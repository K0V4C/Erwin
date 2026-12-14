import 'package:erwin/app.dart';
import 'package:erwin/core/storage/storage.dart';
import 'package:material_ui/material_ui.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final storage = AppStorage.platformDefault();
  await storage.tryOpen();
  runApp(ErwinApp(storage: storage));
}
