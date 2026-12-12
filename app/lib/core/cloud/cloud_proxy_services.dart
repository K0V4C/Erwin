import '../domain/domain.dart';
import 'cloud_error.dart';
import 'src/cloud_codec.dart';

final RegExp _marketSymbolPattern = RegExp(r'^[A-Z0-9.\-]{1,20}$');
final RegExp _nonNegativeDecimalPattern = RegExp(r'^\d+(\.\d{1,12})?$');
final RegExp _isoCountryCodePattern = RegExp(r'^[A-Z]{2}$');

/// Informational asset classes supported by [CloudMarketProxyService].
enum MarketAssetClass { equity, etf, crypto, commodity, fx }

/// Strictly read-only informational market quote returned by the market proxy.
final class MarketQuoteDto {
  factory MarketQuoteDto({
    required String symbol,
    required MarketAssetClass assetClass,
    required String priceDecimal,
    required CurrencyCode quoteCurrency,
    required DateTime asOfUtc,
    required String sourceName,
  }) {
    if (!_marketSymbolPattern.hasMatch(symbol)) {
      throw FormatException(
        'symbol must match ^[A-Z0-9.\\-]{1,20}\$ (got "$symbol").',
      );
    }
    if (!_nonNegativeDecimalPattern.hasMatch(priceDecimal)) {
      throw const FormatException(
        'priceDecimal must be a non-negative decimal with up to 12 fractional digits.',
      );
    }
    validateNonEmptyString(sourceName, 'sourceName');
    return MarketQuoteDto._(
      symbol: symbol,
      assetClass: assetClass,
      priceDecimal: priceDecimal,
      quoteCurrency: quoteCurrency,
      asOfUtc: validateUtcDateTime(asOfUtc, 'asOfUtc'),
      sourceName: sourceName,
    );
  }

  const MarketQuoteDto._({
    required this.symbol,
    required this.assetClass,
    required this.priceDecimal,
    required this.quoteCurrency,
    required this.asOfUtc,
    required this.sourceName,
  });

  factory MarketQuoteDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'MarketQuoteDto');
    return MarketQuoteDto(
      symbol: requireString(map, 'symbol'),
      assetClass: requireEnum(map, 'assetClass', MarketAssetClass.values),
      priceDecimal: requireString(map, 'priceDecimal'),
      quoteCurrency: CurrencyCode.fromJson(map['quoteCurrency']),
      asOfUtc: parseUtcTimestamp(map['asOfUtc'], 'asOfUtc'),
      sourceName: requireString(map, 'sourceName'),
    );
  }

  final String symbol;
  final MarketAssetClass assetClass;
  final String priceDecimal;
  final CurrencyCode quoteCurrency;
  final DateTime asOfUtc;
  final String sourceName;

  bool isStaleAt(DateTime nowUtc, {required Duration maxAge}) {
    if (maxAge.isNegative) {
      throw ArgumentError.value(maxAge, 'maxAge', 'Must not be negative.');
    }
    return nowUtc.toUtc().difference(asOfUtc) > maxAge;
  }

  Map<String, Object?> toJson() => <String, Object?>{
    'symbol': symbol,
    'assetClass': assetClass.name,
    'priceDecimal': priceDecimal,
    'quoteCurrency': quoteCurrency.toJson(),
    'asOfUtc': formatUtcTimestamp(asOfUtc),
    'sourceName': sourceName,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is MarketQuoteDto &&
          other.symbol == symbol &&
          other.assetClass == assetClass &&
          other.priceDecimal == priceDecimal &&
          other.quoteCurrency == quoteCurrency &&
          other.asOfUtc == asOfUtc &&
          other.sourceName == sourceName;

  @override
  int get hashCode => Object.hash(
    symbol,
    assetClass,
    priceDecimal,
    quoteCurrency,
    asOfUtc,
    sourceName,
  );

  @override
  String toString() =>
      'MarketQuoteDto(symbol: $symbol, assetClass: ${assetClass.name}, '
      'priceDecimal: $priceDecimal, quoteCurrency: ${quoteCurrency.code}, '
      'asOfUtc: ${formatUtcTimestamp(asOfUtc)}, sourceName: $sourceName)';
}

