import '../domain/domain.dart';
import 'cloud_error.dart';
import 'src/cloud_codec.dart';

/// Target client platforms supported for push notification registration.
enum PushPlatform { android, ios, macos, windows, linux, web }

/// Device registration payload for [CloudPushService.registerDevice].
/// [pushToken] is always redacted in [toString].
final class PushDeviceRegistrationDto {
  factory PushDeviceRegistrationDto({
    required EntityId deviceId,
    required PushPlatform platform,
    required String pushToken,
    required String locale,
    required List<String> subscribedTopics,
  }) {
    validateSecretToken(pushToken, 'pushToken');
    validateNonEmptyString(locale, 'locale');
    final topics = <String>[];
    for (final topic in subscribedTopics) {
      validateNonEmptyString(topic, 'subscribedTopics');
      topics.add(topic);
    }
    return PushDeviceRegistrationDto._(
      deviceId: deviceId,
      platform: platform,
      pushToken: pushToken,
      locale: locale,
      subscribedTopics: List<String>.unmodifiable(topics),
    );
  }

  const PushDeviceRegistrationDto._({
    required this.deviceId,
    required this.platform,
    required this.pushToken,
    required this.locale,
    required this.subscribedTopics,
  });

  factory PushDeviceRegistrationDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'PushDeviceRegistrationDto');
    return PushDeviceRegistrationDto(
      deviceId: EntityId.fromJson(map['deviceId']),
      platform: requireEnum(map, 'platform', PushPlatform.values),
      pushToken: requireString(map, 'pushToken'),
      locale: requireString(map, 'locale'),
      subscribedTopics: requireStringList(map, 'subscribedTopics'),
    );
  }

  final EntityId deviceId;
  final PushPlatform platform;
  final String pushToken;
  final String locale;
  final List<String> subscribedTopics;

  Map<String, Object?> toJson() => <String, Object?>{
    'deviceId': deviceId.toJson(),
    'platform': platform.name,
    'pushToken': pushToken,
    'locale': locale,
    'subscribedTopics': subscribedTopics,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is PushDeviceRegistrationDto &&
          other.deviceId == deviceId &&
          other.platform == platform &&
          other.pushToken == pushToken &&
          other.locale == locale &&
          listEquals(other.subscribedTopics, subscribedTopics);

  @override
  int get hashCode => Object.hash(
    deviceId,
    platform,
    pushToken,
    locale,
    Object.hashAll(subscribedTopics),
  );

  @override
  String toString() =>
      'PushDeviceRegistrationDto(deviceId: $deviceId, '
      'platform: ${platform.name}, pushToken: $redactedValue, '
      'locale: $locale, topics: $subscribedTopics)';
}

/// Receipt returned by [CloudPushService.registerDevice].
final class PushRegistrationReceiptDto {
  factory PushRegistrationReceiptDto({
    required String registrationId,
    required DateTime registeredAtUtc,
    DateTime? expiresAtUtc,
  }) {
    validateNonEmptyString(registrationId, 'registrationId');
    return PushRegistrationReceiptDto._(
      registrationId: registrationId,
      registeredAtUtc: validateUtcDateTime(registeredAtUtc, 'registeredAtUtc'),
      expiresAtUtc: expiresAtUtc == null
          ? null
          : validateUtcDateTime(expiresAtUtc, 'expiresAtUtc'),
    );
  }

  const PushRegistrationReceiptDto._({
    required this.registrationId,
    required this.registeredAtUtc,
    required this.expiresAtUtc,
  });

  factory PushRegistrationReceiptDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'PushRegistrationReceiptDto');
    return PushRegistrationReceiptDto(
      registrationId: requireString(map, 'registrationId'),
      registeredAtUtc: parseUtcTimestamp(
        map['registeredAtUtc'],
        'registeredAtUtc',
      ),
      expiresAtUtc: parseOptionalUtcTimestamp(map, 'expiresAtUtc'),
    );
  }

  final String registrationId;
  final DateTime registeredAtUtc;
  final DateTime? expiresAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'registrationId': registrationId,
    'registeredAtUtc': formatUtcTimestamp(registeredAtUtc),
    if (expiresAtUtc != null) 'expiresAtUtc': formatUtcTimestamp(expiresAtUtc!),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is PushRegistrationReceiptDto &&
          other.registrationId == registrationId &&
          other.registeredAtUtc == registeredAtUtc &&
          other.expiresAtUtc == expiresAtUtc;

  @override
  int get hashCode =>
      Object.hash(registrationId, registeredAtUtc, expiresAtUtc);

  @override
  String toString() =>
      'PushRegistrationReceiptDto(registrationId: $registrationId, '
      'registeredAtUtc: ${formatUtcTimestamp(registeredAtUtc)})';
}

/// Provider-neutral contract for push notification device registration.
abstract interface class CloudPushService {
  bool get isAvailable;

  Future<CloudResult<PushRegistrationReceiptDto>> registerDevice(
    PushDeviceRegistrationDto registration,
  );

  Future<CloudResult<void>> unregisterDevice({required EntityId deviceId});
}
