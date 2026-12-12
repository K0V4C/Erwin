import 'dart:io';

import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/features/catalog/component_catalog_screen.dart';
import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

Directory _resolveMaterialFontsDir() {
  final String? flutterRoot = Platform.environment['FLUTTER_ROOT'];
  if (flutterRoot != null && flutterRoot.isNotEmpty) {
    final Directory candidate = Directory(
      '$flutterRoot/bin/cache/artifacts/material_fonts',
    );
    if (candidate.existsSync()) {
      return candidate;
    }
  }

  Directory current = File(Platform.resolvedExecutable).parent;
  for (int depth = 0; depth < 10; depth++) {
    final Directory candidate = Directory(
      '${current.path}/bin/cache/artifacts/material_fonts',
    );
    if (candidate.existsSync()) {
      return candidate;
    }
    final Directory parent = current.parent;
    if (parent.path == current.path) {
      break;
    }
    current = parent;
  }

  throw StateError(
    'Unable to locate Flutter SDK material_fonts directory for golden tests.',
  );
}

Future<void> _loadMaterialFonts() async {
  final Directory fontsDir = _resolveMaterialFontsDir();

  final FontLoader roboto = FontLoader('Roboto');
  for (final String fileName in <String>[
    'Roboto-Regular.ttf',
    'Roboto-Medium.ttf',
    'Roboto-Bold.ttf',
  ]) {
    final File file = File('${fontsDir.path}/$fileName');
    roboto.addFont(
      Future<ByteData>.value(ByteData.sublistView(file.readAsBytesSync())),
    );
  }
  await roboto.load();

  final FontLoader materialIcons = FontLoader('MaterialIcons');
  final File iconsFile = File('${fontsDir.path}/MaterialIcons-Regular.otf');
  materialIcons.addFont(
    Future<ByteData>.value(ByteData.sublistView(iconsFile.readAsBytesSync())),
  );
  await materialIcons.load();
}

void main() {
  // Select by rendering host, not the widget test's simulated target platform.
  final String suffix = !kIsWeb && Platform.isWindows ? '_windows' : '';

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    await _loadMaterialFonts();
  });

  Future<void> pumpCatalog(
    WidgetTester tester,
    ThemeData theme,
    Size viewport,
  ) async {
    tester.view.physicalSize = viewport;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    await tester.pumpWidget(
      MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: theme,
        home: const ComponentCatalogScreen(),
      ),
    );
    await tester.pumpAndSettle();
  }

  testWidgets('ComponentCatalogScreen renders mobile 390x844 light golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.light(), const Size(390, 844));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_light$suffix.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders mobile 390x844 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.dark(), const Size(390, 844));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_dark$suffix.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders desktop 1280x800 light golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.light(), const Size(1280, 800));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_desktop_light$suffix.png'),
    );
  });

  testWidgets('ComponentCatalogScreen renders desktop 1280x800 dark golden', (
    WidgetTester tester,
  ) async {
    await pumpCatalog(tester, AppTheme.dark(), const Size(1280, 800));
    expect(find.text('Erwin Component Catalog'), findsOneWidget);
    await expectLater(
      find.byType(ComponentCatalogScreen),
      matchesGoldenFile('goldens/component_catalog_desktop_dark$suffix.png'),
    );
  });
}
