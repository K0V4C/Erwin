import '../domain/domain.dart';
import 'cloud_error.dart';
import 'src/cloud_codec.dart';

final RegExp _syncCollectionPattern = RegExp(r'^[a-z][a-z0-9_]{0,63}$');

/// Crypto-agile envelope metadata attached to each synced record (Phase A
/// schema readiness; no client-side cryptography is executed here).
final class SyncEnvelopeMetadata {
  factory SyncEnvelopeMetadata({
    required int encVersion,
    required String algId,
    String? keyId,
    String? nonce,
  }) {
    if (encVersion < 0) {
      throw FormatException('encVersion must be >= 0 (got $encVersion).');
    }
    validateNonEmptyString(algId, 'algId');
    if (hasControlChars(algId)) {
      throw const FormatException('algId must not contain control characters.');
    }
    if (encVersion == 0) {
      if (algId != plaintextAlgId || keyId != null || nonce != null) {
        throw const FormatException(
          'Plaintext envelope (encVersion == 0) requires algId == "none" '
          'and null keyId/nonce.',
        );
      }
    } else {
      if (algId == plaintextAlgId) {
        throw const FormatException(
          'Encrypted envelope (encVersion > 0) must not use algId "none".',
        );
      }
      if (keyId == null || keyId.trim().isEmpty || hasControlChars(keyId)) {
        throw const FormatException(
          'Encrypted envelope (encVersion > 0) requires a non-empty keyId.',
        );
      }
      if (nonce != null && (nonce.trim().isEmpty || hasControlChars(nonce))) {
        throw const FormatException(
          'nonce must be non-empty without control characters when present.',
        );
      }
    }

    return SyncEnvelopeMetadata._(
      encVersion: encVersion,
      algId: algId,
      keyId: keyId,
      nonce: nonce,
    );
  }

  const SyncEnvelopeMetadata.plaintext()
    : encVersion = 0,
      algId = plaintextAlgId,
      keyId = null,
      nonce = null;

  const SyncEnvelopeMetadata._({
    required this.encVersion,
    required this.algId,
    required this.keyId,
    required this.nonce,
  });

  factory SyncEnvelopeMetadata.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncEnvelopeMetadata');
    return SyncEnvelopeMetadata(
      encVersion: requireInt(map, 'encVersion', min: 0),
      algId: requireString(map, 'algId'),
      keyId: optionalString(map, 'keyId'),
      nonce: optionalString(map, 'nonce'),
    );
  }

  static const String plaintextAlgId = 'none';

  final int encVersion;
  final String algId;
  final String? keyId;
  final String? nonce;

  Map<String, Object?> toJson() => <String, Object?>{
    'encVersion': encVersion,
    'algId': algId,
    if (keyId != null) 'keyId': keyId,
    if (nonce != null) 'nonce': nonce,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncEnvelopeMetadata &&
          other.encVersion == encVersion &&
          other.algId == algId &&
          other.keyId == keyId &&
          other.nonce == nonce;

  @override
  int get hashCode => Object.hash(encVersion, algId, keyId, nonce);

  @override
  String toString() =>
      'SyncEnvelopeMetadata(encVersion: $encVersion, algId: $algId, '
      'keyId: $keyId)';
}

/// Versioned record synchronized between local storage and the cloud backend.
final class SyncRecordDto {
  factory SyncRecordDto({
    required EntityId id,
    required String collection,
    required int version,
    required DateTime updatedAtUtc,
    required bool deleted,
    required SyncEnvelopeMetadata envelope,
    required Map<String, Object?> payload,
  }) {
    if (!_syncCollectionPattern.hasMatch(collection)) {
      throw FormatException(
        'collection must match ^[a-z][a-z0-9_]{0,63}\$ (got "$collection").',
      );
    }
    if (version < 1) {
      throw FormatException('version must be >= 1 (got $version).');
    }
    final frozenPayload = freezeJsonPayload(payload);
    return SyncRecordDto._(
      id: id,
      collection: collection,
      version: version,
      updatedAtUtc: validateUtcDateTime(updatedAtUtc, 'updatedAtUtc'),
      deleted: deleted,
      envelope: envelope,
      payload: frozenPayload,
    );
  }

  const SyncRecordDto._({
    required this.id,
    required this.collection,
    required this.version,
    required this.updatedAtUtc,
    required this.deleted,
    required this.envelope,
    required this.payload,
  });

