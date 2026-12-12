import '../domain/domain.dart';
import 'cloud_error.dart';
import 'src/cloud_codec.dart';

/// Access role for a participant in a shared household budget.
enum SharedBudgetRole { owner, editor, viewer }

/// Member record inside a [SharedBudgetDto].
final class SharedBudgetMemberDto {
  factory SharedBudgetMemberDto({
    required String userId,
    required SharedBudgetRole role,
    String? displayName,
    required DateTime joinedAtUtc,
  }) {
    validateNonEmptyString(userId, 'userId');
    if (displayName != null) {
      validateNonEmptyString(displayName, 'displayName');
    }
    return SharedBudgetMemberDto._(
      userId: userId,
      role: role,
      displayName: displayName,
      joinedAtUtc: validateUtcDateTime(joinedAtUtc, 'joinedAtUtc'),
    );
  }

  const SharedBudgetMemberDto._({
    required this.userId,
    required this.role,
    required this.displayName,
    required this.joinedAtUtc,
  });

  factory SharedBudgetMemberDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SharedBudgetMemberDto');
    return SharedBudgetMemberDto(
      userId: requireString(map, 'userId'),
      role: requireEnum(map, 'role', SharedBudgetRole.values),
      displayName: optionalString(map, 'displayName'),
      joinedAtUtc: parseUtcTimestamp(map['joinedAtUtc'], 'joinedAtUtc'),
    );
  }

  final String userId;
  final SharedBudgetRole role;
  final String? displayName;
  final DateTime joinedAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'userId': userId,
    'role': role.name,
    if (displayName != null) 'displayName': displayName,
    'joinedAtUtc': formatUtcTimestamp(joinedAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SharedBudgetMemberDto &&
          other.userId == userId &&
          other.role == role &&
          other.displayName == displayName &&
          other.joinedAtUtc == joinedAtUtc;

  @override
  int get hashCode => Object.hash(userId, role, displayName, joinedAtUtc);

  @override
  String toString() =>
      'SharedBudgetMemberDto(userId: $userId, role: ${role.name})';
}

/// Shared budget metadata and membership snapshot.
final class SharedBudgetDto {
  factory SharedBudgetDto({
    required EntityId id,
    required String name,
    required Money limit,
    required int epoch,
    required List<SharedBudgetMemberDto> members,
    required DateTime updatedAtUtc,
  }) {
    validateNonEmptyString(name, 'name');
    if (epoch < 1) {
      throw FormatException('epoch must be >= 1 (got $epoch).');
    }
    return SharedBudgetDto._(
      id: id,
      name: name,
      limit: limit,
      epoch: epoch,
      members: List<SharedBudgetMemberDto>.unmodifiable(members),
      updatedAtUtc: validateUtcDateTime(updatedAtUtc, 'updatedAtUtc'),
    );
  }

  const SharedBudgetDto._({
    required this.id,
    required this.name,
    required this.limit,
    required this.epoch,
    required this.members,
    required this.updatedAtUtc,
  });

  factory SharedBudgetDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SharedBudgetDto');
    final rawMembers = requireJsonList(map, 'members');
    return SharedBudgetDto(
      id: EntityId.fromJson(map['id']),
      name: requireString(map, 'name'),
      limit: moneyFromJson(map['limit'], 'limit'),
      epoch: requireInt(map, 'epoch', min: 1),
      members: rawMembers.map(SharedBudgetMemberDto.fromJson).toList(),
      updatedAtUtc: parseUtcTimestamp(map['updatedAtUtc'], 'updatedAtUtc'),
    );
  }

  final EntityId id;
  final String name;
  final Money limit;
  final int epoch;
  final List<SharedBudgetMemberDto> members;
  final DateTime updatedAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'id': id.toJson(),
    'name': name,
    'limit': moneyToJson(limit),
    'epoch': epoch,
    'members': members.map((m) => m.toJson()).toList(),
    'updatedAtUtc': formatUtcTimestamp(updatedAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SharedBudgetDto &&
          other.id == id &&
          other.name == name &&
          other.limit == limit &&
          other.epoch == epoch &&
          listEquals(other.members, members) &&
          other.updatedAtUtc == updatedAtUtc;

  @override
  int get hashCode => Object.hash(
    id,
    name,
    limit,
    epoch,
    Object.hashAll(members),
    updatedAtUtc,
  );

  @override
  String toString() =>
      'SharedBudgetDto(id: $id, name: $name, epoch: $epoch, '
      'memberCount: ${members.length})';
}

