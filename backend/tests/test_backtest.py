"""Pruebas analíticas, cronología y rutas sin red real."""
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal as D
from math import sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from app.main import app
from scripts.resumen_backtest import render
from app.indicators.calculations import Candle, series
from app.backtest.engine import (Costs, BacktestError, plan_entry, simulate_window,
                                 run_backtest, signal_at, WARMUP, STRATEGIES)
from app.market_data import twelve_data
from app.market_data.twelve_data import MarketDataError
from app.market_data.request_guard import RequestGuard

ROUTE = 'app.backtest.routes'
ENGINE = 'app.backtest.engine'


def candles(n=160, close=100):
    return [Candle(date(2026,1,1)+timedelta(days=i),close,close+1,close-1,close,1000)
            for i in range(n)]


def bar(day, opening, low=None, close=None, high=None):
    close = opening if close is None else close
    low = min(opening,close) if low is None else low
    high = max(opening,close) if high is None else high
    return Candle(day,opening,high,low,close,1000)


def history(n=160,symbol='AAPL'):
    today = datetime.now(timezone.utc).date()
    return {'meta':{'symbol':symbol,'interval':'1day','currency':'USD'},
            'values':[{'datetime':(today-timedelta(days=n-i)).isoformat(),
                       'open':100,'close':100,'high':101,'low':99,'volume':1000}
                      for i in range(n)]}


def simulate(directions, prices=None, atr=2, costs=Costs(0,0), name='adaptive'):
    # Dos velas previas de calentamiento; la primera ejecución ocurre en índice 2.
    n = len(directions)+2
    data = candles(n)
    if prices:
        for i,(opening,low,close) in enumerate(prices,2):
            data[i] = bar(data[i].day,opening,low,close)
    points = [{'atr14':atr,'index':i} for i in range(n)]
    def fake_signal(rows,index,method):
        return directions[index-1]
    with patch(ENGINE+'.signal_at',side_effect=fake_signal):
        return simulate_window(data,points,2,n,name,costs,True)


class SizingTest(unittest.TestCase):
    def test_zero_cost_position_cap(self):
        plan, reason = plan_entry(D(300),D(300),2,D(100),Costs(0,0))
        self.assertIsNone(reason)
        self.assertEqual(plan.qty,D('0.6'))
        self.assertEqual(plan.entry_cost,D('60'))
        self.assertEqual(plan.stop,D('96'))

    def test_atr_risk_budget(self):
        plan, _ = plan_entry(D(300),D(300),10,D(100),Costs(0,0))
        self.assertEqual(plan.qty,D('0.15'))
        self.assertEqual(plan.entry_cost,D('15'))

    def test_includes_both_sides_of_costs_in_risk(self):
        costs = Costs(5,10)
        plan,_ = plan_entry(D(300),D(300),10,D(100),costs)
        expected_loss = plan.entry_cost-costs.net_sale(plan.stop,plan.qty)
        self.assertLessEqual(expected_loss,D(3))
        self.assertLess(plan.qty,D('0.15'))

    def test_cash_cap_and_fraction_precision(self):
        plan,_=plan_entry(D(12),D(300),1,D(99.99),Costs(5,10))
        self.assertLessEqual(plan.entry_cost,D(12))
        self.assertLessEqual(-plan.qty.as_tuple().exponent,8)

    def test_capital_not_increased_by_profit(self):
        plan,_=plan_entry(D(1000),D(1000),2,D(100),Costs(0,0))
        self.assertEqual(plan.entry_cost,D(60))

    def test_no_invalid_stop(self):
        for atr in (0,-1,50,100,None):
            with self.subTest(atr=atr):
                self.assertIsNone(plan_entry(D(300),D(300),atr,D(100),Costs(0,0))[0])

    def test_gap_relative_stop_too_close(self):
        self.assertIsNone(plan_entry(D(300),D(300),0.001,D(100),Costs(5,10))[0])

    def test_too_small_plan(self):
        self.assertIsNone(plan_entry(D(300),D(300),40,D(100),Costs(0,0))[0])

    def test_cost_bounds(self):
        for cost in (-1,101,True,2.5):
            with self.subTest(cost=cost), self.assertRaises(BacktestError):
                Costs(cost,0)


