import 'src/cloud_codec.dart';

/// Selects whether Erwin runs with local offline/noop adapters or a remote
/// backend bundle.
enum CloudAdapterMode { offline, remote }

/// Relative versioned API path prefixes for each cloud capability.
final class CloudEndpointPaths {
  factory CloudEndpointPaths({
    String auth = defaultAuth,
    String sync = defaultSync,
    String sharedBudgets = defaultSharedBudgets,
    String push = defaultPush,
    String marketProxy = defaultMarketProxy,
    String bankingProxy = defaultBankingProxy,
  }) {
    return CloudEndpointPaths._(
      auth: validateRelativeApiPath(auth, fieldName: 'auth'),
      sync: validateRelativeApiPath(sync, fieldName: 'sync'),
      sharedBudgets: validateRelativeApiPath(
        sharedBudgets,
        fieldName: 'sharedBudgets',
      ),
      push: validateRelativeApiPath(push, fieldName: 'push'),
      marketProxy: validateRelativeApiPath(
        marketProxy,
        fieldName: 'marketProxy',
      ),
      bankingProxy: validateRelativeApiPath(
        bankingProxy,
        fieldName: 'bankingProxy',
      ),
    );
  }

  const CloudEndpointPaths.defaults()
    : auth = defaultAuth,
      sync = defaultSync,
      sharedBudgets = defaultSharedBudgets,
      push = defaultPush,
      marketProxy = defaultMarketProxy,
      bankingProxy = defaultBankingProxy;

  const CloudEndpointPaths._({
    required this.auth,
    required this.sync,
    required this.sharedBudgets,
    required this.push,
    required this.marketProxy,
    required this.bankingProxy,
  });

  factory CloudEndpointPaths.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudEndpointPaths');
    return CloudEndpointPaths(
      auth: requireString(map, 'auth'),
      sync: requireString(map, 'sync'),
      sharedBudgets: requireString(map, 'sharedBudgets'),
      push: requireString(map, 'push'),
      marketProxy: requireString(map, 'marketProxy'),
      bankingProxy: requireString(map, 'bankingProxy'),
    );
  }

  static const String defaultAuth = '/v1/auth';
  static const String defaultSync = '/v1/sync';
  static const String defaultSharedBudgets = '/v1/shared-budgets';
  static const String defaultPush = '/v1/push';
  static const String defaultMarketProxy = '/v1/market-proxy';
  static const String defaultBankingProxy = '/v1/banking-proxy';

  final String auth;
  final String sync;
  final String sharedBudgets;
  final String push;
  final String marketProxy;
  final String bankingProxy;

  Map<String, Object?> toJson() => <String, Object?>{
    'auth': auth,
    'sync': sync,
    'sharedBudgets': sharedBudgets,
    'push': push,
    'marketProxy': marketProxy,
    'bankingProxy': bankingProxy,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudEndpointPaths &&
          other.auth == auth &&
          other.sync == sync &&
          other.sharedBudgets == sharedBudgets &&
          other.push == push &&
          other.marketProxy == marketProxy &&
          other.bankingProxy == bankingProxy;

  @override
  int get hashCode =>
      Object.hash(auth, sync, sharedBudgets, push, marketProxy, bankingProxy);

  @override
  String toString() =>
      'CloudEndpointPaths(auth: $auth, sync: $sync, '
      'sharedBudgets: $sharedBudgets, push: $push, '
      'marketProxy: $marketProxy, bankingProxy: $bankingProxy)';
}

/// Provider-neutral, secret-free configuration for the cloud client boundary.
final class CloudConfig {
  factory CloudConfig({
    CloudAdapterMode adapterMode = CloudAdapterMode.offline,
    Uri? baseUri,
    Duration connectTimeout = defaultConnectTimeout,
    Duration requestTimeout = defaultRequestTimeout,
    int maxResponseBytes = defaultMaxResponseBytes,
    CloudEndpointPaths endpoints = const CloudEndpointPaths.defaults(),
  }) {
    if (adapterMode == CloudAdapterMode.remote && baseUri == null) {
      throw const FormatException(
        'baseUri is required when adapterMode is remote.',
      );
    }
    final validatedBaseUri = baseUri == null
        ? null
        : validateHttpsUri(baseUri, fieldName: 'baseUri');
    _validateTimeouts(
      connectTimeout: connectTimeout,
      requestTimeout: requestTimeout,
    );
    if (maxResponseBytes < minResponseBytes ||
        maxResponseBytes > maxAllowedResponseBytes) {
      throw FormatException(
        'maxResponseBytes must be in $minResponseBytes..$maxAllowedResponseBytes '
        '(got $maxResponseBytes).',
      );
    }

    return CloudConfig._(
      adapterMode: adapterMode,
      baseUri: validatedBaseUri,
      connectTimeout: connectTimeout,
      requestTimeout: requestTimeout,
      maxResponseBytes: maxResponseBytes,
      endpoints: endpoints,
    );
  }

