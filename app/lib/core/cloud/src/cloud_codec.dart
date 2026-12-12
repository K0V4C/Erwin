import '../../domain/domain.dart';

/// Maximum allowed nesting depth for JSON sync payloads.
const int maxJsonPayloadDepth = 16;

/// Maximum allowed nesting depth for serialized HTTP transport bodies.
/// Accommodates envelope DTOs (such as [SyncPushRequest]) wrapping max-depth
/// sync payloads while still bounding deeply nested JSON.
const int maxTransportBodyDepth = 24;

/// Four-digit ISO-8601 UTC year bounds shared by timestamp reader and writer.
const int minUtcTimestampYear = 0;
const int maxUtcTimestampYear = 9999;

/// Cross-platform JavaScript safe integer bounds (`±(2^53 - 1)`).
const int minSafeJsonInt = -9007199254740991;
const int maxSafeJsonInt = 9007199254740991;

/// Redaction placeholder used in `toString()` outputs for secrets and tokens.
const String redactedValue = '[REDACTED]';

final RegExp _utcIsoTimestampPattern = RegExp(
  r'^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(?:[Zz]|[+-](?:[01]\d|2[0-3]):[0-5]\d)$',
);

final RegExp _printableAsciiPattern = RegExp(r'^[\x20-\x7E]+$');
final RegExp _whitespacePattern = RegExp(r'\s');

bool _isLeapYear(int year) =>
    (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);

int _daysInMonth(int year, int month) => switch (month) {
  1 || 3 || 5 || 7 || 8 || 10 || 12 => 31,
  4 || 6 || 9 || 11 => 30,
  2 => _isLeapYear(year) ? 29 : 28,
  _ => 0,
};

void validateWholeMilliseconds(Duration value, String fieldName) {
  if (value.inMicroseconds % Duration.microsecondsPerMillisecond != 0) {
    throw FormatException(
      '$fieldName must be specified in whole milliseconds.',
    );
  }
}

bool hasControlChars(String value) {
  for (var i = 0; i < value.length; i++) {
    final code = value.codeUnitAt(i);
    if (code < 0x20 || code == 0x7F) {
      return true;
    }
  }
  return false;
}

bool hasHeaderInjectionChars(String value) => hasControlChars(value);

String? validateCorrelationId(
  String? value, {
  String fieldName = 'correlationId',
}) {
  if (value == null) {
    return null;
  }
  if (value.isEmpty ||
      value.length > 128 ||
      !_printableAsciiPattern.hasMatch(value)) {
    throw FormatException(
      '$fieldName must be 1..128 printable ASCII characters.',
    );
  }
  return value;
}

String? sanitizeCorrelationId(String? raw) {
  if (raw == null) {
    return null;
  }
  final trimmed = raw.trim();
  if (trimmed.isEmpty ||
      trimmed.length > 128 ||
      !_printableAsciiPattern.hasMatch(trimmed)) {
    return null;
  }
  return trimmed;
}

Map<String, Object?> requireJsonMap(Object? json, String context) {
  if (json is! Map<Object?, Object?>) {
    throw FormatException(
      'Expected a JSON object for $context, got ${json.runtimeType}.',
    );
  }
  final result = <String, Object?>{};
  for (final entry in json.entries) {
    final key = entry.key;
    if (key is! String) {
      throw FormatException(
        'Expected String keys in $context, got ${key.runtimeType}.',
      );
    }
    result[key] = entry.value;
  }
  return result;
}

String requireString(
  Map<String, Object?> map,
  String key, {
  bool allowEmpty = false,
}) {
  final value = map[key];
  if (value is! String) {
    throw FormatException(
      'Field "$key" must be a String, got ${value.runtimeType}.',
    );
  }
  if (!allowEmpty && value.trim().isEmpty) {
    throw FormatException('Field "$key" must not be empty.');
  }
  return value;
}

String? optionalString(
  Map<String, Object?> map,
  String key, {
  bool allowEmpty = false,
}) {
  final value = map[key];
  if (value == null) {
    return null;
  }
  if (value is! String) {
    throw FormatException(
      'Field "$key" must be a String when present, got ${value.runtimeType}.',
    );
  }
  if (!allowEmpty && value.trim().isEmpty) {
    throw FormatException('Field "$key" must not be empty when present.');
  }
  return value;
}

