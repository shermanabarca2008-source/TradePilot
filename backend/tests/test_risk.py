"""Pruebas de política, cálculos Decimal e integración exclusivamente simulada."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app.main import app
from app.brokers.alpaca_paper import PaperBrokerError
from app.risk.engine import assess, preview
from app.risk.policy import number, RiskDataError

NOW = datetime(2026,12,28,15,tzinfo=timezone.utc)
ROUTE = 'app.risk.routes'


def position(symbol='AAPL', mv='20', qty='0.2', **changes):
    return {'symbol':symbol,'asset_class':'us_equity','side':'long','market_value':mv,
            'qty':qty,**changes}


def snapshot(now=NOW, positions=(), orders=(), account=None, clock=None):
    total = sum((Decimal(p['market_value']) for p in positions),Decimal(0))
    return {'started_at':now-timedelta(seconds=1),'finished_at':now,
        'account':{'status':'ACTIVE','currency':'USD','cash':str(Decimal(300)-total),
                   'equity':'300','last_equity':'300','buying_power':'600',
                   'long_market_value':str(total),'short_market_value':'0',
                   'account_blocked':False,'trading_blocked':False,'trade_suspended_by_user':False,
                   **(account or {})},
        'positions':{'positions':list(positions),'count':len(positions)},
        'orders':{'orders':list(orders),'count':len(orders),'status_filter':'open'},
        'clock':{'timestamp':now.isoformat(),'is_open':True,**(clock or {})}}


def signal(symbol='AAPL', hypothesis='BULLISH', close=100, atr=2, news='available', **changes):
    return {'symbol':symbol,'mode':'paper','order_execution_enabled':False,'live_trading_enabled':False,
            'hypothesis':hypothesis,'latest_indicators':{'close':close,'atr14':atr},
            'news_context':{'status':news},'last_bar_date':'2026-12-24',**changes}


class RiskEngineTest(unittest.TestCase):
    def test_empty_account_passes(self):
        report,internal = assess(snapshot(),NOW)
        self.assertEqual(report['status'],'CHECKS_PASSED')
        self.assertEqual(internal['base'],Decimal('300'))
        self.assertEqual(report['metrics']['previous_close_equity_usd'],'300')
        self.assertFalse(report['metrics']['previous_close_baseline_verified_by_tradepilot'])

    def test_exact_daily_limit_blocks(self):
        report,_ = assess(snapshot(account={'equity':'294','cash':'294'}),NOW)
        self.assertIn('daily_decline_limit',report['block_reasons'])

    def test_daily_gain_not_drawdown(self):
        report,_ = assess(snapshot(account={'equity':'310','cash':'310'}),NOW)
        self.assertNotIn('daily_decline_limit',report['block_reasons'])

    def test_equity_floor(self):
        report,_ = assess(snapshot(account={'equity':'270','cash':'270','last_equity':'270'}),NOW)
        self.assertIn('equity_floor_reached',report['block_reasons'])

    def test_fail_closed_missing_and_invalid_fields(self):
        for value in (None,'NaN','Infinity',True,'0','-10'):
            with self.subTest(value=value):
                report,internal = assess(snapshot(account={'last_equity':value}),NOW)
                self.assertEqual(report['status'],'BLOCKED')
                self.assertIsNone(internal)

    def test_flags_must_be_false(self):
        for value in (None,True,0,'false'):
            with self.subTest(value=value):
                report,_ = assess(snapshot(account={'trading_blocked':value}),NOW)
                self.assertIn('account_blocked_or_unverified',report['block_reasons'])

    def test_margin_or_short_blocked(self):
        report,_=assess(snapshot(account={'cash':'-10','long_market_value':'310','short_market_value':'-5'}),NOW)
        self.assertIn('margin_or_short_exposure',report['block_reasons'])

    def test_open_orders_any_asset(self):
        report,_ = assess(snapshot(orders=[{'symbol':'SPY'}]),NOW)
        self.assertIn('open_orders_present',report['block_reasons'])

    def test_missing_positions_and_orders_blocked(self):
        for key in ('positions','orders'):
            broken = snapshot()
            del broken[key]
            report,_ = assess(broken,NOW)
            self.assertEqual(report['status'],'BLOCKED')

    def test_count_mismatch_blocked(self):
        broken=snapshot()
        broken['positions']['count']=1
        report,_=assess(broken,NOW)
        self.assertIn('broker_data_invalid_or_incomplete',report['block_reasons'])

    def test_duplicate_position_blocked(self):
        report,_=assess(snapshot(positions=[position(),position()]),NOW)
        self.assertIn('broker_data_invalid_or_incomplete',report['block_reasons'])

    def test_unsupported_position_blocks(self):
        item={**position(),'asset_class':'crypto'}
        report,_=assess(snapshot(positions=[item]),NOW)
        self.assertIn('unsupported_or_short_position',report['block_reasons'])

    def test_total_exposure_limit(self):
        report,_=assess(snapshot(positions=[position('AAPL','80'),position('SPY','70')]),NOW)
        self.assertIn('total_exposure_limit',report['block_reasons'])

    def test_position_count_limit(self):
        report,_=assess(snapshot(positions=[position('AAPL','20'),position('SPY','20'),position('MSFT','20')]),NOW)
        self.assertIn('position_count_limit',report['block_reasons'])

    def test_individual_position_limit(self):
        report,_=assess(snapshot(positions=[position('AAPL','60')]),NOW)
        self.assertIn('existing_position_limit',report['block_reasons'])

    def test_inconsistent_portfolio(self):
        report,_=assess(snapshot(account={'long_market_value':'20'}),NOW)
        self.assertIn('portfolio_values_inconsistent',report['block_reasons'])

    def test_clock_closed(self):
        report,_=assess(snapshot(clock={'is_open':False}),NOW)
        self.assertIn('market_closed',report['block_reasons'])

    def test_stale_clock(self):
        report,_=assess(snapshot(clock={'timestamp':(NOW-timedelta(seconds=61)).isoformat()}),NOW)
        self.assertIn('market_clock_unverified',report['block_reasons'])

    def test_stale_snapshot(self):
        report,_=assess(snapshot(now=NOW-timedelta(seconds=40)),NOW)
        self.assertIn('snapshot_too_old',report['block_reasons'])

    def test_pending_transfer(self):
        report,_=assess(snapshot(account={'pending_transfer_in':'20'}),NOW)
        self.assertIn('pending_account_transfer',report['block_reasons'])

    def test_number_precision_and_invalid_values(self):
        self.assertEqual(number('0.1'),Decimal('0.1'))
        for value in (True, None, 'NaN','1e100','1e-30',{},'not-a-number'):
            with self.subTest(value=value):
                with self.assertRaises(RiskDataError):
                    number(value)


class PreviewTest(unittest.TestCase):
    def evaluate(self,sig=None,state=None):
        report,internal=assess(state or snapshot(),NOW)
        self.assertEqual(report['status'],'CHECKS_PASSED',report)
        return preview('AAPL',sig or signal(),internal)

    def test_notional_cap_and_no_margin(self):
        out=self.evaluate()
        self.assertEqual(out['decision'],'LIMITS_PASS_SIMULATION')
        plan=out['illustrative_plan']
        self.assertEqual(plan['notional_cap_usd'],'60.00')
        self.assertEqual(plan['risk_budget_usd'],'3.00')
        self.assertEqual(plan['estimated_loss_at_reference_distance_usd'],'2.40')
        self.assertFalse(plan['fractionability_verified'])
        self.assertFalse(plan['stop_order_created'])

    def test_atr_limits_size(self):
        plan=self.evaluate(signal(atr=10))['illustrative_plan']
        self.assertEqual(plan['notional_cap_usd'],'15.00')
        self.assertEqual(plan['estimated_loss_at_reference_distance_usd'],'3.00')

    def test_cash_and_buying_power_caps(self):
        # Lower buying power than cash also constrains notional.
        state=snapshot(account={'buying_power':'12'})
        self.assertEqual(self.evaluate(state=state)['illustrative_plan']['notional_cap_usd'],'12.00')

    def test_capital_above_simulation_target(self):
        state=snapshot(account={'equity':'100000','cash':'100000','last_equity':'100000','buying_power':'200000'})
        self.assertEqual(self.evaluate(state=state)['illustrative_plan']['notional_cap_usd'],'60.00')

    def test_remaining_exposure_caps_size(self):
        state=snapshot(positions=[position('MSFT','55'),position('SPY','55')])
        plan=self.evaluate(state=state)['illustrative_plan']
        self.assertEqual(plan['notional_cap_usd'],'40.00')

    def test_rounding_down_does_not_exceed_risk(self):
        plan=self.evaluate(signal(close=99.99,atr=11.27))['illustrative_plan']
        self.assertLessEqual(Decimal(plan['estimated_loss_at_reference_distance_usd']),Decimal('3'))
        self.assertLessEqual(Decimal(plan['notional_cap_usd']),Decimal('3')*Decimal('99.99')/Decimal('22.54'))

    def test_missing_news_fail_closed_for_entry(self):
        self.assertEqual(self.evaluate(signal(news='insufficient_articles'))['decision'],'BLOCKED')

    def test_no_pyramiding(self):
        self.assertEqual(self.evaluate(state=snapshot(positions=[position()]))['reasons'],['already_holding_symbol'])

    def test_bearish_no_short(self):
        self.assertEqual(self.evaluate(signal(hypothesis='BEARISH'))['decision'],'WAIT')

    def test_bearish_existing_long_review_only(self):
        out=self.evaluate(signal(hypothesis='BEARISH'),snapshot(positions=[position()]))
        self.assertEqual(out['decision'],'REVIEW_EXIT')
        self.assertIsNone(out['illustrative_plan'])

    def test_wait_no_size(self):
        out=self.evaluate(signal(hypothesis='WAIT'))
        self.assertEqual(out['decision'],'WAIT')
        self.assertIsNone(out['illustrative_plan'])

    def test_invalid_atr(self):
        for atr in (0,-1,50,100,None):
            with self.subTest(atr=atr):
                self.assertEqual(self.evaluate(signal(atr=atr))['decision'],'BLOCKED')

    def test_size_below_preview_minimum(self):
        self.assertEqual(self.evaluate(signal(atr=40))['reasons'], ['size_below_preview_minimum'])

    def test_wrong_signal_symbol_mode_flags(self):
        for item in (signal('MSFT'),signal(mode='live'),signal(order_execution_enabled=True)):
            with self.subTest(item=item):
                self.assertEqual(self.evaluate(item)['decision'],'BLOCKED')


class RiskRouteTest(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
        for target,kwargs,attr in [
            (ROUTE+'.collect',{'return_value':snapshot()},'collect'),
            (ROUTE+'.strategy',{'return_value':signal()},'strategy'),
            (ROUTE+'.now',{'return_value':NOW},'clock'),
            ('os.environ',{'TRADEPILOT_RISK_PAUSED':'false'},'env')]:
            patcher=patch.dict(target,kwargs) if target=='os.environ' else patch(target,**kwargs)
            value=patcher.start()
            setattr(self,attr,value)
            self.addCleanup(patcher.stop)

    def test_policy_no_providers(self):
        data=self.client.get('/risk/policy').json()
        self.assertFalse(data['paused'])
        self.assertFalse(data['order_execution_enabled'])
        self.collect.assert_not_called()
        self.strategy.assert_not_called()

    def test_status_and_preview(self):
        data=self.client.get('/risk/status').json()
        self.assertEqual(data['status'],'CHECKS_PASSED')
        self.strategy.assert_not_called()
        out=self.client.get('/risk/preview?symbol=aapl').json()
        self.assertEqual(out['decision'],'LIMITS_PASS_SIMULATION')
        self.assertFalse(out['live_trading_enabled'])
        self.assertFalse(out['risk_validated'])
        self.strategy.assert_called_once_with(symbol='AAPL',include_news=True)

    def test_pause_and_invalid_configuration(self):
        for value in ('true','yes','garbage'):
            with self.subTest(value=value),patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':value}):
                self.assertEqual(self.client.get('/risk/status').json()['block_reasons'],['manual_pause'])
                self.assertEqual(self.client.get('/risk/preview?symbol=AAPL').json()['reasons'],['manual_pause'])
        self.collect.assert_not_called()
        self.strategy.assert_not_called()

    def test_unsupported_asset_and_invalid_symbol(self):
        out=self.client.get('/risk/preview',params={'symbol':'BTC/USD'}).json()
        self.assertEqual(out['decision'],'BLOCKED')
        self.assertEqual(self.client.get('/risk/preview?symbol=UNKNOWN').status_code,400)
        self.collect.assert_not_called()

    def test_market_closed_avoids_market_and_news_queries(self):
        self.collect.return_value=snapshot(clock={'is_open':False})
        out=self.client.get('/risk/preview?symbol=AAPL').json()
        self.assertIn('market_closed',out['reasons'])
        self.strategy.assert_not_called()

    def test_broker_failure_no_trade(self):
        self.collect.side_effect=PaperBrokerError('mock failure',429)
        out=self.client.get('/risk/preview?symbol=AAPL').json()
        self.assertEqual(out['decision'],'BLOCKED')
        self.assertEqual(out['risk_status']['provider_http_status'],429)
        self.strategy.assert_not_called()

    def test_snapshot_expiry_after_strategy(self):
        self.clock.side_effect=[NOW,NOW+timedelta(seconds=31)]
        out=self.client.get('/risk/preview?symbol=AAPL').json()
        self.assertEqual(out['reasons'],['snapshot_too_old'])

    def test_provider_failure_in_strategy(self):
        self.strategy.side_effect=HTTPException(429,'quota')
        out=self.client.get('/risk/preview?symbol=AAPL').json()
        self.assertEqual(out['reasons'],['strategy_unavailable'])
        self.assertEqual(out['strategy_http_status'],429)
        self.assertIsNone(out['illustrative_plan'])

    def test_manual_pause_activated_during_strategy(self):
        with patch(ROUTE+'.pause',side_effect=[False,True]):
            out=self.client.get('/risk/preview?symbol=AAPL').json()
        self.assertEqual(out['reasons'],['manual_pause'])
        self.assertIsNone(out['illustrative_plan'])

    def test_no_post_routes(self):
        for path in ('/risk/preview','/risk/status','/risk/policy'):
            self.assertEqual(self.client.post(path,json={}).status_code,405)


class PaperIntegrationTest(unittest.TestCase):
    def test_only_four_paper_gets_and_no_market_calls(self):
        now=datetime.now(timezone.utc)
        snap=snapshot(now=now,clock={'is_open':False,'next_open':(now+timedelta(hours=1)).isoformat(),
                                            'next_close':(now+timedelta(hours=7)).isoformat()})
        data={'account':snap['account'],'positions':[],'orders':[],'clock':snap['clock']}

        def get(url,**kwargs):
            base='https://paper-api.alpaca.markets/v2/'
            if not url.startswith(base) or url[len(base):] not in data:
                raise AssertionError('Unexpected URL')
            self.assertFalse(kwargs['follow_redirects'])
            if url.endswith('/orders'):
                self.assertEqual(kwargs['params']['status'],'open')
            return httpx.Response(200,json=data[url[len(base):]],request=httpx.Request('GET',url))

        with (patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'false','ALPACA_PAPER_KEY_ID':'mock','ALPACA_PAPER_SECRET_KEY':'mock'}),
              patch.object(httpx,'get',side_effect=get) as mock,
              patch.object(httpx,'post') as post):
            out=TestClient(app).get('/risk/status')
            self.assertEqual(out.status_code,200,out.text)
            self.assertIn('market_closed',out.json()['block_reasons'])
            self.assertEqual(mock.call_count,4)
            post.assert_not_called()


if __name__=='__main__':
    unittest.main()