  /// Offline-first configuration with zero hostnames or secrets.
  factory CloudConfig.offline({
    Duration connectTimeout = defaultConnectTimeout,
    Duration requestTimeout = defaultRequestTimeout,
    int maxResponseBytes = defaultMaxResponseBytes,
    CloudEndpointPaths endpoints = const CloudEndpointPaths.defaults(),
  }) => CloudConfig(
    adapterMode: CloudAdapterMode.offline,
    baseUri: null,
    connectTimeout: connectTimeout,
    requestTimeout: requestTimeout,
    maxResponseBytes: maxResponseBytes,
    endpoints: endpoints,
  );

  const CloudConfig._({
    required this.adapterMode,
    required this.baseUri,
    required this.connectTimeout,
    required this.requestTimeout,
    required this.maxResponseBytes,
    required this.endpoints,
  });

  factory CloudConfig.fromJson(Object? json) {
    final map = requireJsonMap(json, 'CloudConfig');
    final adapterMode = requireEnum(
      map,
      'adapterMode',
      CloudAdapterMode.values,
    );
    final rawBaseUri = map['baseUri'];
    final baseUri = rawBaseUri == null
        ? null
        : parseHttpsUri(rawBaseUri, fieldName: 'baseUri');
    final maxTimeoutMs = maxTimeout.inMilliseconds;
    final connectTimeoutMs = requireInt(
      map,
      'connectTimeoutMs',
      min: 1,
      max: maxTimeoutMs,
    );
    final requestTimeoutMs = requireInt(
      map,
      'requestTimeoutMs',
      min: 1,
      max: maxTimeoutMs,
    );
    final maxResponseBytes = requireInt(
      map,
      'maxResponseBytes',
      min: minResponseBytes,
      max: maxAllowedResponseBytes,
    );
    final endpoints = map.containsKey('endpoints') && map['endpoints'] != null
        ? CloudEndpointPaths.fromJson(map['endpoints'])
        : const CloudEndpointPaths.defaults();

    return CloudConfig(
      adapterMode: adapterMode,
      baseUri: baseUri,
      connectTimeout: Duration(milliseconds: connectTimeoutMs),
      requestTimeout: Duration(milliseconds: requestTimeoutMs),
      maxResponseBytes: maxResponseBytes,
      endpoints: endpoints,
    );
  }

  static const Duration defaultConnectTimeout = Duration(seconds: 10);
  static const Duration defaultRequestTimeout = Duration(seconds: 15);
  static const Duration maxTimeout = Duration(seconds: 120);
  static const int defaultMaxResponseBytes = 1024 * 1024;
  static const int minResponseBytes = 1;
  static const int maxAllowedResponseBytes = 10 * 1024 * 1024;

  final CloudAdapterMode adapterMode;
  final Uri? baseUri;
  final Duration connectTimeout;
  final Duration requestTimeout;
  final int maxResponseBytes;
  final CloudEndpointPaths endpoints;

  static void _validateTimeouts({
    required Duration connectTimeout,
    required Duration requestTimeout,
  }) {
    validateWholeMilliseconds(connectTimeout, 'connectTimeout');
    validateWholeMilliseconds(requestTimeout, 'requestTimeout');
    if (connectTimeout <= Duration.zero || connectTimeout > maxTimeout) {
      throw FormatException(
        'connectTimeout must be > 0 and <= ${maxTimeout.inSeconds}s.',
      );
    }
    if (requestTimeout <= Duration.zero || requestTimeout > maxTimeout) {
      throw FormatException(
        'requestTimeout must be > 0 and <= ${maxTimeout.inSeconds}s.',
      );
    }
    if (connectTimeout > requestTimeout) {
      throw const FormatException(
        'connectTimeout must not exceed requestTimeout.',
      );
    }
  }

  Map<String, Object?> toJson() => <String, Object?>{
    'adapterMode': adapterMode.name,
    if (baseUri != null) 'baseUri': baseUri.toString(),
    'connectTimeoutMs': connectTimeout.inMilliseconds,
    'requestTimeoutMs': requestTimeout.inMilliseconds,
    'maxResponseBytes': maxResponseBytes,
    'endpoints': endpoints.toJson(),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is CloudConfig &&
          other.adapterMode == adapterMode &&
          other.baseUri == baseUri &&
          other.connectTimeout == connectTimeout &&
          other.requestTimeout == requestTimeout &&
          other.maxResponseBytes == maxResponseBytes &&
          other.endpoints == endpoints;

  @override
  int get hashCode => Object.hash(
    adapterMode,
    baseUri,
    connectTimeout,
    requestTimeout,
    maxResponseBytes,
    endpoints,
  );

  @override
  String toString() =>
      'CloudConfig(adapterMode: ${adapterMode.name}, '
      'baseUri: ${baseUri == null ? 'null' : redactUriForLogs(baseUri!)}, '
      'connectTimeoutMs: ${connectTimeout.inMilliseconds}, '
      'requestTimeoutMs: ${requestTimeout.inMilliseconds}, '
      'maxResponseBytes: $maxResponseBytes)';
}
