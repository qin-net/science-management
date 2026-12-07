import 'package:flutter/material.dart';

import 'app.dart';
import 'core/session_store.dart';
import 'state/app_state.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(ResearchOsApp(state: AppState(store: SessionStore())));
}
