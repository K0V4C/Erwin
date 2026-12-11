import 'package:erwin/app.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  testWidgets('ErwinApp renders home placeholder', (WidgetTester tester) async {
    await tester.pumpWidget(const ErwinApp());

    expect(find.byType(AppBar), findsOneWidget);
    expect(find.text('Erwin'), findsNWidgets(2));
    expect(find.text('Ready for your first feature.'), findsOneWidget);
  });
}