int requireInt(Map<String, Object?> map, String key, {int? min, int? max}) {
  final value = map[key];
  if (value is! int) {
    throw FormatException(
      'Field "$key" must be an int, got ${value.runtimeType}.',
    );
  }
  if (min != null && value < min) {
    throw FormatException('Field "$key" must be >= $min (got $value).');
  }
  if (max != null && value > max) {
    throw FormatException('Field "$key" must be <= $max (got $value).');
  }
  return value;
}

int? optionalInt(Map<String, Object?> map, String key, {int? min, int? max}) {
  final value = map[key];
  if (value == null) {
    return null;
  }
  return requireInt(map, key, min: min, max: max);
}

bool requireBool(Map<String, Object?> map, String key) {
  final value = map[key];
  if (value is! bool) {
    throw FormatException(
      'Field "$key" must be a bool, got ${value.runtimeType}.',
    );
  }
  return value;
}

List<Object?> requireJsonList(Map<String, Object?> map, String key) {
  final value = map[key];
  if (value is! List<Object?>) {
    throw FormatException(
      'Field "$key" must be a JSON array, got ${value.runtimeType}.',
    );
  }
  return value;
}

List<String> requireStringList(
  Map<String, Object?> map,
  String key, {
  bool allowEmptyItems = false,
}) {
  final rawList = requireJsonList(map, key);
  final result = <String>[];
  for (var i = 0; i < rawList.length; i++) {
    final item = rawList[i];
    if (item is! String) {
      throw FormatException(
        'Field "$key[$i]" must be a String, got ${item.runtimeType}.',
      );
    }
    if (!allowEmptyItems && item.trim().isEmpty) {
      throw FormatException('Field "$key[$i]" must not be empty.');
    }
    result.add(item);
  }
  return List<String>.unmodifiable(result);
}

T requireEnum<T extends Enum>(
  Map<String, Object?> map,
  String key,
  List<T> values,
) {
  final raw = requireString(map, key);
  for (final value in values) {
    if (value.name == raw) {
      return value;
    }
  }
  throw FormatException('Unknown value "$raw" for field "$key".');
}

DateTime validateUtcDateTime(DateTime value, String fieldName) {
  final utc = value.toUtc();
  if (utc.year < minUtcTimestampYear || utc.year > maxUtcTimestampYear) {
    throw FormatException(
      '$fieldName must have a 4-digit UTC year in '
      '$minUtcTimestampYear..$maxUtcTimestampYear (got ${utc.year}).',
    );
  }
  return utc;
}

String formatUtcTimestamp(DateTime value) =>
    validateUtcDateTime(value, 'timestamp').toIso8601String();

DateTime parseUtcTimestamp(Object? json, String fieldName) {
  if (json is! String) {
    throw FormatException(
      'Field "$fieldName" must be an ISO-8601 UTC timestamp String, '
      'got ${json.runtimeType}.',
    );
  }
  final match = _utcIsoTimestampPattern.firstMatch(json);
  if (match == null) {
    throw FormatException(
      'Field "$fieldName" must include an explicit timezone offset (Z or ±HH:MM).',
    );
  }
  final year = int.parse(match.group(1)!);
  final month = int.parse(match.group(2)!);
  final day = int.parse(match.group(3)!);
  final hour = int.parse(match.group(4)!);
  final minute = int.parse(match.group(5)!);
  final second = int.parse(match.group(6)!);

  if (month < 1 ||
      month > 12 ||
      day < 1 ||
      day > _daysInMonth(year, month) ||
      hour > 23 ||
      minute > 59 ||
      second > 59) {
    throw FormatException(
      'Field "$fieldName" is not a valid ISO-8601 calendar date or time.',
    );
  }
  try {
    return validateUtcDateTime(DateTime.parse(json), fieldName);
  } on FormatException {
    throw FormatException(
      'Field "$fieldName" is not a valid 4-digit UTC ISO-8601 date-time.',
    );
  }
}

