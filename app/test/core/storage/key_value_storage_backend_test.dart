import 'dart:convert';
import 'dart:typed_data';

import 'package:erwin/core/storage/storage.dart';
import 'package:flutter_test/flutter_test.dart';

final class _FakeKeyValueStore implements KeyValueStore {
  final Map<String, String> data = <String, String>{};
  Object? nextReadError;
  Object? nextWriteError;

  @override
  String? getItem(String key) {
    final err = nextReadError;
    if (err != null) {
      nextReadError = null;
      throw err;
    }
    return data[key];
  }

  @override
  void setItem(String key, String value) {
    final err = nextWriteError;
    if (err != null) {
      nextWriteError = null;
      throw err;
    }
    data[key] = value;
  }
}

void main() {
  group('KeyValueStorageBackend', () {
    test(
      'returns null when absent and round-trips UTF-8/Unicode payloads',
      () async {
        final kv = _FakeKeyValueStore();
        final backend = KeyValueStorageBackend(store: kv);

        expect(await backend.readRaw(), isNull);

        final store = LocalStore(backend: backend);
        await store.open();
        await store.put('accounts', 'balkan', <String, Object?>{
          'latin': 'Štedni račun — Đorđević',
          'cyrillic': 'Штедни рачун — Ђорђевић',
        });
        await store.close();

        final reloaded = LocalStore(backend: backend);
        await reloaded.open();
        expect(await reloaded.get('accounts', 'balkan'), <String, Object?>{
          'latin': 'Štedni račun — Đorđević',
          'cyrillic': 'Штедни рачун — Ђорђевић',
        });
      },
    );

    test(
      'empty string entry is treated as StorageCorruptionError without wiping',
      () async {
        final kv = _FakeKeyValueStore()
          ..data[KeyValueStorageBackend.defaultStorageKey] = '';
        final backend = KeyValueStorageBackend(store: kv);
        final store = LocalStore(backend: backend);

        await expectLater(store.open(), throwsA(isA<StorageCorruptionError>()));
        expect(kv.data[KeyValueStorageBackend.defaultStorageKey], '');
      },
    );

    test('maps SecurityError to StoragePermissionError and QuotaExceededError '
        'to StorageIoError while preserving prior entry', () async {
      final kv = _FakeKeyValueStore();
      final backend = KeyValueStorageBackend(store: kv);
      final initialPayload = Uint8List.fromList(utf8.encode('{"ok":true}'));
      await backend.writeRaw(initialPayload);

      kv.nextReadError = StateError('SecurityError: storage blocked');
      await expectLater(
        backend.readRaw(),
        throwsA(isA<StoragePermissionError>()),
      );

      kv.nextWriteError = StateError('QuotaExceededError: storage full');
      await expectLater(
        backend.writeRaw(Uint8List.fromList(utf8.encode('{"ok":false}'))),
        throwsA(isA<StorageIoError>()),
      );
      expect(kv.data[KeyValueStorageBackend.defaultStorageKey], '{"ok":true}');
    });

    test('rejects empty storageKey and non-positive maxPayloadBytes', () {
      expect(
        () =>
            KeyValueStorageBackend(store: _FakeKeyValueStore(), storageKey: ''),
        throwsArgumentError,
      );
      expect(
        () => KeyValueStorageBackend(
          store: _FakeKeyValueStore(),
          maxPayloadBytes: 0,
        ),
        throwsArgumentError,
      );
      expect(
        () => KeyValueStorageBackend(
          store: _FakeKeyValueStore(),
          maxPayloadBytes: -5,
        ),
        throwsArgumentError,
      );
    });

    test(
      'enforces maxPayloadBytes symmetrically on readRaw and writeRaw',
      () async {
        final kv = _FakeKeyValueStore();
        final backend = KeyValueStorageBackend(store: kv, maxPayloadBytes: 16);

        await expectLater(
          backend.writeRaw(
            Uint8List.fromList(utf8.encode('12345678901234567')),
          ),
          throwsA(isA<StorageIoError>()),
        );
        expect(
          kv.data.containsKey(KeyValueStorageBackend.defaultStorageKey),
          isFalse,
        );

        // Oversized UTF-8 persisted entry fails readRaw with StorageCorruptionError without wiping.
        const oversized = '0123456789abcdefX';
        kv.data[KeyValueStorageBackend.defaultStorageKey] = oversized;
        await expectLater(
          backend.readRaw(),
          throwsA(isA<StorageCorruptionError>()),
        );
        expect(kv.data[KeyValueStorageBackend.defaultStorageKey], oversized);

        // Multi-byte UTF-8 entry whose char length <= 16 but UTF-8 byte length > 16.
        const multiByteOversized = '€€€€€€'; // 6 chars, 18 UTF-8 bytes
        kv.data[KeyValueStorageBackend.defaultStorageKey] = multiByteOversized;
        await expectLater(
          backend.readRaw(),
          throwsA(isA<StorageCorruptionError>()),
        );
        expect(
          kv.data[KeyValueStorageBackend.defaultStorageKey],
          multiByteOversized,
        );
      },
    );
  });
}
