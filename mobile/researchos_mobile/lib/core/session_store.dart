import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

class SessionData {
  const SessionData({required this.baseUrl, this.cookie, this.userJson});

  final String baseUrl;
  final String? cookie;
  final Map<String, dynamic>? userJson;
}

/// The cookie is the server-issued session token. It is stored in app-private
/// preferences; never logged and never written to the repository.
class SessionStore {
  static const baseUrlKey = 'researchos.api_base_url';
  static const cookieKey = 'researchos.session_cookie';
  static const userKey = 'researchos.user_json';

  Future<SessionData> load(String fallbackBaseUrl) async {
    final prefs = await SharedPreferences.getInstance();
    final rawUser = prefs.getString(userKey);
    Map<String, dynamic>? user;
    if (rawUser != null) {
      try {
        final decoded = jsonDecode(rawUser);
        if (decoded is Map<String, dynamic>) user = decoded;
      } catch (_) {
        user = null;
      }
    }
    return SessionData(
      baseUrl: prefs.getString(baseUrlKey) ?? fallbackBaseUrl,
      cookie: prefs.getString(cookieKey),
      userJson: user,
    );
  }

  Future<void> save({
    required String baseUrl,
    String? cookie,
    Map<String, dynamic>? userJson,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(baseUrlKey, baseUrl);
    if (cookie == null || cookie.isEmpty) {
      await prefs.remove(cookieKey);
    } else {
      await prefs.setString(cookieKey, cookie);
    }
    if (userJson == null) {
      await prefs.remove(userKey);
    } else {
      await prefs.setString(userKey, jsonEncode(userJson));
    }
  }

  Future<void> saveBaseUrl(String baseUrl) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(baseUrlKey, baseUrl);
  }

  Future<void> clearSession() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(cookieKey);
    await prefs.remove(userKey);
  }
}
