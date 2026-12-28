from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
import shutil
from install import build_plan

class InstallerTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mobile=Path(self.tmp.name)
        main_dir=self.mobile/'android/app/src/main'
        self.activity=main_dir/'kotlin/com/example/mobile/MainActivity.kt'
        self.activity.parent.mkdir(parents=True)
        self.activity.write_text('package com.example.mobile\nimport io.flutter.embedding.android.FlutterActivity\nclass MainActivity : FlutterActivity()\n')
        self.manifest=main_dir/'AndroidManifest.xml'
        self.manifest.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application /></manifest>')
        self.dash=self.mobile/'lib/tradepilot/dashboard.dart'
        self.dash.parent.mkdir(parents=True)
        # Expected minimal phase 6.1 integration points.
        self.dash.write_text('''const TradePilotDashboardApp({super.key, required this.load});

  final Future<DashboardSnapshot> Function() load;
      home: _DashboardScreen(load: load),
  const _DashboardScreen({required this.load});
  final Future<DashboardSnapshot> Function() load;
        actions: [
          IconButton(
''')
        dst=self.mobile/'tool/notifications'
        dst.mkdir(parents=True)
        shutil.copy(Path(__file__).with_name('TradePilotNotifications.kt.template'),dst)

    def test_plan_does_not_write(self):
        before=self.activity.read_text()
        plan=build_plan(self.mobile)
        self.assertEqual(len(plan),4)
        self.assertEqual(self.activity.read_text(),before)
        self.assertFalse(self.activity.with_name('TradePilotNotifications.kt').exists())

    def test_apply_idempotent(self):
        for path,src in build_plan(self.mobile):
            path.write_text(src)
        self.assertTrue(all(path.read_text()==src for path,src in build_plan(self.mobile)))
        self.assertEqual(self.manifest.read_text().count('POST_NOTIFICATIONS'),1)

    def test_custom_activity_refused(self):
        self.activity.write_text(self.activity.read_text().replace('FlutterActivity()','FlutterActivity() { fun custom() {} }'))
        with self.assertRaises(ValueError):
            build_plan(self.mobile)

    def test_different_dashboard_refused(self):
        self.dash.write_text('custom')
        with self.assertRaises(ValueError):
            build_plan(self.mobile)

    def test_package_substituted(self):
        plans=build_plan(self.mobile)
        text=plans[1][1]
        self.assertIn('package com.example.mobile',text)
        self.assertNotIn('__PACKAGE__',text)

if __name__=='__main__':
    main()