/// Contribution entry recorded against a shared budget.
final class SharedBudgetContributionDto {
  factory SharedBudgetContributionDto({
    required EntityId id,
    required EntityId budgetId,
    required String contributorUserId,
    required Money amount,
    required LocalDate occurredOn,
    String? note,
    required DateTime createdAtUtc,
  }) {
    validateNonEmptyString(contributorUserId, 'contributorUserId');
    if (note != null) {
      validateNonEmptyString(note, 'note');
    }
    return SharedBudgetContributionDto._(
      id: id,
      budgetId: budgetId,
      contributorUserId: contributorUserId,
      amount: amount,
      occurredOn: occurredOn,
      note: note,
      createdAtUtc: validateUtcDateTime(createdAtUtc, 'createdAtUtc'),
    );
  }

  const SharedBudgetContributionDto._({
    required this.id,
    required this.budgetId,
    required this.contributorUserId,
    required this.amount,
    required this.occurredOn,
    required this.note,
    required this.createdAtUtc,
  });

  factory SharedBudgetContributionDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'SharedBudgetContributionDto');
    return SharedBudgetContributionDto(
      id: EntityId.fromJson(map['id']),
      budgetId: EntityId.fromJson(map['budgetId']),
      contributorUserId: requireString(map, 'contributorUserId'),
      amount: moneyFromJson(map['amount'], 'amount'),
      occurredOn: LocalDate.fromJson(map['occurredOn']),
      note: optionalString(map, 'note'),
      createdAtUtc: parseUtcTimestamp(map['createdAtUtc'], 'createdAtUtc'),
    );
  }

  final EntityId id;
  final EntityId budgetId;
  final String contributorUserId;
  final Money amount;
  final LocalDate occurredOn;
  final String? note;
  final DateTime createdAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'id': id.toJson(),
    'budgetId': budgetId.toJson(),
    'contributorUserId': contributorUserId,
    'amount': moneyToJson(amount),
    'occurredOn': occurredOn.toJson(),
    if (note != null) 'note': note,
    'createdAtUtc': formatUtcTimestamp(createdAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is SharedBudgetContributionDto &&
          other.id == id &&
          other.budgetId == budgetId &&
          other.contributorUserId == contributorUserId &&
          other.amount == amount &&
          other.occurredOn == occurredOn &&
          other.note == note &&
          other.createdAtUtc == createdAtUtc;

  @override
  int get hashCode => Object.hash(
    id,
    budgetId,
    contributorUserId,
    amount,
    occurredOn,
    note,
    createdAtUtc,
  );

  @override
  String toString() =>
      'SharedBudgetContributionDto(id: $id, budgetId: $budgetId, '
      'contributorUserId: $contributorUserId, occurredOn: $occurredOn)';
}

/// Provider-neutral contract for shared household budgets.
abstract interface class CloudSharedBudgetService {
  bool get isAvailable;

  Future<CloudResult<List<SharedBudgetDto>>> listBudgets();

  Future<CloudResult<SharedBudgetDto>> createBudget({
    required String name,
    required Money limit,
  });

  Future<CloudResult<List<SharedBudgetContributionDto>>> listContributions({
    required EntityId budgetId,
  });

  Future<CloudResult<SharedBudgetContributionDto>> addContribution(
    SharedBudgetContributionDto contribution,
  );

  Future<CloudResult<void>> removeMember({
    required EntityId budgetId,
    required String memberUserId,
  });
}