/// Batch response returned by [CloudMarketProxyService.fetchQuotes].
final class MarketQuoteBatchResponse {
  factory MarketQuoteBatchResponse({
    required List<MarketQuoteDto> quotes,
    required DateTime fetchedAtUtc,
    required List<String> unavailableSymbols,
  }) {
    final normalizedUnavailable = <String>[];
    for (final symbol in unavailableSymbols) {
      validateNonEmptyString(symbol, 'unavailableSymbols');
      normalizedUnavailable.add(symbol);
    }
    return MarketQuoteBatchResponse._(
      quotes: List<MarketQuoteDto>.unmodifiable(quotes),
      fetchedAtUtc: validateUtcDateTime(fetchedAtUtc, 'fetchedAtUtc'),
      unavailableSymbols: List<String>.unmodifiable(normalizedUnavailable),
    );
  }

  const MarketQuoteBatchResponse._({
    required this.quotes,
    required this.fetchedAtUtc,
    required this.unavailableSymbols,
  });

  factory MarketQuoteBatchResponse.fromJson(Object? json) {
    final map = requireJsonMap(json, 'MarketQuoteBatchResponse');
    final rawQuotes = requireJsonList(map, 'quotes');
    return MarketQuoteBatchResponse(
      quotes: rawQuotes.map(MarketQuoteDto.fromJson).toList(),
      fetchedAtUtc: parseUtcTimestamp(map['fetchedAtUtc'], 'fetchedAtUtc'),
      unavailableSymbols: requireStringList(map, 'unavailableSymbols'),
    );
  }

  final List<MarketQuoteDto> quotes;
  final DateTime fetchedAtUtc;
  final List<String> unavailableSymbols;

  Map<String, Object?> toJson() => <String, Object?>{
    'quotes': quotes.map((q) => q.toJson()).toList(),
    'fetchedAtUtc': formatUtcTimestamp(fetchedAtUtc),
    'unavailableSymbols': unavailableSymbols,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is MarketQuoteBatchResponse &&
          listEquals(other.quotes, quotes) &&
          other.fetchedAtUtc == fetchedAtUtc &&
          listEquals(other.unavailableSymbols, unavailableSymbols);

  @override
  int get hashCode => Object.hash(
    Object.hashAll(quotes),
    fetchedAtUtc,
    Object.hashAll(unavailableSymbols),
  );

  @override
  String toString() =>
      'MarketQuoteBatchResponse(quoteCount: ${quotes.length}, '
      'unavailableCount: ${unavailableSymbols.length}, '
      'fetchedAtUtc: ${formatUtcTimestamp(fetchedAtUtc)})';
}

/// Strictly read-only informational market price proxy contract.
///
/// Erwin never implements live trading, buying, selling, or order execution.
abstract interface class CloudMarketProxyService {
  bool get isAvailable;

  Future<CloudResult<MarketQuoteBatchResponse>> fetchQuotes({
    required List<String> symbols,
    required CurrencyCode quoteCurrency,
  });
}

/// Consent lifecycle state for read-only Open Banking (AIS) connections.
enum OpenBankingConsentStatus {
  unlinked,
  active,
  expiringSoon,
  scaRequired,
  reconfirmationRequired,
  expired,
  bankRevoked,
  userRevoked,
}

/// Data synchronization state for read-only Open Banking (AIS) connections.
enum OpenBankingSyncStatus {
  idle,
  syncing,
  ok,
  emptyImport,
  staleOffline,
  syncError,
}

/// Redirect attempt returned when initiating a consented Open Banking link.
final class OpenBankingLinkAttemptDto {
  factory OpenBankingLinkAttemptDto({
    required EntityId attemptId,
    required EntityId connectionId,
    required Uri authorizationUri,
    required DateTime expiresAtUtc,
  }) {
    final validatedUri = validateHttpsUri(
      authorizationUri,
      fieldName: 'authorizationUri',
      allowQuery: true,
    );
    return OpenBankingLinkAttemptDto._(
      attemptId: attemptId,
      connectionId: connectionId,
      authorizationUri: validatedUri,
      expiresAtUtc: validateUtcDateTime(expiresAtUtc, 'expiresAtUtc'),
    );
  }

