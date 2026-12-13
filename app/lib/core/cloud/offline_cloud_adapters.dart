import '../domain/domain.dart';
import 'cloud_auth_service.dart';
import 'cloud_error.dart';
import 'cloud_proxy_services.dart';
import 'cloud_push_service.dart';
import 'cloud_shared_budget_service.dart';
import 'cloud_sync_service.dart';

/// Offline/noop [CloudAuthService] allowing Erwin to boot and run locally
/// without a remote auth backend.
final class OfflineCloudAuthService implements CloudAuthService {
  const OfflineCloudAuthService();

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<CloudSession?>> currentSession() async =>
      const CloudSuccess<CloudSession?>(null);

  @override
  Future<CloudResult<CloudSession>> signIn(
    CloudAuthSignInRequest request,
  ) async => CloudFailure<CloudSession>(
    CloudError.offline('Cloud sign-in is unavailable in offline mode.'),
  );

  @override
  Future<CloudResult<CloudSession>> refreshSession({
    required String refreshToken,
  }) async => CloudFailure<CloudSession>(
    CloudError.offline('Session refresh is unavailable in offline mode.'),
  );

  @override
  Future<CloudResult<CloudUserProfile>> fetchProfile() async =>
      CloudFailure<CloudUserProfile>(
        CloudError.offline('Cloud profile is unavailable in offline mode.'),
      );

  @override
  Future<CloudResult<void>> signOut() async => const CloudSuccess<void>(null);

  @override
  Future<CloudResult<void>> deleteAccount() async => CloudFailure<void>(
    CloudError.offline('Account deletion is unavailable in offline mode.'),
  );
}

/// Offline/noop [CloudSyncService] returning empty pull deltas and failing
/// remote pushes honestly.
final class OfflineCloudSyncService implements CloudSyncService {
  const OfflineCloudSyncService();

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<SyncPushResponse>> push(SyncPushRequest request) async =>
      CloudFailure<SyncPushResponse>(
        CloudError.offline('Cloud sync push is unavailable in offline mode.'),
      );

  @override
  Future<CloudResult<SyncPullResponse>> pull(SyncPullRequest request) async =>
      CloudSuccess<SyncPullResponse>(
        SyncPullResponse(
          records: const <SyncRecordDto>[],
          nextCursor: request.cursor,
          hasMore: false,
        ),
      );
}

/// Offline/noop [CloudSharedBudgetService] returning empty lists for reads and
/// failing remote mutations honestly.
final class OfflineCloudSharedBudgetService
    implements CloudSharedBudgetService {
  const OfflineCloudSharedBudgetService();

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<List<SharedBudgetDto>>> listBudgets() async =>
      const CloudSuccess<List<SharedBudgetDto>>(<SharedBudgetDto>[]);

  @override
  Future<CloudResult<SharedBudgetDto>> createBudget({
    required String name,
    required Money limit,
  }) async => CloudFailure<SharedBudgetDto>(
    CloudError.offline(
      'Creating shared budgets is unavailable in offline mode.',
    ),
  );

  @override
  Future<CloudResult<List<SharedBudgetContributionDto>>> listContributions({
    required EntityId budgetId,
  }) async => const CloudSuccess<List<SharedBudgetContributionDto>>(
    <SharedBudgetContributionDto>[],
  );

  @override
  Future<CloudResult<SharedBudgetContributionDto>> addContribution(
    SharedBudgetContributionDto contribution,
  ) async => CloudFailure<SharedBudgetContributionDto>(
    CloudError.offline(
      'Adding shared budget contributions is unavailable in offline mode.',
    ),
  );

  @override
  Future<CloudResult<void>> removeMember({
    required EntityId budgetId,
    required String memberUserId,
  }) async => CloudFailure<void>(
    CloudError.offline(
      'Removing shared budget members is unavailable in offline mode.',
    ),
  );
}

/// Offline/noop [CloudPushService] failing device registration honestly while
/// allowing idempotent unregistration.
final class OfflineCloudPushService implements CloudPushService {
  const OfflineCloudPushService();

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<PushRegistrationReceiptDto>> registerDevice(
    PushDeviceRegistrationDto registration,
  ) async => CloudFailure<PushRegistrationReceiptDto>(
    CloudError.offline(
      'Push notification registration is unavailable in offline mode.',
    ),
  );

  @override
  Future<CloudResult<void>> unregisterDevice({
    required EntityId deviceId,
  }) async => const CloudSuccess<void>(null);
}

/// Offline/noop [CloudMarketProxyService] returning an empty quote batch with
/// all requested symbols marked unavailable.
final class OfflineCloudMarketProxyService implements CloudMarketProxyService {
  const OfflineCloudMarketProxyService({this.clock});

  final DateTime Function()? clock;

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<MarketQuoteBatchResponse>> fetchQuotes({
    required List<String> symbols,
    required CurrencyCode quoteCurrency,
  }) async {
    final nowUtc = (clock?.call() ?? DateTime.now()).toUtc();
    final unavailable = symbols
        .where((symbol) => symbol.trim().isNotEmpty)
        .toList();
    return CloudSuccess<MarketQuoteBatchResponse>(
      MarketQuoteBatchResponse(
        quotes: const <MarketQuoteDto>[],
        fetchedAtUtc: nowUtc,
        unavailableSymbols: unavailable,
      ),
    );
  }
}

/// Offline/noop [CloudBankingProxyService] returning empty account/connection
/// lists and idempotent disconnects while failing remote link/sync operations.
final class OfflineCloudBankingProxyService
    implements CloudBankingProxyService {
  const OfflineCloudBankingProxyService();

  @override
  bool get isAvailable => false;

  @override
  Future<CloudResult<List<OpenBankingConnectionDto>>> listConnections() async =>
      const CloudSuccess<List<OpenBankingConnectionDto>>(
        <OpenBankingConnectionDto>[],
      );

  @override
  Future<CloudResult<OpenBankingLinkAttemptDto>> startLinkAttempt({
    required String institutionId,
    required String countryCode,
  }) async => CloudFailure<OpenBankingLinkAttemptDto>(
    CloudError.offline('Open Banking linking is unavailable in offline mode.'),
  );

  @override
  Future<CloudResult<OpenBankingConnectionDto>> getConnectionStatus({
    required EntityId connectionId,
  }) async => CloudFailure<OpenBankingConnectionDto>(
    CloudError.offline(
      'Open Banking status lookup is unavailable in offline mode.',
    ),
  );

  @override
  Future<CloudResult<List<OpenBankingAccountDto>>> listAccounts({
    required EntityId connectionId,
  }) async => const CloudSuccess<List<OpenBankingAccountDto>>(
    <OpenBankingAccountDto>[],
  );

  @override
  Future<CloudResult<OpenBankingSyncResultDto>> syncTransactions({
    required EntityId connectionId,
    LocalDate? since,
  }) async => CloudFailure<OpenBankingSyncResultDto>(
    CloudError.offline(
      'Open Banking transaction sync is unavailable in offline mode.',
    ),
  );

  @override
  Future<CloudResult<void>> disconnectConnection({
    required EntityId connectionId,
  }) async => const CloudSuccess<void>(null);
}
