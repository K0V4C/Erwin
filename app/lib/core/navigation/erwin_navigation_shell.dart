import 'dart:math' as math;

import 'package:erwin/core/l10n/erwin_locale_option.dart';
import 'package:erwin/core/navigation/erwin_destination.dart';
import 'package:erwin/core/navigation/erwin_destination_placeholder.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:erwin/l10n/app_localizations.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

/// Breakpoint (in logical pixels) above which [ErwinNavigationShell] renders
/// its persistent desktop sidebar and workspace header.
const double kErwinDesktopBreakpoint = 840.0;

/// Fixed width (in logical pixels) of the persistent desktop sidebar.
const double kErwinSidebarWidth = 240.0;

/// Adaptive cross-platform root navigation shell for Erwin.
///
/// Renders a compact 5-destination bottom navigation bar with a floating `+`
/// anchor below [kErwinDesktopBreakpoint], and a persistent left sidebar with
/// top workspace header and spacious canvas at or above
/// [kErwinDesktopBreakpoint].
class ErwinNavigationShell extends StatefulWidget {
  const ErwinNavigationShell({
    super.key,
    this.initialDestination = ErwinDestination.home,
    this.onDestinationSelected,
    this.destinationBuilders,
    this.onQuickAddPressed,
    this.onSearchPressed,
  });

  static const Key mobileQuickAddKey = ValueKey<String>(
    'erwin_mobile_quick_add',
  );
  static const Key desktopSidebarKey = ValueKey<String>(
    'erwin_desktop_sidebar',
  );
  static const Key desktopHeaderKey = ValueKey<String>('erwin_desktop_header');
  static const Key desktopSearchKey = ValueKey<String>('erwin_desktop_search');
  static const Key desktopQuickAddKey = ValueKey<String>(
    'erwin_desktop_quick_add',
  );

  final ErwinDestination initialDestination;
  final ValueChanged<ErwinDestination>? onDestinationSelected;
  final Map<ErwinDestination, WidgetBuilder>? destinationBuilders;
  final VoidCallback? onQuickAddPressed;
  final VoidCallback? onSearchPressed;

  @override
  State<ErwinNavigationShell> createState() => _ErwinNavigationShellState();
}

class _ErwinNavigationShellState extends State<ErwinNavigationShell> {
  late ErwinDestination _selectedDestination;

  @override
  void initState() {
    super.initState();
    _selectedDestination = widget.initialDestination;
  }

  void _selectDestination(ErwinDestination destination) {
    if (destination == _selectedDestination) {
      return;
    }
    setState(() {
      _selectedDestination = destination;
    });
    widget.onDestinationSelected?.call(destination);
  }