  const OpenBankingLinkAttemptDto._({
    required this.attemptId,
    required this.connectionId,
    required this.authorizationUri,
    required this.expiresAtUtc,
  });

  factory OpenBankingLinkAttemptDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'OpenBankingLinkAttemptDto');
    return OpenBankingLinkAttemptDto(
      attemptId: EntityId.fromJson(map['attemptId']),
      connectionId: EntityId.fromJson(map['connectionId']),
      authorizationUri: parseHttpsUri(
        map['authorizationUri'],
        fieldName: 'authorizationUri',
        allowQuery: true,
      ),
      expiresAtUtc: parseUtcTimestamp(map['expiresAtUtc'], 'expiresAtUtc'),
    );
  }

  final EntityId attemptId;
  final EntityId connectionId;
  final Uri authorizationUri;
  final DateTime expiresAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'attemptId': attemptId.toJson(),
    'connectionId': connectionId.toJson(),
    'authorizationUri': authorizationUri.toString(),
    'expiresAtUtc': formatUtcTimestamp(expiresAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OpenBankingLinkAttemptDto &&
          other.attemptId == attemptId &&
          other.connectionId == connectionId &&
          other.authorizationUri == authorizationUri &&
          other.expiresAtUtc == expiresAtUtc;

  @override
  int get hashCode =>
      Object.hash(attemptId, connectionId, authorizationUri, expiresAtUtc);

  @override
  String toString() =>
      'OpenBankingLinkAttemptDto(attemptId: $attemptId, '
      'connectionId: $connectionId, '
      'authorizationUri: ${redactUriForLogs(authorizationUri)}, '
      'expiresAtUtc: ${formatUtcTimestamp(expiresAtUtc)})';
}

/// Consented read-only bank connection metadata.
final class OpenBankingConnectionDto {
  factory OpenBankingConnectionDto({
    required EntityId connectionId,
    required String institutionId,
    required String institutionName,
    required String countryCode,
    required OpenBankingConsentStatus consentStatus,
    required OpenBankingSyncStatus syncStatus,
    DateTime? scaDueAtUtc,
    DateTime? reconfirmationDueAtUtc,
    DateTime? consentExpiresAtUtc,
    DateTime? lastSyncedAtUtc,
  }) {
    validateNonEmptyString(institutionId, 'institutionId');
    validateNonEmptyString(institutionName, 'institutionName');
    if (!_isoCountryCodePattern.hasMatch(countryCode)) {
      throw FormatException(
        'countryCode must be a 2-letter uppercase ISO-3166-1 alpha-2 code (got "$countryCode").',
      );
    }
    return OpenBankingConnectionDto._(
      connectionId: connectionId,
      institutionId: institutionId,
      institutionName: institutionName,
      countryCode: countryCode,
      consentStatus: consentStatus,
      syncStatus: syncStatus,
      scaDueAtUtc: scaDueAtUtc == null
          ? null
          : validateUtcDateTime(scaDueAtUtc, 'scaDueAtUtc'),
      reconfirmationDueAtUtc: reconfirmationDueAtUtc == null
          ? null
          : validateUtcDateTime(
              reconfirmationDueAtUtc,
              'reconfirmationDueAtUtc',
            ),
      consentExpiresAtUtc: consentExpiresAtUtc == null
          ? null
          : validateUtcDateTime(consentExpiresAtUtc, 'consentExpiresAtUtc'),
      lastSyncedAtUtc: lastSyncedAtUtc == null
          ? null
          : validateUtcDateTime(lastSyncedAtUtc, 'lastSyncedAtUtc'),
    );
  }

  const OpenBankingConnectionDto._({
    required this.connectionId,
    required this.institutionId,
    required this.institutionName,
    required this.countryCode,
    required this.consentStatus,
    required this.syncStatus,
    required this.scaDueAtUtc,
    required this.reconfirmationDueAtUtc,
    required this.consentExpiresAtUtc,
    required this.lastSyncedAtUtc,
  });

