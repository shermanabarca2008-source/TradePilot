// ignore_for_file: avoid_relative_lib_imports
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../lib/tradepilot/models.dart';
import '../lib/tradepilot/alerts/bridge.dart';
import '../lib/tradepilot/alerts/center.dart';
import '../lib/tradepilot/alerts/controller.dart';
import '../lib/tradepilot/alerts/models.dart';

Json raw(String name) => object(jsonDecode(
    File('test/fixtures/mobile_notices_$name.json').readAsStringSync()));
NoticeFeed fixture(String name) => NoticeFeed.fromJson(raw(name));

const enabled = NoticePreferences(enabled: true);

class FakeBridge implements NoticeBridge {
  FakeBridge({this.memory = const NoticeMemory(),this.failWrite = false});
  NoticeMemory memory;
  bool failWrite;
  final posted = <String>[];
  @override
  Future<NoticeMemory> read() async => memory;
  @override
  Future<void> write(NoticeMemory next) async {
    if (failWrite) throw StateError('mock storage failure');
    memory = next;
  }
  @override
  Future<AndroidNoticeStatus> status() async => const AndroidNoticeStatus(
    allowed: true, proposalAllowed: true, orderAllowed: true);
  @override
  Future<AndroidNoticeStatus> requestPermission() => status();
  @override
  Future<bool> post({required String tag,required String kind,
    required String title,required String message}) async {
    posted.add(tag);
    return true;
  }
}

Future<void> idle(NoticeController c) async {
  for (var i=0;i<30 && c.busy;i++) {
    await Future<void>.delayed(Duration.zero);
  }
  expect(c.busy,false);
}

void main() {
  test('empty fixture and pending proposal parse', () {
    expect(fixture('initial').items,isEmpty);
    final p=fixture('proposal').items.single;
    expect(p.kind,'proposal');
    expect(p.state,'PENDING_REVIEW');
    expect(p.eligible,true);
  });

  test('rejects incompatible modes and authorization', () {
    for (final change in <Json>[
      {'mode':'live'},{'order_execution_enabled':true},{'live_trading_enabled':true},
      {'delivery_guaranteed':true},{'provider_network_used':true},
    ]) {
      expect(() => NoticeFeed.fromJson({...raw('proposal'),...change}),throwsA(isA<DashboardFailure>()));
    }
    final p=raw('proposal');
    objectList(p['items']).first['authorization']=true;
    expect(() => NoticeFeed.fromJson(p),throwsA(isA<DashboardFailure>()));
  });

  test('first successful query establishes silent baseline', () {
    final f=fixture('proposal');
    final plan=planNotices(const NoticeMemory(preferences:enabled),f,f.generatedAt);
    expect(plan.toPost,isEmpty);
    expect(plan.memory.initialized,true);
    expect(plan.memory.seen.length,1);
  });

  test('new proposal emits once and persists seen key', () {
    final f=fixture('proposal');
    final p=planNotices(const NoticeMemory(preferences:enabled,initialized:true),f,f.generatedAt);
    expect(p.toPost.length,1);
    final persisted=NoticeMemory.fromJson(object(jsonDecode(jsonEncode(p.memory.toJson()))));
    expect(planNotices(persisted,f,f.generatedAt).toPost,isEmpty);
  });

  test('disabled categories are still marked seen', () {
    final f=fixture('proposal');
    final p=planNotices(const NoticeMemory(preferences:NoticePreferences(enabled:true,proposals:false),
        initialized:true),f,f.generatedAt);
    expect(p.toPost,isEmpty);
    expect(p.memory.seen.length,1);
    expect(planNotices(p.memory.withPreferences(enabled),f,f.generatedAt).toPost,isEmpty);
  });

  test('disabled master flag does not notify', () {
    final f=fixture('proposal');
    expect(planNotices(const NoticeMemory(initialized:true),f,f.generatedAt).toPost,isEmpty);
  });

  test('expired proposal and clock drift cannot notify', () {
    final expired=fixture('expired');
    const state=NoticeMemory(preferences:enabled,initialized:true);
    expect(planNotices(state,expired,expired.generatedAt).toPost,isEmpty);
    final p=fixture('proposal');
    expect(planNotices(state,p,p.generatedAt.add(const Duration(minutes:8))).toPost,isEmpty);
  });

  test('order transitions distinct and repeats suppressed', () {
    final before=fixture('open_order');
    final partial=fixture('partial_order');
    final complete=fixture('complete_order');
    final first=planNotices(const NoticeMemory(preferences:enabled),before,before.generatedAt);
    final next=planNotices(first.memory,partial,partial.generatedAt);
    expect(next.toPost.single.state,'PARTIAL_OPEN');
    expect(planNotices(next.memory,partial,partial.generatedAt).toPost,isEmpty);
    final last=planNotices(next.memory,complete,complete.generatedAt);
    expect(last.toPost.single.state,'COMPLETE');
  });

  test('conflicting account rejects eligible notices', () {
    expect(() => NoticeFeed.fromJson({...raw('proposal'),'account_binding_consistent':false}),
      throwsA(isA<DashboardFailure>()));
  });

  test('cap at five emissions per query', () {
    final p=raw('proposal');
    final first=objectList(p['items']).single;
    p['items']=[for(var i=1;i<=8;i++) {...first,'key':i.toRadixString(16).padLeft(64,'0'),'subject_id':i}];
    p['count']=8;
    final f=NoticeFeed.fromJson(p);
    final plan=planNotices(const NoticeMemory(preferences:enabled,initialized:true),f,f.generatedAt);
    expect(plan.toPost.length,5);
    expect(plan.memory.seen.length,8);
  });

  test('controller records dedup before post and stops when inactive', () async {
    final bridge=FakeBridge(memory:const NoticeMemory(preferences:enabled,initialized:true));
    final f=fixture('proposal');
    var reads=0;
    final c=NoticeController(load:() async { reads++; return f; },bridge:bridge,clock:()=>f.generatedAt);
    addTearDown(c.dispose);
    c.setForeground(true);
    await idle(c);
    expect(bridge.posted.length,1);
    expect(bridge.memory.seen,contains(bridge.posted.single));
    await c.poll();
    expect(bridge.posted.length,1);
    c.setForeground(false);
    final count=reads;
    await c.poll();
    expect(reads,count);
  });

  test('failed persistence does not post', () async {
    final bridge=FakeBridge(memory:const NoticeMemory(preferences:enabled,initialized:true),failWrite:true);
    final f=fixture('proposal');
    final c=NoticeController(load:() async=>f,bridge:bridge,clock:()=>f.generatedAt);
    addTearDown(c.dispose);
    c.setForeground(true);
    await idle(c);
    expect(bridge.posted,isEmpty);
    expect(c.bridgeError,isNotNull);
  });

  testWidgets('center shows settings and explicit foreground limitation',(tester) async {
    final bridge=FakeBridge();
    final c=NoticeController(load:() async=>fixture('initial'),bridge:bridge);
    await tester.pumpWidget(MaterialApp(home:NoticeCenter(controller:c)));
    expect(find.text('Notificaciones Paper'),findsOneWidget);
    expect(find.text('Avisos del sistema Android'),findsOneWidget);
    expect(find.textContaining('app abierta y conectada por USB'),findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    c.dispose();
  });
}
