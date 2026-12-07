import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

const defaultApiBaseUrl = 'http://10.0.2.2:8000';

/// A server failure with the same code/details contract as the web client.
class ApiException implements Exception {
  const ApiException(
    this.status,
    this.code,
    this.serverMessage, {
    this.details = const {},
    this.requestId,
  });

  final int status;
  final String code;
  final String serverMessage;
  final Map<String, dynamic> details;
  final String? requestId;

  String get message => describeCode(code, serverMessage);

  @override
  String toString() => message;
}

class ApiBytes {
  const ApiBytes(this.bytes, this.headers);

  final Uint8List bytes;
  final Map<String, String> headers;
}

const _messages = <String, String>{
  'not_authenticated': '请先登录',
  'session_expired': '登录已过期，请重新登录',
  'invalid_credentials': '邮箱或密码不正确',
  'email_taken': '该邮箱已注册',
  'registration_closed': '此服务器已关闭注册',
  'account_inactive': '该账号已停用',
  'password_reset_unavailable': '此服务器未配置账号恢复，请联系管理员',
  'invalid_reset_token': '重置链接无效、已过期或已使用',
  'forbidden': '你的角色无权执行此操作',
  'not_found': '内容不存在，或你无权访问',
  'csrf_rejected': '请求来源未被允许，请检查服务端 ALLOWED_ORIGINS',
  'membership_expired': '这次外部协作已到期，请联系所有者延长',
  'project_archived': '项目已归档，只读',
  'backend_unreachable': '无法连接后端，请检查服务器地址与网络',
  'file_too_large': '文件超过上传上限',
  'not_a_pdf': '这不是有效的 PDF 文件',
  'duplicate_file': '项目里已有相同文件',
  'duplicate_paper': '这篇文献已在项目中',
  'duplicate_doi': '项目里已有相同 DOI 的文献',
  'duplicate_arxiv_id': '项目里已有相同 arXiv ID 的文献',
  'invalid_doi': 'DOI 格式不正确，应形如 10.1234/abc',
  'invalid_arxiv_id': 'arXiv ID 格式不正确，应形如 1706.03762',
  'doi_not_found': 'Crossref 和 OpenAlex 都没有这个 DOI',
  'arxiv_not_found': 'arXiv 没有这个编号的条目',
  'sources_unavailable': '所有来源都没有给出答复，请稍后再试',
  'search_rate_limited': '搜索太频繁，请稍后再试',
  'record_incomplete': '来源给出的记录缺少标题，无法导入',
  'invalid_anchor': '批注所指的文本块已不在这个版本的解析结果里',
  'invalid_anchor_quote': '批注引用的原文与这一稿件版本不一致',
  'version_conflict': '内容已被他人修改，请刷新后再试',
  'invalid_transition': '当前状态不能变更为该状态，请刷新后重试',
  'outcome_fields_required': '该状态缺少必填信息，请补全日期或最终稿版本',
  'invalid_date_order': '投稿、修回、录用、发表日期必须按顺序填写',
  'model_not_configured': '服务器没有配置模型密钥，暂时不能使用模型功能',
  'model_unavailable': '模型服务暂时不可用，请稍后再试',
  'model_busy': '模型服务繁忙，请稍后再试',
  'model_rejected': '模型服务拒绝了这次请求',
  'model_timeout': '模型回答超时，请缩小范围后再试',
  'model_refused': '模型拒绝回答这个问题',
  'model_bad_output': '模型返回的内容无法使用，请重试',
  'model_rate_limited': '使用模型太频繁或今日额度已用完',
  'paperagent_not_configured': 'PaperAgent 尚未配置',
  'paperagent_unreachable': 'PaperAgent 服务不可达',
  'paperagent_auth_failed': 'PaperAgent 拒绝了当前服务凭据',
  'paperagent_attachment_invalid': '附件不合法：请检查文件名、重复项、base64 或大小上限',
  'paperagent_attachment_exists': 'PaperAgent 工作区已有同名附件，请改名后重试',
  'paperagent_message_rejected': 'PaperAgent 拒绝了这次研究问题',
  'paperagent_setup_rejected': 'PaperAgent 拒绝了入口配置',
  'paperagent_work_rejected': 'PaperAgent 拒绝了创建工作参数',
  'paperagent_template_not_found': '所选模板不存在',
  'paperagent_template_forbidden': '无权使用所选模板',
  'paperagent_task_not_started': 'PaperAgent 未在限制的轮询次数内创建任务',
  'paperagent_task_failed': 'PaperAgent 研究任务失败，原因以服务端返回为准',
  'paperagent_output_not_found': '所选文件不在 PaperAgent 工作区',
  'paperagent_no_outputs': 'PaperAgent 还没有可导入的文件或论文',
  'paperagent_not_started': '这次运行没有创建外部工作',
  'paperagent_run_finished': '这次 PaperAgent 运行已经结束',
  'paperagent_pause_ineffective': 'PaperAgent 没有真正暂停任务',
  'paperagent_http_error': 'PaperAgent 返回了 HTTP 错误',
};

