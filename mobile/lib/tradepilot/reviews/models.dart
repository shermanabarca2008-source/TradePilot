import '../models.dart';

const reviewStates = <String,String>{
  'PENDING_REVIEW':'Pendiente',
  'ACKNOWLEDGED':'Revisada',
  'DISMISSED':'Descartada',
  'EXPIRED':'Vencida',
  'CANCELED_PAUSE':'Cancelada por pausa',
  'SUPERSEDED':'Reemplazada',
};
const reviewActions = <String,String>{
  'acknowledge':'Marcar revisada',
  'dismiss':'Descartar propuesta',
};
const confirmations = <String,String>{
  'acknowledge':'REVISADA PAPER',
  'dismiss':'DESCARTAR PAPER',
};

class ReviewFailure implements Exception {
  const ReviewFailure(this.message,{this.status});
  final String message;
  final int? status;
  @override
  String toString()=>message;
}

void checkEnvelope(Json raw, bool demo) {
  if (raw['schema_version']!=1 || raw['mode']!='paper' ||
      raw['demo_mode']!=demo || raw['review_only']!=true ||
      raw['execution_authorized']!=false || raw['order_execution_enabled']!=false ||
      raw['live_trading_enabled']!=false || raw['provider_network_used']!=false ||
      raw['submitted_to_broker']!=false || raw['review_is_execution_approval']!=false) {
    invalid();
  }
}

class ReviewItem {
  ReviewItem.fromJson(Json j,{required bool paused,required DateTime serverTime})
    : id=intValue(j['id']), version=intValue(j['review_version']),
      source=intValue(j['source_event_id']), symbol=stringValue(j['symbol']),
      category=stringValue(j['category']), direction=stringValue(j['direction']),
      state=stringValue(j['state']), bar=stringValue(j['bar_date']),
      created=dateValue(j['created_at_utc']), updated=dateValue(j['updated_at_utc']),
      expires=dateValue(j['expires_at_utc']), reserved=boolValue(j['has_submission_record']),
      actions=stringList(j['available_actions']), evidence=object(j['evidence']),
      audit=objectList(j['audit'],limit:20), olderAudit=boolValue(j['older_audit_events']) {
    if (id<1 || version<1 || source<1 || !reviewStates.containsKey(state) ||
        !['stock','etf'].contains(category) ||
        !['ENTRY_REVIEW','EXIT_REVIEW'].contains(direction) ||
        updated.isBefore(created) || updated.isAfter(serverTime) || expires.isBefore(created)) invalid();
    final allowed = !paused && !reserved && expires.isAfter(serverTime)
      ? switch(state) {
          'PENDING_REVIEW'=>['acknowledge','dismiss'],
          'ACKNOWLEDGED'=>['dismiss'],
          _=><String>[],
        }
      : <String>[];
    if (actions.length!=allowed.length || actions.toSet().length!=actions.length ||
        !actions.every(allowed.contains)) invalid();
    stringValue(evidence['risk_decision']);
    stringValue(evidence['strategy_hypothesis']);
    stringValue(evidence['ruleset']);
    stringValue(evidence['risk_policy_version']);
    stringList(evidence['reason_codes']);
    final estimate=optionalObject(evidence['reference_estimate']);
    if (direction=='ENTRY_REVIEW' && estimate==null ||
        direction=='EXIT_REVIEW' && estimate!=null) invalid();
    if (estimate!=null) {
      for(final k in ['reference_close_usd','notional_cap_usd','risk_budget_usd',
          'estimated_loss_at_reference_distance_usd']) {
        final v=amount(estimate[k]);
        if(v==null || v<=0) invalid();
      }
    }
    var lastId=0;
    DateTime? lastTime;
    String? lastState;
    for (final event in audit) {
      final eid=intValue(event['id']);
      final at=dateValue(event['at_utc']);
      final next=stringValue(event['new_state']);
      final old=event['old_state'];
      if(eid<=lastId || at.isAfter(serverTime) ||
          (lastTime!=null && at.isBefore(lastTime)) ||
          !reviewStates.containsKey(next) ||
          (old!=null && !reviewStates.containsKey(old)) ||
          (lastState!=null && old!=lastState)) invalid();
      stringValue(event['reason']);
      lastId=eid; lastTime=at; lastState=next;
    }
    if(lastId!=version || lastState!=state || lastTime!=updated) invalid();
  }
  final int id,version,source;
  final String symbol,category,direction,state,bar;
  final DateTime created,updated,expires;
  final bool reserved,olderAudit;
  final List<String> actions;
  final Json evidence;
  final List<Json> audit;

  Json decision(String action) {
    if(!actions.contains(action)) invalid();
    return {'action':action,'expected_review_version':version,'confirmation':confirmations[action]};
  }
}

class ReviewPage {
  ReviewPage.fromJson(Json raw,{required bool demo})
    : paused=boolValue(raw['paused']), generated=dateValue(raw['generated_at_utc']) {
    checkEnvelope(raw,demo);
    items=objectList(raw['items'],limit:20)
        .map((x)=>ReviewItem.fromJson(x,paused:paused,serverTime:generated)).toList();
    if(intValue(raw['count'])!=items.length) invalid();
    for(var i=1;i<items.length;i++) {
      if(items[i-1].id<=items[i].id) invalid();
    }
    final cursor=raw['next_before_id'];
    next=cursor==null?null:intValue(cursor);
    if(next!=null && (items.isEmpty || next!=items.last.id)) invalid();
  }
  final bool paused;
  final DateTime generated;
  late final List<ReviewItem> items;
  late final int? next;
}

class ReviewDetail {
  ReviewDetail.fromJson(Json raw,{required bool demo, required int expectedId, String? action})
    : paused=boolValue(raw['paused']), generated=dateValue(raw['generated_at_utc']) {
    checkEnvelope(raw,demo);
    item=ReviewItem.fromJson(object(raw['proposal']),paused:paused,serverTime:generated);
    if(item.id!=expectedId) invalid();
    if(action!=null && (raw['review_applied']!=true ||
        item.state!=(action=='acknowledge'?'ACKNOWLEDGED':'DISMISSED'))) invalid();
  }
  final bool paused;
  final DateTime generated;
  late final ReviewItem item;
}
