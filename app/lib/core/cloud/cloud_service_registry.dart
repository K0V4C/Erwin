import 'cloud_auth_service.dart';
import 'cloud_config.dart';
import 'cloud_error.dart';
import 'cloud_proxy_services.dart';
import 'cloud_push_service.dart';
import 'cloud_shared_budget_service.dart';
import 'cloud_sync_service.dart';
import 'offline_cloud_adapters.dart';

/// Factory signature for constructing a remote [CloudServiceBundle] from a
/// validated remote [CloudConfig].
typedef CloudRemoteBundleFactory = CloudServiceBundle Function(
  CloudConfig config,
);

/// Cohesive bundle of all six cloud capability adapters.
final class CloudServiceBundle {
  const CloudServiceBundle({
    required this.auth,
    required this.sync,
    required this.sharedBudgets,
    required this.push,
    required this.marketProxy,
    required this.bankingProxy,
  });

  factory CloudServiceBundle.offline({DateTime Function()? clock}) =>
      CloudServiceBundle(
        auth: const OfflineCloudAuthService(),
        sync: const OfflineCloudSyncService(),
        sharedBudgets: const OfflineCloudSharedBudgetService(),
        push: const OfflineCloudPushService(),
        marketProxy: OfflineCloudMarketProxyService(clock: clock),
        bankingProxy: const OfflineCloudBankingProxyService(),
      );

  final CloudAuthService auth;
  final CloudSyncService sync;
  final CloudSharedBudgetService sharedBudgets;
  final CloudPushService push;
  final CloudMarketProxyService marketProxy;
  final CloudBankingProxyService bankingProxy;
}

/// Injectable registry managing runtime switching between offline/noop adapters
/// and a remote [CloudServiceBundle].
final class CloudServiceRegistry {
  CloudServiceRegistry({
    CloudConfig? initialConfig,
    CloudServiceBundle? offlineBundle,
    CloudRemoteBundleFactory? remoteBundleFactory,
  }) : _offlineBundle = offlineBundle ?? CloudServiceBundle.offline(),
       _remoteBundleFactory = remoteBundleFactory,
       _config = CloudConfig.offline() {
    _activeServices = _offlineBundle;
    if (initialConfig != null) {
      configure(initialConfig, remoteBundleFactory: remoteBundleFactory);
    }
  }

  final CloudServiceBundle _offlineBundle;
  CloudRemoteBundleFactory? _remoteBundleFactory;
  CloudConfig _config;
  late CloudServiceBundle _activeServices;

  CloudConfig get config => _config;
  CloudAdapterMode get activeMode => _config.adapterMode;
  bool get isRemoteActive => activeMode == CloudAdapterMode.remote;
  CloudServiceBundle get activeServices => _activeServices;

  CloudAuthService get auth => _activeServices.auth;
  CloudSyncService get sync => _activeServices.sync;
  CloudSharedBudgetService get sharedBudgets => _activeServices.sharedBudgets;
  CloudPushService get push => _activeServices.push;
  CloudMarketProxyService get marketProxy => _activeServices.marketProxy;
  CloudBankingProxyService get bankingProxy => _activeServices.bankingProxy;

  /// Switches the active adapter bundle according to [nextConfig].
  ///
  /// If [nextConfig] requests [CloudAdapterMode.remote] without an available
  /// [remoteBundleFactory], or if the factory throws, the registry falls back
  /// cleanly to the offline bundle and returns
  /// [CloudFailure] with [CloudErrorCode.configurationError].
  CloudResult<CloudAdapterMode> configure(
    CloudConfig nextConfig, {
    CloudRemoteBundleFactory? remoteBundleFactory,
  }) {
    if (nextConfig.adapterMode == CloudAdapterMode.offline) {
      _config = nextConfig;
      _activeServices = _offlineBundle;
      return const CloudSuccess<CloudAdapterMode>(CloudAdapterMode.offline);
    }

    final factory = remoteBundleFactory ?? _remoteBundleFactory;
    if (factory == null) {
      resetToOffline();
      return CloudFailure<CloudAdapterMode>(
        CloudError.configurationError(
          'Remote cloud adapter factory is not configured.',
        ),
      );
    }

    try {
      final remoteBundle = factory(nextConfig);
      _remoteBundleFactory = factory;
      _config = nextConfig;
      _activeServices = remoteBundle;
      return const CloudSuccess<CloudAdapterMode>(CloudAdapterMode.remote);
    } catch (_) {
      resetToOffline();
      return CloudFailure<CloudAdapterMode>(
        CloudError.configurationError(
          'Failed to initialize remote cloud service bundle.',
        ),
      );
    }
  }

  /// Restores the default offline configuration and offline/noop adapter
  /// bundle.
  void resetToOffline() {
    _config = CloudConfig.offline();
    _activeServices = _offlineBundle;
  }
}
