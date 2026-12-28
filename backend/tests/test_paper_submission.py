"""Pruebas aisladas de autorización, persistencia, límites y recuperación. Nunca red real."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
import httpx
from fastapi import HTTPException
from app.paper_submission.client import (PaperSubmissionClient, fingerprint, validate_account,
                                         validate_sell_position, PAPER_URL)
from app.paper_submission.model import (SubmissionError, make_draft, revalidate, validate_payload,
                                        observe)
from app.paper_submission.store import SubmissionStore
from scripts.demo_paper_order import synthetic_fixture, run_demo, AT
from scripts.paper_order import main

APPROVE=lambda draft,phrase:phrase

class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir=TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path=Path(self.dir.name)/'journal.sqlite3'
        self.service,self.broker,self.pid,self.clock=synthetic_fixture(self.path)

    def draft(self):
        return self.service.preview(self.pid)['draft']

    def submit(self):
        return self.service.submit(self.pid,APPROVE)

    def assert_block(self,call,reason):
        with self.assertRaises(SubmissionError) as cm:
            call()
        self.assertEqual(cm.exception.reason,reason)
        return cm.exception

    def assert_no_post(self):
        self.assertEqual(self.broker.calls,0)

class ModelTests(Fixture):
    def test_preview_exact_limit_day_paper(self):
        d=self.draft()
        self.assertEqual(d['order']['type'],'limit')
        self.assertEqual(d['order']['time_in_force'],'day')
        self.assertEqual(d['order']['limit_price'],'100.10')
        self.assertEqual(d['order']['qty'],'0.599101')
        self.assertFalse(d['order']['extended_hours'])
        self.assertFalse(d['stop_order_created'])
        self.assert_no_post()

    def test_wrong_preflight_flags(self):
        p=self.service.store.get(self.pid,False)
        c=self.service.check(self.pid)
        c['execution_authorized']=True
        self.assert_block(lambda:make_draft(p,c,AT),'preflight_flags_invalid')

    def test_stale_preflight(self):
        p=self.service.store.get(self.pid,False)
        c=self.service.check(self.pid)
        self.assert_block(lambda:make_draft(p,c,AT+timedelta(seconds=30)),'preflight_expired')

    def test_invalid_order_types_and_extra_fields(self):
        d=self.draft()['order']
        for changed in ({'type':'market'},{'time_in_force':'gtc'},{'extended_hours':True},
                        {'symbol':'BTC/USD'},{'side':'short'},{'notional':'60'},
                        {'client_order_id':'other'},{'qty':'0'},{'qty':'NaN'},
                        {'limit_price':'100.123'},{'qty':'1'},{'qty':'0.000000001'}):
            with self.subTest(changed=changed),self.assertRaises(SubmissionError):
                validate_payload({**d,**changed})

    def test_price_increment_incompatible(self):
        p=self.service.store.get(self.pid,False)
        c=self.service.check(self.pid)
        c['asset']['price_increment']='0.003'
        self.assert_block(lambda:make_draft(p,c,AT),'price_increment_not_supported')

    def test_new_qty_cannot_increase_or_reduce_approved_order(self):
        d=self.draft()
        f=deepcopy(d)
        f['order']['qty']='0.3'
        self.assert_block(lambda:revalidate(d,f,AT),'fresh_quote_or_quantity_changed')

    def test_new_quote_outside_limit(self):
        d=self.draft()
        f=deepcopy(d)
        f['ask']='101'
        self.assert_block(lambda:revalidate(d,f,AT),'fresh_quote_or_quantity_changed')

    def test_fresh_limit_lower_blocks(self):
        d=self.draft()
        f=deepcopy(d)
        f['order']['limit_price']='100.09'
        self.assert_block(lambda:revalidate(d,f,AT),'fresh_quote_or_quantity_changed')

    def test_fresh_expiry_guard(self):
        d=self.draft()
        f=deepcopy(d)
        self.assert_block(lambda:revalidate(d,f,AT+timedelta(seconds=28)),'fresh_preflight_expired')

    def test_fresh_order_keeps_same_identity(self):
        d=self.draft()
        f=deepcopy(d)
        f['order']['side']='sell'
        self.assert_block(lambda:revalidate(d,f,AT),'fresh_order_mismatch')

    def test_observe_rejects_mismatch(self):
        d=self.draft()['order']
        raw={**d,'id':'test','status':'new','filled_qty':'0','filled_avg_price':None}
        for change in ({'symbol':'MSFT'},{'side':'sell'},{'qty':'0.5'},{'type':'market'},
                       {'limit_price':'101'},{'extended_hours':True},{'time_in_force':'gtc'},
                       {'filled_qty':'0.5','filled_avg_price':'200'},
                       {'filled_qty':'0.7','filled_avg_price':'100'},{'status':'filled'}):
            with self.subTest(change=change),self.assertRaises(SubmissionError):
                observe({**raw,**change},d)

    def test_observe_partial_and_filled(self):
        d=self.draft()['order']
        raw={**d,'id':'test','status':'partially_filled','filled_qty':'0.1','filled_avg_price':'100'}
        self.assertFalse(observe(raw,d)['terminal'])
        self.assertTrue(observe({**raw,'status':'filled','filled_qty':d['qty']},d)['terminal'])

    def test_account_checks_risk(self):
        account=self.broker.account_raw()
        order=self.draft()['order']
        for change in ({'cash':'10'},{'short_market_value':'1'},{'account_blocked':True},
                       {'last_equity':'400'},{'trade_suspended_by_user':True},
                       {'pending_transfer_out':'5'}):
            with self.subTest(change=change),self.assertRaises(SubmissionError):
                validate_account({**account,**change},order)

    def test_sell_available_required(self):
        a,b,pid,_=synthetic_fixture(Path(self.dir.name)/'sell.sqlite3',sell=True)
        d=a.preview(pid)['draft']['order']
        self.assertEqual(d['side'],'sell')
        self.assertEqual(d['qty'],'0.5')
        self.assertEqual(d['limit_price'],'99.81')
        for change in ({'qty_available':'0.4'},{'qty_available':None},{'side':'short'},{'qty':'1'}):
            with self.subTest(change=change),self.assertRaises(SubmissionError):
                validate_sell_position({**b.position_raw('AAPL'),**change},d)

class ServiceTests(Fixture):
    def test_disabled_prevents_all_network(self):
        self.service.enabled=lambda:False
        self.service.client_factory=Mock()
        self.assert_block(self.submit,'paper_submission_disabled')
        self.service.client_factory.assert_not_called()

    def test_pause_prevents_all_network(self):
        self.service.paused=lambda:True
        self.service.client_factory=Mock()
        self.assert_block(self.submit,'manual_pause')
        self.service.client_factory.assert_not_called()

    def test_acknowledged_not_authorized(self):
        d=self.service.submit(self.pid,lambda draft,phrase:'NO')
        self.assertEqual(d['status'],'NOT_AUTHORIZED')
        self.assert_no_post()
        self.assertEqual(self.service.status()['total'],0)

    def test_confirmation_expiry(self):
        def late(draft,phrase):
            self.clock[0]+=timedelta(seconds=26)
            return phrase
        self.assert_block(lambda:self.service.submit(self.pid,late),'approval_expired')
        self.assert_no_post()

    def test_blocked_preflight(self):
        self.service.check=lambda proposal_id:{'status':'BLOCKED','reasons':['market_closed']}
        e=self.assert_block(self.submit,'preflight_blocked')
        self.assertEqual(e.preflight_reasons,['market_closed'])
        self.assert_no_post()

    def test_revalidation_changes_no_order(self):
        actual=self.service.check
        calls=[0]
        def check(proposal_id):
            calls[0]+=1
            r=actual(proposal_id)
            if calls[0]==2:
                r['status']='BLOCKED'
                r['reasons']=['quote_stale_or_future']
            return r
        self.service.check=check
        self.assert_block(self.submit,'preflight_blocked')
        self.assertEqual(calls[0],2)
        self.assert_no_post()

    def test_changed_proposal_after_confirmation(self):
        def discard(draft,phrase):
            self.service.store.review(self.pid,'dismiss',False)
            return phrase
        self.assert_block(lambda:self.service.submit(self.pid,discard),'proposal_no_longer_eligible')
        self.assert_no_post()

    def test_pause_after_confirmation(self):
        def pause(draft,phrase):
            self.service.paused=lambda:True
            return phrase
        self.assert_block(lambda:self.service.submit(self.pid,pause),'manual_pause')
        self.assert_no_post()

    def test_submit_reserves_before_post(self):
        original=self.broker.submit_once
        def prove(order):
            s=SubmissionStore(self.path,clock=lambda:int(AT.timestamp())).status()
            self.assertEqual(s['recent'][0]['state'],'SUBMITTING')
            self.assertEqual(s['recent'][0]['order'],order)
            return original(order)
        self.broker.submit_once=prove
        r=self.submit()
        self.assertEqual(r['status'],'OBSERVED')
        self.assertEqual(r['submission']['observation']['broker_status'],'new')
        self.assertTrue(r['reconciliation_required'])
        self.assertFalse(r['automatic_execution_enabled'])
        self.assertEqual(self.broker.calls,1)

    def test_callback_cannot_modify_approved_payload(self):
        def mutate(draft,phrase):
            draft['order']['qty']='999'
            return phrase
        r=self.service.submit(self.pid,mutate)
        self.assertEqual(r['submission']['order']['qty'],'0.599101')

    def test_duplicate_blocked_after_restart(self):
        self.submit()
        self.service.store=SubmissionStore(self.path,clock=lambda:int(AT.timestamp()))
        self.assert_block(self.submit,'proposal_already_reserved')
        self.assertEqual(self.broker.calls,1)

    def test_uncertain_response_no_second_post(self):
        self.broker.uncertain=True
        r=self.submit()
        self.assertEqual(r['status'],'UNKNOWN')
        self.assertTrue(r['submission']['blocks_new_submissions'])
        self.assert_block(self.submit,'proposal_already_reserved')
        self.assertEqual(self.broker.calls,1)

    def test_not_found_reconcile_preserves_unknown(self):
        self.broker.uncertain=True
        r=self.submit()
        self.broker.observed=None
        got=self.service.reconcile(r['submission']['id'])
        self.assertEqual(got['status'],'NOT_FOUND_AT_QUERY')
        self.assertTrue(got['still_unresolved'])
        self.assertEqual(self.service.status()['unresolved'],1)
        self.assertEqual(self.broker.calls,1)

    def test_reconcile_recovers_even_disabled_and_paused(self):
        self.broker.uncertain=True
        ident=self.submit()['submission']['id']
        self.service.enabled=lambda:False
        self.service.paused=lambda:True
        got=self.service.reconcile(ident)
        self.assertEqual(got['status'],'OBSERVED')
        self.assertTrue(got['still_unresolved'])
        self.assertEqual(self.broker.calls,1)

    def test_reconcile_terminal_status(self):
        ident=self.submit()['submission']['id']
        self.broker.observed.update(status='filled',filled_qty=self.broker.observed['qty'],filled_avg_price='100')
        got=self.service.reconcile(ident)
        self.assertFalse(got['still_unresolved'])
        self.assertEqual(self.service.status()['unresolved'],0)
        self.assert_block(self.submit,'proposal_already_reserved')

    def test_broker_identity_mismatch_unknown(self):
        original=self.broker.submit_once
        def mismatch(order):
            return {**original(order),'symbol':'MSFT'}
        self.broker.submit_once=mismatch
        self.assertEqual(self.submit()['status'],'UNKNOWN')

    def test_reconcile_account_changed(self):
        ident=self.submit()['submission']['id']
        account={**self.broker.account_raw(),'id':'bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb'}
        self.broker.account_raw=lambda:account
        self.assert_block(lambda:self.service.reconcile(ident),'paper_account_changed')

    def test_final_pre_send_aborted(self):
        self.service.store.verify_before_send=Mock(side_effect=SubmissionError('manual_pause'))
        r=self.submit()
        self.assertEqual(r['status'],'ABORTED_BEFORE_SEND')
        self.assert_no_post()
        self.assert_block(self.submit,'proposal_already_reserved')

    def test_interrupt_during_post_leaves_durable_reservation(self):
        self.broker.submit_once=Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.submit()
        self.assertEqual(self.service.status()['recent'][0]['state'],'SUBMITTING')
        self.assert_block(self.submit,'proposal_already_reserved')

    def test_failed_persist_after_post_leaves_reservation(self):
        import sqlite3
        self.service.store.finish=Mock(side_effect=sqlite3.OperationalError)
        with self.assertRaises(sqlite3.OperationalError):
            self.submit()
        self.assertEqual(self.service.status()['recent'][0]['state'],'SUBMITTING')
        self.assertEqual(self.broker.calls,1)

    def test_sell_quantity_changed_blocks_before_post(self):
        a,b,pid,_=synthetic_fixture(Path(self.dir.name)/'sell.sqlite3',sell=True)
        def reviewed(draft,phrase):
            b.position_raw=lambda symbol:{'symbol':symbol,'asset_class':'us_equity',
                                         'side':'long','qty':'0.5','qty_available':'0.4'}
            return phrase
        self.assert_block(lambda:a.submit(pid,reviewed),'sell_quantity_not_available')
        self.assertEqual(b.calls,0)

    def test_sell_success(self):
        a,b,pid,_=synthetic_fixture(Path(self.dir.name)/'sell.sqlite3',sell=True)
        r=a.submit(pid,APPROVE)
        self.assertEqual(r['submission']['order']['side'],'sell')
        self.assertEqual(r['status'],'OBSERVED')
        self.assertEqual(b.calls,1)

    def test_concurrent_reserve_single_winner(self):
        d=self.draft()
        account=fingerprint(self.broker.account_raw())
        def reserve(_):
            st=SubmissionStore(self.path,clock=lambda:int(AT.timestamp()))
            try:
                st.reserve(d,account,False,AT.timestamp()+29,AT.timestamp())
                return True
            except SubmissionError:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(reserve,range(4)))
        self.assertEqual(sum(results),1)
        self.assertEqual(self.service.status()['unresolved'],1)
        self.assert_no_post()

    def test_account_changed_on_new_attempt(self):
        self.submit()
        account={**self.broker.account_raw(),'id':'bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb'}
        self.broker.account_raw=lambda:account
        self.assert_block(self.submit,'paper_account_changed')

    def test_other_symbol_blocked_while_order_open(self):
        self.submit()
        service,broker,pid,_=synthetic_fixture(self.path,symbol='MSFT',start=AT+timedelta(seconds=61))
        self.assert_block(lambda:service.submit(pid,APPROVE),'unresolved_submission_exists')
        self.assertEqual(broker.calls,0)

    def test_other_symbol_allowed_after_terminal_reconciliation(self):
        ident=self.submit()['submission']['id']
        self.broker.observed.update(status='canceled')
        self.service.reconcile(ident)
        service,broker,pid,_=synthetic_fixture(self.path,symbol='MSFT',start=AT+timedelta(seconds=61))
        r=service.submit(pid,APPROVE)
        self.assertEqual(r['status'],'OBSERVED')
        self.assertEqual(broker.calls,1)

    def test_reconciliation_does_not_regress_terminal_state(self):
        ident=self.submit()['submission']['id']
        self.broker.observed.update(status='filled',filled_qty=self.broker.observed['qty'],filled_avg_price='100')
        self.service.reconcile(ident)
        self.broker.observed.update(status='new',filled_qty='0',filled_avg_price=None)
        r=self.service.reconcile(ident)
        self.assertEqual(r['submission']['observation']['broker_status'],'filled')

    def test_account_risk_change_after_confirmation(self):
        def reviewed(draft,phrase):
            raw={**self.broker.account_raw(),'cash':'10'}
            self.broker.account_raw=lambda:raw
            return phrase
        self.assert_block(lambda:self.service.submit(self.pid,reviewed),'paper_account_values_inconsistent')
        self.assert_no_post()

    def test_preflight_quota_error_no_send(self):
        self.service.check=Mock(side_effect=HTTPException(429,'quota'))
        with self.assertRaises(HTTPException):
            self.submit()
        self.assert_no_post()

    def test_demo_isolated(self):
        out=run_demo()
        self.assertFalse(out['network_used'])
        self.assertEqual(out['actual_orders_sent'],0)
        self.assertEqual(out['fake_post_calls'],1)
        self.assertEqual(out['uncertain_fake_post_calls'],1)

    def test_cli_noninteractive_refuses_submit(self):
        with patch('sys.stdin.isatty',return_value=False),patch('builtins.print'):
            service=Mock()
            self.assertEqual(main(['submit','--proposal-id','1'],service=service),2)
            service.submit.assert_not_called()

class ClientTests(Fixture):
    def setUp(self):
        super().setUp()
        self.env=patch.dict('os.environ',{'ALPACA_PAPER_KEY_ID':'fake-key',
                      'ALPACA_PAPER_SECRET_KEY':'fake-secret','TRADEPILOT_PAPER_SUBMISSION_ENABLED':'true'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def response(self,status=200,data=None):
        return httpx.Response(status,json=data or {},request=httpx.Request('POST',PAPER_URL+'/orders'))

    def test_fixed_paper_host_one_post(self):
        order=self.draft()['order']
        with patch('app.paper_submission.client.httpx.post',return_value=self.response()) as post:
            PaperSubmissionClient().submit_once(order)
            post.assert_called_once()
            args,kwargs=post.call_args
            self.assertEqual(args[0],PAPER_URL+'/orders')
            self.assertEqual(kwargs['json'],order)
            self.assertFalse(kwargs['follow_redirects'])
            self.assertFalse(kwargs['trust_env'])

    def test_disable_write_transport(self):
        order=self.draft()['order']
        with patch.dict('os.environ',{'TRADEPILOT_PAPER_SUBMISSION_ENABLED':'false'}),patch('httpx.post') as post:
            self.assert_block(lambda:PaperSubmissionClient().submit_once(order),'paper_submission_disabled')
            post.assert_not_called()

    def test_refuses_malformed_payload_without_network(self):
        with patch('httpx.post') as post:
            self.assert_block(lambda:PaperSubmissionClient().submit_once({}),'order_fields_invalid')
            post.assert_not_called()

    def test_all_non_success_responses_are_uncertain(self):
        order=self.draft()['order']
        for status in (302,401,403,422,429,500):
            with self.subTest(status=status),patch('httpx.post',return_value=self.response(status,{'detail':'secret'})) as post:
                self.assert_block(lambda:PaperSubmissionClient().submit_once(order),
                                  'broker_http_'+str(status)+'_submission_uncertain')
                post.assert_called_once()

    def test_timeout_attempted_once(self):
        with patch('httpx.post',side_effect=httpx.ReadTimeout('secret')) as post:
            order=self.draft()['order']
            self.assert_block(lambda:PaperSubmissionClient().submit_once(order),
                              'broker_transport_or_response_uncertain')
            post.assert_called_once()

    def test_reconciliation_reads_fixed_endpoints(self):
        with patch('httpx.get',return_value=httpx.Response(200,json={},request=httpx.Request('GET',PAPER_URL))) as get:
            c=PaperSubmissionClient()
            c.account_raw()
            c.position_raw('AAPL')
            c.order_lookup(self.draft()['order']['client_order_id'])
            self.assertEqual([x.args[0] for x in get.call_args_list],
                [PAPER_URL+'/account',PAPER_URL+'/positions/AAPL',PAPER_URL+'/orders:by_client_order_id'])

if __name__=='__main__':
    unittest.main()
