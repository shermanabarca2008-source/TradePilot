// ignore_for_file: avoid_relative_lib_imports
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../lib/tradepilot/models.dart';
import '../lib/tradepilot/settings/api.dart';
import '../lib/tradepilot/settings/models.dart';
import '../lib/tradepilot/settings/screen.dart';

Json raw(String name)=>object(jsonDecode(File('test/fixtures/mobile_settings_$name.json').readAsStringSync()));
SettingsSnapshot sample(String name)=>SettingsSnapshot.fromJson(raw(name));

class FakeControl implements ControlClient {
  FakeControl({this.current='initial',this.reject=false});
  String current;
  bool reject;
  int pauseCalls=0,resumeCalls=0,saveCalls=0,readCalls=0;
  Json? saved;
  @override
  Future<SettingsSnapshot> read(String token) async {
    readCalls++;
    if(reject)throw const ControlFailure('Token rechazado o revocado.',status:401);
    return sample(current);
  }
  @override
  Future<SettingsSnapshot> pause(String token) async {
    pauseCalls++;
    current='paused';
    return sample(current);
  }
  @override
  Future<SettingsSnapshot> resume(String token,SettingsSnapshot snapshot) async {
    resumeCalls++;
    current='resumed';
    return sample(current);
  }
  @override
  Future<SettingsSnapshot> preferences(String token,Json body) async {
    saveCalls++;
    saved=body;
    current='planned';
    return sample(current);
  }
}

Future<void> login(WidgetTester tester,FakeControl api) async {
  await tester.pumpWidget(MaterialApp(home:SettingsScreen(client:api)));
  await tester.enterText(find.byType(TextField),List.filled(64,'a').join());
  await tester.tap(find.text('Conectar configuración'));
  await tester.pumpAndSettle();
}

void main(){
  test('initial and resumed fixtures are explicit about effective pause',(){
    expect(sample('initial').effectivePaused,true);
    expect(sample('initial').persistentPaused,true);
    expect(sample('resumed').effectivePaused,false);
    expect(sample('resumed').revision,3);
  });

  test('automatic is only a saved preference',(){
    final s=sample('planned');
    expect(s.plannedMode,'automatic');
    expect(s.plannedCapital,200);
    expect(s.effectiveRiskCap,300);
    expect(s.persistentPaused,true);
  });

  test('rejects unsafe or incompatible flags',(){
    for(final change in <Json>[
      {'mode':'live'},{'automation_enabled':true},{'order_execution_enabled':true},
      {'preferences_applied_to_strategy':true},{'effective_risk_cap_usd':'500'},
    ]){
      expect(()=>SettingsSnapshot.fromJson({...raw('initial'),...change}),throwsA(isA<DashboardFailure>()));
    }
  });

  test('rejects inconsistent environment and persisted pause',(){
    expect(()=>SettingsSnapshot.fromJson({...raw('initial'),'effective_paused':false}),
        throwsA(isA<DashboardFailure>()));
  });

  test('rejects dangerous planned capital',(){
    final j=raw('initial');
    object(j['settings'])['planned_capital_usd']=500;
    expect(()=>SettingsSnapshot.fromJson(j),throwsA(isA<DashboardFailure>()));
  });

  test('preference and resume bodies have revision not authorization',(){
    final s=sample('initial');
    final body=s.preferencesBody(mode:'automatic',capital:200,window:90);
    expect(body['expected_revision'],1);
    expect(body.keys.toSet(),{'expected_revision','planned_mode','planned_capital_usd','planned_cancel_seconds'});
    expect(s.resumeBody(),{'paused':false,'expected_revision':1,'confirmation':'REANUDAR PAPER'});
    expect(LocalControlApi.tokenPattern.hasMatch('invalid'),false);
  });

  testWidgets('login then effective pause and automatic disabled',(tester) async{
    final api=FakeControl();
    await login(tester,api);
    expect(api.readCalls,1);
    expect(find.text('PAUSADO'),findsOneWidget);
    expect(find.byType(TextField),findsNothing);
    expect(find.text('Activar pausa'),findsOneWidget);
    expect(tester.takeException(),isNull);
  });

  testWidgets('rejected token stays disconnected',(tester) async{
    await login(tester,FakeControl(reject:true));
    expect(find.text('Token rechazado o revocado.'),findsOneWidget);
    expect(find.text('Conectar configuración'),findsOneWidget);
  });

  testWidgets('persistent pause command is confirmed by response',(tester) async{
    final api=FakeControl(current:'resumed');
    await login(tester,api);
    expect(find.text('Sin pausa efectiva'),findsOneWidget);
    await tester.ensureVisible(find.text('Activar pausa'));
    await tester.tap(find.text('Activar pausa'));
    await tester.pumpAndSettle();
    expect(api.pauseCalls,1);
    expect(find.text('PAUSADO'),findsOneWidget);
  });

  testWidgets('resume first requires explicit dialog',(tester) async{
    final api=FakeControl();
    await login(tester,api);
    await tester.ensureVisible(find.text('Reanudar análisis'));
    await tester.tap(find.text('Reanudar análisis'));
    await tester.pumpAndSettle();
    expect(api.resumeCalls,0);
    await tester.tap(find.widgetWithText(FilledButton,'Reanudar análisis'));
    await tester.pumpAndSettle();
    expect(api.resumeCalls,1);
    expect(find.text('Sin pausa efectiva'),findsOneWidget);
  });
}
