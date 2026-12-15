import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/core/widgets/widgets.dart';
import 'package:material_ui/material_ui.dart';

import '../domain/transaction.dart';
import '../domain/transaction_filter.dart';
import 'transaction_form.dart';
import 'transactions_controller.dart';

class TransactionsScreen extends StatefulWidget {
  const TransactionsScreen(this.controller, {super.key});
  final TransactionsController controller;
  @override
  State<TransactionsScreen> createState() => _TransactionsScreenState();
}

class _TransactionsScreenState extends State<TransactionsScreen> {
  final tableScroll = ScrollController();
  TransactionFilter filter = const TransactionFilter();
  TransactionSort sort = TransactionSort.date;
  bool ascending = false;
  EntityId? selected;
  TransactionsController get controller => widget.controller;

  @override
  void initState() {
    super.initState();
    controller.addListener(refresh);
  }

  @override
  void dispose() {
    tableScroll.dispose();
    controller.removeListener(refresh);
    super.dispose();
  }

  void refresh() {
    setState(() {
      if (selected != null &&
          !controller.rows.any((r) => r.id == selected && filter.matches(r))) {
        selected = null;
      }
    });
  }

  Future<void> filters() async {
    final categories = controller.rows.map((r) => r.category).toSet();
    if (filter.category != null) categories.add(filter.category!);
    final result = await showDialog<TransactionFilter>(
      context: context,
      builder: (_) => _Filters(filter, categories.toList()..sort()),
    );
    if (result == null || !mounted) return;
    filter = result;
    refresh();
  }

