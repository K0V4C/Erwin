import 'package:erwin/core/cloud/cloud.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  group('CloudConfig & CloudEndpointPaths', () {
    test('CloudConfig.offline() uses secret-free offline defaults', () {
      final config = CloudConfig.offline();

      expect(config.adapterMode, CloudAdapterMode.offline);
      expect(config.baseUri, isNull);
      expect(config.connectTimeout, const Duration(seconds: 10));
      expect(config.requestTimeout, const Duration(seconds: 15));
      expect(config.maxResponseBytes, 1024 * 1024);
      expect(config.endpoints, const CloudEndpointPaths.defaults());
      expect(config.endpoints.auth, '/v1/auth');
      expect(config.endpoints.sync, '/v1/sync');
      expect(config.endpoints.sharedBudgets, '/v1/shared-budgets');
      expect(config.endpoints.push, '/v1/push');
      expect(config.endpoints.marketProxy, '/v1/market-proxy');
      expect(config.endpoints.bankingProxy, '/v1/banking-proxy');
    });

    test('valid remote HTTPS CloudConfig round-trips through JSON', () {
      final config = CloudConfig(
        adapterMode: CloudAdapterMode.remote,
        baseUri: Uri.parse('https://api.example.invalid/erwin'),
        connectTimeout: const Duration(seconds: 5),
        requestTimeout: const Duration(seconds: 20),
        maxResponseBytes: 512 * 1024,
        endpoints: CloudEndpointPaths(
          auth: '/v2/auth',
          sync: '/v2/sync',
          sharedBudgets: '/v2/shared-budgets',
          push: '/v2/push',
          marketProxy: '/v2/market-proxy',
          bankingProxy: '/v2/banking-proxy',
        ),
      );

      final roundTripped = CloudConfig.fromJson(config.toJson());
      expect(roundTripped, config);
      expect(roundTripped.hashCode, config.hashCode);
    });

    test('offline CloudConfig round-trips through JSON without baseUri', () {
      final config = CloudConfig.offline();
      final json = config.toJson();

      expect(json.containsKey('baseUri'), isFalse);
      expect(CloudConfig.fromJson(json), config);
    });

    test('rejects remote mode with null baseUri', () {
      expect(
        () => CloudConfig(adapterMode: CloudAdapterMode.remote),
        throwsFormatException,
      );
    });

    test('rejects insecure or malformed baseUri values', () {
      final invalidUris = <Uri>[
        Uri.parse('http://api.example.invalid'),
        Uri.parse('file:///etc/passwd'),
        Uri.parse('javascript:alert(1)'),
        Uri.parse('https://user:pass@api.example.invalid'),
        Uri.parse('https://api.example.invalid?token=abc'),
        Uri.parse('https://api.example.invalid#frag'),
        Uri.parse('https://api.example.invalid/v1/..admin'),
        Uri(scheme: 'https', host: ''),
      ];

      for (final uri in invalidUris) {
        expect(
          () => CloudConfig(adapterMode: CloudAdapterMode.remote, baseUri: uri),
          throwsFormatException,
          reason: 'Expected $uri to be rejected',
        );
      }

      // Raw JSON baseUri strings with dot-segment or percent-encoded traversal
      // must be rejected before Uri.tryParse normalizes them away.
      for (final badBaseUri in const <String>[
        'https://api.example.invalid/v1/../admin',
        'https://api.example.invalid/v1/%2e%2e/admin',
        'https://api.example.invalid/v1/%2E%2E/admin',
      ]) {
        expect(
          () => CloudConfig.fromJson(<String, Object?>{
            'adapterMode': 'remote',
            'baseUri': badBaseUri,
            'connectTimeoutMs': 1000,
            'requestTimeoutMs': 2000,
            'maxResponseBytes': 1024,
          }),
          throwsFormatException,
          reason: 'Expected JSON baseUri "$badBaseUri" to be rejected',
        );
      }
    });

    test('rejects invalid timeouts and response size bounds', () {
      final baseUri = Uri.parse('https://api.example.invalid');

      expect(
        () => CloudConfig(
          adapterMode: CloudAdapterMode.remote,
          baseUri: baseUri,
          connectTimeout: Duration.zero,
        ),
        throwsFormatException,
      );
      expect(
        () => CloudConfig(
          adapterMode: CloudAdapterMode.remote,
          baseUri: baseUri,
          connectTimeout: const Duration(seconds: -1),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudConfig(
          adapterMode: CloudAdapterMode.remote,
          baseUri: baseUri,
          requestTimeout: const Duration(seconds: 121),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudConfig(
          adapterMode: CloudAdapterMode.remote,
          baseUri: baseUri,
          connectTimeout: const Duration(seconds: 20),
          requestTimeout: const Duration(seconds: 10),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudConfig.offline(maxResponseBytes: 0),
        throwsFormatException,
      );
      expect(
        () => CloudConfig.offline(maxResponseBytes: 10 * 1024 * 1024 + 1),
        throwsFormatException,
      );

      // Sub-millisecond durations must be rejected at construction.
      expect(
        () => CloudConfig.offline(
          connectTimeout: const Duration(microseconds: 500),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudConfig.offline(
          requestTimeout: const Duration(milliseconds: 1000, microseconds: 1),
        ),
        throwsFormatException,
      );
    });

    test('CloudConfig.fromJson rejects out-of-range duration integers before conversion', () {
      for (final badMs in const <int>[0, -5, 120001, 9007199254740991]) {
        expect(
          () => CloudConfig.fromJson(<String, Object?>{
            'adapterMode': 'offline',
            'connectTimeoutMs': badMs,
            'requestTimeoutMs': 2000,
            'maxResponseBytes': 1024,
          }),
          throwsFormatException,
          reason: 'Expected connectTimeoutMs=$badMs to be rejected',
        );
        expect(
          () => CloudConfig.fromJson(<String, Object?>{
            'adapterMode': 'offline',
            'connectTimeoutMs': 1000,
            'requestTimeoutMs': badMs,
            'maxResponseBytes': 1024,
          }),
          throwsFormatException,
          reason: 'Expected requestTimeoutMs=$badMs to be rejected',
        );
      }
    });

    test('rejects path traversal and injection in CloudEndpointPaths', () {
      const invalidPaths = <String>[
        '',
        'v1/auth',
        '/v1/../admin',
        '/v1/%2e%2e/admin',
        '/v1/%2E%2E/admin',
        '//evil.example.invalid/auth',
        '/v1/https://evil.example.invalid',
        r'/v1\admin',
        '/v1/auth?debug=1',
        '/v1/auth#frag',
        '/v1/auth\r\nX-Injected: 1',
      ];

      for (final badPath in invalidPaths) {
        expect(
          () => CloudEndpointPaths(auth: badPath),
          throwsFormatException,
          reason: 'Expected endpoint path "$badPath" to be rejected',
        );
      }
    });

    test('CloudConfig.fromJson rejects invalid types and unknown mode', () {
      expect(() => CloudConfig.fromJson('not-a-map'), throwsFormatException);
      expect(
        () => CloudConfig.fromJson(<String, Object?>{
          'adapterMode': 'azure',
          'connectTimeoutMs': 1000,
          'requestTimeoutMs': 2000,
          'maxResponseBytes': 1024,
        }),
        throwsFormatException,
      );
      expect(
        () => CloudConfig.fromJson(<String, Object?>{
          'adapterMode': 'offline',
          'connectTimeoutMs': '1000',
          'requestTimeoutMs': 2000,
          'maxResponseBytes': 1024,
        }),
        throwsFormatException,
      );
    });
  });

  group('CloudError & CloudResult', () {
    test('CloudError round-trips through JSON and classifies retryability', () {
      final error = CloudError.rateLimited(
        statusCode: 429,
        retryAfter: const Duration(seconds: 30),
        correlationId: 'corr-12345',
      );

      final roundTripped = CloudError.fromJson(error.toJson());
      expect(roundTripped, error);
      expect(roundTripped.hashCode, error.hashCode);
      expect(roundTripped.isRetryable, isTrue);

      const retryable = <CloudErrorCode>{
        CloudErrorCode.offline,
        CloudErrorCode.timeout,
        CloudErrorCode.rateLimited,
        CloudErrorCode.serverUnavailable,
      };
      for (final code in CloudErrorCode.values) {
        final instance = CloudError(code: code, message: 'Safe summary');
        expect(instance.isRetryable, retryable.contains(code));
      }
    });

    test(
      'CloudError rejects empty message, control chars, and bad correlationId',
      () {
        expect(
          () => CloudError(code: CloudErrorCode.unknown, message: '   '),
          throwsFormatException,
        );
        expect(
          () => CloudError(
            code: CloudErrorCode.unknown,
            message: 'line1\r\nline2',
          ),
          throwsFormatException,
        );
        expect(
          () => CloudError(
            code: CloudErrorCode.unknown,
            message: 'Safe',
            correlationId: 'bad\nid',
          ),
          throwsFormatException,
        );
        expect(
          () => CloudError(
            code: CloudErrorCode.unknown,
            message: 'Safe',
            correlationId: 'a' * 129,
          ),
          throwsFormatException,
        );
        expect(
          () => CloudError.fromJson(<String, Object?>{
            'code': 'nonexistent',
            'message': 'Safe',
          }),
          throwsFormatException,
        );
      },
    );

    test('CloudError enforces whole-millisecond retryAfter and pre-conversion JSON bounds', () {
      expect(
        () => CloudError.rateLimited(
          retryAfter: const Duration(microseconds: 500),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudError.rateLimited(
          retryAfter: const Duration(milliseconds: 10, microseconds: 1),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudError.rateLimited(
          retryAfter: CloudError.maxRetryAfter + const Duration(seconds: 1),
        ),
        throwsFormatException,
      );

      for (final badMs in <int>[
        -1,
        CloudError.maxRetryAfter.inMilliseconds + 1,
        9007199254740991,
      ]) {
        expect(
          () => CloudError.fromJson(<String, Object?>{
            'code': 'rateLimited',
            'message': 'Rate limit exceeded.',
            'retryAfterMs': badMs,
          }),
          throwsFormatException,
          reason: 'Expected retryAfterMs=$badMs to be rejected',
        );
      }
    });

    test('CloudResult supports exhaustive pattern matching', () {
      const CloudResult<int> ok = CloudSuccess<int>(42);
      final CloudResult<int> err = CloudFailure<int>(CloudError.offline());

      expect(ok.isSuccess, isTrue);
      expect(ok.isFailure, isFalse);
      expect(ok.valueOrNull, 42);
      expect(ok.errorOrNull, isNull);

      expect(err.isSuccess, isFalse);
      expect(err.isFailure, isTrue);
      expect(err.valueOrNull, isNull);
      expect(err.errorOrNull?.code, CloudErrorCode.offline);

      final mappedOk = switch (ok) {
        CloudSuccess<int>(value: final v) => v * 2,
        CloudFailure<int>() => -1,
      };
      final mappedErr = switch (err) {
        CloudSuccess<int>(value: final v) => v * 2,
        CloudFailure<int>(error: final e) => e.code.index,
      };

      expect(mappedOk, 84);
      expect(mappedErr, CloudErrorCode.offline.index);
    });
  });
}