  factory OpenBankingConnectionDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'OpenBankingConnectionDto');
    return OpenBankingConnectionDto(
      connectionId: EntityId.fromJson(map['connectionId']),
      institutionId: requireString(map, 'institutionId'),
      institutionName: requireString(map, 'institutionName'),
      countryCode: requireString(map, 'countryCode'),
      consentStatus: requireEnum(
        map,
        'consentStatus',
        OpenBankingConsentStatus.values,
      ),
      syncStatus: requireEnum(map, 'syncStatus', OpenBankingSyncStatus.values),
      scaDueAtUtc: parseOptionalUtcTimestamp(map, 'scaDueAtUtc'),
      reconfirmationDueAtUtc: parseOptionalUtcTimestamp(
        map,
        'reconfirmationDueAtUtc',
      ),
      consentExpiresAtUtc: parseOptionalUtcTimestamp(
        map,
        'consentExpiresAtUtc',
      ),
      lastSyncedAtUtc: parseOptionalUtcTimestamp(map, 'lastSyncedAtUtc'),
    );
  }

  final EntityId connectionId;
  final String institutionId;
  final String institutionName;
  final String countryCode;
  final OpenBankingConsentStatus consentStatus;
  final OpenBankingSyncStatus syncStatus;
  final DateTime? scaDueAtUtc;
  final DateTime? reconfirmationDueAtUtc;
  final DateTime? consentExpiresAtUtc;
  final DateTime? lastSyncedAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'connectionId': connectionId.toJson(),
    'institutionId': institutionId,
    'institutionName': institutionName,
    'countryCode': countryCode,
    'consentStatus': consentStatus.name,
    'syncStatus': syncStatus.name,
    if (scaDueAtUtc != null) 'scaDueAtUtc': formatUtcTimestamp(scaDueAtUtc!),
    if (reconfirmationDueAtUtc != null)
      'reconfirmationDueAtUtc': formatUtcTimestamp(reconfirmationDueAtUtc!),
    if (consentExpiresAtUtc != null)
      'consentExpiresAtUtc': formatUtcTimestamp(consentExpiresAtUtc!),
    if (lastSyncedAtUtc != null)
      'lastSyncedAtUtc': formatUtcTimestamp(lastSyncedAtUtc!),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OpenBankingConnectionDto &&
          other.connectionId == connectionId &&
          other.institutionId == institutionId &&
          other.institutionName == institutionName &&
          other.countryCode == countryCode &&
          other.consentStatus == consentStatus &&
          other.syncStatus == syncStatus &&
          other.scaDueAtUtc == scaDueAtUtc &&
          other.reconfirmationDueAtUtc == reconfirmationDueAtUtc &&
          other.consentExpiresAtUtc == consentExpiresAtUtc &&
          other.lastSyncedAtUtc == lastSyncedAtUtc;

  @override
  int get hashCode => Object.hash(
    connectionId,
    institutionId,
    institutionName,
    countryCode,
    consentStatus,
    syncStatus,
    scaDueAtUtc,
    reconfirmationDueAtUtc,
    consentExpiresAtUtc,
    lastSyncedAtUtc,
  );

  @override
  String toString() =>
      'OpenBankingConnectionDto(connectionId: $connectionId, '
      'institutionId: $institutionId, countryCode: $countryCode, '
      'consentStatus: ${consentStatus.name}, syncStatus: ${syncStatus.name})';
}

/// Read-only bank account snapshot returned by [CloudBankingProxyService].
final class OpenBankingAccountDto {
  factory OpenBankingAccountDto({
    required EntityId accountId,
    required EntityId connectionId,
    required String displayName,
    String? maskedIban,
    required Money balance,
    required DateTime asOfUtc,
  }) {
    validateNonEmptyString(displayName, 'displayName');
    if (maskedIban != null) {
      validateNonEmptyString(maskedIban, 'maskedIban');
    }
    return OpenBankingAccountDto._(
      accountId: accountId,
      connectionId: connectionId,
      displayName: displayName,
      maskedIban: maskedIban,
      balance: balance,
      asOfUtc: validateUtcDateTime(asOfUtc, 'asOfUtc'),
    );
  }

