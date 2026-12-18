import 'dart:io';

import 'package:erwin/app.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../features/transactions/fixtures.dart';
import 'golden_test_helpers.dart';

void main() {
  final suffix = !kIsWeb && Platform.isWindows ? '_windows' : '';
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await loadGoldenMaterialFonts();
  });
  for (final (layout, size) in [
    ('mobile', const Size(390, 844)),
    ('desktop', const Size(1280, 800)),
  ]) {
    for (final brightness in Brightness.values) {
      final name = 'transactions_${layout}_${brightness.name}';
      testWidgets(name, (tester) async {
        tester.view.physicalSize = size;
        tester.view.devicePixelRatio = 1;
        tester.platformDispatcher.platformBrightnessTestValue = brightness;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.platformDispatcher.clearPlatformBrightnessTestValue);
        final storage = await sampleStorage();
        addTearDown(storage.close);
        await tester.pumpWidget(ErwinApp(storage: storage));
        await tester.pumpAndSettle();
        expect(find.text('Market basket'), findsOneWidget);
        if (layout == 'desktop') {
          await tester.tap(find.text('Market basket'));
          await tester.pumpAndSettle();
          expect(find.text('Fresh produce for the weekend.'), findsOneWidget);
        }
        await expectLater(
          find.byType(ErwinNavigationShell),
          matchesGoldenFile('goldens/$name$suffix.png'),
        );
      });
    }
  }
}
