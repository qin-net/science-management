import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

// The backend export route accepts exactly docx/pdf/tex. Text source is shown
// for review; binary formats are saved to the app documents directory and
// handed to the system viewer.
const _exportFormats = <String, String>{
  'docx': 'DOCX',
  'pdf': 'PDF',
  'tex': 'LaTeX',
};

class ManuscriptDetailPage extends StatefulWidget {
  const ManuscriptDetailPage({
    super.key,
    required this.project,
    required this.question,
  });

  final Project project;
  final Map<String, dynamic> question;

  @override
  State<ManuscriptDetailPage> createState() => _ManuscriptDetailPageState();
}

class _ManuscriptData {
  const _ManuscriptData({required this.latest, required this.versions});

  final Map<String, dynamic>? latest;
  final List<Map<String, dynamic>> versions;
}

class _ManuscriptDetailPageState extends State<ManuscriptDetailPage> {
  final TextEditingController _title = TextEditingController();
  final TextEditingController _outline = TextEditingController();
  final TextEditingController _draft = TextEditingController();
  final TextEditingController _plan = TextEditingController();

  Future<_ManuscriptData>? _future;
  bool _editing = false;
  bool _saving = false;
  String? _saveError;
  int _expectedVersion = 0;
  List<Map<String, dynamic>> _citations = const [];
  List<Map<String, dynamic>> _chapters = const [];

  String get _questionId => textOf(widget.question['id']);

