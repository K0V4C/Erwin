import 'package:erwin/core/l10n/format_service.dart';
import 'package:erwin/core/l10n/locale_controller.dart';
import 'package:material_ui/material_ui.dart';

/// Inherited scope exposing [LocaleController] and [FormatService] to the
/// widget tree.
class ErwinLocalizationScope extends InheritedNotifier<LocaleController> {
  const ErwinLocalizationScope({
    super.key,
    required LocaleController controller,
    required super.child,
  }) : super(notifier: controller);

  static final FormatService _fallbackFormatService = FormatService(
    intlLocale: 'en_US',
  );

  static LocaleController? maybeControllerOf(BuildContext context) {
    return context
        .dependOnInheritedWidgetOfExactType<ErwinLocalizationScope>()
        ?.notifier;
  }

  static LocaleController controllerOf(BuildContext context) {
    final LocaleController? controller = maybeControllerOf(context);
    if (controller == null) {
      throw StateError(
        'No ErwinLocalizationScope found in context. Wrap the widget tree in '
        'ErwinApp or ErwinLocalizationScope.',
      );
    }
    return controller;
  }

  static FormatService formatServiceOf(BuildContext context) {
    return maybeControllerOf(context)?.formatService ?? _fallbackFormatService;
  }
}
