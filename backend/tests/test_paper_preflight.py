"""Pruebas sin red, credenciales reales ni órdenes."""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.market_data.request_guard import RequestGuard
from app.paper_proposals.model import dedup_key
from app.paper_preflight.client import PaperReadClient, ReadError, PAPER, DATA
from app.paper_preflight.checks import (asset_info, asset_eligible, quote_info,
    entry_size, exit_size, order_observation, reconciliation_id, CheckError)
from app.risk.engine import assess, preview
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project
from app.paper_proposals.store import ProposalStore
from scripts.demo_preflight import run_demo

AT = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc)
BAR = '2026-12-24'
SYMBOL = 'AAPL'
ROOT = 'app.paper_preflight.routes'
URL = '/paper/preflight'


def asset(**kw):
    return {'symbol':SYMBOL,'class':'us_equity','status':'active','tradable':True,
            'fractionable':True,**kw}


def quote(**kw):
    return {'symbol':SYMBOL,'quote':{'bp':'99.9','ap':'100','bs':100,'as':100,
                                    't':AT.isoformat(),**kw}}


def signal(**kw):
    return {'symbol':SYMBOL,'mode':'paper','order_execution_enabled':False,
            'live_trading_enabled':False,'hypothesis':'BULLISH','last_bar_date':BAR,
            'latest_indicators':{'close':'100','atr14':'2'},
            'news_context':{'status':'available'},**kw}


def snapshot():
    return {'started_at':AT-timedelta(seconds=1),'finished_at':AT,
            'account':{'status':'ACTIVE','currency':'USD','account_blocked':False,
                       'trading_blocked':False,'cash':'300','equity':'300',
                       'buying_power':'300','last_equity':'300','long_market_value':'0',
                       'short_market_value':'0'},
            'positions':{'count':0,'positions':[]},
            'orders':{'count':0,'orders':[],'status_filter':'open'},
            'clock':{'timestamp':AT.isoformat(),'is_open':True,
                     'next_close':(AT+timedelta(hours=6)).isoformat()}}


def internal():
    report, i=assess(snapshot(), AT)
    assert not report['block_reasons']
    return i


def proposal():
    return {'symbol':SYMBOL,'bar_date':BAR,'dedup_key':dedup_key(SYMBOL,BAR),
            'evidence':{'reference_estimate':{'notional_cap_usd':'60','risk_budget_usd':'3'}}}


