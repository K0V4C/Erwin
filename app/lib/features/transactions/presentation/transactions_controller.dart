import 'package:erwin/core/storage/storage.dart';
import 'package:flutter/foundation.dart';

import '../data/transaction_repository.dart';
import '../domain/transaction.dart';

class TransactionsController extends ChangeNotifier {
  TransactionsController(this.storage) : _repo = TransactionRepository(storage);
  final AppStorage storage;
  final TransactionRepository _repo;
  List<Transaction> rows = const [];
  bool loading = true;
  bool failed = false;
  bool writing = false;
  bool _disposed = false;
  bool get canWrite => !_disposed && !loading && !failed && !writing;

  Future<void> load({bool retry = false}) async {
    if (_disposed || writing || (retry && loading)) return;
    loading = true;
    notifyListeners();
    try {
      if (!storage.isReady) {
        final canOpen = retry || storage.startupError == null;
        if (!canOpen || !await storage.tryOpen()) {
          failed = true;
          return;
        }
      }
      rows = await _repo.getAll();
      failed = false;
    } on Exception {
      failed = true;
    } finally {
      loading = false;
      if (!_disposed) notifyListeners();
    }
  }

  Future<bool> write(Transaction row, {bool delete = false}) async {
    if (!canWrite) return false;
    writing = true;
    notifyListeners();
    try {
      if (delete) {
        if (!await _repo.delete(row.id)) return false;
      } else {
        await _repo.save(row);
      }
      rows = [
        for (final old in rows)
          if (old.id != row.id) old,
        if (!delete) row,
      ];
      return true;
    } on StorageError {
      return false;
    } finally {
      writing = false;
      if (!_disposed) notifyListeners();
    }
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
