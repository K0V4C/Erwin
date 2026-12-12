import 'dart:async';
import 'dart:convert';

import 'cloud_config.dart';
import 'cloud_error.dart';
import 'src/cloud_codec.dart';

/// HTTP methods supported by [CloudTransport].
enum CloudHttpMethod { get, post, put, patch, delete }

/// Immutable, validated cloud request passed through [CloudClientBoundary].
final class CloudRequest {
  factory CloudRequest({
    required CloudHttpMethod method,
    required String path,
    Map<String, String> queryParameters = const <String, String>{},
    Map<String, String> headers = const <String, String>{},
    Object? body,
    Duration? timeoutOverride,
  }) {
    final validatedPath = validateRelativeApiPath(path, fieldName: 'path');
    final validatedHeaders = _validateHeaders(headers);
    final validatedQuery = _validateQueryParameters(queryParameters);
    final frozenBody = body == null
        ? null
        : freezeJsonValue(body, maxDepth: maxTransportBodyDepth);
    if (timeoutOverride != null &&
        (timeoutOverride <= Duration.zero ||
            timeoutOverride > CloudConfig.maxTimeout)) {
      throw FormatException(
        'timeoutOverride must be > 0 and <= ${CloudConfig.maxTimeout.inSeconds}s.',
      );
    }

    return CloudRequest._(
      method: method,
      path: validatedPath,
      queryParameters: validatedQuery,
      headers: validatedHeaders,
      body: frozenBody,
      timeoutOverride: timeoutOverride,
    );
  }

  const CloudRequest._({
    required this.method,
    required this.path,
    required this.queryParameters,
    required this.headers,
    required this.body,
    required this.timeoutOverride,
  });

  static const Set<String> _sensitiveHeaderNames = <String>{
    'authorization',
    'proxy-authorization',
    'cookie',
    'set-cookie',
    'x-api-key',
    'x-functions-key',
    'ocp-apim-subscription-key',
  };

  final CloudHttpMethod method;
  final String path;
  final Map<String, String> queryParameters;
  final Map<String, String> headers;
  final Object? body;
  final Duration? timeoutOverride;

  CloudRequest withReplacedHeader(String name, String value) {
    final normalizedTarget = name.toLowerCase();
    final nextHeaders = <String, String>{
      for (final entry in headers.entries)
        if (entry.key.toLowerCase() != normalizedTarget) entry.key: entry.value,
      name: value,
    };
    return CloudRequest(
      method: method,
      path: path,
      queryParameters: queryParameters,
      headers: nextHeaders,
      body: body,
      timeoutOverride: timeoutOverride,
    );
  }

  static Map<String, String> _validateHeaders(Map<String, String> headers) {
    final copy = <String, String>{};
    for (final entry in headers.entries) {
      if (entry.key.trim().isEmpty || hasHeaderInjectionChars(entry.key)) {
        throw const FormatException(
          'Header name must be non-empty and free of control characters.',
        );
      }
      if (hasHeaderInjectionChars(entry.value)) {
        throw FormatException(
          'Header "${entry.key}" value must not contain CR, LF, NUL, or control characters.',
        );
      }
      copy[entry.key] = entry.value;
    }
    return Map<String, String>.unmodifiable(copy);
  }

  static Map<String, String> _validateQueryParameters(
    Map<String, String> queryParameters,
  ) {
    final copy = <String, String>{};
    for (final entry in queryParameters.entries) {
      if (entry.key.isEmpty ||
          hasControlChars(entry.key) ||
          hasControlChars(entry.value)) {
        throw const FormatException(
          'Query parameters must have non-empty keys and no control characters.',
        );
      }
      copy[entry.key] = entry.value;
    }
    return Map<String, String>.unmodifiable(copy);
  }

  @override
  String toString() {
    final safeHeaders = <String, String>{
      for (final entry in headers.entries)
        entry.key: _sensitiveHeaderNames.contains(entry.key.toLowerCase())
            ? redactedValue
            : entry.value,
    };
    return 'CloudRequest(method: ${method.name.toUpperCase()}, path: $path, '
        'queryKeys: ${queryParameters.keys.toList()}, '
        'headers: $safeHeaders, hasBody: ${body != null})';
  }
}