  String get _base =>
      '/projects/${widget.project.id}/research-questions/$_questionId/manuscript';

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _future ??= _load();
  }

  @override
  void dispose() {
    _title.dispose();
    _outline.dispose();
    _draft.dispose();
    _plan.dispose();
    super.dispose();
  }

  Future<_ManuscriptData> _load() async {
    final api = AppScope.of(context).api;
    try {
      final payload = jsonMap(await api.get('$_base?offset=0&limit=10'));
      final latest = payload['latest'] == null
          ? null
          : jsonMap(payload['latest']);
      final versions = jsonList(payload['versions']).map(jsonMap).toList();
      return _ManuscriptData(latest: latest, versions: versions);
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await AppScope.of(context).expireSession();
      }
      rethrow;
    }
  }

  Future<void> _reload() async {
    final future = _load();
    if (mounted) setState(() => _future = future);
    try {
      await future;
    } catch (_) {
      // FutureBuilder renders the real error with a retry action.
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final canWrite =
        (state.selectedWorkspace?.canWrite ?? false) && widget.project.active;
    final questionText = textOf(widget.question['question'], '研究问题');
    return Scaffold(
      appBar: AppBar(
        title: Text(
          '稿件 · $questionText',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
        ),
        actions: [
          IconButton(
            tooltip: '刷新',
            onPressed: _editing ? null : _reload,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: FutureBuilder<_ManuscriptData>(
        future: _future,
        builder: (context, snapshot) {
          if (snapshot.connectionState != ConnectionState.done) {
            return const LoadingView(label: '正在加载稿件…');
          }
          if (snapshot.hasError) {
            return ListView(
              padding: const EdgeInsets.all(16),
              children: [ErrorView(error: snapshot.error!, onRetry: _reload)],
            );
          }
          final data = snapshot.data;
          if (data == null) return const SizedBox.shrink();
          if (_editing) return _editor(context, data);
          return _viewer(context, data, canWrite);
        },
      ),
    );
  }

  Widget _viewer(BuildContext context, _ManuscriptData data, bool canWrite) {
    final theme = Theme.of(context);
    final latest = data.latest;
    final questionText = textOf(widget.question['question'], '研究问题');
    if (latest == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          PageHeader(title: questionText, subtitle: '这个研究问题还没有稿件'),
          if (!widget.project.active)
            const Panel(title: '只读', child: Text('项目已归档，稿件内容只读。'))
          else if (!canWrite)
            const Panel(title: '只读', child: Text('你的角色无权创建稿件。')),
          const Panel(
            child: EmptyView(message: '还没有稿件。', icon: Icons.article_outlined),
          ),
          if (canWrite)
            Center(
              child: FilledButton.icon(
                onPressed: () => _startEditing(null),
                icon: const Icon(Icons.add),
                label: const Text('新建稿件'),
              ),
            ),
        ],
      );
    }

    final versionNo = optionalInt(latest['version_no']) ?? 1;
    final citations = jsonList(latest['citations']).map(jsonMap).toList();
    final chapters = jsonList(latest['chapters']).map(jsonMap).toList();
    final structure = jsonList(latest['structure']).map(jsonMap).toList();
    final outline = textOf(latest['outline']);
    final draft = textOf(latest['draft']);
    final planVersion = optionalInt(latest['plan_version']);

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: textOf(latest['title'], '未命名稿件'),
          subtitle: '第 $versionNo 版 · $questionText',
          actions: [
            if (canWrite)
              FilledButton.icon(
                onPressed: () => _startEditing(latest),
                icon: const Icon(Icons.edit_outlined),
                label: const Text('修订稿件'),
              ),
          ],
        ),
        if (!widget.project.active)
          const Panel(title: '只读', child: Text('项目已归档，稿件内容只读。'))
        else if (!canWrite)
          const Panel(title: '只读', child: Text('你的角色无权修改稿件。')),
        Panel(
          title: '稿件信息',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InfoRow('标题', textOf(latest['title'], '未命名稿件')),
              InfoRow('版本', '第 $versionNo 版'),
              if (planVersion != null) InfoRow('研究方案版本', '第 $planVersion 版'),
              InfoRow('创建时间', formatTime(dateOf(latest['created_at']))),
            ],
          ),
        ),
        if (outline.isNotEmpty)
          Panel(title: '大纲', child: SelectableText(outline)),
        if (draft.isNotEmpty) Panel(title: '草稿', child: SelectableText(draft)),
        if (outline.isEmpty && draft.isEmpty)
          const Panel(title: '内容', child: Text('这个版本没有大纲或草稿内容。')),
        if (chapters.isNotEmpty)
          Panel(
            title: '章节确认',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final chapter in chapters)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(textOf(chapter['title'], '未命名章节')),
                    trailing: StatusBadge(
                      label: textOf(chapter['status']) == 'confirmed'
                          ? '已确认'
                          : '待确认',
                      tone: textOf(chapter['status']) == 'confirmed'
                          ? BadgeTone.success
                          : BadgeTone.neutral,
                    ),
                  ),
              ],
            ),
          ),
        if (structure.isNotEmpty)
          Panel(
            title: '章节结构',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final section in structure)
                  Padding(
                    padding: EdgeInsets.only(
                      left: ((optionalInt(section['level']) ?? 1) - 1) * 12.0,
                      top: 4,
                      bottom: 4,
                    ),
                    child: Row(
                      children: [
                        Text(
                          textOf(section['source']) == 'draft' ? '草稿' : '大纲',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(child: Text(textOf(section['title']))),
                        Text(
                          '第 ${optionalInt(section['line']) ?? 0} 行',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        _citationsPanel(context, citations),
        Panel(
          title: '导出',
          subtitle: '通过后端导出当前第 $versionNo 版 DOCX / PDF / LaTeX',
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final entry in _exportFormats.entries)
                OutlinedButton.icon(
                  onPressed: () => _export(versionNo, entry.key, entry.value),
                  icon: const Icon(Icons.download_outlined, size: 18),
                  label: Text('导出 ${entry.value}'),
                ),
            ],
          ),
        ),
        if (data.versions.length > 1)
          Panel(
            title: '历史版本',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final version in data.versions)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    leading: const Icon(Icons.history),
                    title: Text(
                      '第 ${optionalInt(version['version_no']) ?? 1} 版',
                    ),
                    subtitle: Text(formatTime(dateOf(version['created_at']))),
                    trailing: optionalInt(version['version_no']) == versionNo
                        ? const StatusBadge(
                            label: '当前',
                            tone: BadgeTone.success,
                          )
                        : null,
                  ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _citationsPanel(
    BuildContext context,
    List<Map<String, dynamic>> citations,
  ) {
    final theme = Theme.of(context);
    return Panel(
      title: '原文引用',
      subtitle: '共 ${citations.length} 条',
      child: citations.isEmpty
          ? const Text('未附证据。')
          : Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final citation in citations)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Icon(
                          Icons.link,
                          size: 16,
                          color: theme.colorScheme.outline,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '[[cite:${textOf(citation['key'])}]]',
                                style: const TextStyle(fontFamily: 'monospace'),
                              ),
                              Text(
                                '${textOf(citation['paper_title'], '未命名文献')}'
                                ' · 第 ${optionalInt(citation['page_no']) ?? 0} 页',
                                style: theme.textTheme.bodySmall,
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(width: 8),
                        StatusBadge(
                          label: _citationStatusLabel(
                            textOf(citation['status']),
                          ),
                          tone: textOf(citation['status']) == 'current'
                              ? BadgeTone.success
                              : BadgeTone.warning,
                        ),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }

  String _citationStatusLabel(String status) => switch (status) {
    'current' => '当前',
    'superseded_version' => 'PDF 已换版',
    'superseded_parse' => 'PDF 已重新解析',
    'missing' => '来源已不可用',
    _ => status.isEmpty ? '未知' : status,
  };

  Widget _editor(BuildContext context, _ManuscriptData data) {
    final theme = Theme.of(context);
    final latest = data.latest;
    final nextVersion =
        (latest == null ? 0 : optionalInt(latest['version_no']) ?? 0) + 1;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: latest == null ? '新建稿件' : '修订稿件',
          subtitle:
              '将保存为第 $nextVersion 版 · ${textOf(widget.question['question'], '研究问题')}',
          actions: [
            TextButton(
              onPressed: _saving
                  ? null
                  : () => setState(() => _editing = false),
              child: const Text('取消'),
            ),
          ],
        ),
        if (_saveError != null) ErrorView(error: _saveError!),
        Panel(
          title: '内容',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _title,
                enabled: !_saving,
                maxLength: 200,
                decoration: const InputDecoration(
                  labelText: '稿件标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _plan,
                enabled: !_saving,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: '关联研究方案版本（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _outline,
                enabled: !_saving,
                minLines: 4,
                maxLines: 10,
                maxLength: 8000,
                decoration: const InputDecoration(
                  labelText: '大纲',
                  alignLabelWithHint: true,
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _draft,
                enabled: !_saving,
                minLines: 8,
                maxLines: 18,
                maxLength: 16000,
                decoration: const InputDecoration(
                  labelText: '草稿',
                  alignLabelWithHint: true,
                  border: OutlineInputBorder(),
                ),
              ),
            ],
          ),
        ),
        if (latest != null)
          Panel(
            title: '保留的引用与章节',
            subtitle: '保存时保留已加载的绑定与章节确认',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('原文引用绑定：${_citations.length} 条'),
                if (_citations.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      _citations
                          .map((citation) => '[[cite:${citation['key']}]]')
                          .join('、'),
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontFamily: 'monospace',
                      ),
                    ),
                  ),
                const SizedBox(height: 6),
                Text('章节确认：${_chapters.length} 条'),
                if (_chapters.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      _chapters
                          .map(
                            (chapter) =>
                                '${chapter['title']}'
                                '（${chapter['status'] == 'confirmed' ? '已确认' : '待确认'}）',
                          )
                          .join('、'),
                      style: theme.textTheme.bodySmall,
                    ),
                  ),
              ],
            ),
          ),
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: Text(
            '提示：在大纲或草稿中使用 [[cite:引用键]] 标记出处；'
            '引用键必须与已保留的绑定一一对应。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ),
        FilledButton.icon(
          onPressed: _saving ? null : _save,
          icon: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.save_outlined),
          label: Text(_saving ? '保存中…' : '保存稿件新版本'),
        ),
      ],
    );
  }

  void _startEditing(Map<String, dynamic>? latest) {
    setState(() {
      _editing = true;
      _saveError = null;
      _title.text = latest == null ? '' : textOf(latest['title']);
      _outline.text = latest == null ? '' : textOf(latest['outline']);
      _draft.text = latest == null ? '' : textOf(latest['draft']);
      final planVersion = latest == null
          ? null
          : optionalInt(latest['plan_version']);
      _plan.text = planVersion?.toString() ?? '';
      _expectedVersion = latest == null
          ? 0
          : optionalInt(latest['version_no']) ?? 0;
      _citations = latest == null
          ? const <Map<String, dynamic>>[]
          : jsonList(latest['citations'])
                .map(jsonMap)
                .where((citation) => textOf(citation['status']) == 'current')
                .map(
                  (citation) => <String, dynamic>{
                    'key': textOf(citation['key']),
                    'block_id': textOf(citation['block_id']),
                  },
                )
                .toList();
      _chapters = latest == null
          ? const <Map<String, dynamic>>[]
          : jsonList(latest['chapters'])
                .map(jsonMap)
                .map(
                  (chapter) => <String, dynamic>{
                    'title': textOf(chapter['title']),
                    'status': textOf(chapter['status'], 'planned'),
                  },
                )
                .toList();
    });
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    if (title.isEmpty) {
      showErrorSnack(context, '请填写稿件标题');
      return;
    }
    if (_outline.text.trim().isEmpty && _draft.text.trim().isEmpty) {
      showErrorSnack(context, '大纲或草稿至少填写一项');
      return;
    }
    final planText = _plan.text.trim();
    int? planVersion;
    if (planText.isNotEmpty) {
      planVersion = int.tryParse(planText);
      if (planVersion == null || planVersion < 1) {
        showErrorSnack(context, '研究方案版本必须是正整数');
        return;
      }
    }
    final api = AppScope.of(context).api;
    setState(() {
      _saving = true;
      _saveError = null;
    });
    try {
      await api.put(_base, {
        'title': title,
        'outline': _outline.text,
        'draft': _draft.text,
        'plan_version': planVersion,
        'citations': _citations,
        'chapters': _chapters,
        'expected_version': _expectedVersion,
      });
      if (!mounted) return;
      setState(() {
        _saving = false;
        _editing = false;
      });
      showSuccessSnack(context, '稿件已保存为第 ${_expectedVersion + 1} 版');
      await _reload();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.of(context).expireSession();
        return;
      }
      setState(() {
        _saving = false;
        _saveError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _saveError = error.toString();
      });
    }
  }

  Future<void> _export(int versionNo, String format, String label) async {
    final api = AppScope.of(context).api;
    try {
      final result = await api.fetchBytes(
        '$_base/versions/$versionNo/export?format=$format',
      );
      if (format != 'tex') {
        final directory = await getApplicationDocumentsDirectory();
        final file = File(
          '${directory.path}/manuscript-v$versionNo.$format',
        );
        await file.writeAsBytes(result.bytes, flush: true);
        if (!mounted) return;
        final opened = await OpenFilex.open(file.path);
        if (!mounted) return;
        if (opened.type == ResultType.done) {
          showSuccessSnack(context, '已导出第 $versionNo 版到 ${file.path}');
        } else {
          showSuccessSnack(
            context,
            '已保存到 ${file.path}，但无法打开：${opened.message}',
          );
        }
        return;
      }
      final text = utf8.decode(result.bytes, allowMalformed: true);
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text('导出 $label · 第 $versionNo 版'),
          content: ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 420),
            child: SingleChildScrollView(child: SelectableText(text)),
          ),
          actions: [
            TextButton(
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: text));
                if (dialogContext.mounted) {
                  showSuccessSnack(dialogContext, '已复制导出内容');
                }
              },
              child: const Text('复制'),
            ),
            TextButton(
              onPressed: () async {
                try {
                  final directory = Directory.systemTemp;
                  final file = File(
                    '${directory.path}/manuscript-v$versionNo.$format',
                  );
                  await file.writeAsString(text);
                  if (dialogContext.mounted) {
                    showSuccessSnack(dialogContext, '已保存到 ${file.path}');
                  }
                } catch (error) {
                  if (dialogContext.mounted) {
                    showErrorSnack(dialogContext, error);
                  }
                }
              },
              child: const Text('保存到缓存'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.of(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }
}
