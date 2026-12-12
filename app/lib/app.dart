import 'package:erwin/core/navigation/navigation.dart';
import 'package:erwin/core/theme/app_theme.dart';
import 'package:material_ui/material_ui.dart';

class ErwinApp extends StatelessWidget {
  const ErwinApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Erwin',
      theme: AppTheme.light(),
      darkTheme: AppTheme.dark(),
      home: const ErwinNavigationShell(),
    );
  }
}