/// Immutable response returned by [CloudTransport.send].
final class CloudResponse {
  factory CloudResponse({
    required int statusCode,
    Map<String, String> headers = const <String, String>{},
    String body = '',
    int? byteLength,
  }) {
    if (statusCode < 100 || statusCode > 599) {
      throw FormatException(
        'statusCode must be in 100..599 (got $statusCode).',
      );
    }
    final resolvedByteLength = byteLength ?? utf8.encode(body).length;
    if (resolvedByteLength < 0) {
      throw FormatException(
        'byteLength must be >= 0 (got $resolvedByteLength).',
      );
    }
    return CloudResponse._(
      statusCode: statusCode,
      headers: Map<String, String>.unmodifiable(
        Map<String, String>.of(headers),
      ),
      body: body,
      byteLength: resolvedByteLength,
    );
  }

  const CloudResponse._({
    required this.statusCode,
    required this.headers,
    required this.body,
    required this.byteLength,
  });

  final int statusCode;
  final Map<String, String> headers;
  final String body;
  final int byteLength;

  @override
  String toString() =>
      'CloudResponse(statusCode: $statusCode, byteLength: $byteLength)';
}

/// Transport-layer failure categories thrown by [CloudTransport] implementations.
enum CloudTransportErrorKind { offline, timeout, cancelled, transportFailure }

/// Exception thrown by [CloudTransport.send] for non-HTTP transport failures.
final class CloudTransportException implements Exception {
  const CloudTransportException(this.kind, [this.message = 'Transport error.']);

  const CloudTransportException.offline([
    String message = 'No network connection.',
  ]) : this(CloudTransportErrorKind.offline, message);

  const CloudTransportException.timeout([
    String message = 'Transport request timed out.',
  ]) : this(CloudTransportErrorKind.timeout, message);

  const CloudTransportException.cancelled([
    String message = 'Transport request cancelled.',
  ]) : this(CloudTransportErrorKind.cancelled, message);

  final CloudTransportErrorKind kind;
  final String message;

  @override
  String toString() => 'CloudTransportException(${kind.name}: $message)';
}

/// Platform-agnostic HTTP transport abstraction implemented by future concrete
/// adapters (e.g. `cronet_http`, `cupertino_http`, Fetch, or test fakes).
abstract interface class CloudTransport {
  Future<CloudResponse> send(
    CloudRequest request, {
    required Uri resolvedUri,
    required Duration connectTimeout,
    required Duration requestTimeout,
  });
}

/// Security, timeout, offline-fallback, and error-mapping boundary around
/// [CloudTransport].
final class CloudClientBoundary {
  const CloudClientBoundary({
    required this.config,
    required this.transport,
    this.isOnline,
    this.bearerTokenProvider,
  });

  static final RegExp _digitsOnlyPattern = RegExp(r'^\d+$');

  final CloudConfig config;
  final CloudTransport transport;
  final Future<bool> Function()? isOnline;
  final Future<String?> Function()? bearerTokenProvider;

