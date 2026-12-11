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
      home: const HomePlaceholderPage(),
    );
  }
}

class HomePlaceholderPage extends StatelessWidget {
  const HomePlaceholderPage({super.key});

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;

    return Scaffold(
      appBar: AppBar(title: const Text('Erwin')),
      body: Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Text('Erwin', style: textTheme.headlineMedium),
            const SizedBox(height: 8),
            Text('Ready for your first feature.', style: textTheme.bodyLarge),
          ],
        ),
      ),
    );
  }
}
