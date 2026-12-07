import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:researchos_mobile/core/session_store.dart';
import 'package:researchos_mobile/features/auth/login_page.dart';
import 'package:researchos_mobile/state/app_scope.dart';
import 'package:researchos_mobile/state/app_state.dart';
import 'package:researchos_mobile/ui/theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  Future<AppState> pumpLogin(WidgetTester tester) async {
    SharedPreferences.setMockInitialValues({});
    final state = AppState(
      store: SessionStore(),
      initialBaseUrl: 'http://127.0.0.1:8000',
    );
    await tester.pumpWidget(
      AppScope(
        state: state,
        child: MaterialApp(
          theme: buildAppTheme(Brightness.light),
          home: const LoginPage(),
        ),
      ),
    );
    return state;
  }

  testWidgets('shows server address, credentials and login action', (tester) async {
    final state = await pumpLogin(tester);
    expect(find.text('登录你的科研工作台'), findsOneWidget);
    expect(find.text('邮箱'), findsOneWidget);
    expect(find.text('密码'), findsOneWidget);
    expect(find.textContaining('127.0.0.1:8000/api/v1'), findsOneWidget);
    expect(find.widgetWithText(FilledButton, '登录'), findsOneWidget);
    state.dispose();
  });

  testWidgets('validates empty credentials before calling the server', (tester) async {
    final state = await pumpLogin(tester);
    await tester.tap(find.widgetWithText(FilledButton, '登录'));
    await tester.pump();
    expect(find.text('请填写有效邮箱'), findsOneWidget);
    expect(find.text('请填写密码'), findsOneWidget);
    state.dispose();
  });

  testWidgets('registration mode asks for a display name and 10-char password', (tester) async {
    final state = await pumpLogin(tester);
    await tester.tap(find.text('没有账号？去注册'));
    await tester.pump();
    expect(find.text('显示名称'), findsOneWidget);
    expect(find.text('密码（至少 10 位）'), findsOneWidget);
    expect(find.widgetWithText(FilledButton, '注册'), findsOneWidget);
    state.dispose();
  });
}