class SimulationTest(unittest.TestCase):
    def test_next_open_and_no_future_signal(self):
        out = simulate(['BULLISH','WAIT'],[(101,100,102),(103,102,104)])
        trade = out['trades'][0]
        self.assertEqual(trade['date'],'2026-01-03')
        self.assertEqual(trade['signal_date'],'2026-01-02')
        self.assertEqual(trade['raw_reference'],'101')
        self.assertEqual(out['entries'],1)
        self.assertTrue(out['held_at_end'])

    def test_bearish_exit_next_open_analytical(self):
        out = simulate(['BULLISH','BEARISH'],[(100,99,105),(110,109,111)])
        self.assertEqual(out['end_equity_net_usd'],'306.00')
        self.assertEqual(out['realized_pnl_usd'],'6.00')
        self.assertEqual(out['entries'],1)
        self.assertEqual(out['closed_trades'],1)
        self.assertEqual(out['win_rate_pct'],'100.0000')
        self.assertEqual(out['trades'][1]['raw_reference'],'110')
        self.assertEqual(out['trades'][1]['signal_date'],'2026-01-03')
        self.assertFalse(out['held_at_end'])

    def test_bearish_without_position_never_short(self):
        out = simulate(['BEARISH','BEARISH'])
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['end_equity_net_usd'],'300.00')

    def test_repeated_bullish_does_not_add(self):
        out = simulate(['BULLISH','BULLISH','BULLISH'])
        self.assertEqual(out['entries'],1)

    def test_intraday_stop_on_entry_day(self):
        out = simulate(['BULLISH'],[(100,95,101)])
        self.assertEqual(out['trades'][1]['reason'],'stop_intraday')
        self.assertEqual(D(out['trades'][1]['raw_reference']),D('96'))
        self.assertEqual(out['realized_pnl_usd'],'-2.40')
        self.assertEqual(out['stop_exits'],1)

    def test_gap_stop_loses_more_than_nominal_budget(self):
        out = simulate(['BULLISH','BULLISH','WAIT'],[(100,99,100),(80,79,81),(82,81,82)])
        self.assertEqual(out['trades'][1]['reason'],'stop_gap')
        self.assertEqual(out['trades'][1]['raw_reference'],'80')
        self.assertEqual(out['realized_pnl_usd'],'-12.00')
        self.assertEqual(out['entries'],1)
        self.assertEqual(out['max_drawdown_pct'],'4.0000')

    def test_gap_stop_wins_priority_over_bearish(self):
        out = simulate(['BULLISH','BEARISH'],[(100,99,100),(80,79,81)])
        self.assertEqual(out['trades'][1]['reason'],'stop_gap')

    def test_intraday_stop_next_session(self):
        out = simulate(['BULLISH','WAIT'],[(100,99,100),(98,95,97)])
        self.assertEqual(out['trades'][1]['reason'],'stop_intraday')
        self.assertEqual(out['trades'][1]['date'],'2026-01-04')

    def test_cooldown_after_gap_loss(self):
        out = simulate(['BULLISH','WAIT','BULLISH'],[(100,99,100),(80,79,81),(82,81,82)])
        self.assertEqual(out['blocked_entries']['previous_session_loss_cooldown'],1)
        self.assertEqual(out['entries'],1)

    def test_floor_prevents_new_entries(self):
        out = simulate(['BULLISH','WAIT','BULLISH','BULLISH'],[(100,99,100),(20,19,20),(21,20,21),(22,21,22)])
        self.assertEqual(out['blocked_entries']['equity_floor'],2)
        self.assertEqual(out['entries'],1)

    def test_held_final_mark_to_liquidation_no_fake_sell(self):
        out = simulate(['BULLISH','WAIT'],[(100,99,102),(104,103,105)])
        self.assertEqual(out['end_equity_net_usd'],'303.00')
        self.assertEqual(out['unrealized_net_pnl_usd'],'3.00')
        self.assertEqual(out['closed_trades'],0)
        self.assertIsNone(out['win_rate_pct'])
        self.assertEqual(len(out['trades']),1)

    def test_fees_and_slippage_reduce_flat_price_equity(self):
        result = simulate(['BULLISH','WAIT'],costs=Costs(5,10))
        self.assertLess(D(result['end_equity_net_usd']),D(300))
        self.assertGreater(D(result['fees_paid_usd']),D(0))
        self.assertGreater(D(result['modeled_slippage_paid_usd']),D(0))
        self.assertGreater(D(result['estimated_unpaid_exit_cost_usd']),D(0))

    def test_cash_benchmark_unchanged(self):
        data=candles(5)
        out=simulate_window(data,series(data),2,5,'cash',Costs(),True)
        self.assertEqual(out['end_equity_net_usd'],'300.00')
        self.assertEqual(out['max_drawdown_pct'],'0.0000')
        self.assertEqual(out['trades'],[])

    def test_buy_hold_baseline_equal_exposure_no_stop(self):
        data=candles(5)
        data[3]=bar(data[3].day,70,60,80)
        data[4]=bar(data[4].day,90,85,110)
        out=simulate_window(data,series(data),2,5,'buy_hold_20pct',Costs(0,0),True)
        self.assertEqual(out['entries'],1)
        self.assertEqual(out['stop_exits'],0)
        self.assertEqual(out['end_equity_net_usd'],'306.00')
        self.assertEqual(out['max_drawdown_pct'],'4.0000')

    def test_cash_plus_realized_unrealized_equation(self):
        out=simulate(['BULLISH','BEARISH','BULLISH','WAIT'],[(100,99,101),(110,109,111),(102,101,103),(104,103,104)])
        self.assertEqual(D(out['end_equity_net_usd']),D(300)+D(out['realized_pnl_usd'])+D(out['unrealized_net_pnl_usd']))