DateTime? parseOptionalUtcTimestamp(Map<String, Object?> map, String key) {
  final value = map[key];
  if (value == null) {
    return null;
  }
  return parseUtcTimestamp(value, key);
}

Map<String, Object?> moneyToJson(Money money) {
  if (money.minorUnits < minSafeJsonInt || money.minorUnits > maxSafeJsonInt) {
    throw FormatException(
      'Money.minorUnits must be in $minSafeJsonInt..$maxSafeJsonInt '
      '(got ${money.minorUnits}).',
    );
  }
  return <String, Object?>{
    'minorUnits': money.minorUnits,
    'currency': money.currency.toJson(),
  };
}

Money moneyFromJson(Object? json, String fieldName) {
  final map = requireJsonMap(json, fieldName);
  final minorUnits = requireInt(
    map,
    'minorUnits',
    min: minSafeJsonInt,
    max: maxSafeJsonInt,
  );
  final currency = CurrencyCode.fromJson(map['currency']);
  return Money(minorUnits: minorUnits, currency: currency);
}

void validateNonEmptyString(String value, String fieldName) {
  if (value.trim().isEmpty) {
    throw FormatException('$fieldName must not be empty.');
  }
}

void validateSecretToken(String value, String fieldName) {
  if (value.trim().isEmpty || hasHeaderInjectionChars(value)) {
    throw FormatException(
      '$fieldName must be non-empty and must not contain control characters.',
    );
  }
}

