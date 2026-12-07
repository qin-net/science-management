import 'package:flutter/foundation.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../core/session_store.dart';

enum AuthStatus { booting, signedOut, signedIn }

class AppState extends ChangeNotifier {
  AppState({required this.store, String? initialBaseUrl})
    : _baseUrl = ApiClient.normalizeBaseUrl(initialBaseUrl ?? defaultApiBaseUrl),
      _api = ApiClient(baseUrl: initialBaseUrl ?? defaultApiBaseUrl);

  final SessionStore store;
  late ApiClient _api;
  String _baseUrl;
  AuthStatus _status = AuthStatus.booting;
  User? _user;
  List<Workspace> _workspaces = const [];
  String? _selectedWorkspaceId;
  ApiException? _error;

  ApiClient get api => _api;
  String get baseUrl => _baseUrl;
  AuthStatus get status => _status;
  User? get user => _user;
  List<Workspace> get workspaces => _workspaces;
  ApiException? get error => _error;

  Workspace? get selectedWorkspace {
    for (final workspace in _workspaces) {
      if (workspace.id == _selectedWorkspaceId) return workspace;
    }
    return _workspaces.isEmpty ? null : _workspaces.first;
  }

  Future<void> bootstrap() async {
    try {
      final data = await store.load(_baseUrl);
      _baseUrl = ApiClient.normalizeBaseUrl(data.baseUrl);
      _api = ApiClient(baseUrl: _baseUrl, cookie: data.cookie);
      if (data.cookie == null || data.cookie!.isEmpty) {
        _status = AuthStatus.signedOut;
      } else {
        final me = await _api.get('/auth/me');
        _user = User.fromJson(me);
        _status = AuthStatus.signedIn;
        await refreshWorkspaces();
      }
    } on ApiException catch (failure) {
      if (failure.status == 401) {
        await _clearSession();
        _status = AuthStatus.signedOut;
      } else {
        _error = failure;
        _status = AuthStatus.signedOut;
      }
    } catch (failure) {
      _error = ApiException(0, 'backend_unreachable', failure.toString());
      _status = AuthStatus.signedOut;
    }
    notifyListeners();
  }

  Future<void> signIn({
    required String baseUrl,
    required String email,
    required String password,
  }) async {
    _error = null;
    _baseUrl = ApiClient.normalizeBaseUrl(baseUrl);
    _api = ApiClient(baseUrl: _baseUrl);
    notifyListeners();
    final payload = await _api.post(
      '/auth/login',
      body: {'email': email.trim(), 'password': password},
    );
    await _acceptSession(payload);
  }

  Future<void> register({
    required String baseUrl,
    required String email,
    required String password,
    required String displayName,
  }) async {
    _error = null;
    _baseUrl = ApiClient.normalizeBaseUrl(baseUrl);
    _api = ApiClient(baseUrl: _baseUrl);
    notifyListeners();
    final payload = await _api.post(
      '/auth/register',
      body: {
        'email': email.trim(),
        'password': password,
        'display_name': displayName.trim(),
      },
    );
    await _acceptSession(payload);
  }

  Future<void> _acceptSession(dynamic payload) async {
    _user = User.fromJson(payload);
    _status = AuthStatus.signedIn;
    await store.save(
      baseUrl: _baseUrl,
      cookie: _api.cookie,
      userJson: _user!.toJson(),
    );
    await refreshWorkspaces();
    notifyListeners();
  }

  Future<void> refreshWorkspaces() async {
    if (_status != AuthStatus.signedIn) return;
    final payload = await _api.get('/workspaces');
    _workspaces = jsonList(payload).map(Workspace.fromJson).toList();
    if (_selectedWorkspaceId == null ||
        !_workspaces.any((item) => item.id == _selectedWorkspaceId)) {
      _selectedWorkspaceId = _workspaces.isEmpty ? null : _workspaces.first.id;
    }
    notifyListeners();
  }

  void selectWorkspace(String workspaceId) {
    _selectedWorkspaceId = workspaceId;
    notifyListeners();
  }

  Future<void> changeBaseUrl(String value) async {
    final normalized = ApiClient.normalizeBaseUrl(value);
    await store.saveBaseUrl(normalized);
    if (normalized != _baseUrl) {
      _baseUrl = normalized;
      _api = ApiClient(baseUrl: normalized);
      await _clearSession();
      _status = AuthStatus.signedOut;
      _user = null;
      _workspaces = const [];
      _selectedWorkspaceId = null;
      notifyListeners();
    }
  }

  Future<void> signOut() async {
    try {
      await _api.post('/auth/logout');
    } catch (_) {
      // A failed logout still clears the local session.
    }
    await _clearSession();
    _status = AuthStatus.signedOut;
    _user = null;
    _workspaces = const [];
    _selectedWorkspaceId = null;
    notifyListeners();
  }

  Future<void> expireSession() async {
    await _clearSession();
    _status = AuthStatus.signedOut;
    _user = null;
    _workspaces = const [];
    _selectedWorkspaceId = null;
    _error = const ApiException(401, 'session_expired', 'session expired');
    notifyListeners();
  }

  Future<void> _clearSession() async {
    _api.clearSession();
    await store.clearSession();
  }

  void setError(ApiException? failure) {
    _error = failure;
    notifyListeners();
  }

  @override
  void dispose() {
    _api.close();
    super.dispose();
  }
}
