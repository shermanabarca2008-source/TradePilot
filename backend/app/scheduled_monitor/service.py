"""Orquestación solo de observación y propuestas, con proveedores inyectables."""
from datetime import datetime, timezone
from math import isfinite
import os
import sqlite3
from fastapi import HTTPException
from app.market_data.scanner import CATALOG, InvalidHistory
from app.market_data.twelve_data import TwelveDataClient, MarketDataError, get_local_usage
from app.market_data.scanner import analyze
from app.news.market_news import local_usage, NewsError
from app.brokers.alpaca_paper import AlpacaPaperClient, PaperBrokerError
from app.shadow import routes as shadow
from app.paper_proposals import routes as proposals
from app.risk.policy import pause
from app.mobile_settings.integration import ensure_gate
from .store import BATCH, ScheduleError, ScheduleStore, require

UNIVERSE=tuple(a for a in CATALOG if a.category in ('stock','etf'))
SAFE_FLAGS=('submitted_to_broker','order_execution_enabled','live_trading_enabled')
DIRECTIONAL=('LIMITS_PASS_SIMULATION','REVIEW_EXIT')

def flags(demo=False):
    return {'schema_version':1,'mode':'paper','monitor_only':True,'demo_mode':demo,
            'order_execution_enabled':False,'live_trading_enabled':False,'execution_authorized':False,
            'submitted_to_broker':False,'automatic_order_submission':False}

def enabled_for_review():
    # El planificador no arranca si la ejecución CLI se encuentra habilitada.
    return os.getenv('TRADEPILOT_PAPER_SUBMISSION_ENABLED','false').strip().lower()=='false'

def parse_time(raw):
    require(isinstance(raw,str) and len(raw)<=100,'invalid_market_clock')
    try:
        dt=datetime.fromisoformat(raw)
        require(dt.tzinfo is not None,'invalid_market_clock')
        return dt.timestamp()
    except (ValueError,OverflowError,OSError):
        raise ScheduleError('invalid_market_clock') from None

def market_session(data,now):
    require(isinstance(data,dict) and data.get('provider')=='Alpaca' and data.get('mode')=='paper'
            and data.get('read_only') is True and data.get('order_execution_enabled') is False
            and data.get('live_trading_enabled') is False
            and data.get('market')=='US equities regular session' and type(data.get('is_open')) is bool,
            'invalid_market_clock')
    ts=parse_time(data.get('timestamp'))
    received=parse_time(data.get('fetched_at'))
    opening=parse_time(data.get('next_open'))
    closing=parse_time(data.get('next_close'))
    require(abs(ts-now)<=60 and abs(received-now)<=60
            and ts<opening<=ts+7*86400 and ts<closing<=ts+7*86400,'invalid_or_stale_market_clock')
    if not data['is_open']:
        require(opening<closing,'invalid_market_clock')
    return data['is_open'],int(opening),int(closing)

def remaining(data,window):
    used=data.get(window+'_used')
    limit=data.get(window+'_limit')
    require(type(used) is int and type(limit) is int and 0<=used and 0<limit,'invalid_local_quota')
    return max(0,limit-used)

class ProviderOps:
    """Llama solo a adaptadores/funciones existentes. Nunca importa el CLI de envío."""
    def budget(self):
        td=get_local_usage()
        news=local_usage()
        sh=shadow.journal.stats()
        require(type(sh.get('daily_remaining')) is int and sh['daily_remaining']>=0,'invalid_shadow_quota')
        return (remaining(td,'minute')>=BATCH+1 and remaining(td,'daily')>=BATCH+1
                and remaining(news,'minute')>=1 and remaining(news,'daily')>=1
                and sh['daily_remaining']>=1)

    def market_clock(self):
        return AlpacaPaperClient().clock()

    def scan(self,asset,now):
        # Mismo historial de 200 velas que solicita strategy(): reutilización
        # de caché en este proceso, y RequestGuard global persistente.
        data=TwelveDataClient().get_history(asset.symbol,'1day',200)
        return analyze(asset,data,datetime.fromtimestamp(now,timezone.utc))

    def evaluate(self,symbol):
        return shadow.evaluate(symbol=symbol)

    def propose(self,event_id):
        return proposals.from_shadow(event_id=event_id)