  factory SyncRecordDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncRecordDto');
    final rawPayload = requireJsonMap(map['payload'], 'SyncRecordDto.payload');
    return SyncRecordDto(
      id: EntityId.fromJson(map['id']),
      collection: requireString(map, 'collection'),
      version: requireInt(map, 'version', min: 1),
      updatedAtUtc: parseUtcTimestamp(map['updatedAtUtc'], 'updatedAtUtc'),
      deleted: requireBool(map, 'deleted'),
      envelope: SyncEnvelopeMetadata.fromJson(map['envelope']),
      payload: rawPayload,
    );
  }

  final EntityId id;
  final String collection;
  final int version;
  final DateTime updatedAtUtc;
  final bool deleted;
  final SyncEnvelopeMetadata envelope;
  final Map<String, Object?> payload;

  Map<String, Object?> toJson() => <String, Object?>{
    'id': id.toJson(),
    'collection': collection,
    'version': version,
    'updatedAtUtc': formatUtcTimestamp(updatedAtUtc),
    'deleted': deleted,
    'envelope': envelope.toJson(),
    'payload': payload,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncRecordDto &&
          other.id == id &&
          other.collection == collection &&
          other.version == version &&
          other.updatedAtUtc == updatedAtUtc &&
          other.deleted == deleted &&
          other.envelope == envelope &&
          deepJsonEquals(other.payload, payload);

  @override
  int get hashCode => Object.hash(
    id,
    collection,
    version,
    updatedAtUtc,
    deleted,
    envelope,
    deepJsonHash(payload),
  );

  @override
  String toString() =>
      'SyncRecordDto(id: $id, collection: $collection, version: $version, '
      'deleted: $deleted, envelope: $envelope)';
}

/// Optimistic-concurrency conflict reported during [CloudSyncService.push].
final class SyncConflictDto {
  factory SyncConflictDto({
    required EntityId recordId,
    required String collection,
    required int clientVersion,
    required int serverVersion,
    SyncRecordDto? serverRecord,
  }) {
    if (!_syncCollectionPattern.hasMatch(collection)) {
      throw FormatException(
        'collection must match ^[a-z][a-z0-9_]{0,63}\$ (got "$collection").',
      );
    }
    if (clientVersion < 1) {
      throw FormatException('clientVersion must be >= 1 (got $clientVersion).');
    }
    if (serverVersion < 1) {
      throw FormatException('serverVersion must be >= 1 (got $serverVersion).');
    }
    return SyncConflictDto._(
      recordId: recordId,
      collection: collection,
      clientVersion: clientVersion,
      serverVersion: serverVersion,
      serverRecord: serverRecord,
    );
  }

  const SyncConflictDto._({
    required this.recordId,
    required this.collection,
    required this.clientVersion,
    required this.serverVersion,
    required this.serverRecord,
  });

  factory SyncConflictDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncConflictDto');
    final rawServerRecord = map['serverRecord'];
    return SyncConflictDto(
      recordId: EntityId.fromJson(map['recordId']),
      collection: requireString(map, 'collection'),
      clientVersion: requireInt(map, 'clientVersion', min: 1),
      serverVersion: requireInt(map, 'serverVersion', min: 1),
      serverRecord: rawServerRecord == null
          ? null
          : SyncRecordDto.fromJson(rawServerRecord),
    );
  }

  final EntityId recordId;
  final String collection;
  final int clientVersion;
  final int serverVersion;
  final SyncRecordDto? serverRecord;

  Map<String, Object?> toJson() => <String, Object?>{
    'recordId': recordId.toJson(),
    'collection': collection,
    'clientVersion': clientVersion,
    'serverVersion': serverVersion,
    if (serverRecord != null) 'serverRecord': serverRecord!.toJson(),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncConflictDto &&
          other.recordId == recordId &&
          other.collection == collection &&
          other.clientVersion == clientVersion &&
          other.serverVersion == serverVersion &&
          other.serverRecord == serverRecord;

  @override
  int get hashCode => Object.hash(
    recordId,
    collection,
    clientVersion,
    serverVersion,
    serverRecord,
  );

  @override
  String toString() =>
      'SyncConflictDto(recordId: $recordId, collection: $collection, '
      'clientVersion: $clientVersion, serverVersion: $serverVersion)';
}

/// Request batch pushed by a device to [CloudSyncService.push].
final class SyncPushRequest {
  factory SyncPushRequest({
    required EntityId deviceId,
    required List<SyncRecordDto> records,
  }) {
    return SyncPushRequest._(
      deviceId: deviceId,
      records: List<SyncRecordDto>.unmodifiable(records),
    );
  }

  const SyncPushRequest._({required this.deviceId, required this.records});

  factory SyncPushRequest.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncPushRequest');
    final rawRecords = requireJsonList(map, 'records');
    return SyncPushRequest(
      deviceId: EntityId.fromJson(map['deviceId']),
      records: rawRecords.map(SyncRecordDto.fromJson).toList(),
    );
  }

  final EntityId deviceId;
  final List<SyncRecordDto> records;

  Map<String, Object?> toJson() => <String, Object?>{
    'deviceId': deviceId.toJson(),
    'records': records.map((r) => r.toJson()).toList(),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncPushRequest &&
          other.deviceId == deviceId &&
          listEquals(other.records, records);

  @override
  int get hashCode => Object.hash(deviceId, Object.hashAll(records));

  @override
  String toString() =>
      'SyncPushRequest(deviceId: $deviceId, recordCount: ${records.length})';
}

/// Server acknowledgement returned by [CloudSyncService.push].
final class SyncPushResponse {
  factory SyncPushResponse({
    required List<EntityId> acceptedIds,
    required List<SyncConflictDto> conflicts,
    required String serverCursor,
  }) {
    validateNonEmptyString(serverCursor, 'serverCursor');
    return SyncPushResponse._(
      acceptedIds: List<EntityId>.unmodifiable(acceptedIds),
      conflicts: List<SyncConflictDto>.unmodifiable(conflicts),
      serverCursor: serverCursor,
    );
  }

