import 'package:flutter_test/flutter_test.dart';
import 'package:researchos_mobile/core/session_store.dart';
import 'package:researchos_mobile/state/app_state.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('changing the server address normalizes it and signs out', () async {
    SharedPreferences.setMockInitialValues({});
    final state = AppState(
      store: SessionStore(),
      initialBaseUrl: 'http://127.0.0.1:8000',
    );
    expect(state.baseUrl, 'http://127.0.0.1:8000/api/v1');

    await state.changeBaseUrl('example.com:9000/');
    expect(state.baseUrl, 'http://example.com:9000/api/v1');
    expect(state.status, AuthStatus.signedOut);
    expect(state.user, isNull);
    expect(state.workspaces, isEmpty);

    final saved = await SessionStore().load('unused');
    expect(saved.baseUrl, 'http://example.com:9000/api/v1');
    state.dispose();
  });

  test('the same normalized address keeps the session state untouched', () async {
    SharedPreferences.setMockInitialValues({});
    final state = AppState(
      store: SessionStore(),
      initialBaseUrl: 'http://127.0.0.1:8000',
    );
    await state.changeBaseUrl('http://127.0.0.1:8000/api/v1');
    expect(state.status, AuthStatus.booting);
    state.dispose();
  });
}
