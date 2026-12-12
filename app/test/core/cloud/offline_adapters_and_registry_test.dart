import 'package:erwin/core/cloud/cloud.dart';
import 'package:erwin/core/domain/domain.dart';
import 'package:flutter_test/flutter_test.dart';

final class _StubRemoteAuthService implements CloudAuthService {
  static const _fallback = OfflineCloudAuthService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<CloudSession?>> currentSession() =>
      _fallback.currentSession();

  @override
  Future<CloudResult<CloudSession>> signIn(CloudAuthSignInRequest request) =>
      _fallback.signIn(request);

  @override
  Future<CloudResult<CloudSession>> refreshSession({
    required String refreshToken,
  }) => _fallback.refreshSession(refreshToken: refreshToken);

  @override
  Future<CloudResult<CloudUserProfile>> fetchProfile() =>
      _fallback.fetchProfile();

  @override
  Future<CloudResult<void>> signOut() => _fallback.signOut();

  @override
  Future<CloudResult<void>> deleteAccount() => _fallback.deleteAccount();
}

final class _StubRemoteSyncService implements CloudSyncService {
  static const _fallback = OfflineCloudSyncService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<SyncPushResponse>> push(SyncPushRequest request) =>
      _fallback.push(request);

  @override
  Future<CloudResult<SyncPullResponse>> pull(SyncPullRequest request) =>
      _fallback.pull(request);
}

final class _StubRemoteSharedBudgetService implements CloudSharedBudgetService {
  static const _fallback = OfflineCloudSharedBudgetService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<List<SharedBudgetDto>>> listBudgets() =>
      _fallback.listBudgets();

  @override
  Future<CloudResult<SharedBudgetDto>> createBudget({
    required String name,
    required Money limit,
  }) => _fallback.createBudget(name: name, limit: limit);

  @override
  Future<CloudResult<List<SharedBudgetContributionDto>>> listContributions({
    required EntityId budgetId,
  }) => _fallback.listContributions(budgetId: budgetId);

  @override
  Future<CloudResult<SharedBudgetContributionDto>> addContribution(
    SharedBudgetContributionDto contribution,
  ) => _fallback.addContribution(contribution);

  @override
  Future<CloudResult<void>> removeMember({
    required EntityId budgetId,
    required String memberUserId,
  }) => _fallback.removeMember(budgetId: budgetId, memberUserId: memberUserId);
}

final class _StubRemotePushService implements CloudPushService {
  static const _fallback = OfflineCloudPushService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<PushRegistrationReceiptDto>> registerDevice(
    PushDeviceRegistrationDto registration,
  ) => _fallback.registerDevice(registration);

  @override
  Future<CloudResult<void>> unregisterDevice({required EntityId deviceId}) =>
      _fallback.unregisterDevice(deviceId: deviceId);
}

final class _StubRemoteMarketProxyService implements CloudMarketProxyService {
  static const _fallback = OfflineCloudMarketProxyService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<MarketQuoteBatchResponse>> fetchQuotes({
    required List<String> symbols,
    required CurrencyCode quoteCurrency,
  }) => _fallback.fetchQuotes(symbols: symbols, quoteCurrency: quoteCurrency);
}

final class _StubRemoteBankingProxyService implements CloudBankingProxyService {
  static const _fallback = OfflineCloudBankingProxyService();

  @override
  bool get isAvailable => true;

  @override
  Future<CloudResult<List<OpenBankingConnectionDto>>> listConnections() =>
      _fallback.listConnections();

  @override
  Future<CloudResult<OpenBankingLinkAttemptDto>> startLinkAttempt({
    required String institutionId,
    required String countryCode,
  }) => _fallback.startLinkAttempt(
    institutionId: institutionId,
    countryCode: countryCode,
  );

  @override
  Future<CloudResult<OpenBankingConnectionDto>> getConnectionStatus({
    required EntityId connectionId,
  }) => _fallback.getConnectionStatus(connectionId: connectionId);

  @override
  Future<CloudResult<List<OpenBankingAccountDto>>> listAccounts({
    required EntityId connectionId,
  }) => _fallback.listAccounts(connectionId: connectionId);

