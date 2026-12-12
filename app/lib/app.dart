import 'dart:async' show unawaited;

import 'package:erwin/core/l10n/l10n.dart';
import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

class ErwinApp extends StatefulWidget {
  const ErwinApp({
    super.key,
    this.localeController,
    this.localePreferenceStore,
    this.themeMode,
    this.initialDestination = ErwinDestination.home,
    this.debugShowCheckedModeBanner = true,
  });

  final LocaleController? localeController;
  final LocalePreferenceStore? localePreferenceStore;
  final ThemeMode? themeMode;
  final ErwinDestination initialDestination;
  final bool debugShowCheckedModeBanner;

  @override
  State<ErwinApp> createState() => _ErwinAppState();
}

class _ErwinAppState extends State<ErwinApp> with WidgetsBindingObserver {
  late LocaleController _controller;
  late bool _ownsController;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _attachController(widget.localeController);
  }

  void _attachController(LocaleController? externalController) {
    if (externalController != null) {
      _controller = externalController;
      _ownsController = false;
      return;
    }
    _controller = LocaleController(store: widget.localePreferenceStore);
    _ownsController = true;
    unawaited(_controller.load());
  }

  @override
  void didUpdateWidget(covariant ErwinApp oldWidget) {
    super.didUpdateWidget(oldWidget);
    final bool controllerChanged =
        widget.localeController != oldWidget.localeController;
    final bool ownedStoreChanged =
        widget.localeController == null &&
        widget.localePreferenceStore != oldWidget.localePreferenceStore;
    if (controllerChanged || ownedStoreChanged) {
      if (_ownsController) {
        _controller.dispose();
      }
      _attachController(widget.localeController);
    }
  }

  @override
  void didChangeLocales(List<Locale>? locales) {
    _controller.updateSystemLocales(locales ?? const <Locale>[]);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    if (_ownsController) {
      _controller.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return ErwinLocalizationScope(
      controller: _controller,
      child: AnimatedBuilder(
        animation: _controller,
        builder: (BuildContext context, Widget? child) {
          return MaterialApp(
            debugShowCheckedModeBanner: widget.debugShowCheckedModeBanner,
            onGenerateTitle: (BuildContext context) =>
                ErwinL10n.of(context).appTitle,
            theme: AppTheme.light(),
            darkTheme: AppTheme.dark(),
            themeMode: widget.themeMode,
            locale: _controller.resolvedLocale.uiLocale,
            supportedLocales: ErwinL10n.supportedLocales,
            localizationsDelegates: ErwinL10n.localizationsDelegates,
            localeListResolutionCallback:
                (List<Locale>? locales, Iterable<Locale> supportedLocales) {
                  return ErwinLocaleResolver.resolve(
                    preferredLocaleTag: _controller.preferredOption?.tag,
                    systemLocales: locales ?? const <Locale>[],
                  ).uiLocale;
                },
            home: ErwinNavigationShell(
              initialDestination: widget.initialDestination,
              destinationBuilders: <ErwinDestination, WidgetBuilder>{
                ErwinDestination.profile: (BuildContext context) =>
                    const ErwinProfileLocalePane(),
              },
            ),
          );
        },
      ),
    );
  }
}
