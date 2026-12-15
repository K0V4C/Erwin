import 'dart:async';
import 'dart:ui' show PointerDeviceKind;

import 'package:erwin/app.dart';
import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:erwin/features/transactions/data/transaction_repository.dart';
import 'package:erwin/features/transactions/domain/transaction.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'fixtures.dart';

Future<void> tap(WidgetTester tester, Finder target) async {
  await tester.ensureVisible(target);
  await tester.pumpAndSettle();
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<void> enter(WidgetTester tester, String label, String text) async {
  final field = find.widgetWithText(TextFormField, label);
  await tester.ensureVisible(field);
  await tester.enterText(field, text);
  await tester.pump();
}

Future<void> choose(WidgetTester tester, String current, String choice) async {
  await tap(tester, find.text(current).last);
  await tap(tester, find.text(choice).last);
}

void viewport(WidgetTester tester, bool desktop) {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = desktop
      ? const Size(1280, 800)
      : const Size(390, 844);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
}

void main() {
  testWidgets('tablet table scrolls above the shell FAB', (tester) async {
    viewport(tester, false);
    tester.view.physicalSize = const Size(800, 1024);
    final storage = await sampleStorage();
    addTearDown(storage.close);
    final repo = TransactionRepository(storage);
    for (var i = 0; i < 18; i++) {
      await repo.save(
        Transaction(
          id: EntityId.generate(),
          type: TransactionType.expense,
          amount: const Money.fromMinorUnits(120, CurrencyCode.eur),
          date: LocalDate(2024, 3, 20),
          category: 'Food',
          title: 'Lunch $i',
          createdAt: DateTime.utc(2024),
          updatedAt: DateTime.utc(2024),
        ),
      );
    }
    await tester.pumpWidget(ErwinApp(storage: storage));
    await tester.pumpAndSettle();
    await tester.drag(find.byType(ListView).first, const Offset(0, -3000));
    await tester.pumpAndSettle();
    expect(
      tester.getBottomLeft(find.text('Farm stand')).dy,
      lessThan(
        tester
            .getTopLeft(find.byKey(ErwinNavigationShell.mobileQuickAddKey))
            .dy,
      ),
    );
  });
  testWidgets('mobile long titles keep trailing amounts aligned', (
    tester,
  ) async {
    viewport(tester, false);
    final storage = await sampleStorage();
    addTearDown(storage.close);
    final repo = TransactionRepository(storage);
    const codec = TransactionCodec();
    final first = (await repo.getAll()).firstWhere(
      (r) => r.title == 'Market basket',
    );
    await repo.save(
      codec.fromJson({
        ...codec.toJson(first),
        'title': 'The long name of a neighbourhood farmers market',
      }),
    );
    await tester.pumpWidget(ErwinApp(storage: storage));
    await tester.pumpAndSettle();
    expect(
      tester.getTopRight(find.text('EUR 42.80')).dx,
      tester.getTopRight(find.text('EUR 850.00')).dx,
    );
    await repo.save(
      codec.fromJson({...codec.toJson(first), 'minorUnits': 9007199254740991}),
    );
    await tester.pumpWidget(const SizedBox());
    await tester.pumpWidget(ErwinApp(storage: storage));
    await tester.pumpAndSettle();
    expect(find.text('EUR 90071992547409.91'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  testWidgets(
    'desktop at double text scale retains sorting and selected inspector',
    (tester) async {
      viewport(tester, true);
      tester.platformDispatcher.textScaleFactorTestValue = 2;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      final storage = await sampleStorage();
      addTearDown(storage.close);
      await tester.pumpWidget(ErwinApp(storage: storage));
      await tester.pumpAndSettle();
      expect(find.byType(ErwinMasterDetailPane), findsOneWidget);
      await tester.tap(find.text('Market basket'));
      await tester.pumpAndSettle();
      final filters = find.byTooltip('Filters');
      expect(filters.hitTestable(), findsOneWidget);
      final position = tester.getCenter(filters);
      await tester.tap(filters);
      await tester.pumpAndSettle();
      await tap(tester, find.text('Cancel'));
      await tester.tap(find.text('Title').first);
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(find.text('Bookshop')).dy,
        lessThan(tester.getTopLeft(find.text('City rail')).dy),
      );
      expect(find.text('Fresh produce for the weekend.'), findsOneWidget);
      final scrollbar = find.byWidgetPredicate(
        (w) =>
            w is Scrollbar &&
            w.thumbVisibility == true &&
            w.interactive == true,
      );
      final track = tester.getRect(scrollbar);
      final horizontal = tester.widget<Scrollbar>(scrollbar).controller!;
      await tester.dragFrom(
        Offset(track.center.dx, track.bottom - 4),
        Offset(track.width * .6, 0),
        kind: PointerDeviceKind.mouse,
      );
      await tester.pumpAndSettle();
      expect(horizontal.offset, greaterThan(0));
      expect(tester.getCenter(filters), position);
      expect(filters.hitTestable(), findsOneWidget);
      final amount = find.text('Amount').hitTestable();
      expect(amount, findsOneWidget);
      await tester.tap(amount);
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(find.text('EUR 6.20')).dy,
        lessThan(tester.getTopLeft(find.text('EUR 12.40')).dy),
      );
      await tester.tap(amount);
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(find.text('EUR 850.00')).dy,
        lessThan(tester.getTopLeft(find.text('EUR 150.00')).dy),
      );
      expect(find.text('Fresh produce for the weekend.'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets('desktop Search preserves Undo and failed restore Retry', (
    tester,
  ) async {
    viewport(tester, true);
    final backend = TestBackend();
    final storage = AppStorage(store: LocalStore(backend: backend));
    await storage.open();
    addTearDown(storage.close);
    final repo = TransactionRepository(storage);
    final original = Transaction(
      id: EntityId.generate(),
      type: TransactionType.expense,
      amount: const Money.fromMinorUnits(357, CurrencyCode.eur),
      date: LocalDate(2024, 2, 29),
      title: 'Rail ticket',
      category: 'Travel',
      notes: 'Return',
      goalId: EntityId.generate(),
      createdAt: DateTime.utc(2024),
      updatedAt: DateTime.utc(2025),
    );
    await repo.save(original);
    await tester.pumpWidget(ErwinApp(storage: storage));
    await tester.pumpAndSettle();
    await tap(tester, find.text(original.title));
    await tap(tester, find.text('Delete'));
    await tap(tester, find.text('Delete').last);
    expect(await repo.getAll(), isEmpty);
    final search = find.byKey(ErwinNavigationShell.desktopSearchKey);
    await tap(tester, search);
    expect(find.text('Undo').hitTestable(), findsOneWidget);
    backend.failWrite = true;
    await tap(tester, find.text('Undo'));
    await tap(tester, search);
    expect(find.text('Retry').hitTestable(), findsOneWidget);
    backend.failWrite = false;
    await tap(tester, find.text('Retry'));
    const codec = TransactionCodec();
    expect(codec.toJson((await repo.getAll()).single), codec.toJson(original));
  });
  testWidgets(
    'corrupt rows block quick add; changing scope never rewrites or closes the old store',
    (tester) async {
      final backend = InMemoryStorageBackend();
      final storage = AppStorage.inMemory(backend: backend);
      await storage.open();
      addTearDown(storage.close);
      await storage.store.put('transactions', EntityId.generate().value, {
        'version': 2,
        'title': 'private',
      });
      final before = backend.rawBytesSnapshot;
      await tester.pumpWidget(ErwinApp(storage: storage));
      await tester.pumpAndSettle();
      await tap(tester, find.byKey(ErwinNavigationShell.mobileQuickAddKey));
      expect(find.text('New transaction'), findsNothing);
      expect(find.text('Retry loading transactions on Home.'), findsOneWidget);
      expect(find.textContaining('private'), findsNothing);
      expect(find.text('Could not load transactions'), findsOneWidget);
      final replacement = await sampleStorage();
      addTearDown(replacement.close);
      await tester.pumpWidget(ErwinApp(storage: replacement));
      await tester.pumpAndSettle();
      expect(find.text('Market basket'), findsOneWidget);
      expect(storage.isReady, isTrue);
      expect(backend.rawBytesSnapshot, before);
    },
  );
  for (final desktop in [false, true]) {
    final add = find.byKey(
      desktop
          ? ErwinNavigationShell.desktopQuickAddKey
          : ErwinNavigationShell.mobileQuickAddKey,
    );
    group(desktop ? 'desktop' : 'mobile', () {
      testWidgets('multiline pasted amount cannot silently join digits', (
        tester,
      ) async {
        viewport(tester, desktop);
        final backend = TestBackend();
        final storage = AppStorage(store: LocalStore(backend: backend));
        await storage.open();
        addTearDown(storage.close);
        final repo = TransactionRepository(storage);
        await tester.pumpWidget(ErwinApp(storage: storage));
        await tester.pumpAndSettle();
        await tap(tester, add);
        await enter(tester, 'Title', 'Lunch');
        await enter(tester, 'Category', 'Dining');
        final writes = backend.writes;
        for (final raw in ['12\n34', '12\r\n34', '12\n']) {
          await enter(tester, 'Amount', raw);
          await tap(tester, find.text('Save'));
          expect(backend.writes, writes);
          expect(await repo.getAll(), isEmpty);
          expect(find.textContaining('positive EUR'), findsOneWidget);
        }
        await enter(tester, 'Amount', '12.34');
        await tap(tester, find.text('Save'));
        expect(backend.writes, writes + 1);
        expect((await repo.getAll()).single.amount.minorUnits, 1234);
      });
      testWidgets('Undo restores only the latest consecutive deletion', (
        tester,
      ) async {
        viewport(tester, desktop);
        final storage = await sampleStorage();
        addTearDown(storage.close);
        final repo = TransactionRepository(storage);
        final before = await repo.getAll();
        final second = before.firstWhere((r) => r.title == 'Studio invoice');
        await tester.pumpWidget(ErwinApp(storage: storage));
        await tester.pumpAndSettle();
        for (final title in ['Market basket', 'Studio invoice']) {
          await tap(tester, find.text(title));
          await tap(tester, find.text('Delete'));
          await tap(tester, find.text('Delete').last);
          expect(find.text('Undo'), findsOneWidget);
        }
        await tap(tester, find.text('Undo'));
        final after = await repo.getAll();
        expect(
          after.map((r) => r.id),
          unorderedEquals(
            before.where((r) => r.title != 'Market basket').map((r) => r.id),
          ),
        );
        const codec = TransactionCodec();
        expect(
          codec.toJson(after.singleWhere((r) => r.id == second.id)),
          codec.toJson(second),
        );
      });
      for (final deleting in [false, true]) {
        testWidgets(
          'same-frame cancel and back cannot dismiss pending ${deleting ? 'delete' : 'save'}',
          (tester) async {
            viewport(tester, desktop);
            final backend = TestBackend();
            final storage = AppStorage(store: LocalStore(backend: backend));
            await storage.open();
            addTearDown(storage.close);
            final repo = TransactionRepository(storage);
            await repo.save(
              Transaction(
                id: EntityId.generate(),
                type: TransactionType.expense,
                amount: const Money.fromMinorUnits(120, CurrencyCode.eur),
                date: LocalDate(2024, 3, 20),
                category: 'Food',
                title: 'Lunch',
                createdAt: DateTime.utc(2024),
                updatedAt: DateTime.utc(2024),
              ),
            );
            await tester.pumpWidget(ErwinApp(storage: storage));
            await tester.pumpAndSettle();
            await tap(tester, find.text('Lunch'));
            await tap(tester, find.text(deleting ? 'Delete' : 'Edit'));
            if (!deleting) await enter(tester, 'Title', 'Dinner');
            final action = find.text(deleting ? 'Delete' : 'Save').last;
            await tester.ensureVisible(action);
            await tester.pumpAndSettle();
            backend.writeGate = Completer<void>();
            await tester.tap(action);
            await tester.tap(find.text('Cancel'));
            await tester.binding.handlePopRoute();
            await tester.pumpAndSettle();
            final stillOpen = find
                .text(deleting ? 'Delete transaction?' : 'Edit transaction')
                .evaluate()
                .length;
            backend.writeGate!.complete();
            await tester.pumpAndSettle();
            expect(stillOpen, 1);
            if (deleting) {
              expect(await repo.getAll(), isEmpty);
              await tap(tester, find.text('Undo'));
              expect((await repo.getAll()).single.title, 'Lunch');
            } else {
              expect((await repo.getAll()).single.title, 'Dinner');
              expect(find.text('Edit'), findsOneWidget);
            }
          },
        );
      }
      testWidgets(
        'delayed open, redacted retry, validation and one commit per save',
        (tester) async {
          viewport(tester, desktop);
          final backend = TestBackend()
            ..failRead = true
            ..readGate = Completer<void>();
          final storage = AppStorage(store: LocalStore(backend: backend));
          addTearDown(storage.close);
          await tester.pumpWidget(ErwinApp(storage: storage));
          expect(find.text('Loading transactions'), findsWidgets);
          await tester.tap(add);
          await tester.pump();
          expect(find.text('Please wait for transactions.'), findsOneWidget);
          expect(find.text('New transaction'), findsNothing);
          backend.readGate!.complete();
          await tester.pumpAndSettle();
          expect(find.text('Could not load transactions'), findsOneWidget);
          expect(find.textContaining('private'), findsNothing);
          backend.failRead = false;
          await tap(tester, find.text('Retry'));
          expect(find.text('No transactions yet'), findsOneWidget);
          await tap(tester, add);
          await tap(tester, find.text('Save'));
          expect(find.text('Required'), findsNWidgets(2));
          expect(find.textContaining('positive EUR'), findsOneWidget);
          for (final field in ['Title', 'Category', 'Notes (optional)']) {
            await enter(tester, field, 'x' * 5000);
            expect(find.textContaining('Too long'), findsOneWidget);
            expect(find.text('x' * 5000), findsNothing);
            await enter(tester, field, 'Draft');
            expect(find.textContaining('Too long'), findsNothing);
          }
          await enter(tester, 'Title', 'Lunch');
          await enter(tester, 'Category', 'Dining');
          await enter(tester, 'Date', '2023-02-29');
          for (final amount in ['0', '-1', '1.001', 'x', '90071992547409.92']) {
            await enter(tester, 'Amount', amount);
            await tap(tester, find.text('Save'));
            expect(find.textContaining('positive EUR'), findsOneWidget);
          }
          expect(find.text('Use YYYY-MM-DD'), findsOneWidget);
          await enter(tester, 'Date', '2024-02-29');
          await enter(tester, 'Amount', '${'0' * 90}1');
          await tap(tester, find.text('Save'));
          expect(find.text('New transaction'), findsOneWidget);
          expect(await TransactionRepository(storage).getAll(), isEmpty);
          await enter(tester, 'Amount', '12.34');
          await choose(tester, 'Expense', 'Income');
          backend.failWrite = true;
          await tap(tester, find.text('Save'));
          expect(find.text('Lunch'), findsOneWidget);
          expect(find.textContaining('private'), findsNothing);
          expect(await TransactionRepository(storage).getAll(), isEmpty);
          backend.failWrite = false;
          backend.writeGate = Completer<void>();
          final before = backend.writes;
          final retry = find.text('Retry');
          await tester.ensureVisible(retry);
          await tester.pumpAndSettle();
          await tester.tap(retry);
          await tester.tap(retry);
          await tester.pump();
          backend.writeGate!.complete();
          await tester.pumpAndSettle();
          expect(backend.writes, before + 1);
          final saved = (await TransactionRepository(storage).getAll()).single;
          expect(saved.type, TransactionType.income);
          expect(saved.amount.minorUnits, 1234);
          expect(saved.createdAt, saved.updatedAt);
          expect(saved.date, LocalDate(2024, 2, 29));
          expect(find.text('Lunch'), findsOneWidget);
        },
      );

      testWidgets(
        'edit preserves links, cancel and back do not write, delete and Undo retry exactly',
        (tester) async {
          viewport(tester, desktop);
          final backend = TestBackend();
          final storage = AppStorage(store: LocalStore(backend: backend));
          await storage.open();
          addTearDown(storage.close);
          final repo = TransactionRepository(storage);
          final original = Transaction(
            id: EntityId.generate(),
            type: TransactionType.transfer,
            amount: const Money.fromMinorUnits(350, CurrencyCode.eur),
            date: LocalDate(2024, 1, 1),
            category: 'Savings',
            title: 'Fund',
            notes: 'First deposit',
            budgetId: EntityId.generate(),
            goalId: EntityId.generate(),
            createdAt: DateTime.utc(2024),
            updatedAt: DateTime.utc(2024),
          );
          await repo.save(original);
          final before = backend.writes;
          await tester.pumpWidget(ErwinApp(storage: storage));
          await tester.pumpAndSettle();
          await tap(tester, add);
          await tester.binding.handlePopRoute();
          await tester.pumpAndSettle();
          await tap(tester, find.text('Fund'));
          expect(find.text('First deposit'), findsOneWidget);
          await tap(tester, find.text('Edit'));
          await enter(tester, 'Title', 'Discard');
          await tap(tester, find.text('Cancel'));
          expect(backend.writes, before);
          await tap(tester, find.text('Edit'));
          await enter(tester, 'Title', 'Reserve');
          await tap(tester, find.text('Save'));
          final edited = (await repo.getAll()).single;
          expect(edited.title, 'Reserve');
          expect(edited.id, original.id);
          expect(edited.budgetId, original.budgetId);
          expect(edited.goalId, original.goalId);
          expect(edited.createdAt, original.createdAt);
          expect(edited.updatedAt.isAfter(original.updatedAt), isTrue);
          await tap(tester, find.text('Delete'));
          await tap(tester, find.text('Cancel'));
          expect(backend.writes, before + 1);
          await tap(tester, find.text('Delete'));
          backend.failWrite = true;
          final semantics = tester.ensureSemantics();
          await tap(tester, find.text('Delete').last);
          expect(
            tester
                .getSemantics(find.text('Could not delete. Nothing changed.'))
                .flagsCollection
                .isLiveRegion,
            isTrue,
          );
          semantics.dispose();
          expect((await repo.getAll()).single.title, 'Reserve');
          backend.failWrite = false;
          await tap(tester, find.text('Retry'));
          expect(find.text('No transactions yet'), findsOneWidget);
          expect(await repo.getAll(), isEmpty);
          backend.failWrite = true;
          await tap(tester, find.text('Undo'));
          backend.failWrite = false;
          await tap(tester, find.text('Retry'));
          const codec = TransactionCodec();
          expect(
            codec.toJson((await repo.getAll()).single),
            codec.toJson(edited),
          );
          expect(find.text('Reserve'), findsOneWidget);
          expect(find.text('Edit'), findsNothing);
        },
      );

      testWidgets(
        'month, year, custom, category and type intersect; reversed dates stay unapplied',
        (tester) async {
          viewport(tester, desktop);
          final storage = await sampleStorage();
          addTearDown(storage.close);
          await tester.pumpWidget(ErwinApp(storage: storage));
          await tester.pumpAndSettle();
          if (desktop) {
            await tap(tester, find.text('Market basket'));
          } else {
            expect(find.text('Saturday, March 2, 2024'), findsOneWidget);
            expect(
              tester.getTopLeft(find.text('Market basket')).dy,
              lessThan(tester.getTopLeft(find.text('City rail')).dy),
            );
          }
          await tap(tester, find.byTooltip('Filters'));
          await choose(tester, 'All dates', 'Month');
          await enter(tester, 'Date in month', '2024-02-01');
          await tap(tester, find.text('Apply'));
          expect(find.text('City rail'), findsOneWidget);
          expect(find.text('Market basket'), findsNothing);
          expect(find.text('Edit'), findsNothing);
          await tap(tester, find.byTooltip('Change filters'));
          await choose(tester, 'Month', 'Year');
          await tap(tester, find.text('Apply'));
          expect(find.text('Market basket'), findsOneWidget);
          expect(find.text('Farm stand'), findsNothing);
          await tap(tester, find.byTooltip('Change filters'));
          await choose(tester, 'Year', 'Custom range');
          await enter(tester, 'Start date', '2024-03-02');
          await enter(tester, 'End date', '2024-03-01');
          final semantics = tester.ensureSemantics();
          await tap(tester, find.text('Apply'));
          expect(find.textContaining('must not precede'), findsOneWidget);
          expect(
            tester
                .getSemantics(find.textContaining('must not precede'))
                .flagsCollection
                .isLiveRegion,
            isTrue,
          );
          semantics.dispose();
          expect(find.text('City rail'), findsOneWidget);
          await enter(tester, 'End date', '2024-03-02');
          await tap(tester, find.text('Apply'));
          expect(find.text('Market basket'), findsOneWidget);
          expect(find.text('Studio invoice'), findsOneWidget);
          expect(find.text('Rainy day fund'), findsNothing);
          await tap(tester, find.byTooltip('Change filters'));
          await choose(tester, 'All categories', 'Groceries');
          await choose(tester, 'All types', 'Income');
          await tap(tester, find.text('Apply'));
          expect(find.text('No matching transactions'), findsOneWidget);
          await tap(tester, find.text('Clear filters'));
          expect(find.text('Market basket'), findsOneWidget);
          expect(find.text('Edit'), findsNothing);
          await tap(tester, find.byTooltip('Filters'));
          await choose(tester, 'All categories', 'Groceries');
          await tap(tester, find.text('Apply'));
          expect(find.text('Market basket'), findsOneWidget);
          expect(find.text('Farm stand'), findsOneWidget);
          expect(find.text('Studio invoice'), findsNothing);
          await tap(tester, find.textContaining('Clear filters'));
          await tap(tester, find.byTooltip('Filters'));
          await choose(tester, 'All types', 'Income');
          await tap(tester, find.text('Apply'));
          expect(find.text('Studio invoice'), findsOneWidget);
          expect(find.text('Market basket'), findsNothing);
          expect(find.text('Rainy day fund'), findsNothing);
          await tap(tester, find.textContaining('Clear filters'));
          expect(find.text('Market basket'), findsOneWidget);
        },
      );
    });
  }
  testWidgets(
    'sort directions retain selected ID, keyboard opens edit, resize and large text fall back to list',
    (tester) async {
      viewport(tester, true);
      final storage = await sampleStorage();
      addTearDown(storage.close);
      await tester.pumpWidget(ErwinApp(storage: storage));
      await tester.pumpAndSettle();
      await tap(tester, find.text('Market basket'));
      for (final (header, first, last) in [
        ('Title', 'Bookshop', 'Studio invoice'),
        ('Category', 'Corner café', 'Studio invoice'),
        ('Type', 'City rail', 'Rainy day fund'),
        ('Amount', 'City rail', 'Studio invoice'),
        ('Date', 'Farm stand', 'Studio invoice'),
      ]) {
        await tap(tester, find.text(header).first);
        expect(
          tester.getTopLeft(find.text(first)).dy,
          lessThan(tester.getTopLeft(find.text(last)).dy),
        );
        await tap(tester, find.text(header).first);
        expect(
          tester.getTopLeft(find.text(first)).dy,
          greaterThan(tester.getTopLeft(find.text(last)).dy),
        );
        expect(find.text('Fresh produce for the weekend.'), findsOneWidget);
      }
      Focus.of(tester.element(find.text('Edit'))).requestFocus();
      await tester.pump();
      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expect(find.text('Edit transaction'), findsOneWidget);
      await tap(tester, find.text('Cancel'));
      tester.view.physicalSize = const Size(900, 800);
      await tester.pumpAndSettle();
      expect(find.byType(ErwinMasterDetailPane), findsNothing);
      tester.view.physicalSize = const Size(390, 844);
      tester.platformDispatcher.textScaleFactorTestValue = 2;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await tester.pumpAndSettle();
      await tap(tester, find.text('Market basket'));
      await tap(tester, find.text('Edit'));
      tester.view.viewInsets = const FakeViewPadding(bottom: 320);
      addTearDown(tester.view.resetViewInsets);
      await tester.pumpAndSettle();
      await tap(tester, find.text('Cancel'));
      expect(tester.takeException(), isNull);
    },
  );
}