String describeCode(String? code, [String? fallback]) {
  if (code != null && _messages.containsKey(code)) return _messages[code]!;
  final message = fallback?.trim();
  if (message != null && message.isNotEmpty) return message;
  return code == null || code.isEmpty ? '未知错误' : code;
}

/// Cookie-based API client. It mirrors the web client and never invents data.
class ApiClient {
  ApiClient({required String baseUrl, String? cookie, http.Client? client})
    : baseUrl = normalizeBaseUrl(baseUrl),
      _cookie = cookie,
      _client = client ?? http.Client();

  static const cookieName = 'ros_session';
  static final _cookiePattern = RegExp('$cookieName=([^;,\\s]+)');

  final String baseUrl;
  final http.Client _client;
  String? _cookie;

  String? get cookie => _cookie;

  static String normalizeBaseUrl(String raw) {
    var value = raw.trim();
    if (value.isEmpty) value = defaultApiBaseUrl;
    if (!value.startsWith('http://') && !value.startsWith('https://')) {
      value = 'http://$value';
    }
    while (value.endsWith('/')) {
      value = value.substring(0, value.length - 1);
    }
    if (!value.endsWith('/api/v1')) value = '$value/api/v1';
    return value;
  }

  Map<String, String> _headers(String? contentType) => {
    'Accept': 'application/json',
    'Content-Type': ?contentType,
    'Cookie': ?_cookie,
  };

  Future<http.Response> _send(
    String method,
    String path, {
    Object? body,
    Uint8List? bytes,
    String? contentType,
    Duration timeout = const Duration(seconds: 45),
  }) async {
    final uri = Uri.parse('$baseUrl$path');
    final request = http.Request(method, uri);
    request.headers.addAll(_headers(contentType));
    if (bytes != null) {
      request.bodyBytes = bytes;
    } else if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }
    try {
      final streamed = await _client.send(request).timeout(timeout);
      final response = await http.Response.fromStream(streamed).timeout(timeout);
      final setCookie = response.headers['set-cookie'];
      if (setCookie != null) {
        final match = _cookiePattern.firstMatch(setCookie);
        if (match != null) _cookie = '$cookieName=${match.group(1)}';
      }
      return response;
    } on TimeoutException {
      throw const ApiException(0, 'backend_unreachable', 'request timed out');
    } on http.ClientException catch (error) {
      throw ApiException(0, 'backend_unreachable', error.message);
    }
  }

  Future<dynamic> request(
    String path, {
    String method = 'GET',
    Object? body,
    Uint8List? bytes,
    String? contentType,
    Duration timeout = const Duration(seconds: 45),
  }) async {
    final response = await _send(
      method,
      path,
      body: body,
      bytes: bytes,
      contentType: contentType,
      timeout: timeout,
    );
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw _failure(response);
    }
    if (response.statusCode == 204 || response.bodyBytes.isEmpty) return null;
    try {
      return jsonDecode(utf8.decode(response.bodyBytes));
    } on FormatException {
      return utf8.decode(response.bodyBytes, allowMalformed: true);
    }
  }

  Future<dynamic> get(String path, {Duration timeout = const Duration(seconds: 45)}) =>
      request(path, timeout: timeout);

  Future<dynamic> post(
    String path, {
    Object? body,
    Duration timeout = const Duration(seconds: 45),
  }) => request(path, method: 'POST', body: body, timeout: timeout);

  Future<dynamic> patch(String path, Object? body) =>
      request(path, method: 'PATCH', body: body);

  Future<dynamic> put(String path, Object? body) =>
      request(path, method: 'PUT', body: body);

  Future<dynamic> delete(String path) => request(path, method: 'DELETE');

  Future<dynamic> uploadPdf(
    String path,
    Uint8List bytes,
    String filename, {
    Duration timeout = const Duration(minutes: 5),
  }) {
    final query = Uri.encodeQueryComponent(filename);
    return request(
      '$path?filename=$query',
      method: 'POST',
      bytes: bytes,
      contentType: 'application/pdf',
      timeout: timeout,
    );
  }

  Future<ApiBytes> fetchBytes(String path, {Duration timeout = const Duration(minutes: 5)}) async {
    final response = await _send('GET', path, timeout: timeout);
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw _failure(response);
    }
    return ApiBytes(response.bodyBytes, response.headers);
  }

  ApiException _failure(http.Response response) {
    Map<String, dynamic>? error;
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic> && decoded['error'] is Map) {
        error = Map<String, dynamic>.from(decoded['error'] as Map);
      }
    } catch (_) {
      // Non-JSON failures (proxy error pages) stay explicit.
    }
    if (error == null) {
      return ApiException(
        response.statusCode,
        'backend_unreachable',
        'HTTP ${response.statusCode}',
      );
    }
    final details = error['details'];
    return ApiException(
      response.statusCode,
      (error['code'] as String?) ?? 'backend_unreachable',
      (error['message'] as String?) ?? '',
      details: details is Map ? Map<String, dynamic>.from(details) : const {},
      requestId: error['request_id'] as String?,
    );
  }

  void clearSession() => _cookie = null;

  void close() => _client.close();
}