class WindowsTest(unittest.TestCase):
    def test_minimum_data_and_split(self):
        with self.assertRaises(BacktestError):
            run_backtest(candles(139),Costs())
        out=run_backtest(candles(140),Costs())
        self.assertEqual(out['warmup_sessions'],60)
        self.assertEqual([w['sessions'] for w in out['windows']],[40,40])
        self.assertLess(out['windows'][0]['last_session'],out['windows'][1]['first_session'])
        self.assertEqual([r['strategy'] for r in out['windows'][0]['results']],list(STRATEGIES))
        self.assertTrue(all(r['initial_capital_usd']=='300.00' for w in out['windows'] for r in w['results']))

    def test_futures_do_not_change_first_period(self):
        source=candles(160)
        changed=list(source)
        for i in range(110,160):
            changed[i]=bar(changed[i].day,150+i,140+i,160+i)
        first=run_backtest(source,Costs(),True)['windows'][0]
        modified=run_backtest(changed,Costs(),True)['windows'][0]
        self.assertEqual(first,modified)

    def test_deterministic_and_flags(self):
        data=candles(160)
        original=run_backtest(data,Costs(),True)
        self.assertEqual(original,run_backtest(data,Costs(),True))
        for flag in ('historical_news_included','historical_scanner_included','full_risk_policy_reproduced',
                     'backtest_validated','risk_validated','order_execution_enabled','live_trading_enabled'):
            self.assertFalse(original[flag])

    def test_details_opt_in_and_cash_baseline(self):
        out=run_backtest(candles(),Costs())
        self.assertNotIn('trades',out['windows'][0]['results'][0])
        self.assertNotIn('equity_curve',out['windows'][0]['results'][0])
        for window in out['windows']:
            self.assertEqual(window['results'][-1]['end_equity_net_usd'],'300.00')

    def test_real_rules_nontrivial_synthetic_history(self):
        data=[]
        for i in range(200):
            price=100+0.25*i+5*sin(i*0.35)
            data.append(Candle(date(2026,1,1)+timedelta(days=i),price,price+1,price-1,price,1000))
        result=run_backtest(data,Costs(),True)
        for window in result['windows']:
            adaptive=window['results'][0]
            self.assertGreater(adaptive['entries'],0)
            for trade in adaptive['trades']:
                if trade['signal_date'] is not None:
                    self.assertLess(trade['signal_date'],trade['date'])
            self.assertEqual(len(adaptive['equity_curve']),window['sessions'])

    def test_final_bar_signal_not_consumed(self):
        data=candles(5)
        with patch(ENGINE+'.signal_at',return_value='WAIT') as mock:
            simulate_window(data,series(data),2,5,'adaptive',Costs())
        self.assertEqual([call.args[1] for call in mock.call_args_list],[1,2,3])

    def test_unsorted_rejected(self):
        with self.assertRaises(BacktestError):
            run_backtest(list(reversed(candles())),Costs())

    def test_rule_selection_and_exact_previous_rows(self):
        points=[{'index':i} for i in range(4)]
        output={'technical_hypothesis':'BULLISH','strategies':[{'strategy':'trend_following','hypothesis':'BULLISH'},
                {'strategy':'mean_reversion','hypothesis':'WAIT'}]}
        with patch(ENGINE+'.evaluate',return_value=output) as rule:
            self.assertEqual(signal_at(points,2,'mean_reversion'),'WAIT')
            rule.assert_called_once_with(points[1],points[2])


