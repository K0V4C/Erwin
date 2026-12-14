import 'dart:js_interop';

import '../storage_backend.dart';
import '../storage_error.dart';
import 'key_value_storage_backend.dart';

@JS('window.localStorage')
external _JsLocalStorage? get _browserLocalStorage;

extension type _JsLocalStorage(JSObject _) implements JSObject {
  external JSString? getItem(JSString key);

  external void setItem(JSString key, JSString value);
}

/// Thin `dart:js_interop` adapter over `window.localStorage`.
final class BrowserLocalStorage implements KeyValueStore {
  const BrowserLocalStorage();

  _JsLocalStorage _requireStorage(String operation) {
    final storage = _browserLocalStorage;
    if (storage == null) {
      throw StorageIoError(
        'Browser localStorage is unavailable.',
        operation: operation,
      );
    }
    return storage;
  }

  @override
  String? getItem(String key) {
    return _requireStorage('read').getItem(key.toJS)?.toDart;
  }

  @override
  void setItem(String key, String value) {
    _requireStorage('write').setItem(key.toJS, value.toJS);
  }
}

/// Creates the default Web storage backend backed by `window.localStorage`.
StorageBackend createDefaultStorageBackend() {
  return KeyValueStorageBackend(store: const BrowserLocalStorage());
}
