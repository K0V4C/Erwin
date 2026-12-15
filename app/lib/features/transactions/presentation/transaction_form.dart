import 'package:erwin/core/domain/domain.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

import '../domain/transaction.dart';
import 'transactions_controller.dart';

Future<void> showTransactionForm(
  BuildContext context,
  TransactionsController controller, [
  Transaction? row,
]) {
  final dialog = MediaQuery.sizeOf(context).width >= kErwinDesktopBreakpoint;
  final form = _TransactionForm(controller, row, dialog);
  if (dialog) return showDialog<void>(context: context, builder: (_) => form);
  return Navigator.of(context)
      .push(MaterialPageRoute<void>(builder: (_) => form));
}

class _TransactionForm extends StatefulWidget {
  const _TransactionForm(this.controller, this.row, this.dialog);
  final TransactionsController controller;
  final Transaction? row;
  final bool dialog;
  @override
  State<_TransactionForm> createState() => _TransactionFormState();
}

class _TransactionFormState extends State<_TransactionForm> {
  final form = GlobalKey<FormState>();
  late final id = widget.row?.id ?? EntityId.generate();
  late TransactionType type = widget.row?.type ?? TransactionType.expense;
  late CurrencyCode currency = widget.row?.amount.currency ?? CurrencyCode.eur;
  late String amount = widget.row?.amount.formatPlain() ?? '';
  late String date =
      (widget.row?.date ?? LocalDate.fromDateTime(DateTime.now()))
          .toIsoString();
  late String title = widget.row?.title ?? '';
  late String category = widget.row?.category ?? '';
  late String notes = widget.row?.notes ?? '';
  bool saving = false;
  bool failed = false;

  Future<void> save() async {
    if (saving || !form.currentState!.validate()) return;
    FocusScope.of(context).unfocus();
    setState(() {
      saving = true;
      failed = false;
    });
    final original = widget.row;
    final now = DateTime.now().toUtc();
    final updated = original != null && now.isBefore(original.updatedAt)
        ? original.updatedAt
        : now;
    final saved = await widget.controller.write(
      Transaction(
        id: id,
        type: type,
        amount: Transaction.parseAmount(amount, currency)!,
        date: LocalDate.parse(date),
        title: title,
        category: category,
        notes: notes.trim().isEmpty ? null : notes,
        budgetId: original?.budgetId,
        goalId: original?.goalId,
        createdAt: original?.createdAt ?? now,
        updatedAt: updated,
      ),
    );
    if (!mounted) return;
    if (saved) {
      Navigator.pop(context);
      return;
    }
    setState(() {
      saving = false;
      failed = true;
    });
  }

  String? requiredText(String? value) =>
      value == null || value.trim().isEmpty ? 'Required' : null;

  @override
  Widget build(BuildContext context) {
    final tokens = ErwinTokens.of(context);
    final heading = widget.row == null ? 'New transaction' : 'Edit transaction';
    final content = SingleChildScrollView(
      padding: EdgeInsets.all(
        widget.dialog ? tokens.spacingLg : tokens.spacingMd,
      ),
      child: Form(
        key: form,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          spacing: tokens.spacingMd,
          children: [
            if (widget.dialog)
              Text(heading, style: Theme.of(context).textTheme.headlineSmall),
            DropdownButtonFormField<TransactionType>(
              decoration: const InputDecoration(labelText: 'Type'),
              initialValue: type,
              isExpanded: true,
              items: [
                for (final item in TransactionType.values)
                  DropdownMenuItem(value: item, child: Text(item.label)),
              ],
              onChanged: saving ? null : (value) => type = value!,
            ),
            TextFormField(
              initialValue: title,
              enabled: !saving,
              decoration: const InputDecoration(
                labelText: 'Title',
                hintText: 'Merchant or description',
              ),
              onChanged: (value) => title = value,
              validator: requiredText,
            ),
            TextFormField(
              initialValue: amount,
              enabled: !saving,
              decoration: const InputDecoration(
                labelText: 'Amount',
                errorMaxLines: 4,
              ),
              keyboardType: const TextInputType.numberWithOptions(
                decimal: true,
              ),
              onChanged: (value) => amount = value,
              validator: (_) =>
                  Transaction.parseAmount(amount, currency) == null
                  ? 'Enter a positive ${currency.code} amount (max ${currency.minorUnitDigits} decimal places) within range.'
                  : null,
            ),
            DropdownButtonFormField<CurrencyCode>(
              decoration: const InputDecoration(labelText: 'Currency'),
              initialValue: currency,
              isExpanded: true,
              items: [
                for (final item in CurrencyCode.supportedByCode.values)
                  DropdownMenuItem(value: item, child: Text(item.code)),
              ],
              onChanged: saving ? null : (value) => currency = value!,
            ),
            TextFormField(
              initialValue: date,
              enabled: !saving,
              decoration: const InputDecoration(
                labelText: 'Date',
                hintText: 'YYYY-MM-DD',
              ),
              onChanged: (value) => date = value,
              validator: (_) =>
                  LocalDate.tryParse(date) == null ? 'Use YYYY-MM-DD' : null,
            ),
            TextFormField(
              initialValue: category,
              enabled: !saving,
              decoration: const InputDecoration(labelText: 'Category'),
              onChanged: (value) => category = value,
              validator: requiredText,
            ),
            TextFormField(
              initialValue: notes,
              enabled: !saving,
              decoration: const InputDecoration(labelText: 'Notes (optional)'),
              maxLines: 3,
              onChanged: (value) => notes = value,
            ),
            if (failed)
              Semantics(
                liveRegion: true,
                child: Text(
                  'Could not save. Your draft is still here.',
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: tokens.spacingSm,
              children: [
                TextButton(
                  onPressed: saving ? null : () => Navigator.pop(context),
                  child: const Text('Cancel'),
                ),
                FilledButton(
                  onPressed: saving ? null : save,
                  child: Text(failed ? 'Retry' : 'Save'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
    return PopScope(
      canPop: !saving,
      child: widget.dialog
          ? Dialog(child: SizedBox(width: 480, child: content))
          : Scaffold(
              appBar: AppBar(title: Text(heading)),
              body: SafeArea(child: content),
            ),
    );
  }
}