class SummaryTest(unittest.TestCase):
    def test_table_and_error(self):
        out={'symbol':'AAPL',**run_backtest(candles(),Costs())}
        summary=render(out)
        self.assertIn('AAPL',summary)
        self.assertIn('later_period',summary)
        self.assertIn('Mantener 20%',summary)
        with self.assertRaisesRegex(ValueError,'quota'):
            render({'detail':'quota'})


class EndpointTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
        p=patch(ROUTE+'.TwelveDataClient')
        self.market=p.start()
        self.addCleanup(p.stop)
        self.market.return_value.get_history.return_value=history()

    def test_endpoint_and_no_execution(self):
        res=self.client.get('/backtest/run?symbol=aapl')
        self.assertEqual(res.status_code,200,res.text)
        data=res.json()
        self.assertEqual(data['symbol'],'AAPL')
        self.assertEqual(len(data['windows']),2)
        self.assertFalse(data['order_execution_enabled'])
        self.assertFalse(data['backtest_validated'])
        self.market.return_value.get_history.assert_called_once_with('AAPL','1day',200)

    def test_unknown_and_unsupported_assets_no_api(self):
        for symbol in ('UNKNOWN','BTC/USD','EUR/USD'):
            self.assertEqual(self.client.get('/backtest/run',params={'symbol':symbol}).status_code,400)
        self.market.assert_not_called()

    def test_etf_and_details(self):
        self.market.return_value.get_history.return_value=history(symbol='SPY')
        data=self.client.get('/backtest/run?symbol=SPY&details=true&fee_bps=0&slippage_bps=0').json()
        self.assertEqual(data['category'],'etf')
        self.assertIn('equity_curve',data['windows'][0]['results'][0])
        self.assertEqual(data['costs_per_side']['fee_bps'],0)

    def test_bad_costs_no_api(self):
        for query in ('fee_bps=-1','fee_bps=101','slippage_bps=1.25'):
            self.assertEqual(self.client.get('/backtest/run?symbol=AAPL&'+query).status_code,422)
        self.market.assert_not_called()

    def test_history_short_rejected(self):
        self.market.return_value.get_history.return_value=history(100)
        self.assertEqual(self.client.get('/backtest/run?symbol=AAPL').status_code,422)

    def test_quota_and_no_post(self):
        self.market.return_value.get_history.side_effect=MarketDataError('Quota',429)
        self.assertEqual(self.client.get('/backtest/run?symbol=AAPL').status_code,429)
        self.assertEqual(self.client.post('/backtest/run',json={'symbol':'AAPL'}).status_code,405)


class CacheTest(unittest.TestCase):
    def test_indicators_and_backtest_share_one_market_credit(self):
        with TemporaryDirectory() as tmp:
            guard=RequestGuard(Path(tmp)/'credits.sqlite3',clock=lambda:100)
            payload=history()
            def fake(url,**kwargs):
                self.assertEqual(url,'https://api.twelvedata.com/time_series')
                self.assertEqual(kwargs['params']['outputsize'],200)
                return httpx.Response(200,json=payload,request=httpx.Request('GET',url))
            with (patch.dict('os.environ',{'TWELVEDATA_API_KEY':'test-only'}),
                  patch.object(twelve_data,'guard',guard),
                  patch.object(httpx,'get',side_effect=fake) as get,
                  patch.object(httpx,'post') as post):
                client=TestClient(app)
                for path in ('/analysis/indicators?symbol=AAPL&points=2',
                             '/backtest/run?symbol=AAPL',
                             '/backtest/run?symbol=AAPL&details=true'):
                    res=client.get(path)
                    self.assertEqual(res.status_code,200,res.text)
                self.assertEqual(get.call_count,1)
                self.assertEqual(guard.stats()['daily_used'],1)
                post.assert_not_called()


if __name__=='__main__':
    unittest.main()
