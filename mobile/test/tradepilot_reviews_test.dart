// ignore_for_file: avoid_relative_lib_imports
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import '../lib/tradepilot/models.dart';
import '../lib/tradepilot/reviews/api.dart';
import '../lib/tradepilot/reviews/models.dart';
import '../lib/tradepilot/reviews/screen.dart';

Json fixture(String key)=>object(jsonDecode(File('test/fixtures/mobile_reviews_$key.json').readAsStringSync()));
String get token=>List.filled(64,'a').join();
ReviewDetail detail(String name,{String? action})=>ReviewDetail.fromJson(fixture(name),demo:true,expectedId:1,action:action);

class FakeClient implements ReviewClient {
  int writes=0;
  String? lastAction;
  bool reject=false, conflict=false, empty=false;
  String state='detail';
  @override
  Future<ReviewPage> list(String token,{String? state,int? before}) async {
    if(reject)throw const ReviewFailure('Token rechazado.',status:401);
    final page=fixture('page');
    if(empty){
      page['items']=[];page['count']=0;
    }
    return ReviewPage.fromJson(page,demo:true);
  }
  @override
  Future<ReviewDetail> detail(String token,int id) async=>ReviewDetail.fromJson(
    fixture(state),demo:true,expectedId:id);
  @override
  Future<ReviewDetail> decide(String token,ReviewItem item,String action) async {
    writes++;
    lastAction=action;
    if(conflict)throw const ReviewFailure('La propuesta cambió.',status:409);
    state=action=='acknowledge'?'ack':'dismiss';
    return ReviewDetail.fromJson(fixture(state),demo:true,expectedId:item.id,action:action);
  }
}

Future<void> login(WidgetTester tester,FakeClient c) async {
  await tester.pumpWidget(MaterialApp(home:ReviewScreen(client:c,demo:true)));
  await tester.enterText(find.byType(TextField),token);
  await tester.tap(find.text('Conectar revisión'));
  await tester.pumpAndSettle();
}

Future<void> open(WidgetTester tester) async {
  await tester.ensureVisible(find.text('AAPL · Entrada'));
  await tester.tap(find.text('AAPL · Entrada'));
  await tester.pumpAndSettle();
}

Future<void> selectAck(WidgetTester tester) async {
  final button = find.text('Marcar revisada');

  await tester.scrollUntilVisible(
    button,
    200.0,
    scrollable: find.byType(Scrollable),
  );

  await tester.pumpAndSettle();

  expect(button.hitTestable(), findsOneWidget);

  await tester.tap(button.hitTestable());
  await tester.pumpAndSettle();
}

void main(){
  test('page fixture validates safe contract',(){
    final p=ReviewPage.fromJson(fixture('page'),demo:true);
    expect(p.items.single.actions,['acknowledge','dismiss']);
    expect(p.items.single.state,'PENDING_REVIEW');
  });
  test('demo cannot be read as a real review',(){
    expect(()=>ReviewPage.fromJson(fixture('page'),demo:false),throwsA(isA<DashboardFailure>()));
  });
  test('authorization flags must be false',(){
    final j=fixture('page')..['execution_authorized']=true;
    expect(()=>ReviewPage.fromJson(j,demo:true),throwsA(isA<DashboardFailure>()));
  });
  test('paused or reserved item must have no actions',(){
    final j=fixture('page')..['paused']=true;
    expect(()=>ReviewPage.fromJson(j,demo:true),throwsA(isA<DashboardFailure>()));
    final k=fixture('page');
    objectList(k['items']).single['has_submission_record']=true;
    expect(()=>ReviewPage.fromJson(k,demo:true),throwsA(isA<DashboardFailure>()));
  });
  test('audit must match version and state',(){
    final j=fixture('detail');
    object(j['proposal'])['review_version']=99;
    expect(()=>ReviewDetail.fromJson(j,demo:true,expectedId:1),throwsA(isA<DashboardFailure>()));
  });
  test('decision uses only action version and confirmation',(){
    final p=detail('detail').item;
    expect(p.decision('acknowledge'),{'action':'acknowledge','expected_review_version':1,
      'confirmation':'REVISADA PAPER'});
    expect(()=>p.decision('buy'),throwsA(isA<DashboardFailure>()));
  });
  test('ack and dismissal fixtures have correct states',(){
    final ack=detail('ack',action:'acknowledge');
    expect(ack.item.state,'ACKNOWLEDGED');
    expect(ack.item.actions,['dismiss']);
    final dismissed=detail('dismiss',action:'dismiss');
    expect(dismissed.item.actions,isEmpty);
    expect(dismissed.item.audit.length,3);
  });
  testWidgets('login empty list does not fabricate opportunity',(tester) async {
    await login(tester,FakeClient()..empty=true);
    expect(find.textContaining('No hay propuestas en este filtro'),findsOneWidget);
  });
  testWidgets('invalid token remains at login',(tester) async {
    await login(tester,FakeClient()..reject=true);
    expect(find.text('Token rechazado.'),findsOneWidget);
    expect(find.text('Conectar revisión'),findsOneWidget);
  });
  testWidgets('ack requires confirmation and cancel sends nothing',(tester) async {
    final c=FakeClient();
    await login(tester,c);
    await open(tester);
    await selectAck(tester);
    expect(find.text('Confirmar revisión'),findsOneWidget);
    expect(c.writes,0);
    await tester.tap(find.text('Volver'));
    await tester.pumpAndSettle();
    expect(c.writes,0);
  });
  testWidgets('confirmed review reflects response',(tester) async {
    final c=FakeClient();
    await login(tester,c);
    await open(tester);
    await selectAck(tester);
    await tester.tap(find.text('Confirmar revisión'));
    await tester.pumpAndSettle();
    expect(c.writes,1);
    expect(c.lastAction,'acknowledge');
    await tester.scrollUntilVisible(find.text('Revisión guardada. Ninguna orden enviada.'),-250);
    expect(find.text('Revisión guardada. Ninguna orden enviada.'),findsOneWidget);
  });
  testWidgets('conflict disables action until update',(tester) async {
    final c=FakeClient()..conflict=true;
    await login(tester,c);
    await open(tester);
    await selectAck(tester);
    await tester.tap(find.text('Confirmar revisión'));
    await tester.pumpAndSettle();
    final button=find.text('Marcar revisada');
    await tester.ensureVisible(button);
    final ancestor=find.ancestor(of:button,matching:find.byWidgetPredicate((w)=>w is FilledButton));
    expect(tester.widget<FilledButton>(ancestor.first).onPressed,isNull);
    expect(c.writes,1);
  });
}