  Future<CloudResult<T>> execute<T>(
    CloudRequest request, {
    required T Function(Object? json) parser,
    bool requiresAuth = true,
    T Function()? offlineFallback,
    bool fallbackOnTimeout = false,
  }) async {
    if (config.adapterMode == CloudAdapterMode.offline ||
        config.baseUri == null) {
      return _offlineOrFallback(request, offlineFallback);
    }

    if (isOnline != null) {
      final bool online;
      try {
        online = await isOnline!();
      } catch (_) {
        return _offlineOrFallback(request, offlineFallback);
      }
      if (!online) {
        return _offlineOrFallback(request, offlineFallback);
      }
    }

    var outboundRequest = request;
    if (requiresAuth) {
      final String? token;
      try {
        token = bearerTokenProvider == null
            ? null
            : await bearerTokenProvider!();
      } catch (_) {
        return CloudFailure<T>(
          CloudError.unauthenticated('Failed to obtain bearer token.'),
        );
      }
      if (token == null ||
          token.trim().isEmpty ||
          hasHeaderInjectionChars(token)) {
        return CloudFailure<T>(
          CloudError.unauthenticated('Missing or invalid bearer token.'),
        );
      }
      outboundRequest = outboundRequest.withReplacedHeader(
        'Authorization',
        'Bearer $token',
      );
    }

    final resolvedUri = _resolveSameOriginUri(config.baseUri!, outboundRequest);
    if (resolvedUri == null) {
      return CloudFailure<T>(
        CloudError.configurationError(
          'Resolved request URI violated same-origin HTTPS constraints.',
        ),
      );
    }

    final effectiveTimeout = request.timeoutOverride ?? config.requestTimeout;
    final effectiveConnectTimeout = config.connectTimeout <= effectiveTimeout
        ? config.connectTimeout
        : effectiveTimeout;

    final CloudResponse response;
    try {
      response = await transport
          .send(
            outboundRequest,
            resolvedUri: resolvedUri,
            connectTimeout: effectiveConnectTimeout,
            requestTimeout: effectiveTimeout,
          )
          .timeout(effectiveTimeout);
    } on TimeoutException {
      return _timeoutOrFallback(
        request,
        offlineFallback: offlineFallback,
        fallbackOnTimeout: fallbackOnTimeout,
      );
    } on CloudTransportException catch (error) {
      return switch (error.kind) {
        CloudTransportErrorKind.timeout => _timeoutOrFallback(
          request,
          offlineFallback: offlineFallback,
          fallbackOnTimeout: fallbackOnTimeout,
        ),
        CloudTransportErrorKind.offline => _offlineOrFallback(
          request,
          offlineFallback,
        ),
        CloudTransportErrorKind.cancelled => CloudFailure<T>(
          CloudError.cancelled(),
        ),
        CloudTransportErrorKind.transportFailure => CloudFailure<T>(
          CloudError.serverUnavailable(),
        ),
      };
    } catch (_) {
      return CloudFailure<T>(CloudError.serverUnavailable());
    }

    final correlationId = _extractCorrelationId(response.headers);

    if (response.statusCode >= 200 && response.statusCode <= 299) {
      if (response.byteLength > config.maxResponseBytes ||
          response.body.length > config.maxResponseBytes ||
          _exceedsUtf8ByteLimit(response.body, config.maxResponseBytes)) {
        return CloudFailure<T>(
          CloudError.serializationError(
            'Response exceeded maximum allowed size.',
            correlationId,
          ),
        );
      }
      try {
        final Object? decoded =
            response.statusCode == 204 || response.body.trim().isEmpty
            ? null
            : jsonDecode(response.body);
        return CloudSuccess<T>(parser(decoded));
      } on FormatException {
        return CloudFailure<T>(
          CloudError.serializationError(
            'Failed to parse cloud response.',
            correlationId,
          ),
        );
      } on TypeError {
        return CloudFailure<T>(
          CloudError.serializationError(
            'Cloud response did not match expected schema.',
            correlationId,
          ),
        );
      } on ArgumentError {
        return CloudFailure<T>(
          CloudError.serializationError(
            'Cloud response contained invalid domain values.',
            correlationId,
          ),
        );
      }
    }

    return CloudFailure<T>(_mapHttpError(response, correlationId));
  }

  bool _exceedsUtf8ByteLimit(String value, int maxBytes) {
    var byteCount = 0;
    final length = value.length;
    for (var i = 0; i < length; i++) {
      final unit = value.codeUnitAt(i);
      if (unit <= 0x7F) {
        byteCount += 1;
      } else if (unit <= 0x7FF) {
        byteCount += 2;
      } else if (unit >= 0xD800 && unit <= 0xDBFF && i + 1 < length) {
        final next = value.codeUnitAt(i + 1);
        if (next >= 0xDC00 && next <= 0xDFFF) {
          byteCount += 4;
          i++;
        } else {
          byteCount += 3;
        }
      } else {
        byteCount += 3;
      }
      if (byteCount > maxBytes) {
        return true;
      }
    }
    return false;
  }

