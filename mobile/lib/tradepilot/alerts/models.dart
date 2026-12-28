import 'dart:collection';

import '../models.dart';

final _noticeKey = RegExp(r'^[0-9a-f]{64}$');

class LocalNotice {
  LocalNotice.fromJson(Json raw)
      : key = stringValue(raw['key']),
        kind = stringValue(raw['kind']),
        symbol = stringValue(raw['symbol']),
        state = stringValue(raw['state']),
        title = stringValue(raw['title']),
        message = stringValue(raw['message']),
        direction = stringValue(raw['direction']),
        subjectId = intValue(raw['subject_id']),
        observedAt = dateValue(raw['observed_at_utc']),
        expiresAt = raw['expires_at_utc'] == null ? null : dateValue(raw['expires_at_utc']),
        eligible = boolValue(raw['notify_eligible']) {
    if (!_noticeKey.hasMatch(key) || !['proposal', 'order'].contains(kind) ||
        raw['authorization'] != false || subjectId == 0 || title.length > 120 ||
        (kind == 'proposal' && expiresAt == null) || (kind == 'order' && expiresAt != null)) {
      invalid();
    }
    if (kind == 'proposal' &&
        !['ENTRY_REVIEW', 'EXIT_REVIEW'].contains(direction)) invalid();
    if (kind == 'order' && !['buy', 'sell'].contains(direction)) invalid();
    if (kind == 'proposal' && eligible && state != 'PENDING_REVIEW') invalid();
  }

  final String key, kind, symbol, state, title, message, direction;
  final int subjectId;
  final DateTime observedAt;
  final DateTime? expiresAt;
  final bool eligible;

  bool eligibleNow(DateTime now) {
    if (!eligible) return false;
    final expiry = expiresAt;
    if (kind == 'proposal') {
      return expiry != null && now.isBefore(expiry) &&
          now.difference(observedAt).inSeconds >= -120;
    }
    final age = now.difference(observedAt).inSeconds;
    return age >= -120 && age <= 600;
  }
}

class NoticeFeed {
  NoticeFeed.fromJson(Json raw)
      : generatedAt = dateValue(raw['generated_at_utc']),
        bindingConsistent = boolValue(raw['account_binding_consistent']),
        paused = boolValue(raw['paused']),
        hasMoreProposals = boolValue(raw['has_more_proposals']),
        hasMoreOrders = boolValue(raw['has_more_orders']),
        items = objectList(raw['items'], limit: 40).map(LocalNotice.fromJson).toList(growable: false) {
    if (raw['schema_version'] != 1 ||
        raw['mode'] != 'paper' ||
        raw['mobile_read_only'] != true ||
        raw['order_execution_enabled'] != false ||
        raw['live_trading_enabled'] != false ||
        raw['provider_network_used'] != false ||
        raw['push_notification_sent'] != false ||
        raw['delivery_guaranteed'] != false ||
        raw['scope'] != 'latest_local_states_not_event_stream' ||
        intValue(raw['count']) != items.length) invalid();
    final keys = <String>{};
    for (final item in items) {
      if (!keys.add(item.key) || item.observedAt.isAfter(generatedAt)) invalid();
      if (!bindingConsistent && (item.kind == 'order' || item.eligible)) invalid();
      if (item.kind == 'proposal' && item.eligible &&
          (paused || !generatedAt.isBefore(item.expiresAt!))) invalid();
    }
  }

  final DateTime generatedAt;
  final bool bindingConsistent, paused, hasMoreProposals, hasMoreOrders;
  final List<LocalNotice> items;
}

class NoticePreferences {
  const NoticePreferences({this.enabled = false, this.proposals = true, this.orders = true});
  NoticePreferences.fromJson(Json raw)
      : enabled = boolValue(raw['enabled']),
        proposals = boolValue(raw['proposals']),
        orders = boolValue(raw['orders']);

  final bool enabled, proposals, orders;
  NoticePreferences copyWith({bool? enabled, bool? proposals, bool? orders}) =>
      NoticePreferences(enabled: enabled ?? this.enabled,
        proposals: proposals ?? this.proposals, orders: orders ?? this.orders);
  bool allows(String kind) => enabled && (kind == 'proposal' ? proposals : orders);
  Json toJson() => {'enabled': enabled, 'proposals': proposals, 'orders': orders};
}

class NoticeMemory {
  const NoticeMemory({this.preferences = const NoticePreferences(),
    this.initialized = false, this.seen = const []});
  NoticeMemory.fromJson(Json raw)
      : preferences = NoticePreferences.fromJson(object(raw['preferences'])),
        initialized = boolValue(raw['initialized']),
        seen = stringListBounded(raw['seen']) {
    if (raw['version'] != 1) invalid();
  }

  final NoticePreferences preferences;
  final bool initialized;
  final List<String> seen;
  static List<String> stringListBounded(Object? raw) {
    if (raw is! List || raw.length > 512) invalid();
    final list = raw.map(stringValue).toList(growable: false);
    if (list.any((key) => !_noticeKey.hasMatch(key)) || list.toSet().length != list.length) invalid();
    return list;
  }

  NoticeMemory withPreferences(NoticePreferences p) =>
      NoticeMemory(preferences: p, initialized: initialized, seen: seen);
  Json toJson() => {'version': 1, 'preferences': preferences.toJson(),
    'initialized': initialized, 'seen': seen};
}

class NoticePlan {
  const NoticePlan(this.memory, this.toPost);
  final NoticeMemory memory;
  final List<LocalNotice> toPost;
}

/// Latest-state polling, not a durable event queue. Persist before attempting
/// Android posting: intentionally at-most-once within the retained keys.
NoticePlan planNotices(NoticeMemory previous, NoticeFeed feed, DateTime now) {
  final seen = LinkedHashSet<String>.of(previous.seen);
  final candidates = <LocalNotice>[];
  final clockOk = now.difference(feed.generatedAt).inSeconds.abs() <= 120;
  // Old to new, so eviction retains the newest keys also currently displayed.
  for (final item in feed.items.reversed) {
    final isNew = !seen.remove(item.key);
    seen.add(item.key);
    if (isNew && previous.initialized && clockOk && feed.bindingConsistent &&
        previous.preferences.allows(item.kind) && item.eligibleNow(now)) {
      candidates.add(item);
    }
  }
  final keys = seen.toList();
  final bounded = keys.length <= 512 ? keys : keys.sublist(keys.length - 512);
  return NoticePlan(
    NoticeMemory(preferences: previous.preferences, initialized: true, seen: bounded),
    candidates.reversed.take(5).toList(growable: false),
  );
}

class AndroidNoticeStatus {
  const AndroidNoticeStatus({this.allowed = false, this.proposalAllowed = false,
    this.orderAllowed = false});
  AndroidNoticeStatus.fromJson(Json raw)
      : allowed = boolValue(raw['allowed']),
        proposalAllowed = boolValue(raw['proposalAllowed']),
        orderAllowed = boolValue(raw['orderAllowed']);
  final bool allowed, proposalAllowed, orderAllowed;
  bool permits(String kind) => allowed && (kind == 'proposal' ? proposalAllowed : orderAllowed);
}
