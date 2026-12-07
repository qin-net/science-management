import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';

const _excerptChars = 1200;

const _importLabels = <String, String>{
  'staged': '待导入',
  'imported': '已导入文献库',
  'rejected': '已拒绝（不是 PDF）',
};

class BrowserWorkerPage extends StatelessWidget {
  const BrowserWorkerPage({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    return _BrowserWorkerView(
      project: project,
      workspace: workspace,
      canWrite: canWrite && project.active,
    );
  }
}

class _BrowserWorkerView extends StatefulWidget {
  const _BrowserWorkerView({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_BrowserWorkerView> createState() => _BrowserWorkerViewState();
}

class _BrowserWorkerViewState extends State<_BrowserWorkerView> {
  final _formKey = GlobalKey<FormState>();
  final _urlController = TextEditingController();
  final _timeoutController = TextEditingController();
  final _redirectsController = TextEditingController();

  bool _loading = false;
  bool _refreshing = false;
  bool _expanded = false;
  String? _importingId;
  String? _openingArtifact;
  _BrowserFetch? _result;
  ApiException? _error;
  ApiException? _resultError;
  Future<Uint8List>? _screenshotBytes;

  bool get _canWrite => widget.canWrite;

  String get _basePath =>
      '/projects/${widget.project.id}/browser-fetches';

  @override
  void dispose() {
    _urlController.dispose();
    _timeoutController.dispose();
    _redirectsController.dispose();
    super.dispose();
  }

  void _applyResult(_BrowserFetch fetch) {
    final screenshot = fetch.screenshot == null
        ? null
        : _loadScreenshot(fetch.id);
    if (!mounted) return;
    setState(() {
      _result = fetch;
      _screenshotBytes = screenshot;
    });
  }

  Future<Uint8List> _loadScreenshot(String fetchId) {
    final api = AppScope.read(context).api;
    return api
        .fetchBytes('$_basePath/$fetchId/screenshot')
        .then((value) => value.bytes);
  }

  Future<void> _submitRead() async {
    if (!_canWrite) return;
    if (!(_formKey.currentState?.validate() ?? false)) return;
    final target = _urlController.text.trim();
    if (target.isEmpty) return;

    final body = <String, dynamic>{'url': target};
    final timeoutText = _timeoutController.text.trim();
    if (timeoutText.isNotEmpty) {
      body['timeout_seconds'] = double.parse(timeoutText);
    }
    final redirectsText = _redirectsController.text.trim();
    if (redirectsText.isNotEmpty) {
      body['max_redirects'] = int.parse(redirectsText);
    }

    final state = AppScope.read(context);
    setState(() {
      _loading = true;
      _error = null;
      _resultError = null;
      _result = null;
      _expanded = false;
      _screenshotBytes = null;
    });
    try {
      final payload = await state.api.post(_basePath, body: body);
      if (!mounted) return;
      _applyResult(_BrowserFetch.fromJson(payload));
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _refreshResult() async {
    final current = _result;
    if (current == null || _refreshing) return;
    final state = AppScope.read(context);
    setState(() {
      _refreshing = true;
      _resultError = null;
    });
    try {
      final payload = await state.api.get('$_basePath/${current.id}');
      if (!mounted) return;
      _applyResult(_BrowserFetch.fromJson(payload));
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) setState(() => _resultError = error);
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Future<void> _importDownload(
    _BrowserFetch fetch,
    _BrowserArtifact download,
  ) async {
    if (!_canWrite) return;
    final state = AppScope.read(context);
    setState(() {
      _importingId = download.id;
      _resultError = null;
    });
    try {
      final payload = await state.api.post(
        '$_basePath/${fetch.id}/downloads/${download.id}/import',
      );
      if (!mounted) return;
      final paperId = optionalText(jsonMap(payload)['paper_id']);
      setState(() {
        final current = _result;
        if (current != null) {
          _result = current.withImportedDownload(download.id, paperId);
        }
        _importingId = null;
      });
      showSuccessSnack(context, '已导入文献库并开始解析');
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _importingId = null;
          _resultError = error;
        });
      }
    }
  }

  Future<void> _copyDownloadLink(
    _BrowserFetch fetch,
    _BrowserArtifact download,
  ) async {
    final api = AppScope.read(context).api;
    final url = '${api.baseUrl}'
        '$_basePath/${fetch.id}/downloads/${download.id}/file';
    await Clipboard.setData(ClipboardData(text: url));
    if (mounted) showSuccessSnack(context, '下载链接已复制');
  }

  String _safeFilename(String name, String mediaType) {
    final cleaned = name
        .replaceAll(RegExp(r'[\\/:*?"<>|\x00-\x1f]'), '_')
        .trim();
    final base = cleaned.isEmpty ? 'researchos-download' : cleaned;
    if (base.contains('.')) return base;
    final ext = switch (mediaType.split('/').first) {
      'image' => mediaType == 'image/png' ? '.png' : '.jpg',
      'application' when mediaType.contains('pdf') => '.pdf',
      'audio' => '.m4a',
      _ => '.bin',
    };
    return '$base$ext';
  }

  Future<void> _openRemoteArtifact(
    String url,
    String name,
    String mediaType,
  ) async {
    if (_openingArtifact != null) return;
    setState(() {
      _openingArtifact = url;
      _resultError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await api.fetchBytes(url);
      final directory = await getApplicationDocumentsDirectory();
      final folder = Directory('${directory.path}/ResearchOS');
      await folder.create(recursive: true);
      final file = File(
        '${folder.path}/${_safeFilename(name, mediaType)}',
      );
      await file.writeAsBytes(payload.bytes, flush: true);
      if (!mounted) return;
      final opened = await OpenFilex.open(file.path);
      if (!mounted) return;
      if (opened.type == ResultType.done) {
        showSuccessSnack(context, '已保存到 ${file.path}');
      } else {
        showErrorSnack(
          context,
          '文件已保存到 ${file.path}，但无法打开：${opened.message}',
        );
      }
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _openingArtifact = null);
    }
  }

  Future<void> _openDownload(
    _BrowserFetch fetch,
    _BrowserArtifact download,
  ) {
    final api = AppScope.read(context).api;
    return _openRemoteArtifact(
      '${api.baseUrl}$_basePath/${fetch.id}'
      '/downloads/${download.id}/file',
      download.filename ?? 'download',
      download.mediaType,
    );
  }

  Future<void> _saveScreenshot(
    _BrowserFetch fetch,
    _BrowserArtifact screenshot,
  ) {
    final api = AppScope.read(context).api;
    return _openRemoteArtifact(
      '${api.baseUrl}$_basePath/${fetch.id}/screenshot',
      'screenshot-${fetch.id}',
      screenshot.mediaType.isEmpty ? 'image/png' : screenshot.mediaType,
    );
  }

  Future<void> _openInBrowser(_BrowserFetch fetch) async {
    final target = fetch.finalUrl ?? fetch.requestedUrl;
    final uri = Uri.tryParse(target);
    if (uri == null) {
      showErrorSnack(context, 'URL 无效');
      return;
    }
    final opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
    if (!opened && mounted) {
      showErrorSnack(context, '没有可打开网页的浏览器');
    }
  }

  String? _validateTimeout(String? value) {
    final text = value?.trim() ?? '';
    if (text.isEmpty) return null;
    final parsed = double.tryParse(text);
    if (parsed == null || parsed <= 0 || parsed > 30) return '需在 0–30 秒之间';
    return null;
  }

  String? _validateRedirects(String? value) {
    final text = value?.trim() ?? '';
    if (text.isEmpty) return null;
    final parsed = int.tryParse(text);
    if (parsed == null || parsed < 0 || parsed > 10) return '需在 0–10 之间';
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('网页资料', maxLines: 1, overflow: TextOverflow.ellipsis),
            Text(
              widget.project.name,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
                fontWeight: FontWeight.w400,
              ),
            ),
          ],
        ),
        actions: [
          if (_result != null)
            _refreshing
                ? const Padding(
                    padding: EdgeInsets.all(14),
                    child: SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    ),
                  )
                : IconButton(
                    tooltip: '刷新当前结果',
                    onPressed: _refreshResult,
                    icon: const Icon(Icons.refresh),
                  ),
        ],
      ),
      body: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          if (!_canWrite)
            const Padding(
              padding: EdgeInsets.only(bottom: 12),
              child: ModuleNotice(
                message: '只读成员或已归档项目不能读取网页，也不能导入下载文件。',
                icon: Icons.lock_outline,
              ),
            ),
          _buildReadForm(context),
          const SizedBox(height: 14),
          if (_loading) const LoadingView(label: '正在读取网页…'),
          if (!_loading && _error != null) ...[
            ErrorView(
              error: _error!,
              onRetry: _canWrite ? _submitRead : null,
            ),
            const SizedBox(height: 6),
            Text(
              '可以换一个公开页面重试。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          if (!_loading && _error == null && _result == null)
            const EmptyView(
              message: '还没有读取网页。输入一个公开页面地址开始。',
              icon: Icons.language_outlined,
            ),
          if (!_loading && _result != null) _buildResult(context, _result!),
        ],
      ),
    );
  }

  Widget _buildReadForm(BuildContext context) {
    final enabled = _canWrite && !_loading;
    return Panel(
      title: '读取网页',
      subtitle: '只接受公开 http/https URL。读取失败只表示本次没有取得内容，不代表没有相关研究。',
      child: Form(
        key: _formKey,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            TextFormField(
              controller: _urlController,
              enabled: enabled,
              keyboardType: TextInputType.url,
              textInputAction: TextInputAction.go,
              maxLength: 2048,
              decoration: const InputDecoration(
                labelText: '网页地址',
                hintText: 'https://example.org/page',
                prefixIcon: Icon(Icons.link),
                counterText: '',
              ),
              validator: (value) =>
                  (value == null || value.trim().isEmpty) ? '请输入网页地址' : null,
              onFieldSubmitted: enabled ? (_) => _submitRead() : null,
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: TextFormField(
                    controller: _timeoutController,
                    enabled: enabled,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    decoration: const InputDecoration(
                      labelText: '超时（秒）',
                      hintText: '默认',
                    ),
                    validator: _validateTimeout,
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: TextFormField(
                    controller: _redirectsController,
                    enabled: enabled,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(
                      labelText: '最大跳转',
                      hintText: '默认',
                    ),
                    validator: _validateRedirects,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            Align(
              alignment: Alignment.centerRight,
              child: FilledButton.icon(
                onPressed: enabled ? _submitRead : null,
                icon: _loading
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.travel_explore),
                label: Text(_loading ? '正在读取…' : '读取网页'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildResult(BuildContext context, _BrowserFetch result) {
    final theme = Theme.of(context);
    final text = result.text ?? '';
    final excerpt = _expanded || text.length <= _excerptChars
        ? text
        : text.substring(0, _excerptChars);
    final finalUrl = result.finalUrl ?? result.requestedUrl;
    final screenshot = result.screenshot;

    return Panel(
      title: result.title?.trim().isNotEmpty == true
          ? result.title!.trim()
          : '（无标题）',
      trailing: Wrap(
        spacing: 6,
        children: [
          StatusBadge(
            label: result.status == 'succeeded' ? '抓取成功' : '抓取失败',
            tone: statusTone(result.status),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '抓取于 ${formatTime(result.fetchedAt)}（UTC 记录）',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 8),
          SelectableText(
            finalUrl,
            style: theme.textTheme.bodySmall?.copyWith(
              fontFamily: 'monospace',
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () => _openInBrowser(result),
              icon: const Icon(Icons.open_in_browser, size: 18),
              label: const Text('在浏览器打开'),
            ),
          ),
          if (finalUrl != result.requestedUrl)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '请求地址：${result.requestedUrl}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (result.status == 'failed')
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: _FailureNotice(
                code: result.errorCode,
                message: result.errorMessage,
              ),
            ),
          if (screenshot != null) ...[
            const SizedBox(height: 12),
            _buildScreenshot(context, result, screenshot),
          ],
          const SizedBox(height: 12),
          if (text.isNotEmpty) ...[
            Text(excerpt, style: theme.textTheme.bodyMedium),
            if (text.length > _excerptChars)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton(
                  onPressed: () => setState(() => _expanded = !_expanded),
                  child: Text(_expanded ? '收起正文' : '展开正文'),
                ),
              ),
            if (result.textTruncated)
              Text(
                '正文过长，服务器已截断到上限。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
          ] else
            Text(
              '本次未提取到正文。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          if (result.downloads.isNotEmpty) ...[
            const SizedBox(height: 16),
            Text(
              '下载（${result.downloads.length}）',
              style: theme.textTheme.titleSmall,
            ),
            const SizedBox(height: 4),
            for (final download in result.downloads)
              _buildDownload(context, result, download),
          ],
          if (_resultError != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: ErrorView(error: _resultError!),
            ),
        ],
      ),
    );
  }

  Widget _buildScreenshot(
    BuildContext context,
    _BrowserFetch fetch,
    _BrowserArtifact screenshot,
  ) {
    final theme = Theme.of(context);
    final future = _screenshotBytes;
    if (future == null) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        FutureBuilder<Uint8List>(
          future: future,
          builder: (context, snapshot) {
            if (snapshot.connectionState != ConnectionState.done) {
              return const Center(
                child: Padding(
                  padding: EdgeInsets.all(12),
                  child: CircularProgressIndicator(),
                ),
              );
            }
            if (snapshot.hasError) {
              return ErrorView(
                error: snapshot.error!,
                onRetry: () => setState(
                  () => _screenshotBytes = _loadScreenshot(fetch.id),
                ),
              );
            }
            final bytes = snapshot.data;
            if (bytes == null || bytes.isEmpty) {
              return const EmptyView(
                message: '截图内容为空',
                icon: Icons.image_not_supported_outlined,
              );
            }
            return GestureDetector(
              onTap: () => _openScreenshot(context, bytes),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Image.memory(bytes, fit: BoxFit.contain),
              ),
            );
          },
        ),
        const SizedBox(height: 4),
        Row(
          children: [
            Expanded(
              child: Text(
                '截图 · ${formatBytes(screenshot.sizeBytes)}'
                '${screenshot.mediaType.isEmpty ? '' : ' · ${screenshot.mediaType}'}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
            TextButton.icon(
              onPressed: _openingArtifact == null
                  ? () => _saveScreenshot(fetch, screenshot)
                  : null,
              icon: const Icon(Icons.save_alt, size: 18),
              label: const Text('保存并打开'),
            ),
          ],
        ),
      ],
    );
  }

  void _openScreenshot(BuildContext context, Uint8List bytes) {
    showDialog<void>(
      context: context,
      builder: (context) => Dialog(
        backgroundColor: Colors.transparent,
        insetPadding: const EdgeInsets.all(12),
        child: InteractiveViewer(
          maxScale: 4,
          child: Image.memory(bytes),
        ),
      ),
    );
  }

  Widget _buildDownload(
    BuildContext context,
    _BrowserFetch fetch,
    _BrowserArtifact download,
  ) {
    final theme = Theme.of(context);
    final importing = _importingId == download.id;
    final status = download.importStatus;
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(
                Icons.attach_file,
                size: 16,
                color: theme.colorScheme.outline,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  download.filename ?? '下载文件',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodyMedium,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                formatBytes(download.sizeBytes),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
          if (download.mediaType.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                download.mediaType,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (status != null)
                StatusBadge(
                  label: _importLabels[status] ?? status,
                  tone: _importTone(status),
                ),
              TextButton.icon(
                onPressed: _openingArtifact == null
                    ? () => _openDownload(fetch, download)
                    : null,
                icon: const Icon(Icons.save_alt, size: 16),
                label: const Text('保存并打开'),
              ),
              TextButton.icon(
                onPressed: () => _copyDownloadLink(fetch, download),
                icon: const Icon(Icons.link, size: 16),
                label: const Text('复制下载链接'),
              ),
              if (status == 'staged' && _canWrite)
                FilledButton.tonalIcon(
                  onPressed: _importingId == null
                      ? () => _importDownload(fetch, download)
                      : null,
                  icon: importing
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.upload_file, size: 16),
                  label: Text(importing ? '导入中…' : '导入文献库并解析'),
                ),
            ],
          ),
          if (status == 'imported' && download.paperId != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: SelectableText(
                '已导入文献 · ${download.paperId}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  static BadgeTone _importTone(String status) => switch (status) {
    'imported' => BadgeTone.success,
    'rejected' => BadgeTone.danger,
    _ => BadgeTone.warning,
  };
}

class _FailureNotice extends StatelessWidget {
  const _FailureNotice({this.code, this.message});

  final String? code;
  final String? message;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final detail = message?.trim();
    final errorCode = code?.trim();
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer.withValues(alpha: 0.55),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            Icons.error_outline,
            size: 18,
            color: theme.colorScheme.onErrorContainer,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              detail == null || detail.isEmpty
                  ? (errorCode == null || errorCode.isEmpty
                        ? '本次抓取失败。'
                        : '本次抓取失败：$errorCode')
                  : detail,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onErrorContainer,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _BrowserArtifact {
  const _BrowserArtifact({
    required this.id,
    required this.filename,
    required this.mediaType,
    required this.sizeBytes,
    required this.importStatus,
    required this.paperId,
  });

  final String id;
  final String? filename;
  final String mediaType;
  final int sizeBytes;
  final String? importStatus;
  final String? paperId;

  factory _BrowserArtifact.fromJson(dynamic value) {
    final map = jsonMap(value);
    return _BrowserArtifact(
      id: textOf(map['id']),
      filename: optionalText(map['filename']),
      mediaType: textOf(map['media_type']),
      sizeBytes: optionalInt(map['size_bytes']) ?? 0,
      importStatus: optionalText(map['import_status']),
      paperId: optionalText(map['paper_id']),
    );
  }

  _BrowserArtifact copyWith({String? importStatus, String? paperId}) {
    return _BrowserArtifact(
      id: id,
      filename: filename,
      mediaType: mediaType,
      sizeBytes: sizeBytes,
      importStatus: importStatus ?? this.importStatus,
      paperId: paperId ?? this.paperId,
    );
  }
}

class _BrowserFetch {
  const _BrowserFetch({
    required this.id,
    required this.requestedUrl,
    required this.finalUrl,
    required this.title,
    required this.text,
    required this.textTruncated,
    required this.status,
    required this.errorCode,
    required this.errorMessage,
    required this.fetchedAt,
    required this.screenshot,
    required this.downloads,
  });

  final String id;
  final String requestedUrl;
  final String? finalUrl;
  final String? title;
  final String? text;
  final bool textTruncated;
  final String status;
  final String? errorCode;
  final String? errorMessage;
  final DateTime? fetchedAt;
  final _BrowserArtifact? screenshot;
  final List<_BrowserArtifact> downloads;

  factory _BrowserFetch.fromJson(dynamic value) {
    final map = jsonMap(value);
    final screenshot = map['screenshot'];
    return _BrowserFetch(
      id: textOf(map['id']),
      requestedUrl: textOf(map['requested_url']),
      finalUrl: optionalText(map['final_url']),
      title: optionalText(map['title']),
      text: optionalText(map['text']),
      textTruncated: boolOf(map['text_truncated']),
      status: textOf(map['status'], 'failed'),
      errorCode: optionalText(map['error_code']),
      errorMessage: optionalText(map['error_message']),
      fetchedAt: dateOf(map['fetched_at']),
      screenshot: screenshot == null
          ? null
          : _BrowserArtifact.fromJson(screenshot),
      downloads: [
        for (final item in jsonList(map['downloads']))
          _BrowserArtifact.fromJson(item),
      ],
    );
  }

  _BrowserFetch withImportedDownload(String downloadId, String? paperId) {
    return _BrowserFetch(
      id: id,
      requestedUrl: requestedUrl,
      finalUrl: finalUrl,
      title: title,
      text: text,
      textTruncated: textTruncated,
      status: status,
      errorCode: errorCode,
      errorMessage: errorMessage,
      fetchedAt: fetchedAt,
      screenshot: screenshot,
      downloads: [
        for (final download in downloads)
          download.id == downloadId
              ? download.copyWith(importStatus: 'imported', paperId: paperId)
              : download,
      ],
    );
  }
}