  @override
  Future<CloudResult<OpenBankingSyncResultDto>> syncTransactions({
    required EntityId connectionId,
    LocalDate? since,
  }) => _fallback.syncTransactions(connectionId: connectionId, since: since);

  @override
  Future<CloudResult<void>> disconnectConnection({
    required EntityId connectionId,
  }) => _fallback.disconnectConnection(connectionId: connectionId);
}

CloudServiceBundle _buildStubRemoteBundle(CloudConfig _) => CloudServiceBundle(
  auth: _StubRemoteAuthService(),
  sync: _StubRemoteSyncService(),
  sharedBudgets: _StubRemoteSharedBudgetService(),
  push: _StubRemotePushService(),
  marketProxy: _StubRemoteMarketProxyService(),
  bankingProxy: _StubRemoteBankingProxyService(),
);

void main() {
  final idA = EntityId.parse('550e8400-e29b-41d4-a716-446655440000');
  final idB = EntityId.parse('6ba7b810-9dad-41d1-80b4-00c04fd430c8');
  final fixedClock = DateTime.utc(2026, 12, 12, 15, 0, 0);

  group('OfflineCloud* adapters', () {
    test('all offline adapters report isAvailable == false and honor read-vs-mutation split', () async {
      final bundle = CloudServiceBundle.offline(clock: () => fixedClock);

      // Auth
      expect(bundle.auth.isAvailable, isFalse);
      expect(
        await bundle.auth.currentSession(),
        const CloudSuccess<CloudSession?>(null),
      );
      expect((await bundle.auth.signOut()).isSuccess, isTrue);
      expect(
        (await bundle.auth.signIn(
          CloudAuthSignInRequest(provider: CloudAuthProvider.email),
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.auth.refreshSession(refreshToken: 'tok'))
            .errorOrNull
            ?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.auth.fetchProfile()).errorOrNull?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.auth.deleteAccount()).errorOrNull?.code,
        CloudErrorCode.offline,
      );

      // Sync
      expect(bundle.sync.isAvailable, isFalse);
      final pullRes = await bundle.sync.pull(SyncPullRequest(cursor: 'c1'));
      expect(
        pullRes,
        CloudSuccess<SyncPullResponse>(
          SyncPullResponse(
            records: const <SyncRecordDto>[],
            nextCursor: 'c1',
            hasMore: false,
          ),
        ),
      );
      expect(
        (await bundle.sync.push(
          SyncPushRequest(deviceId: idA, records: const <SyncRecordDto>[]),
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );

      // Shared Budgets
      expect(bundle.sharedBudgets.isAvailable, isFalse);
      expect((await bundle.sharedBudgets.listBudgets()).valueOrNull, isEmpty);
      expect(
        (await bundle.sharedBudgets.listContributions(budgetId: idA))
            .valueOrNull,
        isEmpty,
      );
      expect(
        (await bundle.sharedBudgets.createBudget(
          name: 'Home',
          limit: const Money(minorUnits: 10000, currency: CurrencyCode.eur),
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.sharedBudgets.addContribution(
          SharedBudgetContributionDto(
            id: idB,
            budgetId: idA,
            contributorUserId: 'usr-1',
            amount: const Money(minorUnits: 1000, currency: CurrencyCode.eur),
            occurredOn: LocalDate(2026, 12, 12),
            createdAtUtc: fixedClock,
          ),
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.sharedBudgets.removeMember(
          budgetId: idA,
          memberUserId: 'usr-2',
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );

      // Push
      expect(bundle.push.isAvailable, isFalse);
      expect(
        (await bundle.push.unregisterDevice(deviceId: idA)).isSuccess,
        isTrue,
      );
      expect(
        (await bundle.push.registerDevice(
          PushDeviceRegistrationDto(
            deviceId: idA,
            platform: PushPlatform.android,
            pushToken: 'tok-123',
            locale: 'en-US',
            subscribedTopics: const <String>['alerts'],
          ),
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );

      // Market Proxy
      expect(bundle.marketProxy.isAvailable, isFalse);
      final quoteRes = await bundle.marketProxy.fetchQuotes(
        symbols: const <String>['AAPL', 'BTC'],
        quoteCurrency: CurrencyCode.usd,
      );
      expect(
        quoteRes,
        CloudSuccess<MarketQuoteBatchResponse>(
          MarketQuoteBatchResponse(
            quotes: const <MarketQuoteDto>[],
            fetchedAtUtc: fixedClock,
            unavailableSymbols: const <String>['AAPL', 'BTC'],
          ),
        ),
      );

      // Open Banking Proxy
      expect(bundle.bankingProxy.isAvailable, isFalse);
      expect(
        (await bundle.bankingProxy.listConnections()).valueOrNull,
        isEmpty,
      );
      expect(
        (await bundle.bankingProxy.listAccounts(connectionId: idA)).valueOrNull,
        isEmpty,
      );
      expect(
        (await bundle.bankingProxy.disconnectConnection(connectionId: idA))
            .isSuccess,
        isTrue,
      );
      expect(
        (await bundle.bankingProxy.startLinkAttempt(
          institutionId: 'bank-1',
          countryCode: 'RS',
        )).errorOrNull?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.bankingProxy.getConnectionStatus(connectionId: idA))
            .errorOrNull
            ?.code,
        CloudErrorCode.offline,
      );
      expect(
        (await bundle.bankingProxy.syncTransactions(connectionId: idA))
            .errorOrNull
            ?.code,
        CloudErrorCode.offline,
      );
    });
  });

  group('CloudServiceRegistry', () {
    final remoteConfig = CloudConfig(
      adapterMode: CloudAdapterMode.remote,
      baseUri: Uri.parse('https://api.example.invalid'),
    );

    test(
      'starts offline, switches to remote bundle, and switches back cleanly',
      () {
        final registry = CloudServiceRegistry();
        expect(registry.activeMode, CloudAdapterMode.offline);
        expect(registry.isRemoteActive, isFalse);
        expect(registry.auth.isAvailable, isFalse);

        final switched = registry.configure(
          remoteConfig,
          remoteBundleFactory: _buildStubRemoteBundle,
        );
        expect(
          switched,
          const CloudSuccess<CloudAdapterMode>(CloudAdapterMode.remote),
        );
        expect(registry.isRemoteActive, isTrue);
        expect(registry.auth.isAvailable, isTrue);
        expect(registry.sync.isAvailable, isTrue);
        expect(registry.sharedBudgets.isAvailable, isTrue);
        expect(registry.push.isAvailable, isTrue);
        expect(registry.marketProxy.isAvailable, isTrue);
        expect(registry.bankingProxy.isAvailable, isTrue);

        final backOffline = registry.configure(CloudConfig.offline());
        expect(
          backOffline,
          const CloudSuccess<CloudAdapterMode>(CloudAdapterMode.offline),
        );
        expect(registry.isRemoteActive, isFalse);
        expect(registry.auth.isAvailable, isFalse);

        // Re-enabling remote uses previously registered factory
        expect(registry.configure(remoteConfig).isSuccess, isTrue);
        expect(registry.isRemoteActive, isTrue);

        registry.resetToOffline();
        expect(registry.activeMode, CloudAdapterMode.offline);
        expect(registry.isRemoteActive, isFalse);
        expect(registry.sync.isAvailable, isFalse);
      },
    );

    test(
      'falls back safely to offline when remote factory is missing or throws',
      () {
        final registry = CloudServiceRegistry();

        final missingFactory = registry.configure(remoteConfig);
        expect(
          missingFactory.errorOrNull?.code,
          CloudErrorCode.configurationError,
        );
        expect(registry.activeMode, CloudAdapterMode.offline);
        expect(registry.isRemoteActive, isFalse);
        expect(registry.auth.isAvailable, isFalse);

        final throwingFactory = registry.configure(
          remoteConfig,
          remoteBundleFactory: (_) => throw StateError('init failure'),
        );
        expect(
          throwingFactory.errorOrNull?.code,
          CloudErrorCode.configurationError,
        );
        expect(registry.activeMode, CloudAdapterMode.offline);
        expect(registry.isRemoteActive, isFalse);
        expect(registry.auth.isAvailable, isFalse);
      },
    );
  });
}
