import 'dart:io';

import 'package:flutter/services.dart';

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

/// Loads real Flutter SDK Roboto and MaterialIcons fonts for crisp golden PNGs.
Future<void> loadGoldenMaterialFonts() async {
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
