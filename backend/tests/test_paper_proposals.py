"""Flujo de revisión, deduplicación durable, expiración y rechazo sin red."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.shadow.journal import ShadowJournal
from app.shadow.observation import project, failure
from app.paper_proposals.model import ProposalError, SOURCE_MAX_AGE, REVIEW_WINDOW
from app.paper_proposals.store import ProposalStore
from scripts.demo_proposals import run_demo
from scripts.prepare_proposal import run
from app.paper_proposals.model import flags

ROUTE='app.paper_proposals.routes'
START=int(datetime(2026,12,28,15,tzinfo=timezone.utc).timestamp())


def payload(symbol='AAPL',category='stock',bar='2026-12-24',entry=True):
    raw={'symbol':symbol,'category':category,'mode':'paper','order_execution_enabled':False,
         'live_trading_enabled':False,'backtest_validated':False,'risk_validated':False,
         'decision':'LIMITS_PASS_SIMULATION' if entry else 'REVIEW_EXIT',
         'strategy_hypothesis':'BULLISH' if entry else 'BEARISH',
         'last_bar_date':bar,'reasons':['historical_estimate_only' if entry else 'existing_long_position_review_only'],
         'illustrative_plan':{'reference_close_usd':'100','notional_cap_usd':'60',
             'risk_budget_usd':'3','estimated_loss_at_reference_distance_usd':'2.40',
             'asset_tradability_verified':False,'fractionability_verified':False,
             'live_price_verified':False,'stop_order_created':False} if entry else None}
    return project(symbol,category,raw)


class LocalFixture(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'test.sqlite3'
        self.clock=START
        self.journal=ShadowJournal(self.path,clock=lambda:self.clock)
        self.store=ProposalStore(self.path,clock=lambda:self.clock)

    def event(self,symbol='AAPL',category='stock',bar='2026-12-24',entry=True,
              paused=False,decision_override=None,alter=None,failed=False):
        event,fresh=self.journal.reserve(symbol,category,'manual',paused)
        self.assertTrue(fresh)
        decision,data=payload(symbol,category,bar,entry)
        if alter:
            data.update(alter)
        if decision_override:
            decision=decision_override
        return self.journal.finish(event['id'],decision,data,failed)

    def create(self,**kw):
        event=self.event(**kw)
        return self.store.from_shadow(event['id'],False)['proposal']

    def assert_refused(self,fn,reason,status=None):
        with self.assertRaises(ProposalError) as e:
            fn()
        self.assertEqual(e.exception.reason,reason)
        if status is not None:
            self.assertEqual(e.exception.status,status)


class StoreTests(LocalFixture):
    def test_created_only_review_and_notification(self):
        p=self.create()
        self.assertEqual(p['state'],'PENDING_REVIEW')
        self.assertEqual(p['direction'],'ENTRY_REVIEW')
        self.assertTrue(p['notification_preview']['requires_review'])
        self.assertEqual(p['notification_preview']['delivery_status'],'not_sent_to_phone')
        self.assertEqual(p['evidence']['reference_estimate']['notional_cap_usd'],'60')
        for k in ('order_execution_enabled','execution_authorized','submitted_to_broker',
                  'live_trading_enabled','review_is_execution_approval','push_notification_sent'):
            self.assertFalse(p[k])
        self.assertNotIn('qty',p)
        self.assertEqual(len(p['dedup_key']),64)

    def test_exit_review_without_sizing_or_short(self):
        p=self.create(entry=False)
        self.assertEqual(p['direction'],'EXIT_REVIEW')
        self.assertIsNone(p['evidence']['reference_estimate'])
        self.assertIn('posición larga',p['notification_preview']['body'])

    def test_source_needs_recent_recorded_candidate(self):
        for decision in ('WAIT','BLOCKED'):
            self.clock+=900
            event=self.event(decision_override=decision)
            self.assert_refused(lambda:self.store.from_shadow(event['id'],False),
                                'source_not_a_directional_review_candidate')
        self.assertEqual(self.store.status(False)['total'],0)

    def test_source_failed_or_paused_rejected(self):
        a=self.event(failed=True)
        self.assert_refused(lambda:self.store.from_shadow(a['id'],False),'source_not_a_directional_review_candidate')
        self.clock+=900
        b=self.event(paused=True)
        self.assert_refused(lambda:self.store.from_shadow(b['id'],False),'source_not_a_directional_review_candidate')

    def test_missing_source_404(self):
        self.assert_refused(lambda:self.store.from_shadow(999,False),'shadow_event_not_found',404)

    def test_source_expiration(self):
        event=self.event()
        self.clock+=SOURCE_MAX_AGE+1
        self.assert_refused(lambda:self.store.from_shadow(event['id'],False),'source_observation_expired')

    def test_closed_bar_validation(self):
        for bar in ('2026-12-28','2026-12-23','2026-12-29','2026-12-24T00:00:00'):
            self.clock+=900
            event=self.event(alter={'last_bar_date':bar})
            self.assert_refused(lambda:self.store.from_shadow(event['id'],False),'source_observation_invalid')

    def test_corrupt_estimate_and_policy_rejected(self):
        for changes in ({'reference_estimate':{'notional_cap_usd':'1000'}},
                        {'risk_policy_version':'unknown'},
                        {'strategy_hypothesis':'BEARISH'},
                        {'ruleset':'unknown'}):
            self.clock+=900
            event=self.event(alter=changes)
            self.assert_refused(lambda:self.store.from_shadow(event['id'],False),'source_observation_invalid')

    def test_not_latest_observation(self):
        first=self.event()
        self.clock+=60
        self.event(paused=True)
        self.assert_refused(lambda:self.store.from_shadow(first['id'],False),'source_is_not_latest_observation')

    def test_same_event_idempotent_after_restart(self):
        p=self.create()
        other=ProposalStore(self.path,clock=lambda:self.clock)
        second=other.from_shadow(p['source_event_id'],False)
        self.assertFalse(second['created'])
        self.assertEqual(second['proposal']['id'],p['id'])
        self.assertEqual(other.status(False)['total'],1)
        self.assertEqual(len(other.audit(p['id'],False)['events']),1)

    def test_concurrent_creation_one_winner(self):
        event=self.event()
        def create(_):
            worker=ProposalStore(self.path,clock=lambda:self.clock)
            return worker.from_shadow(event['id'],False)
        with ThreadPoolExecutor(max_workers=4) as pool:
            result=list(pool.map(create,range(4)))
        self.assertEqual(sum(r['created'] for r in result),1)
        self.assertEqual(len({r['proposal']['id'] for r in result}),1)

    def test_new_event_same_bar_no_second_or_opposite_proposal(self):
        first=self.create()
        self.clock+=900
        second=self.event(entry=False)
        result=self.store.from_shadow(second['id'],False)
        self.assertFalse(result['created'])
        self.assertEqual(result['reason'],'symbol_bar_already_reserved')
        self.assertEqual(result['proposal']['id'],first['id'])
        self.assertEqual(result['proposal']['state'],'EXPIRED')

    def test_new_closed_bar_can_create(self):
        first=self.create()
        self.clock+=86400
        second=self.event(bar='2026-12-28')
        result=self.store.from_shadow(second['id'],False)
        self.assertTrue(result['created'])
        self.assertNotEqual(result['proposal']['id'],first['id'])

    def test_acknowledge_is_not_approval_and_idempotent(self):
        p=self.create()
        result=self.store.review(p['id'],'acknowledge',False)
        self.assertTrue(result['review_applied'])
        self.assertEqual(result['proposal']['state'],'ACKNOWLEDGED')
        self.assertFalse(result['proposal']['execution_authorized'])
        self.assertFalse(result['proposal']['review_is_execution_approval'])
        second=self.store.review(p['id'],'acknowledge',False)
        self.assertFalse(second['review_applied'])
        self.assertEqual(len(self.store.audit(p['id'],False)['events']),2)

    def test_discard_after_ack_and_no_reactivation(self):
        p=self.create()
        self.store.review(p['id'],'acknowledge',False)
        result=self.store.review(p['id'],'dismiss',False)
        self.assertEqual(result['proposal']['state'],'DISMISSED')
        denied=self.store.review(p['id'],'acknowledge',False)
        self.assertFalse(denied['review_applied'])
        self.assertEqual(denied['proposal']['state'],'DISMISSED')

    def test_expired_draft_cannot_be_reviewed(self):
        p=self.create()
        self.clock+=REVIEW_WINDOW
        out=self.store.review(p['id'],'acknowledge',False)
        self.assertFalse(out['review_applied'])
        self.assertEqual(out['proposal']['state'],'EXPIRED')
        self.assertFalse(self.store.from_shadow(p['source_event_id'],False)['created'])

    def test_acknowledged_review_also_expires(self):
        p=self.create()
        self.store.review(p['id'],'acknowledge',False)
        self.clock+=REVIEW_WINDOW
        self.assertEqual(self.store.get(p['id'],False)['state'],'EXPIRED')
        self.assertEqual([r['new_state'] for r in self.store.audit(p['id'],False)['events']],
                         ['PENDING_REVIEW','ACKNOWLEDGED','EXPIRED'])

    def test_pause_cancels_and_blocks_new(self):
        p=self.create()
        paused=self.store.review(p['id'],'acknowledge',True)
        self.assertEqual(paused['proposal']['state'],'CANCELED_PAUSE')
        self.assertFalse(paused['review_applied'])
        self.clock+=60
        other=self.event(symbol='MSFT')
        self.assert_refused(lambda:self.store.from_shadow(other['id'],True),'manual_pause')
        self.assertEqual(self.store.get(p['id'],False)['state'],'CANCELED_PAUSE')

    def test_newer_observation_supersedes_active(self):
        p=self.create()
        self.clock+=60
        self.event(paused=True)
        result=self.store.review(p['id'],'acknowledge',False)
        self.assertEqual(result['proposal']['state'],'SUPERSEDED')
        self.assertFalse(result['review_applied'])

    def test_clock_regression_denied(self):
        p=self.create()
        self.clock-=1
        self.assert_refused(lambda:self.store.get(p['id'],False),'local_clock_regression',503)

    def test_list_filters_pagination_and_audit(self):
        p=self.create()
        self.clock+=60
        q=self.create(symbol='MSFT')
        self.store.review(p['id'],'dismiss',False)
        result=self.store.list(False,limit=1)
        self.assertEqual(result['next_before_id'],q['id'])
        self.assertEqual(self.store.list(False,before_id=q['id'])['proposals'][0]['id'],p['id'])
        self.assertEqual(self.store.list(False,state='PENDING_REVIEW')['count'],1)
        self.assertEqual(self.store.status(False)['pending_reviews'],1)
        self.assertEqual(self.store.audit(p['id'],False)['events'][-1]['reason'],'user_dismissed')


class RouteTests(LocalFixture):
    def setUp(self):
        super().setUp()
        p=patch(ROUTE+'.store',self.store)
        p.start()
        self.addCleanup(p.stop)
        p=patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'false'})
        p.start()
        self.addCleanup(p.stop)
        self.client=TestClient(app)

    def test_full_flow_all_local_no_provider_requests(self):
        e=self.event()
        with patch.object(httpx,'get') as get,patch.object(httpx,'post') as post:
            res=self.client.post('/paper/proposals/from-shadow',params={'event_id':e['id']})
            self.assertEqual(res.status_code,200,res.text)
            id_=res.json()['proposal']['id']
            self.assertEqual(self.client.get('/paper/proposals?state=PENDING_REVIEW').json()['count'],1)
            data=self.client.post(f'/paper/proposals/{id_}/review?action=acknowledge').json()
            self.assertTrue(data['review_applied'])
            self.assertFalse(data['execution_authorized'])
            self.assertEqual(self.client.get(f'/paper/proposals/{id_}/audit').json()['events'][-1]['new_state'],'ACKNOWLEDGED')
            self.assertFalse(self.client.get(f'/paper/proposals/{id_}').json()['push_notification_sent'])
            get.assert_not_called()
            post.assert_not_called()

    def test_wait_returns_conflict_and_empty_inbox(self):
        e=self.event(decision_override='WAIT')
        result=self.client.post('/paper/proposals/from-shadow',params={'event_id':e['id']})
        self.assertEqual(result.status_code,409,result.text)
        self.assertEqual(self.client.get('/paper/proposals').json()['count'],0)

    def test_no_execute_route(self):
        self.assertEqual(self.client.post('/paper/proposals/1/execute').status_code,404)
        self.assertEqual(self.client.post('/paper/proposals/1/review?action=approve').status_code,422)
        self.assertEqual(self.client.get('/paper/proposals/from-shadow?event_id=1').status_code,422)

    def test_invalid_ids_and_state_no_mutations(self):
        self.assertEqual(self.client.post('/paper/proposals/from-shadow?event_id=0').status_code,422)
        self.assertEqual(self.client.get('/paper/proposals?state=APPROVED').status_code,422)
        self.assertEqual(self.client.get('/paper/proposals/999').status_code,404)

    def test_pause_read_cancels_existing(self):
        p=self.create()
        with patch.dict('os.environ',{'TRADEPILOT_RISK_PAUSED':'true'}):
            self.assertTrue(self.client.get('/paper/proposals/status').json()['paused'])
            self.assertEqual(self.client.get(f"/paper/proposals/{p['id']}").json()['state'],'CANCELED_PAUSE')

    def test_database_failure_redacted(self):
        with patch.object(self.store,'from_shadow',side_effect=sqlite3.OperationalError('secret-path')):
            response=self.client.post('/paper/proposals/from-shadow?event_id=1')
        self.assertEqual(response.status_code,503)
        self.assertNotIn('secret-path',response.text)


class PrepareCliTests(unittest.TestCase):
    def response(self,status,data):
        result=Mock(status_code=status)
        result.json.return_value=data
        return result

    def shadow(self,decision='LIMITS_PASS_SIMULATION'):
        return {'mode':'paper','submitted_to_broker':False,'order_execution_enabled':False,
                'live_trading_enabled':False,'observation_is_order_authorization':False,
                'event':{'id':6,'state':'RECORDED','decision':decision,
                         'observation':{'reason_codes':['test_reason']}}}

    def test_local_two_step_only(self):
        client=Mock()
        client.post.side_effect=[self.response(200,self.shadow()),self.response(200,{**flags(),'created':True})]
        status,out=run(client,'AAPL')
        self.assertEqual(status,0)
        self.assertTrue(out['created'])
        self.assertEqual(client.post.call_count,2)
        self.assertEqual(client.post.call_args_list[0].args[0],'http://127.0.0.1:8000/shadow/evaluate')
        self.assertEqual(client.post.call_args_list[1].kwargs['params'],{'event_id':6})

    def test_blocked_no_proposal(self):
        client=Mock()
        client.post.return_value=self.response(200,self.shadow('BLOCKED'))
        status,out=run(client,None)
        self.assertEqual((status,out['status']),(0,'NO_PROPOSAL'))
        client.post.assert_called_once()

    def test_old_source_no_retry(self):
        client=Mock()
        client.post.side_effect=[self.response(200,self.shadow()),self.response(409,{'detail':'source_observation_expired'})]
        status,out=run(client,'AAPL')
        self.assertEqual(status,0)
        self.assertEqual(out['status'],'PROPOSAL_NOT_CREATED')
        self.assertEqual(client.post.call_count,2)

    def test_invalid_live_mode_stops(self):
        client=Mock()
        client.post.return_value=self.response(200,{**self.shadow(),'mode':'live'})
        self.assertEqual(run(client,'AAPL')[0],1)
        client.post.assert_called_once()


class DemoTests(unittest.TestCase):
    def test_demo_isolated_and_no_network(self):
        with patch.object(httpx,'get') as get,patch.object(httpx,'post') as post:
            data=run_demo()
        self.assertTrue(data['synthetic_demo'])
        self.assertTrue(data['duplicate']['same_id'])
        self.assertFalse(data['acknowledged']['execution_authorized'])
        self.assertEqual(data['after_expiry'],'EXPIRED')
        get.assert_not_called()
        post.assert_not_called()


if __name__=='__main__':
    unittest.main()
