import 'dart:async';

import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

class ErwinApp extends StatefulWidget {
  const ErwinApp({super.key, this.storage});

  final AppStorage? storage;

  @override
  State<ErwinApp> createState() => _ErwinAppState();
}

class _ErwinAppState extends State<ErwinApp> {
  AppStorage? _fallbackStorage;

  AppStorage get _effectiveStorage =>
      widget.storage ?? (_fallbackStorage ??= AppStorage.inMemory());

  @override
  void didUpdateWidget(covariant ErwinApp oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.storage != null && _fallbackStorage != null) {
      unawaited(_fallbackStorage!.close());
      _fallbackStorage = null;
    }
  }

  @override
  void dispose() {
    final fallback = _fallbackStorage;
    if (fallback != null) {
      unawaited(fallback.close());
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return StorageScope(
      storage: _effectiveStorage,
      child: MaterialApp(
        title: 'Erwin',
        theme: AppTheme.light(),
        darkTheme: AppTheme.dark(),
        home: const ErwinNavigationShell(),
      ),
    );
  }
}
