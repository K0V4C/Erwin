import 'package:erwin/core/cloud/cloud.dart';
import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final idA = EntityId.parse('550e8400-e29b-41d4-a716-446655440000');
  final idB = EntityId.parse('6ba7b810-9dad-41d1-80b4-00c04fd430c8');
  final utcTime = DateTime.utc(2026, 12, 12, 14, 30, 0);

  group('Auth DTOs', () {
    test(
      'CloudUserProfile, CloudSession, and CloudAuthSignInRequest round-trip',
      () {
        final profile = CloudUserProfile(
          userId: 'usr-01',
          email: 'user@example.invalid',
          displayName: 'Alex',
          linkedProviders: const <CloudAuthProvider>[
            CloudAuthProvider.email,
            CloudAuthProvider.oidc,
          ],
          createdAtUtc: utcTime,
        );
        expect(CloudUserProfile.fromJson(profile.toJson()), profile);

        final session = CloudSession(
          userId: 'usr-01',
          accessToken: 'secret-access-token-value',
          refreshToken: 'secret-refresh-token-value',
          expiresAtUtc: utcTime.add(const Duration(hours: 1)),
          provider: CloudAuthProvider.oidc,
        );
        expect(CloudSession.fromJson(session.toJson()), session);
        expect(session.isExpiredAt(utcTime), isFalse);
        expect(
          session.isExpiredAt(utcTime.add(const Duration(hours: 1))),
          isTrue,
        );

        final signIn = CloudAuthSignInRequest(
          provider: CloudAuthProvider.google,
          idToken: 'secret-id-token-value',
          email: 'user@example.invalid',
          redirectUri: Uri.parse(
            'https://app.example.invalid/callback?state=xyz',
          ),
        );
        expect(CloudAuthSignInRequest.fromJson(signIn.toJson()), signIn);

        // Secret redaction checks
        expect(
          session.toString(),
          isNot(contains('secret-access-token-value')),
        );
        expect(
          session.toString(),
          isNot(contains('secret-refresh-token-value')),
        );
        expect(signIn.toString(), isNot(contains('secret-id-token-value')));
        expect(signIn.toString(), isNot(contains('state=xyz')));
      },
    );

    test('rejects non-HTTPS redirectUri and timestamps without offset', () {
      expect(
        () => CloudAuthSignInRequest(
          provider: CloudAuthProvider.oidc,
          redirectUri: Uri.parse('http://app.example.invalid/callback'),
        ),
        throwsFormatException,
      );
      expect(
        () => CloudSession.fromJson(<String, Object?>{
          'userId': 'usr-01',
          'accessToken': 'tok',
          'expiresAtUtc': '2026-12-12T14:30:00',
          'provider': 'email',
        }),
        throwsFormatException,
      );
    });

    test('strictly validates RFC3339 calendar dates and clock components', () {
      for (final invalidTimestamp in const <String>[
        '2025-02-29T12:00:00Z',
        '2025-02-30T12:00:00Z',
        '2025-04-31T12:00:00Z',
        '2025-13-01T12:00:00Z',
        '2025-00-10T12:00:00Z',
        '2100-02-29T00:00:00Z',
        '2025-01-01T24:00:00Z',
        '2025-01-01T12:60:00Z',
        '2025-01-01T12:00:60Z',
      ]) {
        expect(
          () => CloudSession.fromJson(<String, Object?>{
            'userId': 'usr-01',
            'accessToken': 'tok',
            'expiresAtUtc': invalidTimestamp,
            'provider': 'email',
          }),
          throwsFormatException,
          reason: 'Expected impossible timestamp "$invalidTimestamp" to fail',
        );
      }

      // Valid leap day and explicit non-Z offset must parse accurately.
      final leapSession = CloudSession.fromJson(<String, Object?>{
        'userId': 'usr-01',
        'accessToken': 'tok',
        'expiresAtUtc': '2024-02-29T23:30:00+02:00',
        'provider': 'email',
      });
      expect(leapSession.expiresAtUtc, DateTime.utc(2024, 2, 29, 21, 30, 0));

      final centuryLeapSession = CloudSession.fromJson(<String, Object?>{
        'userId': 'usr-01',
        'accessToken': 'tok',
        'expiresAtUtc': '2000-02-29T00:15:00-05:00',
        'provider': 'email',
      });
      expect(
        centuryLeapSession.expiresAtUtc,
        DateTime.utc(2000, 2, 29, 5, 15, 0),
      );
    });

    test('enforces 4-digit UTC year parity across reader, writer, and DTO constructors', () {
      // Offset normalization crossing into extended year +010000 or negative year -000001
      // must be rejected on read so accepted values always round-trip cleanly.
      for (final boundaryCrossingTimestamp in const <String>[
        '9999-12-31T23:30:00-01:00',
        '0000-01-01T00:30:00+01:00',
      ]) {
        expect(
          () => CloudSession.fromJson(<String, Object?>{
            'userId': 'usr-01',
            'accessToken': 'tok',
            'expiresAtUtc': boundaryCrossingTimestamp,
            'provider': 'email',
          }),
          throwsFormatException,
          reason:
              'Expected UTC year-boundary crossing "$boundaryCrossingTimestamp" to fail',
        );
      }

      // Directly constructed extended-year and negative-year DateTimes must be
      // rejected immediately at DTO construction.
      for (final outOfRangeDate in <DateTime>[
        DateTime.utc(10000, 1, 1),
        DateTime.utc(-1, 12, 31, 23, 30),
      ]) {
        expect(
          () => CloudSession(
            userId: 'usr-01',
            accessToken: 'tok',
            expiresAtUtc: outOfRangeDate,
            provider: CloudAuthProvider.email,
          ),
          throwsFormatException,
        );
        expect(
          () => CloudUserProfile(
            userId: 'usr-01',
            linkedProviders: const <CloudAuthProvider>[CloudAuthProvider.email],
            createdAtUtc: outOfRangeDate,
          ),
          throwsFormatException,
        );
        expect(
          () => SyncRecordDto(
            id: idA,
            collection: 'transactions',
            version: 1,
            updatedAtUtc: outOfRangeDate,
            deleted: false,
            envelope: const SyncEnvelopeMetadata.plaintext(),
            payload: const <String, Object?>{'k': 'v'},
          ),
          throwsFormatException,
        );
        expect(
          () => PushRegistrationReceiptDto(
            registrationId: 'reg-1',
            registeredAtUtc: utcTime,
            expiresAtUtc: outOfRangeDate,
          ),
          throwsFormatException,
        );
        expect(
          () => OpenBankingConnectionDto(
            connectionId: idA,
            institutionId: 'bank-1',
            institutionName: 'Bank',
            countryCode: 'RS',
            consentStatus: OpenBankingConsentStatus.active,
            syncStatus: OpenBankingSyncStatus.ok,
            lastSyncedAtUtc: outOfRangeDate,
          ),
          throwsFormatException,
        );
      }

      // Valid 4-digit UTC boundary timestamps round-trip cleanly.
      for (final validBoundary in const <String>[
        '0000-01-01T00:00:00Z',
        '9999-12-31T23:59:59Z',
      ]) {
        final parsed = CloudSession.fromJson(<String, Object?>{
          'userId': 'usr-01',
          'accessToken': 'tok',
          'expiresAtUtc': validBoundary,
          'provider': 'email',
        });
        expect(CloudSession.fromJson(parsed.toJson()), parsed);
      }
    });

    test('allows opaque query parameters containing dot sequences in HTTPS URIs while blocking path traversal', () {
      final signIn = CloudAuthSignInRequest(
        provider: CloudAuthProvider.oidc,
        redirectUri: Uri.parse(
          'https://app.example.invalid/callback?state=v1..opaque%2etoken',
        ),
      );
      expect(CloudAuthSignInRequest.fromJson(signIn.toJson()), signIn);

      final linkAttempt = OpenBankingLinkAttemptDto(
        attemptId: idA,
        connectionId: idB,
        authorizationUri: Uri.parse(
          'https://auth.bank.example.invalid/authorize?state=abc..def&next=%2e%2e',
        ),
        expiresAtUtc: utcTime.add(const Duration(minutes: 10)),
      );
      expect(
        OpenBankingLinkAttemptDto.fromJson(linkAttempt.toJson()),
        linkAttempt,
      );

      // Path traversal must still be rejected even when query is allowed.
      for (final badUri in const <String>[
        'https://auth.bank.example.invalid/authorize/../admin?state=ok',
        'https://auth.bank.example.invalid/authorize/%2e%2e/admin?state=ok',
        r'https://auth.bank.example.invalid/authorize\admin?state=ok',
      ]) {
        expect(
          () => OpenBankingLinkAttemptDto.fromJson(<String, Object?>{
            'attemptId': idA.value,
            'connectionId': idB.value,
            'authorizationUri': badUri,
            'expiresAtUtc': '2026-12-12T14:40:00Z',
          }),
          throwsFormatException,
          reason: 'Expected traversal URI "$badUri" to be rejected',
        );
      }
    });
  });

  group('Sync DTOs', () {
    test('SyncEnvelopeMetadata, SyncRecordDto, SyncConflictDto, Push & Pull round-trip', () {
      final encryptedEnvelope = SyncEnvelopeMetadata(
        encVersion: 1,
        algId: 'xchacha20-poly1305',
        keyId: 'key-epoch-1',
        nonce: 'base64-nonce',
      );
      expect(
        SyncEnvelopeMetadata.fromJson(encryptedEnvelope.toJson()),
        encryptedEnvelope,
      );

      final record = SyncRecordDto(
        id: idA,
        collection: 'transactions',
        version: 3,
        updatedAtUtc: utcTime,
        deleted: false,
        envelope: const SyncEnvelopeMetadata.plaintext(),
        payload: <String, Object?>{
          'amountMinor': 1250,
          'tags': <Object?>['groceries', 'home'],
          'meta': <String, Object?>{'flagged': false},
        },
      );
      expect(SyncRecordDto.fromJson(record.toJson()), record);
      expect(() => record.payload['injected'] = true, throwsUnsupportedError);

      final conflict = SyncConflictDto(
        recordId: idA,
        collection: 'transactions',
        clientVersion: 2,
        serverVersion: 3,
        serverRecord: record,
      );
      final pushReq = SyncPushRequest(
        deviceId: idB,
        records: <SyncRecordDto>[record],
      );
      final pushRes = SyncPushResponse(
        acceptedIds: <EntityId>[idA],
        conflicts: <SyncConflictDto>[conflict],
        serverCursor: 'cur-100',
      );
      final pullReq = SyncPullRequest(cursor: 'cur-100', limit: 250);
      final pullRes = SyncPullResponse(
        records: <SyncRecordDto>[record],
        nextCursor: 'cur-200',
        hasMore: true,
      );

      expect(SyncPushRequest.fromJson(pushReq.toJson()), pushReq);
      expect(SyncPushResponse.fromJson(pushRes.toJson()), pushRes);
      expect(SyncPullRequest.fromJson(pullReq.toJson()), pullReq);
      expect(SyncPullResponse.fromJson(pullRes.toJson()), pullRes);
    });

    test('enforces SyncEnvelopeMetadata anti-downgrade and payload bounds', () {
      expect(
        () => SyncEnvelopeMetadata(encVersion: 0, algId: 'aes-256-gcm'),
        throwsFormatException,
      );
      expect(
        () => SyncEnvelopeMetadata(
          encVersion: 0,
          algId: 'none',
          keyId: 'unexpected',
        ),
        throwsFormatException,
      );
      expect(
        () => SyncEnvelopeMetadata(encVersion: 1, algId: 'none', keyId: 'k1'),
        throwsFormatException,
      );
      expect(
        () => SyncEnvelopeMetadata(
          encVersion: 1,
          algId: 'xchacha20-poly1305',
          keyId: '  ',
        ),
        throwsFormatException,
      );

      // Invalid collection name
      expect(
        () => SyncRecordDto(
          id: idA,
          collection: 'Transactions-Bad',
          version: 1,
          updatedAtUtc: utcTime,
          deleted: false,
          envelope: const SyncEnvelopeMetadata.plaintext(),
          payload: const <String, Object?>{},
        ),
        throwsFormatException,
      );

      // Non-finite double in payload
      expect(
        () => SyncRecordDto(
          id: idA,
          collection: 'accounts',
          version: 1,
          updatedAtUtc: utcTime,
          deleted: false,
          envelope: const SyncEnvelopeMetadata.plaintext(),
          payload: <String, Object?>{'bad': double.nan},
        ),
        throwsFormatException,
      );

      // Overly deep payload (> 16 levels)
      Map<String, Object?> deep = <String, Object?>{'leaf': 1};
      for (var i = 0; i < 17; i++) {
        deep = <String, Object?>{'next': deep};
      }
      expect(
        () => SyncRecordDto(
          id: idA,
          collection: 'accounts',
          version: 1,
          updatedAtUtc: utcTime,
          deleted: false,
          envelope: const SyncEnvelopeMetadata.plaintext(),
          payload: deep,
        ),
        throwsFormatException,
      );

      // Pull limit out of bounds
      expect(() => SyncPullRequest(limit: 0), throwsFormatException);
      expect(() => SyncPullRequest(limit: 501), throwsFormatException);
    });
  });

  group('Shared Budget & Push DTOs', () {
    test('SharedBudgetDto and SharedBudgetContributionDto round-trip with exact Money', () {
      final member = SharedBudgetMemberDto(
        userId: 'usr-1',
        role: SharedBudgetRole.owner,
        displayName: 'Ana',
        joinedAtUtc: utcTime,
      );
      final budget = SharedBudgetDto(
        id: idA,
        name: 'Household',
        limit: const Money(minorUnits: 50000, currency: CurrencyCode.eur),
        epoch: 2,
        members: <SharedBudgetMemberDto>[member],
        updatedAtUtc: utcTime,
      );
      final contribution = SharedBudgetContributionDto(
        id: idB,
        budgetId: idA,
        contributorUserId: 'usr-1',
        amount: const Money(minorUnits: 12345, currency: CurrencyCode.eur),
        occurredOn: LocalDate(2026, 12, 12),
        note: 'Weekly market',
        createdAtUtc: utcTime,
      );

      expect(SharedBudgetDto.fromJson(budget.toJson()), budget);
      expect(
        SharedBudgetContributionDto.fromJson(contribution.toJson()),
        contribution,
      );
    });

    test(
      'rejects unknown SharedBudgetRole and floating-point Money minorUnits',
      () {
        expect(
          () => SharedBudgetMemberDto.fromJson(<String, Object?>{
            'userId': 'usr-1',
            'role': 'superadmin',
            'joinedAtUtc': '2026-12-12T14:30:00Z',
          }),
          throwsFormatException,
        );
        expect(
          () => SharedBudgetDto.fromJson(<String, Object?>{
            'id': idA.value,
            'name': 'Household',
            'limit': <String, Object?>{'minorUnits': 12.34, 'currency': 'EUR'},
            'epoch': 1,
            'members': const <Object?>[],
            'updatedAtUtc': '2026-12-12T14:30:00Z',
          }),
          throwsFormatException,
        );
      },
    );

    test('enforces cross-platform JS safe integer bounds on Money JSON read and write', () {
      const maxSafe = 9007199254740991;
      const minSafe = -9007199254740991;

      final maxBudget = SharedBudgetDto(
        id: idA,
        name: 'Max Safe',
        limit: const Money(minorUnits: maxSafe, currency: CurrencyCode.eur),
        epoch: 1,
        members: const <SharedBudgetMemberDto>[],
        updatedAtUtc: utcTime,
      );
      expect(SharedBudgetDto.fromJson(maxBudget.toJson()), maxBudget);

      final minTx = OpenBankingTransactionDto(
        externalTransactionId: 'ext-min',
        accountId: idA,
        amount: const Money(minorUnits: minSafe, currency: CurrencyCode.eur),
        bookedOn: LocalDate(2026, 12, 11),
        description: 'Boundary',
        pending: false,
      );
      expect(OpenBankingTransactionDto.fromJson(minTx.toJson()), minTx);

      // Values outside ±(2^53 - 1) must be rejected on both write and read.
      final tooLargeBudget = SharedBudgetDto(
        id: idA,
        name: 'Overflow',
        limit: const Money(minorUnits: maxSafe + 1, currency: CurrencyCode.eur),
        epoch: 1,
        members: const <SharedBudgetMemberDto>[],
        updatedAtUtc: utcTime,
      );
      expect(() => tooLargeBudget.toJson(), throwsFormatException);

      final tooSmallTx = OpenBankingTransactionDto(
        externalTransactionId: 'ext-underflow',
        accountId: idA,
        amount: const Money(
          minorUnits: minSafe - 1,
          currency: CurrencyCode.eur,
        ),
        bookedOn: LocalDate(2026, 12, 11),
        description: 'Underflow',
        pending: false,
      );
      expect(() => tooSmallTx.toJson(), throwsFormatException);

      for (final outOfRange in const <int>[maxSafe + 1, minSafe - 1]) {
        expect(
          () => SharedBudgetDto.fromJson(<String, Object?>{
            'id': idA.value,
            'name': 'Household',
            'limit': <String, Object?>{
              'minorUnits': outOfRange,
              'currency': 'EUR',
            },
            'epoch': 1,
            'members': const <Object?>[],
            'updatedAtUtc': '2026-12-12T14:30:00Z',
          }),
          throwsFormatException,
          reason: 'Expected minorUnits=$outOfRange to be rejected',
        );
      }
    });

    test('PushDeviceRegistrationDto round-trips and redacts pushToken', () {
      final reg = PushDeviceRegistrationDto(
        deviceId: idA,
        platform: PushPlatform.ios,
        pushToken: 'secret-apns-device-token',
        locale: 'en-US',
        subscribedTopics: const <String>['budget_alerts'],
      );
      final receipt = PushRegistrationReceiptDto(
        registrationId: 'reg-1',
        registeredAtUtc: utcTime,
        expiresAtUtc: utcTime.add(const Duration(days: 30)),
      );

      expect(PushDeviceRegistrationDto.fromJson(reg.toJson()), reg);
      expect(PushRegistrationReceiptDto.fromJson(receipt.toJson()), receipt);
      expect(reg.toString(), isNot(contains('secret-apns-device-token')));
    });
  });

  group('Market & Open Banking Proxy DTOs', () {
    test('MarketQuoteDto round-trips and computes staleness boundaries', () {
      final quote = MarketQuoteDto(
        symbol: 'BTC-EUR',
        assetClass: MarketAssetClass.crypto,
        priceDecimal: '94250.12345678',
        quoteCurrency: CurrencyCode.eur,
        asOfUtc: utcTime,
        sourceName: 'public-feed',
      );
      final batch = MarketQuoteBatchResponse(
        quotes: <MarketQuoteDto>[quote],
        fetchedAtUtc: utcTime.add(const Duration(seconds: 5)),
        unavailableSymbols: const <String>['UNKNOWN'],
      );

      expect(MarketQuoteBatchResponse.fromJson(batch.toJson()), batch);
      expect(
        quote.isStaleAt(
          utcTime.add(const Duration(minutes: 5)),
          maxAge: const Duration(minutes: 5),
        ),
        isFalse,
      );
      expect(
        quote.isStaleAt(
          utcTime.add(const Duration(minutes: 5, seconds: 1)),
          maxAge: const Duration(minutes: 5),
        ),
        isTrue,
      );
    });

    test('MarketQuoteDto rejects negative or malformed priceDecimal and invalid symbol', () {
      expect(
        () => MarketQuoteDto(
          symbol: 'BTC',
          assetClass: MarketAssetClass.crypto,
          priceDecimal: '-10.50',
          quoteCurrency: CurrencyCode.usd,
          asOfUtc: utcTime,
          sourceName: 'feed',
        ),
        throwsFormatException,
      );
      expect(
        () => MarketQuoteDto(
          symbol: 'btc_lower',
          assetClass: MarketAssetClass.crypto,
          priceDecimal: '10.50',
          quoteCurrency: CurrencyCode.usd,
          asOfUtc: utcTime,
          sourceName: 'feed',
        ),
        throwsFormatException,
      );
    });

    test(
      'Open Banking DTOs round-trip and enforce HTTPS + countryCode invariants',
      () {
        final linkAttempt = OpenBankingLinkAttemptDto(
          attemptId: idA,
          connectionId: idB,
          authorizationUri: Uri.parse(
            'https://auth.bank.example.invalid/authorize?state=secret-state',
          ),
          expiresAtUtc: utcTime.add(const Duration(minutes: 10)),
        );
        final connection = OpenBankingConnectionDto(
          connectionId: idB,
          institutionId: 'bank-rs-01',
          institutionName: 'Example Bank',
          countryCode: 'RS',
          consentStatus: OpenBankingConsentStatus.active,
          syncStatus: OpenBankingSyncStatus.ok,
          lastSyncedAtUtc: utcTime,
        );
        final account = OpenBankingAccountDto(
          accountId: idA,
          connectionId: idB,
          displayName: 'Checking',
          maskedIban: 'RS35****1234',
          balance: const Money(minorUnits: 250000, currency: CurrencyCode.rsd),
          asOfUtc: utcTime,
        );
        final tx = OpenBankingTransactionDto(
          externalTransactionId: 'ext-tx-1',
          accountId: idA,
          amount: const Money(minorUnits: -4500, currency: CurrencyCode.rsd),
          bookedOn: LocalDate(2026, 12, 11),
          description: 'Supermarket',
          counterpartyName: 'Market Co',
          pending: false,
        );
        final syncResult = OpenBankingSyncResultDto(
          connectionId: idB,
          syncStatus: OpenBankingSyncStatus.ok,
          transactions: <OpenBankingTransactionDto>[tx],
          syncedAtUtc: utcTime,
        );

        expect(
          OpenBankingLinkAttemptDto.fromJson(linkAttempt.toJson()),
          linkAttempt,
        );
        expect(linkAttempt.toString(), isNot(contains('secret-state')));
        expect(
          OpenBankingConnectionDto.fromJson(connection.toJson()),
          connection,
        );
        expect(OpenBankingAccountDto.fromJson(account.toJson()), account);
        expect(
          OpenBankingSyncResultDto.fromJson(syncResult.toJson()),
          syncResult,
        );

        expect(
          () => OpenBankingLinkAttemptDto(
            attemptId: idA,
            connectionId: idB,
            authorizationUri: Uri.parse(
              'http://auth.bank.example.invalid/auth',
            ),
            expiresAtUtc: utcTime,
          ),
          throwsFormatException,
        );
        expect(
          () => OpenBankingConnectionDto(
            connectionId: idB,
            institutionId: 'bank-1',
            institutionName: 'Bank',
            countryCode: 'rs',
            consentStatus: OpenBankingConsentStatus.active,
            syncStatus: OpenBankingSyncStatus.idle,
          ),
          throwsFormatException,
        );
      },
    );
  });
}
