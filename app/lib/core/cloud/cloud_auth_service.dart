import 'cloud_error.dart';
import 'src/cloud_codec.dart';

/// Supported authentication providers for future cloud accounts.
enum CloudAuthProvider { email, google, apple, oidc }

/// Authenticated user profile returned by [CloudAuthService.fetchProfile].
final class CloudUserProfile {
  factory CloudUserProfile({
    required String userId,
    String? email,
    String? displayName,
    required List<CloudAuthProvider> linkedProviders,
    required DateTime createdAtUtc,
  }) {
    validateNonEmptyString(userId, 'userId');
    if (email != null) {
      validateNonEmptyString(email, 'email');
    }
    if (displayName != null) {
      validateNonEmptyString(displayName, 'displayName');
    }
    return CloudUserProfile._(
      userId: userId,
      email: email,
      displayName: displayName,
      linkedProviders: List<CloudAuthProvider>.unmodifiable(linkedProviders),
      createdAtUtc: validateUtcDateTime(createdAtUtc, 'createdAtUtc'),
    );
  }

  const CloudUserProfile._({
    required this.userId,
    required this.email,
    required this.displayName,
    required this.linkedProviders,
    required this.createdAtUtc,
  });

  factory CloudUserProfile.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudUserProfile');
    final rawProviders = requireJsonList(map, 'linkedProviders');
    final providers = <CloudAuthProvider>[];
    for (var i = 0; i < rawProviders.length; i++) {
      final raw = rawProviders[i];
      if (raw is! String) {
        throw FormatException(
          'linkedProviders[$i] must be a String, got ${raw.runtimeType}.',
        );
      }
      final match = CloudAuthProvider.values.where((p) => p.name == raw);
      if (match.isEmpty) {
        throw FormatException('Unknown CloudAuthProvider "$raw".');
      }
      providers.add(match.first);
    }

    return CloudUserProfile(
      userId: requireString(map, 'userId'),
      email: optionalString(map, 'email'),
      displayName: optionalString(map, 'displayName'),
      linkedProviders: providers,
      createdAtUtc: parseUtcTimestamp(map['createdAtUtc'], 'createdAtUtc'),
    );
  }

  final String userId;
  final String? email;
  final String? displayName;
  final List<CloudAuthProvider> linkedProviders;
  final DateTime createdAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'userId': userId,
    if (email != null) 'email': email,
    if (displayName != null) 'displayName': displayName,
    'linkedProviders': linkedProviders.map((p) => p.name).toList(),
    'createdAtUtc': formatUtcTimestamp(createdAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudUserProfile &&
          other.userId == userId &&
          other.email == email &&
          other.displayName == displayName &&
          listEquals(other.linkedProviders, linkedProviders) &&
          other.createdAtUtc == createdAtUtc;

  @override
  int get hashCode => Object.hash(
    userId,
    email,
    displayName,
    Object.hashAll(linkedProviders),
    createdAtUtc,
  );

  @override
  String toString() =>
      'CloudUserProfile(userId: $userId, '
      'providers: ${linkedProviders.map((p) => p.name).toList()}, '
      'createdAtUtc: ${formatUtcTimestamp(createdAtUtc)})';
}

/// Active cloud authentication session. Tokens are always redacted in
/// [toString].
final class CloudSession {
  factory CloudSession({
    required String userId,
    required String accessToken,
    String? refreshToken,
    required DateTime expiresAtUtc,
    required CloudAuthProvider provider,
  }) {
    validateNonEmptyString(userId, 'userId');
    validateSecretToken(accessToken, 'accessToken');
    if (refreshToken != null) {
      validateSecretToken(refreshToken, 'refreshToken');
    }
    return CloudSession._(
      userId: userId,
      accessToken: accessToken,
      refreshToken: refreshToken,
      expiresAtUtc: validateUtcDateTime(expiresAtUtc, 'expiresAtUtc'),
      provider: provider,
    );
  }

  const CloudSession._({
    required this.userId,
    required this.accessToken,
    required this.refreshToken,
    required this.expiresAtUtc,
    required this.provider,
  });

