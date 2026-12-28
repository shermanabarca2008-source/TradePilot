"""Pruebas sin red y con bases temporales del módulo de rendimiento."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,mock
import httpx
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from app.paper_submission.model import SubmissionError
from app.paper_submission.client import fingerprint
from app.paper_preflight.client import ReadError,PAPER
from app.paper_performance.client import PerformanceReadClient
from app.paper_performance.fifo import fifo_report
from app.paper_performance.history import account_projection,project_history,HISTORY_PARAMS
from app.paper_performance.store import PerformanceStore
from app.paper_performance.service import PerformanceService
from app.paper_performance import routes
from scripts.demo_paper_performance import AT,example_order,example_orders,example_account,example_history,FakeClient,run_demo
from scripts.demo_paper_tracking import fixture,advance
from app.market_data.request_guard import RequestGuard,QuotaExceeded

class TestFIFO(TestCase):
    def test_empty(self):
        r=fifo_report([])
        self.assertIsNone(r['matched_gross_pnl_usd'])
        self.assertIsNone(r['win_rate_fully_matched_sales_pct'])
        self.assertIn('no_matched_closed_sales',r['limitations'])

    def test_single_buy(self):
        r=fifo_report([example_order(1)])
        self.assertEqual(r['local_inventory'][0]['local_gross_cost_usd'],'50.00')
        self.assertIsNone(r['local_inventory'][0]['unrealized_pnl_usd'])
        self.assertIsNone(r['complete_local_gross_pnl_estimate_usd'])

    def test_fifo_fractional(self):
        r=fifo_report(list(reversed(example_orders())))
        self.assertEqual(r['matched_gross_cost_usd'],'61.00')
        self.assertEqual(r['matched_gross_pnl_usd'],'11.00')
        self.assertEqual(r['matched_return_on_cost_pct'],'18.0328')
        self.assertEqual(r['local_inventory'][0]['local_gross_cost_usd'],'16.50')
        self.assertEqual([x['buy_submission_id'] for x in r['sales'][0]['lots']],[1,2])

    def test_loss(self):
        r=fifo_report([example_order(1),example_order(2,'sell','0.5','90')])
        self.assertEqual(r['matched_gross_pnl_usd'],'-5.00')
        self.assertEqual(r['losing_sales'],1)
        self.assertEqual(r['profit_factor_fully_matched_sales'],'0.0000')

    def test_breakeven(self):
        r=fifo_report([example_order(1),example_order(2,'sell')])
        self.assertEqual(r['breakeven_sales'],1)
        self.assertEqual(r['matched_gross_pnl_usd'],'0.00')
        self.assertIsNone(r['profit_factor_fully_matched_sales'])

    def test_profit_factor(self):
        r=fifo_report([example_order(1),example_order(2,'sell','0.25','120'),
                       example_order(3,'sell','0.25','90')])
        self.assertEqual(r['profit_factor_fully_matched_sales'],'2.0000')
        self.assertEqual(r['win_rate_fully_matched_sales_pct'],'50.0000')

    def test_unmatched(self):
        r=fifo_report([example_order(1,'sell')])
        self.assertIsNone(r['matched_gross_pnl_usd'])
        self.assertEqual(r['unmatched_sales_by_symbol'],{'AAPL':'0.5'})
        self.assertFalse(r['sales'][0]['fully_matched'])

    def test_partially_matched(self):
        r=fifo_report([example_order(1),example_order(2,'sell','0.6','120')])
        self.assertEqual(r['matched_gross_pnl_usd'],'10.00')
        self.assertIsNone(r['complete_local_gross_pnl_estimate_usd'])
        self.assertEqual(r['fully_matched_sale_count'],0)

    def test_no_cross_symbol(self):
        r=fifo_report([example_order(1),example_order(2,'sell',symbol='MSFT')])
        self.assertEqual(r['unmatched_sales_by_symbol'],{'MSFT':'0.5'})
        self.assertIsNone(r['matched_gross_pnl_usd'])

    def test_partial_canceled(self):
        r=fifo_report([example_order(1,broker_status='canceled',filled_qty='0.2'),
                       example_order(2,'sell','0.2','110',broker_status='expired')])
        self.assertEqual(r['matched_gross_pnl_usd'],'2.00')

    def test_rejected_zero(self):
        row=example_order(1,broker_status='rejected',filled_qty='0')
        row['observation']['filled_avg_price']=None
        r=fifo_report([row])
        self.assertEqual(r['terminal_order_count'],1)
        self.assertEqual(r['terminal_orders_with_fills_used'],0)

    def test_abort(self):
        row=example_order(1)
        row.update(state='ABORTED_BEFORE_SEND',observation=None)
        self.assertEqual(fifo_report([row])['terminal_order_count'],0)

    def test_unknown_blocks_later_basis(self):
        rows=example_orders()
        rows[0].update(state='UNKNOWN',blocks_new_submissions=True,observation=None)
        r=fifo_report(rows)
        self.assertEqual(r['unresolved_count'],1)
        self.assertEqual(r['ignored_after_uncertain_count'],2)
        self.assertIsNone(r['matched_gross_pnl_usd'])

    def test_open_partial_not_used(self):
        row=example_order(1)
        row['blocks_new_submissions']=True
        row['observation'].update(terminal=False,broker_status='partially_filled',filled_qty='0.2')
        self.assertEqual(fifo_report([row])['local_inventory'],[])

    def test_duplicate_order(self):
        rows=example_orders()
        rows[1]['observation']['broker_order_id']=rows[0]['observation']['broker_order_id']
        self.assertEqual(fifo_report(rows)['data_issues'][0]['reason'],'duplicate_broker_order_identity')

    def test_duplicate_id(self):
        with self.assertRaises(SubmissionError):
            fifo_report([example_order(1),example_order(1)])

    def test_fill_invalid(self):
        for change in ({'filled_qty':'0.6'},{'filled_avg_price':'0'},
                       {'filled_avg_price':'102'},{'filled_qty':'0.3'},
                       {'broker_status':'new'}, {'terminal':False}):
            with self.subTest(change=change):
                row=example_order(1)
                row['observation'].update(change)
                self.assertEqual(fifo_report([row])['data_issue_count'],1)

    def test_no_actual_net_or_basis_claim(self):
        r=fifo_report(example_orders())
        self.assertIsNone(r['net_realized_pnl_usd'])
        self.assertFalse(r['actual_fees_verified'])
        self.assertFalse(r['actual_cost_basis_verified'])
        self.assertFalse(r['profitable_strategy_validated'])

class TestProjection(TestCase):
    def test_account(self):
        key,r=account_projection(example_account())
        self.assertEqual(key,fingerprint(example_account()))
        self.assertNotIn('id',r)
        self.assertNotIn(key,str(r))
        self.assertEqual(r['equity_minus_reference_usd'],'15.00')
        self.assertEqual(r['equity_change_vs_reference_pct'],'5.0000')
        self.assertTrue(r['equity_comparison_is_not_investment_return'])

    def test_bad_currency_or_identity(self):
        for change in ({'currency':'EUR'},{'id':'invalid'}):
            with self.subTest(change=change),self.assertRaises(SubmissionError):
                account_projection({**example_account(),**change})

    def test_account_inconsistent(self):
        with self.assertRaises(SubmissionError):
            account_projection({**example_account(),'equity':'600'})

    def test_account_invalid(self):
        with self.assertRaises(SubmissionError):
            account_projection({**example_account(),'long_market_value':True})

    def test_no_last_equity(self):
        _,r=account_projection({**example_account(),'last_equity':'0'})
        self.assertIsNone(r['raw_equity_change_vs_previous_close_pct'])

    def test_history(self):
        r=project_history(example_history(),AT)
        self.assertEqual(r['raw_sampled_equity_change_pct'],'5.0000')
        self.assertEqual(r['raw_sampled_equity_drawdown_pct'],'2.5806')
        self.assertEqual(r['latest_valued_point']['provider_profit_loss_pct'],'1.6129')
        self.assertIsNone(r['cashflow_adjusted_portfolio_return_pct'])

    def test_cashflow_preserved(self):
        r=project_history(example_history(),AT)
        self.assertEqual(r['points'][1]['cashflow_by_type'],{'CSD':'10'})
        self.assertEqual(r['nonzero_cashflow_entries'],1)

    def test_missing_cashflows(self):
        raw=example_history()
        del raw['cashflow']
        r=project_history(raw,AT)
        self.assertFalse(r['cashflow_fields_present'])
        self.assertIsNone(r['nonzero_cashflow_entries'])

    def test_null_gaps(self):
        raw=example_history()
        raw['equity'][1]=None
        raw['profit_loss_pct'][1]=None
        r=project_history(raw,AT)
        self.assertEqual(r['missing_equity_points'],1)
        self.assertIsNone(r['points'][1]['equity_usd'])
        self.assertIsNone(r['points'][1]['provider_profit_loss_pct'])

    def test_empty_history(self):
        raw={'timeframe':'1D','base_value':None,'timestamp':[],'equity':[],
             'profit_loss':[],'profit_loss_pct':[]}
        r=project_history(raw,AT)
        self.assertEqual(r['status'],'NO_VALUED_HISTORY')
        self.assertIsNone(r['raw_sampled_equity_change_pct'])

    def test_unfunded(self):
        raw=example_history()
        raw['equity']=[0,0,0,0]
        r=project_history(raw,AT)
        self.assertIsNone(r['raw_sampled_equity_drawdown_pct'])

    def test_invalid_history(self):
        for change in ({'timeframe':'5Min'},{'equity':[300]},
                       {'cashflow':{'CSD':[0]}},{'timestamp':[1,2,3,4]},
                       {'profit_loss':[0,1,2,'NaN']},{'base_value_asof':'invalid'}):
            with self.subTest(change=change),self.assertRaises(SubmissionError):
                project_history({**example_history(),**change},AT)

    def test_duplicate_or_future_timestamp(self):
        for dates in ([int(AT.timestamp())]*4,
                      [int((AT+timedelta(days=i+1)).timestamp()) for i in range(4)]):
            with self.subTest(dates=dates),self.assertRaises(SubmissionError):
                project_history({**example_history(),'timestamp':dates},AT)

class TestService(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'p.sqlite3'
        self.clock=AT
        self.store=PerformanceStore(self.path,clock=lambda:self.clock.timestamp())
        self.client=mock.Mock(spec=FakeClient)
        self.client.account_raw.return_value=example_account()
        self.client.portfolio_history.return_value=example_history()
        self.guard=RequestGuard(Path(self.tmp.name)/'quota.sqlite3',minute_limit=2,daily_limit=24,
                                clock=lambda:self.clock.timestamp())
        self.svc=PerformanceService(store=self.store,client_factory=lambda:self.client,
                     clock=lambda:self.clock,guarded=lambda key,fn:self.guard.run(key,0,fn),
                     budget=self.guard.stats)

    def test_status_no_network_and_no_quota(self):
        r=self.svc.status()
        self.assertIsNone(r['account_report'])
        self.assertIsNone(r['local_fifo']['matched_gross_pnl_usd'])
        self.assertEqual(self.svc.history()['status'],'NO_SNAPSHOT')
        self.assertEqual(self.svc.trades()['count'],0)
        self.assertEqual(self.guard.stats()['daily_used'],0)
        self.assertEqual(self.client.mock_calls,[])

    def test_refresh(self):
        r=self.svc.refresh()
        self.assertEqual(r['status'],'SNAPSHOT_SAVED')
        self.assertEqual(r['broker_get_attempts'],2)
        self.assertEqual(self.svc.history()['point_count'],4)
        self.assertEqual(self.svc.status()['account_report']['equity_usd'],'315')
        self.assertFalse(r['order_execution_enabled'])
        self.assertEqual(self.guard.stats()['daily_used'],1)

    def test_persistent(self):
        r=self.svc.refresh()
        reopened=PerformanceStore(self.path,clock=lambda:AT.timestamp())
        summary=reopened.performance_summary()
        self.assertEqual(summary['snapshot_id'],r['snapshot_id'])
        self.assertNotIn('points',summary['portfolio_history'])
        self.assertTrue(summary['account_binding_consistent'])

    def test_stale(self):
        self.svc.refresh()
        self.clock+=timedelta(seconds=901)
        self.assertTrue(self.svc.status()['snapshot_stale'])

    def test_invalid_history_keeps_previous(self):
        r=self.svc.refresh()
        self.client.portfolio_history.return_value={}
        self.assertEqual(self.svc.refresh()['status'],'BLOCKED')
        self.assertEqual(self.svc.status()['snapshot_id'],r['snapshot_id'])

    def test_read_error_keeps_previous(self):
        r=self.svc.refresh()
        self.client.portfolio_history.side_effect=ReadError('alpaca_read_timeout')
        blocked=self.svc.refresh()
        self.assertEqual(blocked['reason'],'alpaca_read_timeout')
        self.assertEqual(self.svc.status()['snapshot_id'],r['snapshot_id'])

    def test_changed_account(self):
        self.svc.refresh()
        self.client.account_raw.return_value={**example_account(),'id':'aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa'}
        r=self.svc.refresh()
        self.assertEqual(r['reason'],'paper_account_changed')
        self.assertEqual(self.client.portfolio_history.call_count,1)

    def test_budget(self):
        self.svc.refresh()
        self.svc.refresh()
        with self.assertRaises(QuotaExceeded):
            self.svc.refresh()
        self.assertEqual(self.client.account_raw.call_count,2)

    def test_existing_journal_terminal(self):
        tracker,_,broker,ident,clock=fixture(self.path)
        advance(broker,clock,status='filled',filled_qty=broker.observed['qty'],filled_avg_price='100')
        tracker.sync(ident)
        r=self.svc.status()['local_fifo']
        self.assertEqual(r['terminal_order_count'],1)
        self.assertEqual(len(r['local_inventory']),1)
        self.client.account_raw.return_value=broker.account_raw()
        self.assertEqual(self.svc.refresh()['status'],'SNAPSHOT_SAVED')

    def test_existing_journal_different_account(self):
        fixture(self.path)
        r=self.svc.refresh()
        self.assertEqual(r['reason'],'paper_account_changed')
        self.client.portfolio_history.assert_not_called()

    def test_snapshot_not_mixed_with_new_journal(self):
        self.svc.refresh()
        fixture(self.path)
        r=self.svc.status()
        self.assertFalse(r['account_binding_consistent'])
        self.assertIsNone(r['account_report'])
        self.assertEqual(self.svc.history()['status'],'NO_SNAPSHOT')

    def test_store_rechecks_identity(self):
        self.svc.refresh()
        with self.assertRaises(SubmissionError):
            self.store.save('a'*64,{},{})

    def test_http_routes(self):
        app=FastAPI()
        app.include_router(routes.router)
        with mock.patch.object(routes,'service',self.svc):
            with TestClient(app) as client:
                self.assertEqual(client.get('/paper/performance/status').status_code,200)
                self.assertEqual(client.get('/paper/performance/trades?limit=0').status_code,422)
                self.assertEqual(client.get('/paper/performance/history').json()['status'],'NO_SNAPSHOT')
                self.assertEqual(client.post('/paper/performance/refresh').json()['status'],'SNAPSHOT_SAVED')
                self.assertEqual(client.get('/paper/performance/history').json()['point_count'],4)
                self.assertEqual(client.post('/paper/performance/trades').status_code,405)

    def test_read_client_fixed_hosts(self):
        with mock.patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':'fake','ALPACA_PAPER_SECRET_KEY':'fake'}):
            with mock.patch('app.paper_preflight.client.httpx.get') as get:
                get.side_effect=[httpx.Response(200,json=example_account(),request=httpx.Request('GET',PAPER+'/account')),
                    httpx.Response(200,json=example_history(),request=httpx.Request('GET',PAPER+'/account/portfolio/history'))]
                client=PerformanceReadClient()
                client.account_raw()
                client.portfolio_history()
                self.assertEqual(get.call_args_list[0].args[0],PAPER+'/account')
                self.assertEqual(get.call_args_list[1].args[0],PAPER+'/account/portfolio/history')
                self.assertEqual(get.call_args_list[1].kwargs['params'],HISTORY_PARAMS)
                self.assertFalse(get.call_args.kwargs['follow_redirects'])

    def test_demo(self):
        r=run_demo()
        self.assertTrue(r['synthetic_demo_only'])
        self.assertFalse(r['real_network_used'])
        self.assertEqual(r['fictional_local_fifo']['matched_gross_pnl_usd'],'11.00')
