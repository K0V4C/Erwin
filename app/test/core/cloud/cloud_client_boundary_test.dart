import 'dart:async';
import 'dart:convert';

import 'package:erwin/core/cloud/cloud.dart';
import 'package:erwin/core/domain/domain.dart';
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

    test('mutating requests never invoke offlineFallback across offline and timeout paths', () async {
      const mutatingMethods = <CloudHttpMethod>[
        CloudHttpMethod.post,
        CloudHttpMethod.put,
        CloudHttpMethod.patch,
        CloudHttpMethod.delete,
      ];

      for (final method in mutatingMethods) {
        var fallbackCalls = 0;

        // 1. Offline config
        final offlineBoundary = CloudClientBoundary(
          config: CloudConfig.offline(),
          transport: _FakeCloudTransport(
            (_, _, _, _) async => throw StateError('must not run'),
          ),
        );
        final offlineRes = await offlineBoundary.execute<int>(
          CloudRequest(method: method, path: '/v1/sync/push'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () {
            fallbackCalls++;
            return 99;
          },
          fallbackOnTimeout: true,
        );
        expect(offlineRes.errorOrNull?.code, CloudErrorCode.offline);

        // 2. Connectivity false
        final disconnectedBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: _FakeCloudTransport(
            (_, _, _, _) async => throw StateError('must not run'),
          ),
          isOnline: () async => false,
        );
        final disconnectedRes = await disconnectedBoundary.execute<int>(
          CloudRequest(method: method, path: '/v1/sync/push'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () {
            fallbackCalls++;
            return 99;
          },
          fallbackOnTimeout: true,
        );
        expect(disconnectedRes.errorOrNull?.code, CloudErrorCode.offline);

        // 3. Transport offline exception
        final transportOfflineBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: _FakeCloudTransport(
            (_, _, _, _) async => throw const CloudTransportException.offline(),
          ),
        );
        final transportOfflineRes = await transportOfflineBoundary.execute<int>(
          CloudRequest(method: method, path: '/v1/sync/push'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () {
            fallbackCalls++;
            return 99;
          },
          fallbackOnTimeout: true,
        );
        expect(transportOfflineRes.errorOrNull?.code, CloudErrorCode.offline);

        // 4. Transport timeout exception
        final transportTimeoutBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: _FakeCloudTransport(
            (_, _, _, _) async => throw const CloudTransportException.timeout(),
          ),
        );
        final transportTimeoutRes = await transportTimeoutBoundary.execute<int>(
          CloudRequest(method: method, path: '/v1/sync/push'),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () {
            fallbackCalls++;
            return 99;
          },
          fallbackOnTimeout: true,
        );
        expect(transportTimeoutRes.errorOrNull?.code, CloudErrorCode.timeout);

        // 5. Stalled timeout
        final stalledBoundary = CloudClientBoundary(
          config: remoteConfig,
          transport: _FakeCloudTransport(
            (_, _, _, _) => Completer<CloudResponse>().future,
          ),
        );
        final stalledRes = await stalledBoundary.execute<int>(
          CloudRequest(
            method: method,
            path: '/v1/sync/push',
            timeoutOverride: const Duration(milliseconds: 15),
          ),
          requiresAuth: false,
          parser: (_) => 1,
          offlineFallback: () {
            fallbackCalls++;
            return 99;
          },
          fallbackOnTimeout: true,
        );
        expect(stalledRes.errorOrNull?.code, CloudErrorCode.timeout);
        expect(
          fallbackCalls,
          0,
          reason: '${method.name} must never invoke offlineFallback',
        );
      }
    });

    test('wraps throwing isOnline, bearerTokenProvider, and offlineFallback callbacks safely', () async {
      final transport = _FakeCloudTransport((_, _, _, _) async {
        throw StateError('Transport must not be called');
      });

      // isOnline throws -> offline failure for mutation (or without fallback)
      final onlineThrowBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
        isOnline: () async => throw StateError('SECRET_CONNECTIVITY_PII'),
      );
      final onlineThrowFailure = await onlineThrowBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (_) => 1,
      );
      expect(onlineThrowFailure.errorOrNull?.code, CloudErrorCode.offline);
      expect(
        onlineThrowFailure.errorOrNull!.message,
        isNot(contains('SECRET_CONNECTIVITY_PII')),
      );
      expect(transport.callCount, 0);

      // isOnline throws on GET with offlineFallback -> runs fallback
      final onlineThrowFallback = await onlineThrowBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (_) => 1,
        offlineFallback: () => 17,
      );
      expect(onlineThrowFallback, const CloudSuccess<int>(17));
      expect(transport.callCount, 0);

      // bearerTokenProvider throws -> unauthenticated WITHOUT fallback or transport
      var fallbackInvoked = false;
      final tokenThrowBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
        bearerTokenProvider: () async =>
            throw StateError('SECRET_KEYCHAIN_TOKEN'),
      );
      final tokenThrowRes = await tokenThrowBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/auth/me'),
        parser: (_) => 1,
        offlineFallback: () {
          fallbackInvoked = true;
          return 42;
        },
      );
      expect(tokenThrowRes.errorOrNull?.code, CloudErrorCode.unauthenticated);
      expect(
        tokenThrowRes.errorOrNull!.message,
        isNot(contains('SECRET_KEYCHAIN_TOKEN')),
      );
      expect(fallbackInvoked, isFalse);
      expect(transport.callCount, 0);

      // offlineFallback throws -> sanitized typed CloudFailure
      final offlineBoundary = CloudClientBoundary(
        config: CloudConfig.offline(),
        transport: transport,
      );
      final fallbackThrowRes = await offlineBoundary.execute<int>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (_) => 1,
        offlineFallback: () => throw StateError('SECRET_CACHE_PII'),
      );
      expect(fallbackThrowRes.isFailure, isTrue);
      expect(fallbackThrowRes.errorOrNull?.code, CloudErrorCode.unknown);
      expect(
        fallbackThrowRes.errorOrNull!.message,
        isNot(contains('SECRET_CACHE_PII')),
      );
      expect(transport.callCount, 0);
    });

    test('enforces actual UTF-8 response byte length even when byteLength is understated', () async {
      // 40 4-byte emoji characters = 160 UTF-8 bytes (> 128 maxResponseBytes),
      // while reported byteLength is understated as 10.
      final multibyteBody = jsonEncode(<String, Object?>{'text': '😀' * 40});
      expect(utf8.encode(multibyteBody).length, greaterThan(128));

      var parserCalled = false;
      final transport = _FakeCloudTransport((_, _, _, _) async {
        return CloudResponse(
          statusCode: 200,
          body: multibyteBody,
          byteLength: 10,
        );
      });
      final boundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
      );

      final result = await boundary.execute<Object?>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          parserCalled = true;
          return json;
        },
      );

      expect(result.errorOrNull?.code, CloudErrorCode.serializationError);
      expect(parserCalled, isFalse);
    });

    test('enforces exact-cap and 1-byte-over-cap response limits for ASCII, multibyte UTF-8, and reported byteLength', () async {
      // Exact-cap ASCII body: {"v":"<120 x>"} => 128 UTF-8 bytes == maxResponseBytes.
      final exactAscii = '{"v":"${'x' * 120}"}';
      expect(utf8.encode(exactAscii).length, 128);
      var exactAsciiParserCalled = false;
      final exactAsciiBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: _FakeCloudTransport(
          (_, _, _, _) async =>
              CloudResponse(statusCode: 200, body: exactAscii, byteLength: 128),
        ),
      );
      final exactAsciiResult = await exactAsciiBoundary.execute<String>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          exactAsciiParserCalled = true;
          return (json! as Map<String, Object?>)['v']! as String;
        },
      );
      expect(exactAsciiResult, CloudSuccess<String>('x' * 120));
      expect(exactAsciiParserCalled, isTrue);

      // 1 byte over cap ASCII body (129 bytes) with understated byteLength.
      final overAscii = '{"v":"${'x' * 121}"}';
      expect(utf8.encode(overAscii).length, 129);
      var overAsciiParserCalled = false;
      final overAsciiBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: _FakeCloudTransport(
          (_, _, _, _) async =>
              CloudResponse(statusCode: 200, body: overAscii, byteLength: 10),
        ),
      );
      final overAsciiResult = await overAsciiBoundary.execute<Object?>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          overAsciiParserCalled = true;
          return json;
        },
      );
      expect(
        overAsciiResult.errorOrNull?.code,
        CloudErrorCode.serializationError,
      );
      expect(overAsciiParserCalled, isFalse);

      // Exact-cap multibyte UTF-8 body: {"v":"<30 emoji>"} => 8 + 30*4 = 128 bytes
      // while body.length (UTF-16 code units) is 8 + 60 = 68 <= 128.
      final exactMultibyte = '{"v":"${'😀' * 30}"}';
      expect(exactMultibyte.length, lessThan(128));
      expect(utf8.encode(exactMultibyte).length, 128);
      var exactMultiParserCalled = false;
      final exactMultiBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: _FakeCloudTransport(
          (_, _, _, _) async => CloudResponse(
            statusCode: 200,
            body: exactMultibyte,
            byteLength: 10,
          ),
        ),
      );
      final exactMultiResult = await exactMultiBoundary.execute<String>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          exactMultiParserCalled = true;
          return (json! as Map<String, Object?>)['v']! as String;
        },
      );
      expect(exactMultiResult, CloudSuccess<String>('😀' * 30));
      expect(exactMultiParserCalled, isTrue);

      // 1 byte over cap multibyte UTF-8 body: 8 + 30*4 + 1 = 129 bytes
      // while body.length is 69 <= 128 and byteLength is understated as 10.
      final overMultibyte = '{"v":"${'😀' * 30}a"}';
      expect(overMultibyte.length, lessThan(128));
      expect(utf8.encode(overMultibyte).length, 129);
      var overMultiParserCalled = false;
      final overMultiBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: _FakeCloudTransport(
          (_, _, _, _) async => CloudResponse(
            statusCode: 200,
            body: overMultibyte,
            byteLength: 10,
          ),
        ),
      );
      final overMultiResult = await overMultiBoundary.execute<Object?>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          overMultiParserCalled = true;
          return json;
        },
      );
      expect(
        overMultiResult.errorOrNull?.code,
        CloudErrorCode.serializationError,
      );
      expect(overMultiParserCalled, isFalse);

      // Reported byteLength > maxResponseBytes short-circuits without parsing.
      var reportedOverParserCalled = false;
      final reportedOverBoundary = CloudClientBoundary(
        config: remoteConfig,
        transport: _FakeCloudTransport(
          (_, _, _, _) async => CloudResponse(
            statusCode: 200,
            body: '{"ok":true}',
            byteLength: 129,
          ),
        ),
      );
      final reportedOverResult = await reportedOverBoundary.execute<Object?>(
        CloudRequest(method: CloudHttpMethod.get, path: '/v1/sync'),
        requiresAuth: false,
        parser: (json) {
          reportedOverParserCalled = true;
          return json;
        },
      );
      expect(
        reportedOverResult.errorOrNull?.code,
        CloudErrorCode.serializationError,
      );
      expect(reportedOverParserCalled, isFalse);
    });

    test('sends serialized max-depth SyncPushRequest through CloudClientBoundary while still bounding excessive depth', () async {
      // Build a SyncRecordDto payload at exact max payload depth (16):
      // root map (depth 0) -> 15 nested maps -> leaf int (depth 16).
      Map<String, Object?> maxDepthPayload = <String, Object?>{'leaf': 42};
      for (var i = 0; i < 15; i++) {
        maxDepthPayload = <String, Object?>{'n': maxDepthPayload};
      }

      final record = SyncRecordDto(
        id: EntityId.parse('550e8400-e29b-41d4-a716-446655440000'),
        collection: 'transactions',
        version: 1,
        updatedAtUtc: DateTime.utc(2026, 12, 12, 14, 30, 0),
        deleted: false,
        envelope: const SyncEnvelopeMetadata.plaintext(),
        payload: maxDepthPayload,
      );
      final pushRequest = SyncPushRequest(
        deviceId: EntityId.parse('6ba7b810-9dad-41d1-80b4-00c04fd430c8'),
        records: <SyncRecordDto>[record],
      );

      final transport = _FakeCloudTransport((_, _, _, _) async {
        return CloudResponse(
          statusCode: 200,
          body: jsonEncode(<String, Object?>{'ok': true}),
        );
      });
      final boundary = CloudClientBoundary(
        config: remoteConfig,
        transport: transport,
      );

      final result = await boundary.execute<bool>(
        CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync/push',
          body: pushRequest.toJson(),
        ),
        requiresAuth: false,
        parser: (json) => (json! as Map<String, Object?>)['ok']! as bool,
      );

      expect(result, const CloudSuccess<bool>(true));
      expect(transport.callCount, 1);
      expect(
        SyncPushRequest.fromJson(transport.lastRequest!.body),
        pushRequest,
      );

      // Abusively deeply nested transport body (depth 25) is still rejected.
      Map<String, Object?> tooDeepBody = <String, Object?>{'leaf': 1};
      for (var i = 0; i < 24; i++) {
        tooDeepBody = <String, Object?>{'n': tooDeepBody};
      }
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync/push',
          body: tooDeepBody,
        ),
        throwsFormatException,
      );
    });

    test('CloudRequest validates JSON body values and deep-freezes nested structures', () {
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync',
          body: <String, Object?>{'bad': double.nan},
        ),
        throwsFormatException,
      );
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync',
          body: <String, Object?>{'bad': double.infinity},
        ),
        throwsFormatException,
      );
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync',
          body: DateTime.utc(2026),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudRequest(
          method: CloudHttpMethod.post,
          path: '/v1/sync',
          body: <Object?, Object?>{1: 'non-string-key'},
        ),
        throwsFormatException,
      );

      final nestedList = <Object?>['a'];
      final nestedMap = <String, Object?>{'items': nestedList};
      final req = CloudRequest(
        method: CloudHttpMethod.post,
        path: '/v1/sync',
        body: nestedMap,
      );

      // Mutating caller inputs must not affect the frozen request body.
      nestedList.add('mutated');
      nestedMap['extra'] = true;

      final frozenMap = req.body! as Map<String, Object?>;
      expect(frozenMap.containsKey('extra'), isFalse);
      expect(frozenMap['items'], <Object?>['a']);
      expect(() => frozenMap['injected'] = 1, throwsUnsupportedError);
      expect(
        () => (frozenMap['items']! as List<Object?>).add('x'),
        throwsUnsupportedError,
      );
    });

    test(
      'ignores oversized Retry-After integers without overflowing or throwing',
      () async {
        for (final statusCode in const <int>[429, 503]) {
          for (final rawRetryAfter in const <String>[
            '9223372036854775807',
            '999999999999999999999999',
            '99999999999',
          ]) {
            final transport = _FakeCloudTransport((_, _, _, _) async {
              return CloudResponse(
                statusCode: statusCode,
                headers: <String, String>{'Retry-After': rawRetryAfter},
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
            );

            expect(result.isFailure, isTrue);
            expect(
              result.errorOrNull!.code,
              statusCode == 429
                  ? CloudErrorCode.rateLimited
                  : CloudErrorCode.serverUnavailable,
            );
            expect(result.errorOrNull!.statusCode, statusCode);
            expect(result.errorOrNull!.retryAfter, isNull);
          }
        }
      },
    );
  });
}