  factory CloudSession.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudSession');
    return CloudSession(
      userId: requireString(map, 'userId'),
      accessToken: requireString(map, 'accessToken'),
      refreshToken: optionalString(map, 'refreshToken'),
      expiresAtUtc: parseUtcTimestamp(map['expiresAtUtc'], 'expiresAtUtc'),
      provider: requireEnum(map, 'provider', CloudAuthProvider.values),
    );
  }

  final String userId;
  final String accessToken;
  final String? refreshToken;
  final DateTime expiresAtUtc;
  final CloudAuthProvider provider;

  bool isExpiredAt(DateTime nowUtc) => !nowUtc.toUtc().isBefore(expiresAtUtc);

  Map<String, Object?> toJson() => <String, Object?>{
    'userId': userId,
    'accessToken': accessToken,
    if (refreshToken != null) 'refreshToken': refreshToken,
    'expiresAtUtc': formatUtcTimestamp(expiresAtUtc),
    'provider': provider.name,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudSession &&
          other.userId == userId &&
          other.accessToken == accessToken &&
          other.refreshToken == refreshToken &&
          other.expiresAtUtc == expiresAtUtc &&
          other.provider == provider;

  @override
  int get hashCode =>
      Object.hash(userId, accessToken, refreshToken, expiresAtUtc, provider);

  @override
  String toString() =>
      'CloudSession(userId: $userId, accessToken: $redactedValue, '
      'refreshToken: ${refreshToken == null ? 'null' : redactedValue}, '
      'expiresAtUtc: ${formatUtcTimestamp(expiresAtUtc)}, '
      'provider: ${provider.name})';
}

/// Sign-in request payload. Sensitive [idToken] values are redacted in
/// [toString].
final class CloudAuthSignInRequest {
  factory CloudAuthSignInRequest({
    required CloudAuthProvider provider,
    String? idToken,
    String? email,
    Uri? redirectUri,
  }) {
    if (idToken != null) {
      validateSecretToken(idToken, 'idToken');
    }
    if (email != null) {
      validateNonEmptyString(email, 'email');
    }
    final validatedRedirect = redirectUri == null
        ? null
        : validateHttpsUri(
            redirectUri,
            fieldName: 'redirectUri',
            allowQuery: true,
          );
    return CloudAuthSignInRequest._(
      provider: provider,
      idToken: idToken,
      email: email,
      redirectUri: validatedRedirect,
    );
  }

  const CloudAuthSignInRequest._({
    required this.provider,
    required this.idToken,
    required this.email,
    required this.redirectUri,
  });

  factory CloudAuthSignInRequest.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudAuthSignInRequest');
    final rawRedirect = map['redirectUri'];
    return CloudAuthSignInRequest(
      provider: requireEnum(map, 'provider', CloudAuthProvider.values),
      idToken: optionalString(map, 'idToken'),
      email: optionalString(map, 'email'),
      redirectUri: rawRedirect == null
          ? null
          : parseHttpsUri(
              rawRedirect,
              fieldName: 'redirectUri',
              allowQuery: true,
            ),
    );
  }

  final CloudAuthProvider provider;
  final String? idToken;
  final String? email;
  final Uri? redirectUri;

  Map<String, Object?> toJson() => <String, Object?>{
    'provider': provider.name,
    if (idToken != null) 'idToken': idToken,
    if (email != null) 'email': email,
    if (redirectUri != null) 'redirectUri': redirectUri.toString(),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudAuthSignInRequest &&
          other.provider == provider &&
          other.idToken == idToken &&
          other.email == email &&
          other.redirectUri == redirectUri;

  @override
  int get hashCode => Object.hash(provider, idToken, email, redirectUri);

  @override
  String toString() =>
      'CloudAuthSignInRequest(provider: ${provider.name}, '
      'idToken: ${idToken == null ? 'null' : redactedValue}, '
      'redirectUri: ${redirectUri == null ? 'null' : redactUriForLogs(redirectUri!)})';
}

/// Provider-neutral contract for cloud authentication and account lifecycle.
abstract interface class CloudAuthService {
  bool get isAvailable;

  Future<CloudResult<CloudSession?>> currentSession();

  Future<CloudResult<CloudSession>> signIn(CloudAuthSignInRequest request);

  Future<CloudResult<CloudSession>> refreshSession({
    required String refreshToken,
  });

  Future<CloudResult<CloudUserProfile>> fetchProfile();

  Future<CloudResult<void>> signOut();

  Future<CloudResult<void>> deleteAccount();
}
