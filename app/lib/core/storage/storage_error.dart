/// Base class for all typed storage failures raised by Erwin's local storage
/// layer.
///
/// Error messages and [toString] output intentionally contain only structural
/// metadata (such as operation name, collection name, record ID, or schema
/// version) and never raw record payloads, financial values, or file contents.
sealed class StorageError implements Exception {
  const StorageError(this.message, {this.cause});

  final String message;
  final Object? cause;
}

/// General local storage I/O failure (read/write failure, disk full, browser
/// quota exceeded, or unavailable platform backend).
final class StorageIoError extends StorageError {
  const StorageIoError(super.message, {this.operation, super.cause});

  final String? operation;

  @override
  String toString() {
    if (operation == null) {
      return 'StorageIoError: $message';
    }
    return 'StorageIoError($operation): $message';
  }
}

/// Access or permission denied by the operating system or browser sandbox.
final class StoragePermissionError extends StorageError {
  const StoragePermissionError(super.message, {this.operation, super.cause});

  final String? operation;

  @override
  String toString() {
    if (operation == null) {
      return 'StoragePermissionError: $message';
    }
    return 'StoragePermissionError($operation): $message';
  }
}

/// Persisted storage bytes or an individual record are corrupted or violate the
/// expected schema contract.
///
/// Raising this error must never delete, truncate, or overwrite persisted data.
final class StorageCorruptionError extends StorageError {
  const StorageCorruptionError(
    super.message, {
    this.collection,
    this.recordId,
    super.cause,
  });

  final String? collection;
  final String? recordId;

  @override
  String toString() {
    final parts = <String>[];
    if (collection != null) {
      parts.add('collection=$collection');
    }
    if (recordId != null) {
      parts.add('recordId=$recordId');
    }
    if (parts.isEmpty) {
      return 'StorageCorruptionError: $message';
    }
    return 'StorageCorruptionError(${parts.join(', ')}): $message';
  }
}

/// Persisted data was written by a newer schema version than this build
/// supports.
final class UnsupportedSchemaVersionError extends StorageError {
  const UnsupportedSchemaVersionError({
    required this.storedVersion,
    required this.supportedVersion,
    String? message,
    super.cause,
  }) : super(
         message ??
             'Persisted schema version $storedVersion is newer than supported version $supportedVersion.',
       );

  final int storedVersion;
  final int supportedVersion;

  @override
  String toString() =>
      'UnsupportedSchemaVersionError(stored=$storedVersion, supported=$supportedVersion): $message';
}

/// Forward schema migration failed due to a missing step, step error, or commit
/// failure. Persisted data remains at the pre-migration snapshot.
final class StorageMigrationError extends StorageError {
  const StorageMigrationError(
    super.message, {
    required this.fromVersion,
    required this.toVersion,
    super.cause,
  });

  final int fromVersion;
  final int toVersion;

  @override
  String toString() =>
      'StorageMigrationError(v$fromVersion->v$toVersion): $message';
}

/// Invalid storage lifecycle usage such as operating before open, after close,
/// or starting a nested transaction on the same store.
final class StorageStateError extends StorageError {
  const StorageStateError(super.message, {this.operation, super.cause});

  final String? operation;

  @override
  String toString() {
    if (operation == null) {
      return 'StorageStateError: $message';
    }
    return 'StorageStateError($operation): $message';
  }
}