  const SyncPushResponse._({
    required this.acceptedIds,
    required this.conflicts,
    required this.serverCursor,
  });

  factory SyncPushResponse.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncPushResponse');
    final rawAccepted = requireJsonList(map, 'acceptedIds');
    final rawConflicts = requireJsonList(map, 'conflicts');
    return SyncPushResponse(
      acceptedIds: rawAccepted.map(EntityId.fromJson).toList(),
      conflicts: rawConflicts.map(SyncConflictDto.fromJson).toList(),
      serverCursor: requireString(map, 'serverCursor'),
    );
  }

  final List<EntityId> acceptedIds;
  final List<SyncConflictDto> conflicts;
  final String serverCursor;

  Map<String, Object?> toJson() => <String, Object?>{
    'acceptedIds': acceptedIds.map((id) => id.toJson()).toList(),
    'conflicts': conflicts.map((c) => c.toJson()).toList(),
    'serverCursor': serverCursor,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncPushResponse &&
          listEquals(other.acceptedIds, acceptedIds) &&
          listEquals(other.conflicts, conflicts) &&
          other.serverCursor == serverCursor;

  @override
  int get hashCode => Object.hash(
    Object.hashAll(acceptedIds),
    Object.hashAll(conflicts),
    serverCursor,
  );

  @override
  String toString() =>
      'SyncPushResponse(accepted: ${acceptedIds.length}, '
      'conflicts: ${conflicts.length}, serverCursor: $serverCursor)';
}

/// Paginated delta pull request passed to [CloudSyncService.pull].
final class SyncPullRequest {
  factory SyncPullRequest({String? cursor, int limit = defaultLimit}) {
    if (cursor != null) {
      validateNonEmptyString(cursor, 'cursor');
    }
    if (limit < minLimit || limit > maxLimit) {
      throw FormatException(
        'limit must be in $minLimit..$maxLimit (got $limit).',
      );
    }
    return SyncPullRequest._(cursor: cursor, limit: limit);
  }

  const SyncPullRequest._({required this.cursor, required this.limit});

  factory SyncPullRequest.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncPullRequest');
    return SyncPullRequest(
      cursor: optionalString(map, 'cursor'),
      limit:
          optionalInt(map, 'limit', min: minLimit, max: maxLimit) ??
          defaultLimit,
    );
  }

  static const int minLimit = 1;
  static const int defaultLimit = 100;
  static const int maxLimit = 500;

  final String? cursor;
  final int limit;

  Map<String, Object?> toJson() => <String, Object?>{
    if (cursor != null) 'cursor': cursor,
    'limit': limit,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncPullRequest &&
          other.cursor == cursor &&
          other.limit == limit;

  @override
  int get hashCode => Object.hash(cursor, limit);

  @override
  String toString() => 'SyncPullRequest(cursor: $cursor, limit: $limit)';
}

/// Paginated delta pull response returned by [CloudSyncService.pull].
final class SyncPullResponse {
  factory SyncPullResponse({
    required List<SyncRecordDto> records,
    String? nextCursor,
    required bool hasMore,
  }) {
    if (nextCursor != null) {
      validateNonEmptyString(nextCursor, 'nextCursor');
    }
    return SyncPullResponse._(
      records: List<SyncRecordDto>.unmodifiable(records),
      nextCursor: nextCursor,
      hasMore: hasMore,
    );
  }

  const SyncPullResponse._({
    required this.records,
    required this.nextCursor,
    required this.hasMore,
  });

  factory SyncPullResponse.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SyncPullResponse');
    final rawRecords = requireJsonList(map, 'records');
    return SyncPullResponse(
      records: rawRecords.map(SyncRecordDto.fromJson).toList(),
      nextCursor: optionalString(map, 'nextCursor'),
      hasMore: requireBool(map, 'hasMore'),
    );
  }

  final List<SyncRecordDto> records;
  final String? nextCursor;
  final bool hasMore;

  Map<String, Object?> toJson() => <String, Object?>{
    'records': records.map((r) => r.toJson()).toList(),
    if (nextCursor != null) 'nextCursor': nextCursor,
    'hasMore': hasMore,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SyncPullResponse &&
          listEquals(other.records, records) &&
          other.nextCursor == nextCursor &&
          other.hasMore == hasMore;

  @override
  int get hashCode => Object.hash(Object.hashAll(records), nextCursor, hasMore);

  @override
  String toString() =>
      'SyncPullResponse(recordCount: ${records.length}, '
      'nextCursor: $nextCursor, hasMore: $hasMore)';
}

/// Provider-neutral contract for delta cloud sync and backup.
abstract interface class CloudSyncService {
  bool get isAvailable;

  Future<CloudResult<SyncPushResponse>> push(SyncPushRequest request);

  Future<CloudResult<SyncPullResponse>> pull(SyncPullRequest request);
}
