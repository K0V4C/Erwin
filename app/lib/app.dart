import 'dart:async';

import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/features/transactions/presentation/transaction_form.dart';
import 'package:erwin/features/transactions/presentation/transactions_controller.dart';
import 'package:erwin/features/transactions/presentation/transactions_screen.dart';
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
        key: ObjectKey(_effectiveStorage),
        title: 'Erwin',
        theme: AppTheme.light(),
        darkTheme: AppTheme.dark(),
        home: Builder(
          builder: (context) => _Workspace(StorageScope.of(context)),
        ),
      ),
    );
  }
}

class _Workspace extends StatefulWidget {
  const _Workspace(this.storage);
  final AppStorage storage;
  @override
  State<_Workspace> createState() => _WorkspaceState();
}

class _WorkspaceState extends State<_Workspace> {
  late final controller = TransactionsController(widget.storage);
  @override
  void initState() {
    super.initState();
    unawaited(controller.load());
  }

  @override
  void dispose() {
    controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ErwinNavigationShell(
    destinationBuilders: {
      ErwinDestination.home: (_) => TransactionsScreen(controller),
    },
    // Queue informational feedback behind any active Undo or Retry.
    onSearchPressed: () => ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Text(
          'Search across accounts, budgets, and holdings is ready to connect.',
        ),
      ),
    ),
    onQuickAddPressed: () {
      if (controller.canWrite) {
        unawaited(showTransactionForm(context, controller));
        return;
      }
      ScaffoldMessenger.of(context)
        ..clearSnackBars()
        ..showSnackBar(
          SnackBar(
            content: Text(
              controller.failed
                  ? 'Retry loading transactions on Home.'
                  : 'Please wait for transactions.',
            ),
          ),
        );
    },
  );
}