Uri validateHttpsUri(
  Uri uri, {
  required String fieldName,
  bool allowQuery = false,
  bool allowFragment = false,
}) {
  final raw = uri.toString();
  if (hasControlChars(raw)) {
    throw FormatException('$fieldName must not contain control characters.');
  }
  if (!uri.isScheme('https')) {
    throw FormatException('$fieldName must use the https scheme.');
  }
  if (uri.host.isEmpty || _whitespacePattern.hasMatch(uri.host)) {
    throw FormatException('$fieldName must have a valid host.');
  }
  if (uri.userInfo.isNotEmpty) {
    throw FormatException('$fieldName must not embed userInfo credentials.');
  }
  if (!allowQuery && uri.hasQuery) {
    throw FormatException('$fieldName must not contain query parameters.');
  }
  if (!allowFragment && uri.hasFragment) {
    throw FormatException('$fieldName must not contain a fragment.');
  }
  final lowerPath = uri.path.toLowerCase();
  if (uri.pathSegments.contains('..') ||
      lowerPath.contains('..') ||
      lowerPath.contains('%2e') ||
      uri.path.contains(r'\')) {
    throw FormatException(
      '$fieldName must not contain path traversal segments.',
    );
  }
  return uri;
}

Uri parseHttpsUri(
  Object? json, {
  required String fieldName,
  bool allowQuery = false,
  bool allowFragment = false,
}) {
  if (json is! String || json.trim().isEmpty) {
    throw FormatException('$fieldName must be a non-empty HTTPS URI string.');
  }
  if (hasControlChars(json)) {
    throw FormatException('$fieldName must not contain control characters.');
  }
  final queryIndex = json.indexOf('?');
  final fragmentIndex = json.indexOf('#');
  var pathEnd = json.length;
  if (queryIndex != -1 && queryIndex < pathEnd) {
    pathEnd = queryIndex;
  }
  if (fragmentIndex != -1 && fragmentIndex < pathEnd) {
    pathEnd = fragmentIndex;
  }
  final beforeQueryOrFragment = json.substring(0, pathEnd);
  final schemeEnd = beforeQueryOrFragment.indexOf('://');
  final String rawPath;
  if (schemeEnd != -1) {
    final pathStart = beforeQueryOrFragment.indexOf('/', schemeEnd + 3);
    rawPath = pathStart == -1 ? '' : beforeQueryOrFragment.substring(pathStart);
  } else {
    rawPath = beforeQueryOrFragment;
  }
  final lowerRawPath = rawPath.toLowerCase();
  if (beforeQueryOrFragment.contains(r'\') ||
      rawPath.contains('..') ||
      lowerRawPath.contains('%2e')) {
    throw FormatException(
      '$fieldName must not contain path traversal segments.',
    );
  }
  final uri = Uri.tryParse(json);
  if (uri == null) {
    throw FormatException('$fieldName is not a valid URI.');
  }
  return validateHttpsUri(
    uri,
    fieldName: fieldName,
    allowQuery: allowQuery,
    allowFragment: allowFragment,
  );
}

String validateRelativeApiPath(String path, {required String fieldName}) {
  if (path.isEmpty || !path.startsWith('/')) {
    throw FormatException(
      '$fieldName must be a non-empty path starting with "/".',
    );
  }
  if (hasControlChars(path)) {
    throw FormatException('$fieldName must not contain control characters.');
  }
  final lower = path.toLowerCase();
  if (path.contains('//') ||
      path.contains('://') ||
      path.contains(r'\') ||
      path.contains('..') ||
      lower.contains('%2e') ||
      path.contains('?') ||
      path.contains('#')) {
    throw FormatException(
      '$fieldName contains forbidden path characters or traversal.',
    );
  }
  return path;
}

String redactUriForLogs(Uri uri) =>
    '${uri.scheme}://${uri.authority}${uri.path}';

Object? freezeJsonValue(Object? value, {int maxDepth = maxJsonPayloadDepth}) =>
    _freezeJsonValue(value, 0, maxDepth);

Map<String, Object?> freezeJsonPayload(
  Map<String, Object?> payload, {
  int maxDepth = maxJsonPayloadDepth,
}) {
  final frozen = _freezeJsonValue(payload, 0, maxDepth);
  return frozen! as Map<String, Object?>;
}

Object? _freezeJsonValue(Object? value, int depth, int maxDepth) {
  if (depth > maxDepth) {
    throw FormatException(
      'JSON payload exceeds maximum nesting depth of $maxDepth.',
    );
  }
  if (value == null || value is bool || value is int || value is String) {
    return value;
  }
  if (value is double) {
    if (!value.isFinite) {
      throw const FormatException(
        'JSON payload must not contain NaN or Infinity.',
      );
    }
    return value;
  }
  if (value is List<Object?>) {
    final items = <Object?>[
      for (final item in value) _freezeJsonValue(item, depth + 1, maxDepth),
    ];
    return List<Object?>.unmodifiable(items);
  }
  if (value is Map<Object?, Object?>) {
    final result = <String, Object?>{};
    for (final entry in value.entries) {
      final key = entry.key;
      if (key is! String) {
        throw FormatException(
          'JSON payload map keys must be String, got ${key.runtimeType}.',
        );
      }
      result[key] = _freezeJsonValue(entry.value, depth + 1, maxDepth);
    }
    return Map<String, Object?>.unmodifiable(result);
  }
  throw FormatException(
    'Unsupported JSON payload value type: ${value.runtimeType}.',
  );
}

bool listEquals<T>(List<T> a, List<T> b) {
  if (identical(a, b)) {
    return true;
  }
  if (a.length != b.length) {
    return false;
  }
  for (var i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}

bool deepJsonEquals(Object? a, Object? b) {
  if (identical(a, b)) {
    return true;
  }
  if (a is List<Object?> && b is List<Object?>) {
    if (a.length != b.length) {
      return false;
    }
    for (var i = 0; i < a.length; i++) {
      if (!deepJsonEquals(a[i], b[i])) {
        return false;
      }
    }
    return true;
  }
  if (a is Map<String, Object?> && b is Map<String, Object?>) {
    if (a.length != b.length) {
      return false;
    }
    for (final entry in a.entries) {
      if (!b.containsKey(entry.key) ||
          !deepJsonEquals(entry.value, b[entry.key])) {
        return false;
      }
    }
    return true;
  }
  return a == b;
}

int deepJsonHash(Object? value) {
  if (value is List<Object?>) {
    return Object.hashAll(value.map(deepJsonHash));
  }
  if (value is Map<String, Object?>) {
    final sortedKeys = value.keys.toList()..sort();
    return Object.hashAll(
      sortedKeys.map((key) => Object.hash(key, deepJsonHash(value[key]))),
    );
  }
  return value.hashCode;
}