class ChecksTests(unittest.TestCase):
    def test_asset_active_fractionable(self):
        a=asset_info(asset(),SYMBOL)
        self.assertTrue(asset_eligible(a))
        self.assertTrue(a['fractionable'])
        self.assertIsNone(a['min_trade_increment'])

    def test_inactive_asset(self):
        self.assertFalse(asset_eligible(asset_info(asset(status='inactive'),SYMBOL)))
        self.assertFalse(asset_eligible(asset_info(asset(tradable=False),SYMBOL)))

    def test_asset_rejects_identity_class_and_flags(self):
        for bad in (asset(symbol='MSFT'),asset(**{'class':'crypto'}),
                    asset(tradable='true'),asset(fractionable=1),
                    asset(asset_class='crypto'),asset(min_order_size='0')):
            with self.subTest(bad=bad), self.assertRaises(CheckError):
                asset_info(bad,SYMBOL)

    def test_quote_usable(self):
        q=quote_info(quote(),SYMBOL,AT)
        self.assertTrue(q['quote_usable_for_preview'])
        self.assertEqual(q['ask'],'100')

    def test_quote_stale_and_future(self):
        for seconds in (-31,1):
            q=quote_info(quote(t=(AT+timedelta(seconds=seconds)).isoformat()),SYMBOL,AT)
            self.assertIn('quote_stale_or_future',q['block_reasons'])

    def test_quote_wide_spread(self):
        q=quote_info(quote(bp='99'),SYMBOL,AT)
        self.assertIn('quote_spread_over_limit',q['block_reasons'])

    def test_quote_invalid(self):
        for raw in (quote(bp='100'),quote(bp='101'),quote(bp='0'),quote(bs=0),
                    quote(ap='NaN'),quote(t='invalid'),{'symbol':'MSFT','quote':{}},
                    {**quote(),'currency':'EUR'}):
            with self.subTest(raw=raw),self.assertRaises(CheckError):
                quote_info(raw,SYMBOL,AT)

    def size(self,p=None,s=None,i=None,a=None,q=None,plan=None):
        p=p or proposal()
        s=s or signal()
        i=i or internal()
        a=a or asset_info(asset(),SYMBOL)
        q=q or quote_info(quote(),SYMBOL,AT)
        plan=plan or preview(SYMBOL,s,i)['illustrative_plan']
        return entry_size(p,s,i,plan,a,q)

    def test_entry_limits_cost_risk_and_precision(self):
        r=self.size()
        self.assertLessEqual(D(r['estimated_cost_usd']),D('60'))
        self.assertLessEqual(D(r['estimated_loss_at_stop_usd']),D('3'))
        self.assertGreater(D(r['estimated_quantity']),0)
        self.assertFalse(r['broker_quantity_validation_complete'])
        self.assertFalse(r['stop_order_created'])

    def test_original_plan_cap_never_increased(self):
        p=proposal()
        p['evidence']['reference_estimate']['notional_cap_usd']='15'
        self.assertLessEqual(D(self.size(p=p)['estimated_cost_usd']),D('15'))

    def test_fresh_plan_cap(self):
        r=self.size(plan={'risk_budget_usd':'1','notional_cap_usd':'12'})
        self.assertLessEqual(D(r['estimated_cost_usd']),D('12'))
        self.assertLessEqual(D(r['estimated_loss_at_stop_usd']),D('1'))

    def test_cash_exposure_cap(self):
        for key,val in [('cash','8'),('buying_power','8'),('exposure','142')]:
            i=internal()
            i[key]=D(val)
            self.assertLessEqual(D(self.size(i=i)['estimated_cost_usd']),D('8'))

    def test_high_atr_reduces_quantity(self):
        r=self.size(s=signal(latest_indicators={'close':'100','atr14':'10'}))
        self.assertLess(D(r['estimated_quantity']),D(self.size()['estimated_quantity']))
        self.assertLessEqual(D(r['estimated_loss_at_stop_usd']),D('3'))

    def test_whole_share_too_expensive(self):
        with self.assertRaisesRegex(CheckError,'size_below_minimum'):
            self.size(a=asset_info(asset(fractionable=False),SYMBOL))

    def test_whole_share_allowed(self):
        r=self.size(a=asset_info(asset(fractionable=False),SYMBOL),
                    q=quote_info(quote(bp='19.99',ap='20'),SYMBOL,AT),
                    s=signal(latest_indicators={'close':'20','atr14':'0.2'}))
        qty=D(r['estimated_quantity'])
        self.assertEqual(qty,qty.to_integral_value())
        self.assertGreater(qty,0)

    def test_explicit_step_and_visible_size(self):
        r=self.size(a=asset_info(asset(min_trade_increment='0.05'),SYMBOL),
                    q=quote_info(quote(**{'as':'0.26'}),SYMBOL,AT))
        self.assertEqual(D(r['estimated_quantity']),D('0.25'))

    def test_minimum_and_precision(self):
        for a in (asset(min_order_size='1'),asset(min_trade_increment='0.000000003')):
            with self.subTest(a=a),self.assertRaises(CheckError):
                self.size(a=asset_info(a,SYMBOL))

    def test_drift_over_limit(self):
        with self.assertRaisesRegex(CheckError,'price_drift'):
            self.size(q=quote_info(quote(bp='106.9',ap='107'),SYMBOL,AT))

    def test_exit_only_existing_long(self):
        i=internal()
        i['held'][SYMBOL]={'quantity':D('0.5'),'value':D('50')}
        r=exit_size(SYMBOL,i,asset_info(asset(),SYMBOL),quote_info(quote(),SYMBOL,AT))
        self.assertEqual(r['observed_long_quantity'],'0.5')
        self.assertFalse(r['available_to_sell_verified'])
        with self.assertRaisesRegex(CheckError,'exit_position_unverified'):
            exit_size('MSFT',i,asset_info(asset(),SYMBOL),quote_info(quote(),SYMBOL,AT))

    def test_exit_insufficient_visible_bid(self):
        i=internal()
        i['held'][SYMBOL]={'quantity':D('2'),'value':D('200')}
        with self.assertRaisesRegex(CheckError,'visible_bid_size'):
            exit_size(SYMBOL,i,asset_info(asset(),SYMBOL),quote_info(quote(bs=1),SYMBOL,AT))

    def test_reconciliation_id_stable(self):
        p=proposal()
        key=reconciliation_id(p)
        self.assertEqual(key,reconciliation_id(deepcopy(p)))
        self.assertEqual(len(key),45)
        p['dedup_key']='wrong'
        with self.assertRaises(CheckError):
            reconciliation_id(p)

    def test_order_observation_not_found_and_found(self):
        k=reconciliation_id(proposal())
        self.assertFalse(order_observation(None,k,SYMBOL)['broker_order_observed'])
        raw={'client_order_id':k,'symbol':SYMBOL,'status':'filled','side':'buy',
             'filled_qty':'0.5','filled_avg_price':'100','secret':'never return'}
        r=order_observation(raw,k,SYMBOL)
        self.assertTrue(r['broker_order_observed'])
        self.assertNotIn('secret',r)
        for bad in ({**raw,'client_order_id':'other'},{**raw,'filled_qty':'-1'}):
            with self.assertRaises(CheckError):
                order_observation(bad,k,SYMBOL)

    def test_demo(self):
        r=run_demo()
        self.assertTrue(r['synthetic_data'])
        self.assertFalse(r['submitted_to_broker'])
        self.assertEqual(r['status'],'SYNTHETIC_CHECKS_PASS')


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':'fake-key',
                                         'ALPACA_PAPER_SECRET_KEY':'fake-secret'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def response(self,code,data=None):
        return httpx.Response(code,json=data or {},request=httpx.Request('GET',PAPER))

    def test_fixed_get_hosts_and_params(self):
        with patch('app.paper_preflight.client.httpx.get',return_value=self.response(200)) as get:
            c=PaperReadClient()
            c.asset(SYMBOL)
            c.quote(SYMBOL)
            c.order_lookup(reconciliation_id(proposal()))
            self.assertEqual(get.call_args_list[0].args[0],PAPER+'/assets/AAPL')
            self.assertEqual(get.call_args_list[1].args[0],DATA+'/stocks/AAPL/quotes/latest')
            self.assertEqual(get.call_args_list[1].kwargs['params'],{'feed':'iex','currency':'USD'})
            self.assertEqual(get.call_args_list[2].args[0],PAPER+'/orders:by_client_order_id')
            self.assertFalse(get.call_args_list[0].kwargs['follow_redirects'])
            self.assertFalse(get.call_args_list[0].kwargs['trust_env'])

    def test_missing_credentials(self):
        with patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':''}),self.assertRaises(ReadError):
            PaperReadClient()

    def test_invalid_symbol_and_client_id_never_network(self):
        with patch('app.paper_preflight.client.httpx.get') as get:
            c=PaperReadClient()
            for call in (lambda:c.asset('AAPL/../../account'),lambda:c.order_lookup('x')):
                with self.assertRaises(ReadError):
                    call()
            get.assert_not_called()

    def test_rejected_status_sanitized(self):
        for code in (401,403,429,302):
            with patch('app.paper_preflight.client.httpx.get',return_value=self.response(code,{'message':'SECRET'})):
                with self.assertRaises(ReadError) as e:
                    PaperReadClient().quote(SYMBOL)
                self.assertEqual(e.exception.status,code)
                self.assertNotIn('SECRET',str(e.exception))

    def test_404_only_lookup_returns_absence(self):
        with patch('app.paper_preflight.client.httpx.get',return_value=self.response(404)):
            c=PaperReadClient()
            self.assertIsNone(c.order_lookup(reconciliation_id(proposal())))
            with self.assertRaises(ReadError):
                c.asset(SYMBOL)


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path=Path(self.temp.name)
        self.seconds=int(AT.timestamp())
        self.journal=ShadowJournal(path/'shadow.sqlite3',clock=lambda:self.seconds)
        self.store=ProposalStore(path/'shadow.sqlite3',clock=lambda:self.seconds)
        s=signal()
        i=internal()
        plan=preview(SYMBOL,s,i)['illustrative_plan']
        raw={'symbol':SYMBOL,'category':'stock','mode':'paper','order_execution_enabled':False,
             'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
             'decision':'LIMITS_PASS_SIMULATION','strategy_hypothesis':'BULLISH',
             'last_bar_date':BAR,'reasons':['historical_estimate_only'],'illustrative_plan':plan}
        event,_=self.journal.reserve(SYMBOL,'stock','manual',False)
        decision,data=project(SYMBOL,'stock',raw)
        event=self.journal.finish(event['id'],decision,data,False)
        p=self.store.from_shadow(event['id'],False)['proposal']
        self.pid=p['id']
        self.store.review(self.pid,'acknowledge',False)
        self.broker=Mock()
        self.broker.asset.return_value=asset()
        self.broker.quote.return_value=quote()
        self.broker.order_lookup.return_value=None
        self.collect=Mock(return_value=snapshot())
        self.strategy=Mock(return_value=s)
        self.paused=Mock(return_value=False)
        for name,value in {
            'proposals':self.store,'guard':RequestGuard(path/'quota.sqlite3',2,24,clock=lambda:self.seconds),
            'now':lambda:AT, 'pause':self.paused,'collect':self.collect,'strategy':self.strategy,
            'PaperReadClient':Mock(return_value=self.broker)}.items():
            p=patch(ROOT+'.'+name,value)
            p.start()
            self.addCleanup(p.stop)
        self.http=TestClient(app)
        self.addCleanup(self.http.close)

    def check(self):
        r=self.http.post(URL+'/check',params={'proposal_id':self.pid})
        self.assertEqual(r.status_code,200,r.text)
        v=r.json()
        for field in ('order_execution_enabled','live_trading_enabled','execution_authorized',
                      'submitted_to_broker','risk_validated','backtest_validated'):
            self.assertIs(v[field],False)
        return v

    def test_check_with_real_local_proposal(self):
        r=self.check()
        self.assertEqual(r['status'],'CHECKS_PASS_REVIEW_ONLY',r)
        self.assertTrue(r['market_session_verified'])
        self.assertEqual(r['sizing_estimate']['maximum_cost_budget_usd'],'60.00')
        self.assertEqual(r['reconciliation']['lookup_status'],'NOT_FOUND_AT_QUERY')

    def test_pause_no_provider(self):
        self.paused.return_value=True
        self.assertIn('manual_pause',self.check()['reasons'])
        self.collect.assert_not_called()
        self.broker.quote.assert_not_called()

    def test_expired_proposal_no_provider(self):
        self.seconds+=301
        self.assertIn('proposal_not_acknowledged_or_expired',self.check()['reasons'])
        self.collect.assert_not_called()

    def test_closed_market_no_quote(self):
        self.collect.return_value['clock']['is_open']=False
        self.assertIn('market_closed',self.check()['reasons'])
        self.strategy.assert_not_called()
        self.broker.quote.assert_not_called()

    def test_changed_strategy_blocks(self):
        self.strategy.return_value['hypothesis']='WAIT'
        self.assertIn('fresh_risk_or_signal_disagrees',self.check()['reasons'])
        self.broker.asset.assert_not_called()

    def test_changed_bar_blocks(self):
        self.strategy.return_value['last_bar_date']='2026-12-23'
        self.assertIn('strategy_bar_changed_or_unverified',self.check()['reasons'])

    def test_existing_order_blocks(self):
        self.broker.order_lookup.return_value={
            'client_order_id':reconciliation_id(proposal()),'symbol':SYMBOL,
            'status':'filled','side':'buy'}
        self.assertIn('broker_order_id_already_observed',self.check()['reasons'])
        self.broker.quote.assert_not_called()

    def test_stale_quote_blocks(self):
        self.broker.quote.return_value=quote(t=(AT-timedelta(seconds=31)).isoformat())
        self.assertIn('quote_stale_or_future',self.check()['reasons'])

    def test_near_close_blocks(self):
        self.collect.return_value['clock']['next_close']=(AT+timedelta(seconds=30)).isoformat()
        self.assertIn('market_close_too_near_or_unverified',self.check()['reasons'])

    def test_snapshot_stale_blocks(self):
        self.collect.return_value['started_at']=AT-timedelta(seconds=31)
        self.assertIn('snapshot_too_old',self.check()['reasons'])

    def test_proposal_discarded_during_quote(self):
        def discard(_):
            self.store.review(self.pid,'dismiss',False)
            return quote()
        self.broker.quote.side_effect=discard
        self.assertIn('proposal_changed_or_expired',self.check()['reasons'])

    def test_provider_failure_blocks(self):
        self.broker.quote.side_effect=ReadError('alpaca_read_rejected',403)
        r=self.check()
        self.assertEqual(r['provider_http_status'],403)
        self.assertEqual(r['status'],'BLOCKED')

    def test_read_only_instrument_and_persistent_local_quota(self):
        for _ in range(2):
            r=self.http.get(URL+'/instrument',params={'symbol':SYMBOL})
            self.assertEqual(r.status_code,200)
            self.assertFalse(r.json()['market_session_verified'])
        self.assertEqual(self.broker.quote.call_count,2)
        r=self.http.get(URL+'/instrument',params={'symbol':SYMBOL})
        self.assertEqual(r.status_code,429)
        budget=self.http.get(URL+'/status').json()['local_operation_budget']
        self.assertEqual(budget['minute_used'],2)
        self.assertEqual(budget['cache_hits'],0)

    def test_reconcile_during_pause(self):
        self.paused.return_value=True
        r=self.http.get(URL+'/reconcile',params={'proposal_id':self.pid})
        self.assertEqual(r.status_code,200)
        self.assertTrue(r.json()['lookup_is_not_authorization'])
        self.assertFalse(r.json()['reconciliation']['broker_order_observed'])

    def test_unknown_asset_denied(self):
        self.assertEqual(self.http.get(URL+'/instrument',params={'symbol':'BTC/USD'}).status_code,400)
        self.broker.asset.assert_not_called()


if __name__=='__main__':
    unittest.main()
