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