  void _handleQuickAdd({required bool isDesktop}) {
    final VoidCallback? customHandler = widget.onQuickAddPressed;
    if (customHandler != null) {
      customHandler();
      return;
    }

    if (isDesktop) {
      showDialog<void>(
        context: context,
        builder: (BuildContext dialogContext) {
          final AppLocalizations l10n = ErwinL10n.of(dialogContext);
          return AlertDialog(
            scrollable: true,
            title: Text(l10n.quickEntryTitle),
            content: Text(l10n.quickEntryMessage),
            actions: <Widget>[
              FilledButton(
                onPressed: () => Navigator.of(dialogContext).pop(),
                child: Text(l10n.actionClose),
              ),
            ],
          );
        },
      );
      return;
    }

    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (BuildContext sheetContext) {
        final AppLocalizations l10n = ErwinL10n.of(sheetContext);
        final ErwinTokens tokens = ErwinTokens.of(sheetContext);
        final TextTheme text = Theme.of(sheetContext).textTheme;
        final ColorScheme colors = Theme.of(sheetContext).colorScheme;
        return SafeArea(
          child: SingleChildScrollView(
            padding: EdgeInsets.fromLTRB(
              tokens.spacingLg,
              tokens.spacingSm,
              tokens.spacingLg,
              tokens.spacingLg,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: <Widget>[
                Text(l10n.quickEntryTitle, style: text.titleLarge),
                SizedBox(height: tokens.spacingSm),
                Text(
                  l10n.quickEntryMessage,
                  style: text.bodyMedium?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
                SizedBox(height: tokens.spacingLg),
                FilledButton(
                  onPressed: () => Navigator.of(sheetContext).pop(),
                  child: Text(l10n.actionClose),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  void _handleSearch() {
    final VoidCallback? customHandler = widget.onSearchPressed;
    if (customHandler != null) {
      customHandler();
      return;
    }

    final AppLocalizations l10n = ErwinL10n.of(context);
    final ScaffoldMessengerState? messenger = ScaffoldMessenger.maybeOf(
      context,
    );
    messenger?.clearSnackBars();
    messenger?.showSnackBar(SnackBar(content: Text(l10n.searchReadyMessage)));
  }

  Widget _buildDestinationBody({required bool isDesktop}) {
    final WidgetBuilder? builder =
        widget.destinationBuilders?[_selectedDestination];
    if (builder != null) {
      return Builder(
        key: ValueKey<ErwinDestination>(_selectedDestination),
        builder: builder,
      );
    }
    return ErwinDestinationPlaceholder(
      destination: _selectedDestination,
      onQuickAdd: () => _handleQuickAdd(isDesktop: isDesktop),
    );
  }

  double? _mobileNavigationBarHeight(
    BuildContext context,
    double availableWidth,
  ) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final TextScaler rawScaler = MediaQuery.textScalerOf(context);
    final ThemeData theme = Theme.of(context);
    final NavigationBarThemeData navigationBarTheme = NavigationBarTheme.of(
      context,
    );
    final double baseHeight = navigationBarTheme.height ?? 68.0;
    final TextStyle labelStyle =
        navigationBarTheme.labelTextStyle?.resolve(const <WidgetState>{
          WidgetState.selected,
        }) ??
        theme.textTheme.labelMedium!;
    final TextScaler effectiveScaler = rawScaler.clamp(maxScaleFactor: 1.3);
    final TextDirection textDirection = Directionality.of(context);
    final EdgeInsets labelPadding =
        (navigationBarTheme.labelPadding ?? const EdgeInsets.only(top: 4))
            .resolve(textDirection);
    final double usableRowWidth = math.max(
      0.0,
      availableWidth - MediaQuery.paddingOf(context).horizontal,
    );
    final double destinationWidth = math.max(
      0.0,
      (usableRowWidth / ErwinDestination.values.length) -
          labelPadding.horizontal,
    );

    double maxLabelHeight = 0.0;
    for (final ErwinDestination destination in ErwinDestination.values) {
      final TextPainter painter = TextPainter(
        text: TextSpan(
          text: destination.localizedLabel(l10n),
          style: labelStyle,
        ),
        textDirection: textDirection,
        textScaler: effectiveScaler,
      );
      try {
        painter.layout(maxWidth: destinationWidth);
        maxLabelHeight = math.max(maxLabelHeight, painter.height);
      } finally {
        painter.dispose();
      }
    }

    // Material 3 NavigationBar centers the 32dp indicator and padded label
    // vertically without reserving additional outer padding.
    const double indicatorHeight = 32.0;
    final double requiredHeight =
        (indicatorHeight + labelPadding.vertical + maxLabelHeight)
            .ceilToDouble();
    return requiredHeight > baseHeight ? requiredHeight : null;
  }

  Map<ShortcutActivator, VoidCallback> _shortcutBindings() {
    return <ShortcutActivator, VoidCallback>{
      const SingleActivator(LogicalKeyboardKey.digit1, alt: true): () =>
          _selectDestination(ErwinDestination.home),
      const SingleActivator(LogicalKeyboardKey.digit2, alt: true): () =>
          _selectDestination(ErwinDestination.savings),
      const SingleActivator(LogicalKeyboardKey.digit3, alt: true): () =>
          _selectDestination(ErwinDestination.budgets),
      const SingleActivator(LogicalKeyboardKey.digit4, alt: true): () =>
          _selectDestination(ErwinDestination.investments),
      const SingleActivator(LogicalKeyboardKey.digit5, alt: true): () =>
          _selectDestination(ErwinDestination.profile),
    };
  }

  Widget _buildMobileLayout(BuildContext context, double maxWidth) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ErwinTokens tokens = ErwinTokens.of(context);
    return Scaffold(
      appBar: AppBar(
        centerTitle: false,
        title: Semantics(
          header: true,
          child: Text(_selectedDestination.localizedLabel(l10n)),
        ),
      ),
      body: SafeArea(
        top: false,
        bottom: false,
        child: Padding(
          padding: EdgeInsets.all(tokens.spacingMd),
          child: _buildDestinationBody(isDesktop: false),
        ),
      ),
      floatingActionButton: FloatingActionButton(
        key: ErwinNavigationShell.mobileQuickAddKey,
        onPressed: () => _handleQuickAdd(isDesktop: false),
        tooltip: l10n.actionQuickAdd,
        child: const Icon(Icons.add),
      ),
      floatingActionButtonLocation: FloatingActionButtonLocation.endFloat,
      bottomNavigationBar: NavigationBar(
        height: _mobileNavigationBarHeight(context, maxWidth),
        selectedIndex: _selectedDestination.index,
        onDestinationSelected: (int index) =>
            _selectDestination(ErwinDestination.values[index]),
        destinations: <NavigationDestination>[
          for (final ErwinDestination destination in ErwinDestination.values)
            NavigationDestination(
              icon: Icon(destination.icon),
              selectedIcon: Icon(destination.selectedIcon),
              label: destination.localizedLabel(l10n),
            ),
        ],
      ),
    );
  }

  Widget _buildDesktopLayout(BuildContext context) {
    final ColorScheme colors = Theme.of(context).colorScheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    return Scaffold(
      body: SafeArea(
        child: FocusTraversalGroup(
          policy: OrderedTraversalPolicy(),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              FocusTraversalOrder(
                order: const NumericFocusOrder(1),
                child: _ErwinDesktopSidebar(
                  selectedDestination: _selectedDestination,
                  onDestinationSelected: _selectDestination,
                ),
              ),
              VerticalDivider(
                width: tokens.panelBorderWidth,
                thickness: tokens.panelBorderWidth,
                color: colors.outlineVariant,
              ),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: <Widget>[
                    FocusTraversalOrder(
                      order: const NumericFocusOrder(2),
                      child: _ErwinDesktopHeader(
                        destination: _selectedDestination,
                        onSearchPressed: _handleSearch,
                        onQuickAddPressed: () =>
                            _handleQuickAdd(isDesktop: true),
                      ),
                    ),
                    Divider(
                      height: tokens.panelBorderWidth,
                      thickness: tokens.panelBorderWidth,
                      color: colors.outlineVariant,
                    ),
                    Expanded(
                      child: FocusTraversalOrder(
                        order: const NumericFocusOrder(3),
                        child: ColoredBox(
                          color: colors.surface,
                          child: Padding(
                            padding: EdgeInsets.all(tokens.spacingLg),
                            child: _buildDestinationBody(isDesktop: true),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return CallbackShortcuts(
      bindings: _shortcutBindings(),
      child: FocusScope(
        autofocus: true,
        child: LayoutBuilder(
          builder: (BuildContext context, BoxConstraints constraints) {
            if (constraints.maxWidth >= kErwinDesktopBreakpoint) {
              return _buildDesktopLayout(context);
            }
            return _buildMobileLayout(context, constraints.maxWidth);
          },
        ),
      ),
    );
  }
}

class _ErwinDesktopSidebar extends StatefulWidget {
  const _ErwinDesktopSidebar({
    required this.selectedDestination,
    required this.onDestinationSelected,
  });

  final ErwinDestination selectedDestination;
  final ValueChanged<ErwinDestination> onDestinationSelected;

  @override
  State<_ErwinDesktopSidebar> createState() => _ErwinDesktopSidebarState();
}

class _ErwinDesktopSidebarState extends State<_ErwinDesktopSidebar> {
  late final List<FocusNode> _itemFocusNodes;

  @override
  void initState() {
    super.initState();
    _itemFocusNodes = <FocusNode>[
      for (final ErwinDestination destination in ErwinDestination.values)
        FocusNode(debugLabel: 'erwin_sidebar_${destination.name}'),
    ];
  }

  @override
  void dispose() {
    for (final FocusNode node in _itemFocusNodes) {
      node.dispose();
    }
    super.dispose();
  }

  void _focusIndex(int targetIndex) {
    final FocusNode targetNode = _itemFocusNodes[targetIndex];
    targetNode.requestFocus();
    final BuildContext? targetContext = targetNode.context;
    if (targetContext == null || !targetContext.mounted) {
      return;
    }

    final RenderObject? renderObject = targetContext.findRenderObject();
    final ScrollableState? scrollable = Scrollable.maybeOf(targetContext);
    final RenderAbstractViewport? viewport = renderObject != null
        ? RenderAbstractViewport.maybeOf(renderObject)
        : null;
    if (renderObject == null || scrollable == null || viewport == null) {
      Scrollable.ensureVisible(targetContext);
      return;
    }

    final double currentPixels = scrollable.position.pixels;
    final double revealStartOffset = viewport
        .getOffsetToReveal(renderObject, 0.0)
        .offset;
    final double revealEndOffset = viewport
        .getOffsetToReveal(renderObject, 1.0)
        .offset;

    if (currentPixels > revealStartOffset) {
      Scrollable.ensureVisible(
        targetContext,
        alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtStart,
      );
    } else if (currentPixels < revealEndOffset) {
      Scrollable.ensureVisible(
        targetContext,
        alignmentPolicy: ScrollPositionAlignmentPolicy.keepVisibleAtEnd,
      );
    }
  }

  void _moveFocus(int currentIndex, int delta) {
    final int count = _itemFocusNodes.length;
    final int nextIndex = (currentIndex + delta + count) % count;
    _focusIndex(nextIndex);
  }

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    return SizedBox(
      key: ErwinNavigationShell.desktopSidebarKey,
      width: kErwinSidebarWidth,
      child: Material(
        color: colors.surfaceContainerLow,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            Padding(
              padding: EdgeInsets.all(tokens.spacingMd),
              child: Row(
                children: <Widget>[
                  Container(
                    width: 40,
                    height: 40,
                    decoration: BoxDecoration(
                      color: colors.primary,
                      borderRadius: BorderRadius.circular(
                        tokens.spacingSm + tokens.spacingXs,
                      ),
                    ),
                    alignment: Alignment.center,
                    child: Icon(
                      Icons.account_balance_wallet_rounded,
                      color: colors.onPrimary,
                    ),
                  ),
                  SizedBox(width: tokens.spacingMd - tokens.spacingXs),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: <Widget>[
                        Text(
                          l10n.appTitle,
                          style: text.titleMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        Text(
                          l10n.appSubtitle,
                          style: text.bodySmall?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            Divider(
              height: tokens.panelBorderWidth,
              thickness: tokens.panelBorderWidth,
              color: colors.outlineVariant,
            ),
            Expanded(
              child: FocusTraversalGroup(
                child: SingleChildScrollView(
                  primary: false,
                  padding: EdgeInsets.symmetric(
                    horizontal: tokens.spacingSm,
                    vertical: tokens.spacingMd,
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: <Widget>[
                      for (
                        int index = 0;
                        index < ErwinDestination.values.length;
                        index++
                      ) ...<Widget>[
                        if (index > 0) SizedBox(height: tokens.spacingXs),
                        _ErwinSidebarDestinationTile(
                          destination: ErwinDestination.values[index],
                          selected:
                              ErwinDestination.values[index] ==
                              widget.selectedDestination,
                          focusNode: _itemFocusNodes[index],
                          onTap: () => widget.onDestinationSelected(
                            ErwinDestination.values[index],
                          ),
                          onMoveUp: () => _moveFocus(index, -1),
                          onMoveDown: () => _moveFocus(index, 1),
                          onMoveHome: () => _focusIndex(0),
                          onMoveEnd: () =>
                              _focusIndex(ErwinDestination.values.length - 1),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ),
            Divider(
              height: tokens.panelBorderWidth,
              thickness: tokens.panelBorderWidth,
              color: colors.outlineVariant,
            ),
            Padding(
              padding: EdgeInsets.all(tokens.spacingMd),
              child: Row(
                children: <Widget>[
                  Icon(
                    Icons.shield_outlined,
                    size: tokens.spacingMd,
                    color: colors.onSurfaceVariant,
                  ),
                  SizedBox(width: tokens.spacingSm),
                  Expanded(
                    child: Text(
                      l10n.offlineFirstWorkspace,
                      style: text.labelSmall?.copyWith(
                        color: colors.onSurfaceVariant,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _ErwinSidebarDestinationTile extends StatelessWidget {
  const _ErwinSidebarDestinationTile({
    required this.destination,
    required this.selected,
    required this.focusNode,
    required this.onTap,
    required this.onMoveUp,
    required this.onMoveDown,
    required this.onMoveHome,
    required this.onMoveEnd,
  });

  final ErwinDestination destination;
  final bool selected;
  final FocusNode focusNode;
  final VoidCallback onTap;
  final VoidCallback onMoveUp;
  final VoidCallback onMoveDown;
  final VoidCallback onMoveHome;
  final VoidCallback onMoveEnd;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);
    final BorderRadius radius = BorderRadius.circular(
      tokens.spacingSm + tokens.spacingXs,
    );
    final Color foreground = selected
        ? colors.onPrimaryContainer
        : colors.onSurfaceVariant;

    return CallbackShortcuts(
      bindings: <ShortcutActivator, VoidCallback>{
        const SingleActivator(LogicalKeyboardKey.arrowUp): onMoveUp,
        const SingleActivator(LogicalKeyboardKey.arrowDown): onMoveDown,
        const SingleActivator(LogicalKeyboardKey.home): onMoveHome,
        const SingleActivator(LogicalKeyboardKey.end): onMoveEnd,
      },
      child: Semantics(
        selected: selected,
        button: true,
        child: Material(
          color: selected ? colors.primaryContainer : Colors.transparent,
          borderRadius: radius,
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            focusNode: focusNode,
            onTap: onTap,
            borderRadius: radius,
            child: ConstrainedBox(
              constraints: BoxConstraints(minHeight: tokens.minTapTarget),
              child: Padding(
                padding: EdgeInsets.symmetric(
                  horizontal: tokens.spacingSm,
                  vertical: tokens.spacingSm,
                ),
                child: Row(
                  children: <Widget>[
                    Container(
                      width: tokens.spacingXs,
                      height: tokens.spacingLg,
                      decoration: BoxDecoration(
                        color: selected ? colors.primary : Colors.transparent,
                        borderRadius: BorderRadius.circular(tokens.spacingXs),
                      ),
                    ),
                    SizedBox(width: tokens.spacingSm),
                    Icon(
                      selected ? destination.selectedIcon : destination.icon,
                      color: foreground,
                    ),
                    SizedBox(width: tokens.spacingMd - tokens.spacingXs),
                    Expanded(
                      child: Text(
                        destination.localizedLabel(l10n),
                        style: text.titleSmall?.copyWith(
                          color: foreground,
                          fontWeight: selected
                              ? FontWeight.w600
                              : FontWeight.w500,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ErwinDesktopHeader extends StatelessWidget {
  const _ErwinDesktopHeader({
    required this.destination,
    required this.onSearchPressed,
    required this.onQuickAddPressed,
  });

  final ErwinDestination destination;
  final VoidCallback onSearchPressed;
  final VoidCallback onQuickAddPressed;

  @override
  Widget build(BuildContext context) {
    final AppLocalizations l10n = ErwinL10n.of(context);
    final ColorScheme colors = Theme.of(context).colorScheme;
    final TextTheme text = Theme.of(context).textTheme;
    final ErwinTokens tokens = ErwinTokens.of(context);

    return Material(
      key: ErwinNavigationShell.desktopHeaderKey,
      color: colors.surfaceContainerLowest,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 64),
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: tokens.spacingLg,
            vertical: tokens.spacingSm,
          ),
          child: Row(
            children: <Widget>[
              Semantics(
                header: true,
                child: Text(
                  destination.localizedLabel(l10n),
                  style: text.headlineSmall,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              SizedBox(width: tokens.spacingMd),
              Expanded(
                child: Align(
                  alignment: AlignmentDirectional.centerEnd,
                  child: ConstrainedBox(
                    constraints: BoxConstraints(
                      minWidth: tokens.minTapTarget,
                      maxWidth: 260,
                      minHeight: tokens.minTapTarget,
                    ),
                    child: OutlinedButton(
                      key: ErwinNavigationShell.desktopSearchKey,
                      onPressed: onSearchPressed,
                      child: Row(
                        children: <Widget>[
                          Icon(
                            Icons.search,
                            size: 20,
                            color: colors.onSurfaceVariant,
                          ),
                          SizedBox(width: tokens.spacingSm),
                          Expanded(
                            child: Text(
                              l10n.searchErwin,
                              style: text.bodyMedium?.copyWith(
                                color: colors.onSurfaceVariant,
                              ),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
              SizedBox(width: tokens.spacingSm + tokens.spacingXs),
              FilledButton.icon(
                key: ErwinNavigationShell.desktopQuickAddKey,
                onPressed: onQuickAddPressed,
                icon: const Icon(Icons.add),
                label: Text(l10n.actionQuickAdd),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