  bool _isReadOnlyFallbackEligible(CloudRequest request) =>
      request.method == CloudHttpMethod.get;

  CloudResult<T> _invokeOfflineFallback<T>(T Function() offlineFallback) {
    try {
      return CloudSuccess<T>(offlineFallback());
    } catch (_) {
      return CloudFailure<T>(CloudError.unknown('Offline fallback failed.'));
    }
  }

  CloudResult<T> _offlineOrFallback<T>(
    CloudRequest request,
    T Function()? offlineFallback,
  ) {
    if (offlineFallback != null && _isReadOnlyFallbackEligible(request)) {
      return _invokeOfflineFallback(offlineFallback);
    }
    return CloudFailure<T>(CloudError.offline());
  }

  CloudResult<T> _timeoutOrFallback<T>(
    CloudRequest request, {
    required T Function()? offlineFallback,
    required bool fallbackOnTimeout,
  }) {
    if (offlineFallback != null &&
        fallbackOnTimeout &&
        _isReadOnlyFallbackEligible(request)) {
      return _invokeOfflineFallback(offlineFallback);
    }
    return CloudFailure<T>(CloudError.timeout());
  }

  Uri? _resolveSameOriginUri(Uri baseUri, CloudRequest request) {
    var basePath = baseUri.path;
    while (basePath.endsWith('/')) {
      basePath = basePath.substring(0, basePath.length - 1);
    }
    final joinedPath = '$basePath${request.path}';
    final resolved = baseUri.replace(
      path: joinedPath,
      queryParameters: request.queryParameters.isEmpty
          ? null
          : request.queryParameters,
    );

    if (!resolved.isScheme('https') ||
        resolved.host != baseUri.host ||
        resolved.port != baseUri.port ||
        resolved.userInfo.isNotEmpty ||
        resolved.hasFragment) {
      return null;
    }
    if (basePath.isNotEmpty &&
        resolved.path != basePath &&
        !resolved.path.startsWith('$basePath/')) {
      return null;
    }
    return resolved;
  }

  String? _extractCorrelationId(Map<String, String> headers) {
    final raw =
        _headerLookup(headers, 'x-correlation-id') ??
        _headerLookup(headers, 'x-ms-request-id');
    return sanitizeCorrelationId(raw);
  }

  String? _headerLookup(Map<String, String> headers, String lowerName) {
    for (final entry in headers.entries) {
      if (entry.key.toLowerCase() == lowerName) {
        return entry.value;
      }
    }
    return null;
  }

  Duration? _parseRetryAfter(Map<String, String> headers) {
    final raw = _headerLookup(headers, 'retry-after')?.trim();
    if (raw == null || !_digitsOnlyPattern.hasMatch(raw)) {
      return null;
    }
    final seconds = int.tryParse(raw);
    if (seconds == null ||
        seconds < 0 ||
        seconds > CloudError.maxRetryAfter.inSeconds) {
      return null;
    }
    return Duration(seconds: seconds);
  }

  CloudError _mapHttpError(CloudResponse response, String? correlationId) {
    final status = response.statusCode;
    return switch (status) {
      400 || 422 => CloudError.badRequest(
        'Cloud request was rejected.',
        status,
        correlationId,
      ),
      401 => CloudError.unauthenticated(
        'Cloud authentication failed.',
        status,
        correlationId,
      ),
      403 => CloudError.forbidden(
        'Cloud access forbidden.',
        status,
        correlationId,
      ),
      404 => CloudError.notFound(
        'Cloud resource not found.',
        status,
        correlationId,
      ),
      409 => CloudError.conflict(
        'Cloud resource conflict.',
        status,
        correlationId,
      ),
      429 => CloudError.rateLimited(
        statusCode: status,
        retryAfter: _parseRetryAfter(response.headers),
        correlationId: correlationId,
      ),
      >= 500 && <= 599 => CloudError.serverUnavailable(
        statusCode: status,
        retryAfter: _parseRetryAfter(response.headers),
        correlationId: correlationId,
      ),
      _ => CloudError.unknown(
        'Unexpected cloud HTTP status.',
        status,
        correlationId,
      ),
    };
  }
}
