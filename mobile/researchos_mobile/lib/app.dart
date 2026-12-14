import 'package:flutter/material.dart';

import 'features/auth/login_page.dart';
import 'features/shell/app_shell.dart';
import 'state/app_scope.dart';
import 'state/app_state.dart';
import 'ui/theme.dart';

class ResearchOsApp extends StatefulWidget {
  const ResearchOsApp({super.key, required this.state});

  final AppState state;

  @override
  State<ResearchOsApp> createState() => _ResearchOsAppState();
}

class _ResearchOsAppState extends State<ResearchOsApp> {
  final _navigatorKey = GlobalKey<NavigatorState>();
  late AuthStatus _lastStatus;

  @override
  void initState() {
    super.initState();
    _lastStatus = widget.state.status;
    widget.state.addListener(_onStateChanged);
    widget.state.bootstrap();
  }

  void _onStateChanged() {
    final status = widget.state.status;
    if (status == AuthStatus.signedOut && _lastStatus != AuthStatus.signedOut) {
      // Pushed detail pages sit above the auth gate; return to it so a 401
      // cannot leave the user on a stale page with polling timers.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        _navigatorKey.currentState?.popUntil((route) => route.isFirst);
      });
    }
    _lastStatus = status;
  }

  @override
  void dispose() {
    widget.state.removeListener(_onStateChanged);
    widget.state.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AppScope(
      state: widget.state,
      child: MaterialApp(
        navigatorKey: _navigatorKey,
        title: 'ResearchOS',
        debugShowCheckedModeBanner: false,
        theme: buildAppTheme(Brightness.light),
        darkTheme: buildAppTheme(Brightness.dark),
        home: _AuthGate(state: widget.state),
      ),
    );
  }
}

class _AuthGate extends StatelessWidget {
  const _AuthGate({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: state,
      builder: (context, _) {
        return switch (state.status) {
          AuthStatus.booting => const _BootScreen(),
          AuthStatus.signedOut => const LoginPage(),
          AuthStatus.signedIn => const AppShell(),
        };
      },
    );
  }
}

class _BootScreen extends StatelessWidget {
  const _BootScreen();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 76,
              height: 76,
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.primaryContainer,
                borderRadius: BorderRadius.circular(16),
              ),
              child: Icon(
                Icons.science_outlined,
                size: 36,
                color: Theme.of(context).colorScheme.onPrimaryContainer,
              ),
            ),
            const SizedBox(height: 20),
            Text(
              'ResearchOS',
              style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 18),
            const SizedBox(
              width: 22,
              height: 22,
              child: CircularProgressIndicator(strokeWidth: 2.4),
            ),
          ],
        ),
      ),
    );
  }
}
