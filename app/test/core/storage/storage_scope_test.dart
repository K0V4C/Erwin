import 'dart:convert';
import 'dart:typed_data';

import 'package:erwin/app.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('StorageScope & AppStorage widget integration', () {
    testWidgets(
      'ErwinApp exposes injected AppStorage via StorageScope for repository reads/writes',
      (WidgetTester tester) async {
        final storage = AppStorage.inMemory();
        await storage.open();
        addTearDown(storage.close);

        AppStorage? captured;
        await tester.pumpWidget(
          StorageScope(
            storage: storage,
            child: Builder(
              builder: (BuildContext context) {
                captured = StorageScope.of(context);
                return const SizedBox.shrink();
              },
            ),
          ),
        );

        expect(captured, same(storage));
        expect(captured!.isReady, isTrue);
        await captured!.settings.set('ui', <String, Object?>{'theme': 'dark'});
        expect(await storage.settings.get('ui'), <String, Object?>{
          'theme': 'dark',
        });
      },
    );

    testWidgets(
      'AppStorage.tryOpen captures StorageCorruptionError without wiping bytes and ErwinApp renders cleanly',
      (WidgetTester tester) async {
        final corruptBytes = Uint8List.fromList(utf8.encode('{corrupt'));
        final backend = InMemoryStorageBackend(initialBytes: corruptBytes);
        final storage = AppStorage(store: LocalStore(backend: backend));
        addTearDown(storage.close);

        final opened = await storage.tryOpen();
        expect(opened, isFalse);
        expect(storage.isReady, isFalse);
        expect(storage.startupError, isA<StorageCorruptionError>());
        expect(backend.rawBytesSnapshot, equals(corruptBytes));

        await tester.pumpWidget(ErwinApp(storage: storage));
        expect(find.byType(StorageScope), findsOneWidget);
        final scope = tester.widget<StorageScope>(find.byType(StorageScope));
        expect(scope.storage, same(storage));
        expect(scope.storage.startupError, isA<StorageCorruptionError>());
      },
    );

    testWidgets(
      'StorageScope.of throws StateError when missing and maybeOf returns null',
      (WidgetTester tester) async {
        AppStorage? maybeResult;
        Object? caughtError;

        await tester.pumpWidget(
          Builder(
            builder: (BuildContext context) {
              maybeResult = StorageScope.maybeOf(context);
              try {
                StorageScope.of(context);
              } on StateError catch (error) {
                caughtError = error;
              }
              return const SizedBox.shrink();
            },
          ),
        );

        expect(maybeResult, isNull);
        expect(caughtError, isA<StateError>());
      },
    );

    testWidgets('default const ErwinApp boots and disposes cleanly', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(const ErwinApp());
      expect(find.byType(StorageScope), findsOneWidget);

      await tester.pumpWidget(const SizedBox.shrink());
      expect(find.byType(StorageScope), findsNothing);
    });
  });
}
