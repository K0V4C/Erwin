import 'dart:typed_data';

/// Minimal cross-platform persistence contract used by [LocalStore].
///
/// Implementations must ensure [writeRaw] commits the full payload atomically
/// or leaves previously persisted bytes completely untouched on failure.
abstract interface class StorageBackend {
  /// Returns persisted bytes, `null` if no store has been initialized yet, or
  /// an empty [Uint8List] if an existing store is 0 bytes (treated as
  /// corruption by [LocalStore]).
  Future<Uint8List?> readRaw();

  /// Atomically replaces the persisted store payload with [bytes].
  Future<void> writeRaw(Uint8List bytes);
}

/// Fast deterministic in-memory [StorageBackend] for unit and widget tests.
final class InMemoryStorageBackend implements StorageBackend {
  InMemoryStorageBackend({Uint8List? initialBytes})
    : _bytes = initialBytes == null ? null : Uint8List.fromList(initialBytes);

  Uint8List? _bytes;

  /// Defensive copy of the currently persisted raw bytes, or `null` if absent.
  Uint8List? get rawBytesSnapshot =>
      _bytes == null ? null : Uint8List.fromList(_bytes!);

  @override
  Future<Uint8List?> readRaw() async {
    final current = _bytes;
    return current == null ? null : Uint8List.fromList(current);
  }

  @override
  Future<void> writeRaw(Uint8List bytes) async {
    _bytes = Uint8List.fromList(bytes);
  }
}