  const OpenBankingAccountDto._({
    required this.accountId,
    required this.connectionId,
    required this.displayName,
    required this.maskedIban,
    required this.balance,
    required this.asOfUtc,
  });

  factory OpenBankingAccountDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'OpenBankingAccountDto');
    return OpenBankingAccountDto(
      accountId: EntityId.fromJson(map['accountId']),
      connectionId: EntityId.fromJson(map['connectionId']),
      displayName: requireString(map, 'displayName'),
      maskedIban: optionalString(map, 'maskedIban'),
      balance: moneyFromJson(map['balance'], 'balance'),
      asOfUtc: parseUtcTimestamp(map['asOfUtc'], 'asOfUtc'),
    );
  }

  final EntityId accountId;
  final EntityId connectionId;
  final String displayName;
  final String? maskedIban;
  final Money balance;
  final DateTime asOfUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'accountId': accountId.toJson(),
    'connectionId': connectionId.toJson(),
    'displayName': displayName,
    if (maskedIban != null) 'maskedIban': maskedIban,
    'balance': moneyToJson(balance),
    'asOfUtc': formatUtcTimestamp(asOfUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OpenBankingAccountDto &&
          other.accountId == accountId &&
          other.connectionId == connectionId &&
          other.displayName == displayName &&
          other.maskedIban == maskedIban &&
          other.balance == balance &&
          other.asOfUtc == asOfUtc;

  @override
  int get hashCode => Object.hash(
    accountId,
    connectionId,
    displayName,
    maskedIban,
    balance,
    asOfUtc,
  );

  @override
  String toString() =>
      'OpenBankingAccountDto(accountId: $accountId, '
      'connectionId: $connectionId, displayName: $displayName)';
}

/// Read-only bank transaction imported through [CloudBankingProxyService].
final class OpenBankingTransactionDto {
  factory OpenBankingTransactionDto({
    required String externalTransactionId,
    required EntityId accountId,
    required Money amount,
    required LocalDate bookedOn,
    required String description,
    String? counterpartyName,
    required bool pending,
  }) {
    validateNonEmptyString(externalTransactionId, 'externalTransactionId');
    validateNonEmptyString(description, 'description');
    if (counterpartyName != null) {
      validateNonEmptyString(counterpartyName, 'counterpartyName');
    }
    return OpenBankingTransactionDto._(
      externalTransactionId: externalTransactionId,
      accountId: accountId,
      amount: amount,
      bookedOn: bookedOn,
      description: description,
      counterpartyName: counterpartyName,
      pending: pending,
    );
  }

  const OpenBankingTransactionDto._({
    required this.externalTransactionId,
    required this.accountId,
    required this.amount,
    required this.bookedOn,
    required this.description,
    required this.counterpartyName,
    required this.pending,
  });

  factory OpenBankingTransactionDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'OpenBankingTransactionDto');
    return OpenBankingTransactionDto(
      externalTransactionId: requireString(map, 'externalTransactionId'),
      accountId: EntityId.fromJson(map['accountId']),
      amount: moneyFromJson(map['amount'], 'amount'),
      bookedOn: LocalDate.fromJson(map['bookedOn']),
      description: requireString(map, 'description'),
      counterpartyName: optionalString(map, 'counterpartyName'),
      pending: requireBool(map, 'pending'),
    );
  }

  final String externalTransactionId;
  final EntityId accountId;
  final Money amount;
  final LocalDate bookedOn;
  final String description;
  final String? counterpartyName;
  final bool pending;

  Map<String, Object?> toJson() => <String, Object?>{
    'externalTransactionId': externalTransactionId,
    'accountId': accountId.toJson(),
    'amount': moneyToJson(amount),
    'bookedOn': bookedOn.toJson(),
    'description': description,
    if (counterpartyName != null) 'counterpartyName': counterpartyName,
    'pending': pending,
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OpenBankingTransactionDto &&
          other.externalTransactionId == externalTransactionId &&
          other.accountId == accountId &&
          other.amount == amount &&
          other.bookedOn == bookedOn &&
          other.description == description &&
          other.counterpartyName == counterpartyName &&
          other.pending == pending;

  @override
  int get hashCode => Object.hash(
    externalTransactionId,
    accountId,
    amount,
    bookedOn,
    description,
    counterpartyName,
    pending,
  );

  @override
  String toString() =>
      'OpenBankingTransactionDto(externalTransactionId: $externalTransactionId, '
      'accountId: $accountId, bookedOn: $bookedOn, pending: $pending)';
}