  @override
  Widget build(BuildContext context) {
    if (controller.loading) {
      return const ErwinStateView.loading(title: 'Loading transactions');
    }
    if (controller.failed) {
      return ErwinStateView.error(
        title: 'Could not load transactions',
        onAction: () => controller.load(retry: true),
      );
    }
    if (controller.rows.isEmpty) {
      return const ErwinStateView.empty(
        title: 'No transactions yet',
        message:
            'Use Quick add (+) to log your first expense, income or transfer.',
        icon: Icons.receipt_long_outlined,
      );
    }
    final theme = Theme.of(context);
    final tokens = ErwinTokens.of(context);
    final active =
        filter.range != null || filter.category != null || filter.type != null;
    return LayoutBuilder(
      builder: (context, box) {
        final wide = box.maxWidth >= kErwinTwoPaneMinWidth;
        final rows = wide
            ? filter.apply(controller.rows, sort: sort, ascending: ascending)
            : filter.apply(controller.rows);
        final current = rows.where((r) => r.id == selected).firstOrNull;
        final toolbar = Row(
          children: [
            Expanded(
              child: Text('Transactions', style: theme.textTheme.headlineSmall),
            ),
            IconButton.filledTonal(
              tooltip: active ? 'Change filters' : 'Filters',
              icon: Icon(active ? Icons.filter_alt : Icons.tune),
              onPressed: filters,
            ),
          ],
        );
        if (rows.isEmpty) {
          return Column(
            children: [
              toolbar,
              Expanded(
                child: ErwinStateView.empty(
                  title: 'No matching transactions',
                  message: 'Try a different date, category or type.',
                  actionLabel: 'Clear filters',
                  onAction: () =>
                      setState(() => filter = const TransactionFilter()),
                ),
              ),
            ],
          );
        }
        final controls = Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            toolbar,
            if (active)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  icon: const Icon(Icons.close),
                  label: Text(
                    'Clear filters · ${rows.length} ${rows.length == 1 ? 'result' : 'results'}',
                  ),
                  onPressed: () =>
                      setState(() => filter = const TransactionFilter()),
                ),
              ),
            SizedBox(height: tokens.spacingSm),
          ],
        );
        final master = ListView.builder(
          primary: false,
          padding: EdgeInsets.only(bottom: wide ? tokens.spacingMd : 0),
          itemCount: rows.length + 1,
          itemBuilder: (context, index) {
            if (index == 0) {
              return wide ? tableHeader(context) : controls;
            }
            final row = rows[index - 1];
            if (wide) return tableRow(context, row);
            return mobileRow(
              context,
              row,
              newDay: index == 1 || rows[index - 2].date != row.date,
            );
          },
        );
        final mobileShell =
            MediaQuery.sizeOf(context).width < kErwinDesktopBreakpoint;
        return Padding(
          padding: EdgeInsets.only(
            bottom: mobileShell
                ? kFloatingActionButtonMargin + tokens.minTapTarget
                : 0,
          ),
          child: !wide
              ? master
              : ErwinMasterDetailPane(
                  masterFlex: 7,
                  detailFlex: 3,
                  master: Column(
                    children: [
                      controls,
                      Expanded(child: scrollableTable(master)),
                    ],
                  ),
                  detail: current == null
                      ? null
                      : ErwinPanelCard(
                          padding: EdgeInsets.zero,
                          child: _Details(controller, current),
                        ),
                ),
        );
      },
    );
  }

  Widget scrollableTable(Widget table) => LayoutBuilder(
    builder: (context, bounds) {
      const tableWidthInEms = 36;
      final textSize = Theme.of(context).textTheme.bodyMedium!.fontSize!;
      final minWidth =
          MediaQuery.textScalerOf(context).scale(textSize) * tableWidthInEms;
      if (bounds.maxWidth >= minWidth) return table;
      return Scrollbar(
        controller: tableScroll,
        thumbVisibility: true,
        trackVisibility: true,
        thickness: ErwinTokens.of(context).spacingSm,
        interactive: true,
        child: ScrollConfiguration(
          behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
          child: SingleChildScrollView(
            controller: tableScroll,
            scrollDirection: Axis.horizontal,
            child: SizedBox(width: minWidth, child: table),
          ),
        ),
      );
    },
  );

  Widget mobileRow(
    BuildContext context,
    Transaction row, {
    required bool newDay,
  }) {
    final tokens = ErwinTokens.of(context);
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (newDay)
          Padding(
            padding: EdgeInsets.symmetric(vertical: tokens.spacingSm),
            child: Text(
              MaterialLocalizations.of(context).formatFullDate(
                DateTime.utc(row.date.year, row.date.month, row.date.day),
              ),
              style: theme.textTheme.titleSmall,
            ),
          ),
        Padding(
          padding: EdgeInsets.only(bottom: tokens.spacingSm),
          child: ErwinPanelCard(
            onTap: () => Navigator.push<void>(
              context,
              MaterialPageRoute(
                builder: (_) => Scaffold(
                  appBar: AppBar(title: const Text('Transaction')),
                  body: SafeArea(
                    child: _Details(controller, row, mobile: true),
                  ),
                ),
              ),
            ),
            child: Row(
              children: [
                _TypeIcon(row.type),
                SizedBox(width: tokens.spacingMd),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SizedBox(
                        width: double.infinity,
                        child: OverflowBar(
                          alignment: MainAxisAlignment.spaceBetween,
                          overflowAlignment: OverflowBarAlignment.end,
                          spacing: tokens.spacingSm,
                          children: [
                            Text(
                              row.title,
                              style: theme.textTheme.titleMedium,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                            ),
                            Text(
                              row.amount.toString(),
                              textAlign: TextAlign.end,
                              style: theme.textTheme.titleMedium,
                            ),
                          ],
                        ),
                      ),
                      Text(
                        '${row.category} · ${row.type.label}',
                        style: theme.textTheme.bodyMedium?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  static const columns = ['Date', 'Title', 'Category', 'Type', 'Amount'];
  Widget cells(List<Widget> children) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 12),
    child: Row(
      children: [
        for (final (i, cell) in children.indexed)
          Expanded(flex: const [20, 23, 20, 16, 21][i], child: cell),
      ],
    ),
  );

  Widget tableHeader(BuildContext context) => cells([
    for (final column in TransactionSort.values)
      TextButton(
        style: TextButton.styleFrom(
          padding: EdgeInsets.zero,
          alignment: column == TransactionSort.amount
              ? Alignment.centerRight
              : Alignment.centerLeft,
        ),
        onPressed: () => setState(() {
          ascending = sort != column || !ascending;
          sort = column;
        }),
        child: Wrap(
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(columns[column.index]),
            if (sort == column)
              Icon(
                ascending ? Icons.arrow_upward : Icons.arrow_downward,
                size: 16,
                semanticLabel: ascending ? 'Ascending' : 'Descending',
              ),
          ],
        ),
      ),
  ]);

  Widget tableRow(BuildContext context, Transaction row) {
    final colors = Theme.of(context).colorScheme;
    final active = selected == row.id;
    final values = [
      row.date.toIsoString(),
      row.title,
      row.category,
      row.type.label,
      row.amount.toString(),
    ];
    return Semantics(
      selected: active,
      button: true,
      child: Material(
        color: active ? colors.secondaryContainer : colors.surface,
        child: InkWell(
          onTap: () => setState(() => selected = row.id),
          child: Container(
            constraints: BoxConstraints(
              minHeight: ErwinTokens.of(context).minTapTarget,
            ),
            decoration: BoxDecoration(
              border: Border(bottom: BorderSide(color: colors.outlineVariant)),
            ),
            child: cells([
              for (final (i, value) in values.indexed)
                Padding(
                  padding: EdgeInsets.only(
                    right: i == 4 ? 0 : 8,
                    top: 8,
                    bottom: 8,
                  ),
                  child: Text(
                    value,
                    textAlign: i == 4 ? TextAlign.right : TextAlign.left,
                    style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                      color: active
                          ? colors.onSecondaryContainer
                          : colors.onSurface,
                      fontWeight: i == 1 || i == 4 ? FontWeight.w600 : null,
                    ),
                  ),
                ),
            ]),
          ),
        ),
      ),
    );
  }
}

class _TypeIcon extends StatelessWidget {
  const _TypeIcon(this.type);
  final TransactionType type;
  @override
  Widget build(BuildContext context) {
    final tokens = ErwinTokens.of(context);
    final (icon, background, foreground) = switch (type) {
      TransactionType.expense => (
        Icons.north_east,
        tokens.pastelYellow,
        tokens.onPastelYellow,
      ),
      TransactionType.income => (
        Icons.south_west,
        tokens.pastelTeal,
        tokens.onPastelTeal,
      ),
      TransactionType.transfer => (
        Icons.swap_horiz,
        tokens.pastelPurple,
        tokens.onPastelPurple,
      ),
    };
    return CircleAvatar(
      backgroundColor: background,
      foregroundColor: foreground,
      child: Icon(icon),
    );
  }
}

class _Details extends StatelessWidget {
  const _Details(this.controller, this.row, {this.mobile = false});
  final TransactionsController controller;
  final Transaction row;
  final bool mobile;

  Future<void> remove(BuildContext context, Transaction row) async {
    bool deleting = false;
    bool failed = false;
    final messenger = ScaffoldMessenger.of(context);
    final detailRoute = ModalRoute.of(context);
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (dialog) {
        final route = ModalRoute.of(dialog)!;
        void cancel() {
          if (!deleting && route.isCurrent) Navigator.pop(dialog);
        }

        Future<void> confirm(StateSetter update) async {
          if (deleting || !route.isCurrent) return;
          update(() => deleting = true);
          final success = await controller.write(row, delete: true);
          if (!success) {
            if (dialog.mounted && route.isCurrent) {
              update(() {
                deleting = false;
                failed = true;
              });
            }
            return;
          }
          if (dialog.mounted && route.isCurrent) Navigator.pop(dialog);
          if (mobile && context.mounted && detailRoute?.isCurrent == true) {
            Navigator.pop(context);
          }
          if (messenger.mounted) offerUndo(messenger, row);
        }

        return StatefulBuilder(
          builder: (dialog, update) => PopScope<void>(
            canPop: false,
            onPopInvokedWithResult: (didPop, _) {
              if (!didPop) cancel();
            },
            child: AlertDialog(
              scrollable: true,
              title: const Text('Delete transaction?'),
              content: Semantics(
                liveRegion: true,
                child: Text(
                  failed
                      ? 'Could not delete. Nothing changed.'
                      : 'Remove “${row.title}” (${row.amount}) from this device?',
                ),
              ),
              actions: [
                TextButton(
                  onPressed: deleting ? null : cancel,
                  child: const Text('Cancel'),
                ),
                FilledButton(
                  onPressed: deleting ? null : () => confirm(update),
                  child: Text(failed ? 'Retry' : 'Delete'),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  void offerUndo(
    ScaffoldMessengerState messenger,
    Transaction row, {
    bool retry = false,
  }) {
    messenger
      ..clearSnackBars()
      ..removeCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          persist: false,
          duration: const Duration(seconds: 8),
          content: Text(
            retry ? 'Could not restore transaction.' : 'Deleted “${row.title}”',
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
          action: SnackBarAction(
            label: retry ? 'Retry' : 'Undo',
            onPressed: () async {
              if (!await controller.write(row) && messenger.mounted) {
                offerUndo(messenger, row, retry: true);
              }
            },
          ),
        ),
      );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final tokens = ErwinTokens.of(context);
    return ListenableBuilder(
      listenable: controller,
      builder: (context, _) {
        final item = controller.rows.where((r) => r.id == row.id).firstOrNull;
        if (item == null) return const SizedBox.shrink();
        return SingleChildScrollView(
          padding: EdgeInsets.all(tokens.spacingLg),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            spacing: tokens.spacingMd,
            children: [
              _TypeIcon(item.type),
              Text(item.title, style: theme.textTheme.titleLarge),
              Text(
                item.amount.toString(),
                style: theme.textTheme.headlineSmall,
              ),
              const Divider(),
              for (final (label, value) in [
                ('Type', item.type.label),
                ('Category', item.category),
                ('Date', item.date.toIsoString()),
                ('Notes', item.notes ?? 'No notes'),
              ])
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      label,
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    Text(value, style: theme.textTheme.bodyLarge),
                  ],
                ),
              Wrap(
                spacing: tokens.spacingSm,
                children: [
                  FilledButton.icon(
                    icon: const Icon(Icons.edit_outlined),
                    onPressed: controller.canWrite
                        ? () => showTransactionForm(context, controller, item)
                        : null,
                    label: const Text('Edit'),
                  ),
                  TextButton.icon(
                    icon: const Icon(Icons.delete_outline),
                    onPressed: controller.canWrite
                        ? () => remove(context, item)
                        : null,
                    label: const Text('Delete'),
                  ),
                ],
              ),
            ],
          ),
        );
      },
    );
  }
}

class _Filters extends StatefulWidget {
  const _Filters(this.filter, this.categories);
  final TransactionFilter filter;
  final List<String> categories;
  @override
  State<_Filters> createState() => _FiltersState();
}

class _FiltersState extends State<_Filters> {
  late DateFilter period = widget.filter.period;
  late String? category = widget.filter.category;
  late TransactionType? type = widget.filter.type;
  late String start =
      (widget.filter.range?.start ?? LocalDate.fromDateTime(DateTime.now()))
          .toIsoString();
  late String end = widget.filter.range?.end.toIsoString() ?? start;
  String? startError;
  String? endError;

  Widget? fieldError(String? message) => message == null
      ? null
      : Semantics(
          liveRegion: true,
          child: Text(
            message,
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
        );

  void apply() {
    final first = LocalDate.tryParse(start);
    final last = LocalDate.tryParse(end);
    const invalid = 'Use YYYY-MM-DD for dates.';
    setState(() {
      startError = period != DateFilter.all && first == null ? invalid : null;
      endError = null;
      if (period != DateFilter.custom) return;
      if (last == null) {
        endError = invalid;
      } else if (first != null && last < first) {
        endError = 'End date must not precede start date.';
      }
    });
    if (startError != null || endError != null) return;
    final range = switch (period) {
      DateFilter.all => null,
      DateFilter.month => MonthlyInterval().periodContaining(first!),
      DateFilter.year => YearlyInterval().periodContaining(first!),
      DateFilter.custom => CustomFixedInterval(first!, last!).range,
    };
    Navigator.pop(
      context,
      TransactionFilter(
        period: period,
        range: range,
        category: category,
        type: type,
      ),
    );
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    scrollable: true,
    title: const Text('Filters'),
    content: SizedBox(
      width: 360,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        spacing: ErwinTokens.of(context).spacingMd,
        children: [
          DropdownButtonFormField<DateFilter>(
            initialValue: period,
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Period'),
            items: [
              for (final p in DateFilter.values)
                DropdownMenuItem(
                  value: p,
                  child: Text(
                    const [
                      'All dates',
                      'Month',
                      'Year',
                      'Custom range',
                    ][p.index],
                  ),
                ),
            ],
            onChanged: (value) => setState(() {
              period = value!;
              startError = endError = null;
            }),
          ),
          if (period != DateFilter.all)
            TextFormField(
              initialValue: start,
              maxLength: 32,
              decoration: InputDecoration(
                error: fieldError(startError),
                counterText: '',
                labelText: period == DateFilter.custom
                    ? 'Start date'
                    : 'Date in ${period.name}',
                hintText: 'YYYY-MM-DD',
              ),
              onChanged: (value) => start = value,
            ),
          if (period == DateFilter.custom)
            TextFormField(
              initialValue: end,
              maxLength: 32,
              decoration: InputDecoration(
                error: fieldError(endError),
                counterText: '',
                labelText: 'End date',
                hintText: 'YYYY-MM-DD',
              ),
              onChanged: (value) => end = value,
            ),
          DropdownButtonFormField<String>(
            initialValue: category ?? '',
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Category'),
            items: [
              const DropdownMenuItem(value: '', child: Text('All categories')),
              for (final c in widget.categories)
                DropdownMenuItem(
                  value: c,
                  child: Text(c, overflow: TextOverflow.ellipsis),
                ),
            ],
            onChanged: (value) => category = value == '' ? null : value,
          ),
          DropdownButtonFormField<String>(
            initialValue: type?.name ?? '',
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Type'),
            items: [
              const DropdownMenuItem(value: '', child: Text('All types')),
              for (final t in TransactionType.values)
                DropdownMenuItem(value: t.name, child: Text(t.label)),
            ],
            onChanged: (value) => type = value == ''
                ? null
                : TransactionType.values.byName(value!),
          ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(onPressed: apply, child: const Text('Apply')),
    ],
  );
}