class Monitor:
    def __init__(self,store=None,ops=None,pause_fn=pause,allowed_fn=enabled_for_review,gate=ensure_gate,demo=False):
        self.store=store if store is not None else ScheduleStore()
        self.ops=ops if ops is not None else ProviderOps()
        self.pause_fn=pause_fn
        self.allowed_fn=allowed_fn
        self.gate=gate
        self.demo=demo

    def _blocked(self):
        if self.allowed_fn() is not True:
            return 'SUBMISSION_ENABLED'
        if self.pause_fn() is not False:
            return 'PAUSED'
        return None

    def status(self):
        self.gate()
        return {**self.store.status(),**flags(self.demo),'blocked_by':self._blocked(),
                'worker_autostart':False,'universe_size':len(UNIVERSE),
                'selection_scope':'rotating_batch_of_stocks_and_etfs',
                'provider_network_used_for_status':False}

    def tick(self):
        """El llamador mantiene el flock. No realiza catch-up ni reintentos."""
        self.gate()
        blocked=self._blocked()
        if blocked:
            return {**flags(self.demo),'status':blocked,'cycle_reserved':False,'provider_stage_reached':False}
        reservation=self.store.reserve()
        if reservation is None:
            return {**flags(self.demo),'status':'NOT_DUE','cycle_reserved':False,'provider_stage_reached':False}
        ident=reservation['id']
        stage='budget'
        result={}
        def finish(state,reason,not_before=None):
            cycle=self.store.finish(ident,state,{**result,'reason':reason},not_before)
            return {**flags(self.demo),'status':state,'cycle_reserved':True,'cycle':cycle}
        try:
            if self._blocked():
                return finish('PAUSED','blocked_before_budget')
            if self.ops.budget() is not True:
                return finish('QUOTA_BLOCKED','insufficient_local_credits_or_shadow_quota')
            if self._blocked():
                return finish('PAUSED','blocked_before_market_clock')
            stage='market_clock'
            opened,opening,closing=market_session(self.ops.market_clock(),int(self.store.clock()))
            result['market_open']=opened
            if not opened:
                return finish('MARKET_CLOSED','regular_session_closed',opening)
            if closing-int(self.store.clock())<180:
                return finish('MARKET_CLOSED','too_close_to_session_end',opening)
            if self._blocked():
                return finish('PAUSED','blocked_before_scan')
            stage='scan'
            cursor=reservation['cursor']
            require(0<=cursor<len(UNIVERSE),'invalid_persisted_cursor')
            batch=[UNIVERSE[(cursor+i)%len(UNIVERSE)] for i in range(BATCH)]
            self.store.set_batch(ident,[a.symbol for a in batch],(cursor+BATCH)%len(UNIVERSE))
            rows=[]
            for asset in batch:
                if self._blocked():
                    return finish('PAUSED','blocked_during_scan')
                if int(self.store.clock())>=closing-60:
                    return finish('MARKET_CLOSED','session_end_near',opening)
                try:
                    row=self.ops.scan(asset,int(self.store.clock()))
                except InvalidHistory:
                    continue
                require(isinstance(row,dict) and row.get('symbol')==asset.symbol
                        and row.get('category')==asset.category
                        and type(row.get('score')) in (int,float)
                        and isfinite(row['score']) and row['score']>=0,'invalid_scan_result')
                rows.append(row)
            result['valid_candidates']=len(rows)
            if not rows:
                return finish('NO_CANDIDATE','no_valid_closed_history_in_batch')
            candidate=min(rows,key=lambda r:(-r['score'],r['symbol']))
            symbol=candidate['symbol']
            result['symbol']=symbol
            result['scanner_score']=candidate['score']
            if self._blocked():
                return finish('PAUSED','blocked_before_shadow')
            if int(self.store.clock())>=closing-60:
                return finish('MARKET_CLOSED','session_end_near',opening)
            stage='shadow'
            data=self.ops.evaluate(symbol)
            require(isinstance(data,dict) and data.get('mode')=='paper'
                    and all(data.get(k) is False for k in SAFE_FLAGS)
                    and data.get('observation_is_order_authorization') is False
                    and type(data.get('recorded_now')) is bool
                    and type(data.get('evaluated_now')) is bool
                    and type(data.get('reused_historical_observation')) is bool
                    and type(data.get('paused_now')) is bool,'invalid_shadow_envelope')
            event=data.get('event')
            require(isinstance(event,dict) and event.get('symbol')==symbol
                    and type(event.get('id')) is int and event['id']>0
                    and event.get('decision') in ('WAIT','BLOCKED',*DIRECTIONAL)
                    and all(event.get(k) is False for k in SAFE_FLAGS),'invalid_shadow_event')
            result['shadow_event_id']=event['id']
            result['decision']=event['decision']
            if data['paused_now'] or self._blocked():
                return finish('PAUSED','blocked_after_shadow')
            if event.get('state')!='RECORDED':
                return finish('ERROR','shadow_evaluation_failed')
            obs=event.get('observation')
            require(isinstance(obs,dict) and isinstance(obs.get('reason_codes'),list),'invalid_shadow_observation')
            if ('paper_broker_unavailable' in obs['reason_codes'] or 'strategy_unavailable' in obs['reason_codes']
                    or obs.get('paper_provider_http_status') is not None or obs.get('strategy_http_status') is not None):
                return finish('ERROR','shadow_provider_unavailable')
            if not data['recorded_now'] or not data['evaluated_now'] or data['reused_historical_observation']:
                return finish('NO_PROPOSAL','historical_observation_not_reused_for_proposal')
            if event['decision'] not in DIRECTIONAL:
                return finish('NO_PROPOSAL','non_directional_or_blocked_observation')
            if self._blocked():
                return finish('PAUSED','blocked_before_proposal')
            if int(self.store.clock())>=closing:
                return finish('MARKET_CLOSED','session_end_reached',opening)
            stage='proposal'
            p=self.ops.propose(event['id'])
            require(isinstance(p,dict) and p.get('mode')=='paper' and p.get('proposal_only') is True
                    and all(p.get(k) is False for k in SAFE_FLAGS)
                    and p.get('execution_authorized') is False and type(p.get('created')) is bool,
                    'invalid_proposal_envelope')
            item=p.get('proposal')
            require(isinstance(item,dict) and type(item.get('id')) is int and item['id']>0
                    and item.get('symbol')==symbol and item.get('execution_authorized') is False
                    and all(item.get(k) is False for k in SAFE_FLAGS),'invalid_proposal_record')
            result['proposal_id']=item['id']
            if p['created']:
                require(item.get('state')=='PENDING_REVIEW' and item.get('source_event_id')==event['id'],
                        'invalid_created_proposal_state')
                return finish('PROPOSAL_CREATED','local_review_required')
            return finish('PROPOSAL_ALREADY_EXISTS','existing_proposal_not_reactivated')
        except HTTPException as exc:
            if stage=='shadow' and exc.status_code in (409,429):
                return finish('SHADOW_BUSY','shadow_conflict_or_quota')
            if stage=='proposal' and exc.status_code==409:
                return finish('PROPOSAL_REJECTED','proposal_gate_rejected')
            return finish('ERROR','local_stage_failed_'+stage)
        except (MarketDataError,NewsError,PaperBrokerError):
            return finish('ERROR','provider_or_quota_failed_'+stage)
        except (sqlite3.Error,OSError):
            raise
        except ScheduleError:
            return finish('ERROR','invalid_stage_'+stage)
        except Exception:
            # Nunca guardar la excepción original: puede contener claves o URL.
            return finish('ERROR','unexpected_stage_'+stage)
