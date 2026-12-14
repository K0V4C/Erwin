import 'package:flutter/widgets.dart';

import 'app_storage.dart';

/// Exposes [AppStorage] to descendant widgets without coupling UI to I/O.
class StorageScope extends InheritedWidget {
  const StorageScope({super.key, required this.storage, required super.child});

  final AppStorage storage;

  static AppStorage? maybeOf(BuildContext context) {
    return context.dependOnInheritedWidgetOfExactType<StorageScope>()?.storage;
  }

  static AppStorage of(BuildContext context) {
    final storage = maybeOf(context);
    if (storage == null) {
      throw StateError(
        'No StorageScope found in context. Wrap the widget tree in StorageScope.',
      );
    }
    return storage;
  }

  @override
  bool updateShouldNotify(StorageScope oldWidget) =>
      !identical(storage, oldWidget.storage);
}
