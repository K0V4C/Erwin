import 'src/cloud_codec.dart';

/// Structured error categories returned by cloud service contracts and the
/// client boundary.
enum CloudErrorCode {
  offline,
  timeout,
  unauthenticated,
  forbidden,
  notFound,
  conflict,
  rateLimited,
  badRequest,
  serverUnavailable,
  serializationError,
  configurationError,
  cancelled,
  unknown,
}

/// Non-secret structured error value returned inside [CloudFailure].
final class CloudError {
  factory CloudError({
    required CloudErrorCode code,
    required String message,
    int? statusCode,
    Duration? retryAfter,
    String? correlationId,
  }) {
    validateNonEmptyString(message, 'message');
    if (hasControlChars(message)) {
      throw const FormatException(
        'message must not contain control characters.',
      );
    }
    if (statusCode != null && (statusCode < 100 || statusCode > 599)) {
      throw FormatException(
        'statusCode must be in 100..599 (got $statusCode).',
      );
    }
    if (retryAfter != null) {
      if (retryAfter.isNegative || retryAfter > maxRetryAfter) {
        throw FormatException(
          'retryAfter must be in 0..${maxRetryAfter.inSeconds}s.',
        );
      }
      validateWholeMilliseconds(retryAfter, 'retryAfter');
    }
    final validatedCorrelation = validateCorrelationId(correlationId);
    return CloudError._(
      code: code,
      message: message,
      statusCode: statusCode,
      retryAfter: retryAfter,
      correlationId: validatedCorrelation,
    );
  }

  const CloudError._({
    required this.code,
    required this.message,
    this.statusCode,
    this.retryAfter,
    this.correlationId,
  });

  factory CloudError.offline([String message = 'Cloud service is offline.']) =>
      CloudError(code: CloudErrorCode.offline, message: message);

  factory CloudError.timeout([
    String message = 'Cloud request timed out.',
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.timeout,
    message: message,
    correlationId: correlationId,
  );

  factory CloudError.unauthenticated([
    String message = 'Authentication is required.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.unauthenticated,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.forbidden([
    String message = 'Access denied.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.forbidden,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.notFound([
    String message = 'Resource not found.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.notFound,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.conflict([
    String message = 'Resource conflict.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.conflict,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.rateLimited({
    String message = 'Rate limit exceeded.',
    int? statusCode,
    Duration? retryAfter,
    String? correlationId,
  }) => CloudError(
    code: CloudErrorCode.rateLimited,
    message: message,
    statusCode: statusCode,
    retryAfter: retryAfter,
    correlationId: correlationId,
  );

  factory CloudError.badRequest([
    String message = 'Invalid request.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.badRequest,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.serverUnavailable({
    String message = 'Cloud service is temporarily unavailable.',
    int? statusCode,
    Duration? retryAfter,
    String? correlationId,
  }) => CloudError(
    code: CloudErrorCode.serverUnavailable,
    message: message,
    statusCode: statusCode,
    retryAfter: retryAfter,
    correlationId: correlationId,
  );

  factory CloudError.serializationError([
    String message = 'Invalid response payload.',
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.serializationError,
    message: message,
    correlationId: correlationId,
  );

  factory CloudError.configurationError([
    String message = 'Invalid cloud configuration.',
  ]) => CloudError(code: CloudErrorCode.configurationError, message: message);

  factory CloudError.cancelled([
    String message = 'Cloud request was cancelled.',
  ]) => CloudError(code: CloudErrorCode.cancelled, message: message);

  factory CloudError.unknown([
    String message = 'Unexpected cloud error.',
    int? statusCode,
    String? correlationId,
  ]) => CloudError(
    code: CloudErrorCode.unknown,
    message: message,
    statusCode: statusCode,
    correlationId: correlationId,
  );

  factory CloudError.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudError');
    final code = requireEnum(map, 'code', CloudErrorCode.values);
    final message = requireString(map, 'message');
    final statusCode = optionalInt(map, 'statusCode', min: 100, max: 599);
    final retryAfterMs = optionalInt(
      map,
      'retryAfterMs',
      min: 0,
      max: maxRetryAfter.inMilliseconds,
    );
    final correlationId = optionalString(map, 'correlationId');

    return CloudError(
      code: code,
      message: message,
      statusCode: statusCode,
      retryAfter: retryAfterMs == null
          ? null
          : Duration(milliseconds: retryAfterMs),
      correlationId: correlationId,
    );
  }

  static const Duration maxRetryAfter = Duration(days: 365);

  final CloudErrorCode code;
  final String message;
  final int? statusCode;
  final Duration? retryAfter;
  final String? correlationId;

  bool get isRetryable =>
      code == CloudErrorCode.offline ||
      code == CloudErrorCode.timeout ||
      code == CloudErrorCode.rateLimited ||
      code == CloudErrorCode.serverUnavailable;

  Map<String, Object?> toJson() => <String, Object?>{
    'code': code.name,
    'message': message,
    if (statusCode != null) 'statusCode': statusCode,
    if (retryAfter != null) 'retryAfterMs': retryAfter!.inMilliseconds,
    if (correlationId != null) 'correlationId': correlationId,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudError &&
          other.code == code &&
          other.message == message &&
          other.statusCode == statusCode &&
          other.retryAfter == retryAfter &&
          other.correlationId == correlationId;

  @override
  int get hashCode =>
      Object.hash(code, message, statusCode, retryAfter, correlationId);

  @override
  String toString() =>
      'CloudError(code: ${code.name}, message: $message'
      '${statusCode == null ? '' : ', statusCode: $statusCode'}'
      '${retryAfter == null ? '' : ', retryAfterMs: ${retryAfter!.inMilliseconds}'}'
      '${correlationId == null ? '' : ', correlationId: $correlationId'})';
}

/// Exhaustive result wrapper returned by all cloud contract methods.
sealed class CloudResult<T> {
  const CloudResult();

  bool get isSuccess => this is CloudSuccess<T>;
  bool get isFailure => this is CloudFailure<T>;

  T? get valueOrNull => switch (this) {
    CloudSuccess<T>(value: final v) => v,
    CloudFailure<T>() => null,
  };

  CloudError? get errorOrNull => switch (this) {
    CloudSuccess<T>() => null,
    CloudFailure<T>(error: final e) => e,
  };
}

final class CloudSuccess<T> extends CloudResult<T> {
  const CloudSuccess(this.value);

  final T value;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudSuccess<T> && other.value == value;

  @override
  int get hashCode => value.hashCode;

  @override
  String toString() => 'CloudSuccess($value)';
}

final class CloudFailure<T> extends CloudResult<T> {
  const CloudFailure(this.error);

  final CloudError error;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudFailure<T> && other.error == error;

  @override
  int get hashCode => error.hashCode;

  @override
  String toString() => 'CloudFailure($error)';
}
