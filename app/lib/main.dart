import 'package:erwin/app.dart';
import 'package:erwin/core/l10n/l10n.dart';
import 'package:material_ui/material_ui.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await FormatService.ensureInitialized();
  runApp(const ErwinApp());
}
