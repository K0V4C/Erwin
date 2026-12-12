import 'dart:async';
import 'dart:convert';

import 'package:erwin/core/cloud/cloud.dart';
import 'package:flutter_test/flutter_test.dart';

final class _FakeCloudTransport implements CloudTransport {
  _FakeCloudTransport(this._handler);

  final Future<CloudResponse> Function(
    CloudRequest request,
    Uri resolvedUri,
    Duration connectTimeout,
    Duration requestTimeout,
  )
  _handler;

  int callCount = 0;
  CloudRequest? lastRequest;
  Uri? lastUri;

  @override
  Future<CloudResponse> send(
    CloudRequest request, {
    required Uri resolvedUri,
    required Duration connectTimeout,
    required Duration requestTimeout,
  }) {
    callCount++;
    lastRequest = request;
    lastUri = resolvedUri;
    return _handler(request, resolvedUri, connectTimeout, requestTimeout);
  }
}

void main() {
  final remoteConfig = CloudConfig(
    adapterMode: CloudAdapterMode.remote,
    baseUri: Uri.parse('https://api.example.invalid/erwin/'),
    connectTimeout: const Duration(milliseconds: 200),
    requestTimeout: const Duration(milliseconds: 500),
    maxResponseBytes: 128,
  );

  group('CloudClientBoundary', () {
    test(
      'joins base path safely, injects bearer token, and parses JSON',
      () async {
        final transport = _FakeCloudTransport((req, uri, _, _) async {
          return CloudResponse(
            statusCode: 200,
            headers: const <String, String>{'X-Correlation-Id': 'corr-42'},
            body: jsonEncode(<String, Object?>{'ok': true}),
          );
        });

        final boundary = CloudClientBoundary(
          config: remoteConfig,
          transport: transport,
          isOnline: () async => true,
          bearerTokenProvider: () async => 'live-token-123',
        );

        final result = await boundary.execute<bool>(
          CloudRequest(
            method: CloudHttpMethod.get,
            path: '/v1/sync/status',
            queryParameters: const <String, String>{'cursor': 'a/b c'},
            headers: const <String, String>{'authorization': 'Bearer stale'},
          ),
          parser: (json) => (json! as Map<String, Object?>)['ok']! as bool,
        );

        expect(result, const CloudSuccess<bool>(true));
        expect(transport.callCount, 1);
        expect(
          transport.lastUri.toString(),
          'https://api.example.invalid/erwin/v1/sync/status?cursor=a%2Fb+c',
        );
        expect(
          transport.lastRequest!.headers['Authorization'],
          'Bearer live-token-123',
        );
        expect(
          transport.lastRequest!.headers.containsKey('authorization'),
          isFalse,
        );
      },
    );

    test('handles 204 No Content and unauthenticated public calls', () async {
      final transport = _FakeCloudTransport((_, _, _, _) async {
        return CloudResponse(statusCode: 204);
      });
      final boundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
      );

      final result = await boundary.execute<String>(
        CloudRequest(method: CloudHttpMethod.delete, path: '/v1/push/device'),
        requiresAuth: false,
        parser: (json) => json == null ? 'empty' : 'unexpected',
      );

      expect(result, const CloudSuccess<String>('empty'));
      expect(
        transport.lastRequest!.headers.containsKey('Authorization'),
        isFalse,
      );
    });

    test('short-circuits offline config and offline connectivity without calling transport', () async {
      final transport = _FakeCloudTransport((_, _, _, _) async {
        throw StateError('Transport must not be called');
      });

      final offlineBoundary = CloudClientBoundary(
        config: CloudConfig.offline(),
        transport: transport,
      );
      final noFallback = await offlineBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        parser: (_) => 1,
      );
      final withFallback = await offlineBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        parser: (_) => 1,
        offlineFallback: () => 99,
      );

      expect(noFallback.errorOrNull?.code, CloudErrorCode.offline);
      expect(withFallback, const CloudSuccess<int>(99));
      expect(transport.callCount, 0);

      final disconnectedBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
        isOnline: () async => false,
      );
      final disconnectedRes = await disconnectedBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        parser: (_) => 1,
        offlineFallback: () => 7,
      );
      expect(disconnectedRes, const CloudSuccess<int>(7));
      expect(transport.callCount, 0);
    });

    test('fails fast on missing bearer token without calling transport or fallback', () async {
      final transport = _FakeCloudTransport((_, _, _, _) async {
        throw StateError('Transport must not be called');
      });
      final boundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
        bearerTokenProvider: () async => null,
      );

      final result = await boundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/auth/me'),
        parser: (_) => 1,
        offlineFallback: () => 42,
      );

      expect(result.errorOrNull?.code, CloudErrorCode.unauthenticated);
      expect(transport.callCount, 0);
    });

    test(
      'enforces timeout via stalled Completer and respects fallbackOnTimeout',
      () async {
        final stalled = Completer<CloudResponse>();
        final transport = _FakeCloudTransport((_, _, _, _) => stalled.future);
        final boundary = CloudClientBoundary(
          config: remoteConfig,
          transport: transport,
        );

        final defaultTimeoutResult = await boundary.execute<int>(
          CloudRequest(
            method: CloudHttpMethod.get,
            path: '/v1/market-proxy/quotes',
            timeoutOverride: const Duration(milliseconds: 20),
          ),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () => 5,
        );
        expect(defaultTimeoutResult.errorOrNull?.code, CloudErrorCode.timeout);

        final fallbackTimeoutResult = await boundary.execute<int>(
          CloudRequest(
            method: CloudHttpMethod.get,
            path: '/v1/market-proxy/quotes',
            timeoutOverride: const Duration(milliseconds: 20),
          ),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () => 5,
          fallbackOnTimeout: true,
        );
        expect(fallbackTimeoutResult, const CloudSuccess<int>(5));
      },
    );

    test('maps CloudTransportException kinds accurately', () async {
      Future<CloudResult<int>> runWith(
        CloudTransportException exception, {
        int Function()? fallback,
        bool fallbackOnTimeout = false,
      }) {
        final transport = _FakeCloudTransport(
          (_, _, _, _) async => throw exception,
        );
        final boundary = CloudClientBoundary(
          config: remoteConfig,
          transport: transport,
        );
        return boundary.execute<int>(
          CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: fallback,
          fallbackOnTimeout: fallbackOnTimeout,
        );
      }

      expect(
        (await runWith(const CloudTransportException.offline()))
            .errorOrNull
            ?.code,
        CloudErrorCode.offline,
      );
      expect(
        await runWith(
          const CloudTransportException.offline(),
          fallback: () => 11,
        ),
        const CloudSuccess<int>(11),
      );
      expect(
        (await runWith(const CloudTransportException.timeout()))
            .errorOrNull
            ?.code,
        CloudErrorCode.timeout,
      );
      expect(
        await runWith(
          const CloudTransportException.timeout(),
          fallback: () => 12,
          fallbackOnTimeout: true,
        ),
        const CloudSuccess<int>(12),
      );
      expect(
        (await runWith(const CloudTransportException.cancelled()))
            .errorOrNull
            ?.code,
        CloudErrorCode.cancelled,
      );
      expect(
        (await runWith(
          const CloudTransportException(
            CloudTransportErrorKind.transportFailure,
          ),
        )).errorOrNull?.code,
        CloudErrorCode.serverUnavailable,
      );
    });

    test('maps HTTP status codes without leaking raw bodies or invoking offlineFallback', () async {
      final cases = <int, CloudErrorCode>{
        400: CloudErrorCode.badRequest,
        422: CloudErrorCode.badRequest,
        401: CloudErrorCode.unauthenticated,
        403: CloudErrorCode.forbidden,
        404: CloudErrorCode.notFound,
        409: CloudErrorCode.conflict,
        429: CloudErrorCode.rateLimited,
        500: CloudErrorCode.serverUnavailable,
        503: CloudErrorCode.serverUnavailable,
      };

      for (final entry in cases.entries) {
        final transport = _FakeCloudTransport((_, _, _, _) async {
          return CloudResponse(
            statusCode: entry.key,
            headers: const <String, String>{
              'x-ms-request-id': 'req-abc-123',
              'Retry-After': '45',
            },
            body: '{"secretStack":"SENSITIVE_INTERNAL_TRACE"}',
          );
        });
        final boundary = CloudClientBoundary(
          config: remoteConfig,
          transport: transport,
        );

        final result = await boundary.execute<int>(
          CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () => 999,
        );

        expect(
          result.isFailure,
          isTrue,
          reason: 'HTTP ${entry.key} must not fallback',
        );
        final error = result.errorOrNull!;
        expect(error.code, entry.value);
        expect(error.statusCode, entry.key);
        expect(error.correlationId, 'req-abc-123');
        expect(error.message, isNot(contains('SENSITIVE_INTERNAL_TRACE')));
        if (entry.key == 429 || entry.key >= 500) {
          expect(error.retryAfter, const Duration(seconds: 45));
        }
      }
    });

    test(
      'maps oversized responses and malformed JSON to serializationError',
      () async {
        final oversizedTransport = _FakeCloudTransport((_, _, _, _) async {
          return CloudResponse(
            statusCode: 200,
            body: jsonEncode(<String, Object?>{'data': 'x' * 200}),
          );
        });
        final oversizedBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: oversizedTransport,
        );
        final oversizedResult = await oversizedBoundary.execute<Object?>(
          CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
          requiresAuth: false,
          parser: (json) => json,
        );
        expect(
          oversizedResult.errorOrNull?.code,
          CloudErrorCode.serializationError,
        );

        final malformedTransport = _FakeCloudTransport((_, _, _, _) async {
          return CloudResponse(statusCode: 200, body: '{not-valid-json');
        });
        final malformedBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: malformedTransport,
        );
        final malformedResult = await malformedBoundary.execute<Object?>(
          CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
          requiresAuth: false,
          parser: (json) => json,
        );
        expect(
          malformedResult.errorOrNull?.code,
          CloudErrorCode.serializationError,
        );
      },
    );

    test('CloudRequest blocks header injection, path traversal, and redacts sensitive headers', () {
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.get,
          path: '/v1/sync',
          headers: const <String, String>{'X-Test': 'ok\r\nEvil: injected'},
        ),
        throwsFormatException,
      );
      expect(
        () => CloudRequest(method: CloudHttpMethod.get, path: '/v1/../secrets'),
        throwsFormatException,
      );
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.get,
          path: '//evil.example.invalid/steal',
        ),
        throwsFormatException,
      );

      final req = CloudRequest(
        method: CloudHttpMethod.post,
        path: '/v1/sync',
        headers: const <String, String>{
          'Authorization': 'Bearer super-secret-jwt',
          'Cookie': 'sid=secret-cookie',
          'X-Api-Key': 'secret-api-key',
          'X-Functions-Key': 'secret-func-key',
          'Ocp-Apim-Subscription-Key': 'secret-apim-key',
          'X-Client-Version': '1.0.0',
        },
        body: const <String, Object?>{'password': 'never-log-this'},
      );
      final text = req.toString();
      expect(text, isNot(contains('super-secret-jwt')));
      expect(text, isNot(contains('secret-cookie')));
      expect(text, isNot(contains('secret-api-key')));
      expect(text, isNot(contains('secret-func-key')));
      expect(text, isNot(contains('secret-apim-key')));
      expect(text, isNot(contains('never-log-this')));
      expect(text, contains('1.0.0'));
    });
  });
}