/// Result returned by [CloudBankingProxyService.syncTransactions].
final class OpenBankingSyncResultDto {
  factory OpenBankingSyncResultDto({
    required EntityId connectionId,
    required OpenBankingSyncStatus syncStatus,
    required List<OpenBankingTransactionDto> transactions,
    required DateTime syncedAtUtc,
  }) {
    return OpenBankingSyncResultDto._(
      connectionId: connectionId,
      syncStatus: syncStatus,
      transactions: List<OpenBankingTransactionDto>.unmodifiable(transactions),
      syncedAtUtc: validateUtcDateTime(syncedAtUtc, 'syncedAtUtc'),
    );
  }

  const OpenBankingSyncResultDto._({
    required this.connectionId,
    required this.syncStatus,
    required this.transactions,
    required this.syncedAtUtc,
  });

  factory OpenBankingSyncResultDto.fromJson(Object? json) {
    final map = requireJsonMap(json, 'OpenBankingSyncResultDto');
    final rawTx = requireJsonList(map, 'transactions');
    return OpenBankingSyncResultDto(
      connectionId: EntityId.fromJson(map['connectionId']),
      syncStatus: requireEnum(map, 'syncStatus', OpenBankingSyncStatus.values),
      transactions: rawTx.map(OpenBankingTransactionDto.fromJson).toList(),
      syncedAtUtc: parseUtcTimestamp(map['syncedAtUtc'], 'syncedAtUtc'),
    );
  }

  final EntityId connectionId;
  final OpenBankingSyncStatus syncStatus;
  final List<OpenBankingTransactionDto> transactions;
  final DateTime syncedAtUtc;

  Map<String, Object?> toJson() => <String, Object?>{
    'connectionId': connectionId.toJson(),
    'syncStatus': syncStatus.name,
    'transactions': transactions.map((t) => t.toJson()).toList(),
    'syncedAtUtc': formatUtcTimestamp(syncedAtUtc),
  };

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is OpenBankingSyncResultDto &&
          other.connectionId == connectionId &&
          other.syncStatus == syncStatus &&
          listEquals(other.transactions, transactions) &&
          other.syncedAtUtc == syncedAtUtc;

  @override
  int get hashCode => Object.hash(
    connectionId,
    syncStatus,
    Object.hashAll(transactions),
    syncedAtUtc,
  );

  @override
  String toString() =>
      'OpenBankingSyncResultDto(connectionId: $connectionId, '
      'syncStatus: ${syncStatus.name}, '
      'transactionCount: ${transactions.length})';
}

/// Strictly read-only consented Open Banking (AIS) proxy contract.
///
/// Payment initiation (PISP) and bank credential collection are intentionally
/// absent from this interface.
abstract interface class CloudBankingProxyService {
  bool get isAvailable;

  Future<CloudResult<List<OpenBankingConnectionDto>>> listConnections();

  Future<CloudResult<OpenBankingLinkAttemptDto>> startLinkAttempt({
    required String institutionId,
    required String countryCode,
  });

  Future<CloudResult<OpenBankingConnectionDto>> getConnectionStatus({
    required EntityId connectionId,
  });

  Future<CloudResult<List<OpenBankingAccountDto>>> listAccounts({
    required EntityId connectionId,
  });

  Future<CloudResult<OpenBankingSyncResultDto>> syncTransactions({
    required EntityId connectionId,
    LocalDate? since,
  });

  Future<CloudResult<void>> disconnectConnection({
    required EntityId connectionId,
  });
}
