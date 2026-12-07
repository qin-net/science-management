import 'dart:io';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

const _maxTitle = 200;
const _maxOutline = 8000;
const _maxDraft = 16000;
const _maxChapters = 40;
const _maxChapterTitle = 120;
const _maxCitations = 10;
const _maxSuggestionChars = 4000;
const _maxRichBlocks = 100;
const _monoStyle = TextStyle(fontFamily: 'monospace', fontSize: 13);

final _citePattern = RegExp(r'\[\[cite:([a-zA-Z0-9_-]{1,32})\]\]');

String _newBlockId() {
  final now = DateTime.now().microsecondsSinceEpoch.toRadixString(36);
  final random = Random().nextInt(1 << 30).toRadixString(36);
  final value = 'b$now$random';
  return value.length <= 40 ? value : value.substring(0, 40);
}

int _codePointOffset(String text, int utf16Offset) {
  if (utf16Offset <= 0) return 0;
  final capped = utf16Offset > text.length ? text.length : utf16Offset;
  return text.substring(0, capped).runes.length;
}

Set<String> _citeKeysIn(String text) =>
    {for (final match in _citePattern.allMatches(text)) match.group(1)!};

bool _hasMalformedCite(String text) =>
    text.replaceAll(_citePattern, '').contains('[[cite:');

List<Map<String, dynamic>> _maps(dynamic value) =>
    [for (final item in jsonList(value)) jsonMap(item)];

/// Deep-copies a JSON map so local edits never mutate another tab's payload.
Map<String, dynamic> _copyMap(Map<String, dynamic> source) =>
    Map<String, dynamic>.from(source);

// ---------------------------------------------------------------------------------------------
// Page shell: pick one research question, then expose the writing workbench tabs.
// ---------------------------------------------------------------------------------------------

class WritingModulesPage extends StatefulWidget {
  const WritingModulesPage({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<WritingModulesPage> createState() => _WritingModulesPageState();
}

class _WritingModulesPageState extends State<WritingModulesPage> {
  static const _pageSize = 20;

  final List<Map<String, dynamic>> _questions = [];
  String? _selectedId;
  bool _loading = true;
  bool _loadingMore = false;
  bool _hasMore = false;
  Object? _error;
  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadQuestions();
    });
  }

  Map<String, dynamic>? get _selectedQuestion {
    for (final question in _questions) {
      if (textOf(question['id']) == _selectedId) return question;
    }
    return null;
  }

  Future<void> _loadQuestions({bool append = false}) async {
    final api = AppScope.read(context).api;
    if (append) {
      setState(() => _loadingMore = true);
    } else {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final offset = append ? _questions.length : 0;
      final payload = jsonMap(
        await api.get(
          '/projects/${widget.project.id}/research-questions'
          '?limit=$_pageSize&offset=$offset',
        ),
      );
      if (!mounted) return;
      final items = _maps(payload['items']);
      setState(() {
        if (!append) _questions.clear();
        for (final item in items) {
          if (!_questions.any((row) => textOf(row['id']) == textOf(item['id']))) {
            _questions.add(item);
          }
        }
        _hasMore = boolOf(payload['has_more']);
        _loading = false;
        _loadingMore = false;
        if (_selectedId == null ||
            !_questions.any((row) => textOf(row['id']) == _selectedId)) {
          _selectedId = _questions.isEmpty ? null : textOf(_questions.first['id']);
        }
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _loadingMore = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _loadingMore = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final writeAllowed = widget.canWrite && widget.project.active;
    final question = _selectedQuestion;
    final subtitle = question == null
        ? widget.project.name
        : '${widget.project.name} · '
              '${truncate(moduleText(question['question'], '研究问题'), 40)}';

    final actions = <Widget>[
      PopupMenuButton<String>(
        tooltip: '选择研究问题',
        icon: const Icon(Icons.list_alt_outlined),
        onSelected: (value) {
          if (value == '__more__') {
            _loadQuestions(append: true);
          } else if (value != _selectedId) {
            setState(() => _selectedId = value);
          }
        },
        itemBuilder: (context) => [
          for (final row in _questions)
            PopupMenuItem<String>(
              value: textOf(row['id']),
              child: Text(
                truncate(moduleText(row['question'], '研究问题'), 60),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          if (_hasMore && !_loadingMore)
            const PopupMenuItem<String>(
              value: '__more__',
              child: Text('加载更多研究问题…'),
            ),
        ],
      ),
      IconButton(
        tooltip: '刷新研究问题',
        onPressed: _loading || _loadingMore ? null : () => _loadQuestions(),
        icon: const Icon(Icons.refresh),
      ),
    ];

    if (_loading) {
      return ModuleGroupScaffold(
        title: '写作与质量',
        subtitle: subtitle,
        actions: actions,
        tabs: const [
          ModuleTab(label: '稿件', child: LoadingView(label: '正在加载研究问题…')),
        ],
      );
    }
    if (_error != null) {
      return ModuleGroupScaffold(
        title: '写作与质量',
        subtitle: subtitle,
        actions: actions,
        tabs: [
          ModuleTab(
            label: '稿件',
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                ErrorView(error: _error!, onRetry: () => _loadQuestions()),
              ],
            ),
          ),
        ],
      );
    }
    if (question == null) {
      return ModuleGroupScaffold(
        title: '写作与质量',
        subtitle: subtitle,
        actions: actions,
        tabs: [
          ModuleTab(
            label: '稿件',
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: const [
                Panel(
                  child: EmptyView(
                    message: '还没有研究问题。稿件按研究问题组织，请先在“研究问题与方案”中创建。',
                    icon: Icons.help_outline,
                  ),
                ),
              ],
            ),
          ),
        ],
      );
    }

    final questionId = textOf(question['id']);
    final canRun = widget.workspace.canRun && widget.project.active;
    return ModuleGroupScaffold(
      title: '写作与质量',
      subtitle: subtitle,
      actions: actions,
      tabs: [
        ModuleTab(
          label: '稿件',
          child: _ManuscriptWorkspaceTab(
            key: ValueKey('manuscript-$questionId'),
            project: widget.project,
            questionId: questionId,
            canWrite: writeAllowed,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '富文本',
          child: _RichDocTab(
            key: ValueKey('richdoc-$questionId'),
            project: widget.project,
            questionId: questionId,
            canWrite: writeAllowed,
          ),
        ),
        ModuleTab(
          label: 'LaTeX',
          child: _LatexTab(
            key: ValueKey('latex-$questionId'),
            project: widget.project,
            questionId: questionId,
            canWrite: writeAllowed,
          ),
        ),
        ModuleTab(
          label: '协作批注',
          child: _CollaborationTab(
            key: ValueKey('collab-$questionId'),
            project: widget.project,
            questionId: questionId,
            canWrite: writeAllowed,
          ),
        ),
        ModuleTab(
          label: '质量报告',
          child: _QualityReportTab(
            key: ValueKey('quality-$questionId'),
            project: widget.project,
            questionId: questionId,
            workspace: widget.workspace,
          ),
        ),
        ModuleTab(
          label: '模拟审稿',
          child: _MockReviewTab(
            key: ValueKey('mock-review-$questionId'),
            project: widget.project,
            questionId: questionId,
            canRun: canRun,
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Plain-text manuscript versions, chapter confirmation, citations and checks.
// ---------------------------------------------------------------------------------------------

class _ManuscriptWorkspaceTab extends StatefulWidget {
  const _ManuscriptWorkspaceTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.canWrite,
    required this.canRun,
  });

  final Project project;
  final String questionId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_ManuscriptWorkspaceTab> createState() => _ManuscriptWorkspaceTabState();
}

class _ManuscriptWorkspaceTabState extends State<_ManuscriptWorkspaceTab> {
  static const _limit = 10;

  Map<String, dynamic>? _latest;
  List<Map<String, dynamic>> _versions = const [];
  bool _hasMore = false;
  int _offset = 0;
  int? _viewVersion;
  Map<String, dynamic>? _history;
  bool _loading = true;
  Object? _error;
  bool _busy = false;
  String? _busyLabel;
  int? _compareWith;
  Map<String, dynamic>? _diff;
  Map<String, dynamic>? _formatResult;
  Map<String, dynamic>? _claimResult;
  String? _checkError;
  bool _started = false;

  String get _base =>
      '/projects/${widget.project.id}/research-questions/${widget.questionId}/manuscript';

  Map<String, dynamic>? get _current =>
      _viewVersion == null ? _latest : _history;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final payload = jsonMap(
        await api.get('$_base?offset=$_offset&limit=$_limit'),
      );
      if (!mounted) return;
      final latest = payload['latest'] == null ? null : jsonMap(payload['latest']);
      final versions = _maps(payload['versions']);
      Map<String, dynamic>? history;
      final view = _viewVersion;
      if (view != null) {
        history = jsonMap(await api.get('$_base/versions/$view'));
        if (!mounted) return;
      }
      setState(() {
        _latest = latest;
        _versions = versions;
        _hasMore = boolOf(payload['has_more']);
        _history = history;
        if (view != null && history == null) _viewVersion = null;
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _selectVersion(int value) async {
    setState(() {
      _viewVersion = value == 0 ? null : value;
      _history = null;
      _diff = null;
      _compareWith = null;
      _formatResult = null;
      _claimResult = null;
      _checkError = null;
    });
    if (value == 0) return;
    final api = AppScope.read(context).api;
    try {
      final history = jsonMap(await api.get('$_base/versions/$value'));
      if (!mounted || _viewVersion != value) return;
      setState(() => _history = history);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }

  Future<void> _run(String label, Future<void> Function(ApiClient api) action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _busyLabel = label;
    });
    try {
      await action(AppScope.read(context).api);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _busyLabel = null;
        });
      }
    }
  }

  Future<void> _openEditor() async {
    final api = AppScope.read(context).api;
    final result = await showDialog<Map<String, dynamic>>(
      context: context,
      barrierDismissible: false,
      builder: (context) => _ManuscriptEditorDialog(
        api: api,
        base: _base,
        projectId: widget.project.id,
        version: _latest,
        canRun: widget.canRun,
      ),
    );
    if (result != null && mounted) {
      await _load();
      if (mounted) showSuccessSnack(context, '已保存稿件第 ${result['version_no']} 版');
    }
  }

  Future<void> _compare() async {
    final before = _compareWith;
    final current = _current;
    if (before == null || current == null) return;
    final after = moduleInt(current['version_no']);
    if (before == after) {
      showErrorSnack(context, '请选择两个不同的版本');
      return;
    }
    await _run('正在比较版本…', (api) async {
      final payload = jsonMap(
        await api.get('$_base/compare?before=$before&after=$after'),
      );
      if (!mounted) return;
      setState(() => _diff = payload);
    });
  }

  Future<void> _runFormatCheck() async {
    final latest = _latest;
    if (latest == null) return;
    await _run('正在运行格式检查…', (api) async {
      final payload = jsonMap(
        await api.get(
          '/projects/${widget.project.id}/manuscripts/'
          '${textOf(latest['manuscript_id'])}/format-check',
        ),
      );
      if (!mounted) return;
      setState(() {
        _formatResult = payload;
        _checkError = null;
      });
    });
  }

  Future<void> _runClaimCheck() async {
    final current = _current;
    if (current == null) return;
    await _run('正在检查引用句…', (api) async {
      final payload = jsonMap(
        await api.post(
          '/projects/${widget.project.id}/manuscripts/'
          '${textOf(current['manuscript_id'])}/versions/'
          '${moduleInt(current['version_no'])}/claim-check',
          body: const <String, dynamic>{},
        ),
      );
      if (!mounted) return;
      setState(() {
        _claimResult = payload;
        _checkError = null;
      });
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载稿件…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final latest = _latest;
    final current = _current;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '稿件与章节',
          subtitle: latest == null
              ? '按研究问题组织'
              : '当前第 ${moduleInt(latest['version_no'])} 版',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
            if (widget.canWrite && _viewVersion == null)
              FilledButton.icon(
                onPressed: _busy ? null : _openEditor,
                icon: const Icon(Icons.edit_document),
                label: Text(latest == null ? '新建稿件' : '修订稿件'),
              ),
          ],
        ),
        if (!widget.canWrite)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色或项目归档状态为只读，可以查看稿件但不能保存新版本。'),
          ),
        if (_busy) ...[
          LinearProgressIndicator(
            minHeight: 3,
            borderRadius: BorderRadius.circular(999),
          ),
          if (_busyLabel != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(_busyLabel!, style: Theme.of(context).textTheme.bodySmall),
            ),
          const SizedBox(height: 12),
        ],
        if (latest == null)
          const Panel(
            child: EmptyView(
              message: '这个研究问题还没有稿件。',
              icon: Icons.article_outlined,
            ),
          )
        else ...[
          _versionSelector(latest),
          if (current != null) ...[
            const SizedBox(height: 12),
            _contentPanel(current),
            const SizedBox(height: 12),
            _checksPanel(current),
            if (_versions.length > 1 && _viewVersion == null) ...[
              const SizedBox(height: 12),
              _comparePanel(latest),
            ],
          ],
        ],
        const SizedBox(height: 12),
        if (_hasMore || _offset > 0)
          Wrap(
            spacing: 8,
            children: [
              if (_offset > 0)
                OutlinedButton(
                  onPressed: _busy
                      ? null
                      : () {
                          setState(() =>
                              _offset = max(0, _offset - _limit));
                          _load();
                        },
                  child: const Text('上一批版本'),
                ),
              if (_hasMore)
                OutlinedButton(
                  onPressed: _busy
                      ? null
                      : () {
                          setState(() => _offset += _limit);
                          _load();
                        },
                  child: const Text('下一批版本'),
                ),
            ],
          ),
      ],
    );
  }

  Widget _versionSelector(Map<String, dynamic> latest) {
    final numbers = <int>{
      0,
      moduleInt(latest['version_no']),
      for (final row in _versions) moduleInt(row['version_no']),
      ?_viewVersion,
    }.toList()..sort();
    return Panel(
      title: '打开版本',
      child: DropdownButtonFormField<int>(
        initialValue: _viewVersion ?? 0,
        isExpanded: true,
        decoration: const InputDecoration(border: OutlineInputBorder()),
        items: [
          for (final number in numbers)
            DropdownMenuItem<int>(
              value: number,
              child: Text(
                number == 0
                    ? '当前（第 ${moduleInt(latest['version_no'])} 版）'
                    : '第 $number 版',
              ),
            ),
        ],
        onChanged: _busy ? null : (value) => _selectVersion(value ?? 0),
      ),
    );
  }

  Future<void> _exportVersion(
    Map<String, dynamic> version,
    String format,
  ) async {
    if (_busy) return;
    final versionNo = moduleInt(version['version_no'], 1);
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _busyLabel = '正在导出 $format…';
      _checkError = null;
    });
    try {
      final payload = await api.fetchBytes(
        '$_base/versions/$versionNo/export?format=$format',
      );
      final directory = await getApplicationDocumentsDirectory();
      final file = File('${directory.path}/manuscript-v$versionNo.$format');
      await file.writeAsBytes(payload.bytes, flush: true);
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
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _busyLabel = null;
        });
      }
    }
  }

  Widget _contentPanel(Map<String, dynamic> version) {
    final theme = Theme.of(context);
    final outline = textOf(version['outline']);
    final draft = textOf(version['draft']);
    final planVersion = optionalInt(version['plan_version']);
    final structure = _maps(version['structure']);
    final chapters = _maps(version['chapters']);
    final citations = _maps(version['citations']);
    return Panel(
      title: textOf(version['title'], '未命名稿件'),
      subtitle:
          '第 ${moduleInt(version['version_no'])} 版'
          '${planVersion != null ? ' · 研究方案第 $planVersion 版' : ''}',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (outline.isNotEmpty) ...[
            const Text('大纲', style: TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            SelectableText(
              outline,
              style: theme.textTheme.bodyMedium?.copyWith(height: 1.5),
            ),
            const SizedBox(height: 12),
          ],
          if (draft.isNotEmpty) ...[
            const Text('草稿', style: TextStyle(fontWeight: FontWeight.w700)),
            const SizedBox(height: 4),
            SelectableText(
              draft,
              style: theme.textTheme.bodyMedium?.copyWith(height: 1.5),
            ),
            const SizedBox(height: 12),
          ],
          if (outline.isEmpty && draft.isEmpty)
            const Text('这个版本没有大纲或草稿内容。'),
          const Text('章节结构', style: TextStyle(fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          if (structure.isEmpty)
            Text(
              '未从大纲或草稿中识别到 ATX 标题。',
              style: theme.textTheme.bodySmall,
            )
          else
            for (final section in structure)
              Padding(
                padding: EdgeInsets.only(
                  left: (moduleInt(section['level'], 1) - 1) * 12.0,
                  bottom: 2,
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${textOf(section['source']) == 'draft' ? '草稿' : '大纲'} · '
                      '第 ${moduleInt(section['line'])} 行',
                      style: theme.textTheme.bodySmall,
                    ),
                    const SizedBox(width: 8),
                    Expanded(child: Text(textOf(section['title']))),
                  ],
                ),
              ),
          const SizedBox(height: 12),
          const Text('章节确认', style: TextStyle(fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          if (chapters.isEmpty)
            Text('未记录章节范围。', style: theme.textTheme.bodySmall)
          else
            for (final chapter in chapters)
              Text(
                '${textOf(chapter['title'])} · '
                '${textOf(chapter['status']) == 'confirmed' ? '已确认' : '待确认'}',
              ),
          const SizedBox(height: 12),
          const Text('原文引用', style: TextStyle(fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          if (citations.isEmpty)
            const Text('未附证据。')
          else
            for (final citation in citations)
              Padding(
                padding: const EdgeInsets.only(bottom: 4),
                child: Text(
                  '[[cite:${textOf(citation['key'])}]] · '
                  '${textOf(citation['paper_title'], '未命名文献')}'
                  '${optionalInt(citation['page_no']) == null ? '' : ' · 第 ${moduleInt(citation['page_no'])} 页'} · '
                  '${_citationStatusLabel(textOf(citation['status']))}',
                ),
              ),
          const SizedBox(height: 8),
          const Text('导出当前版本', style: TextStyle(fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final entry in const {
                'docx': 'DOCX',
                'pdf': 'PDF',
                'tex': 'TEX',
              }.entries)
                OutlinedButton.icon(
                  onPressed: _busy
                      ? null
                      : () => _exportVersion(version, entry.key),
                  icon: const Icon(Icons.download_outlined, size: 18),
                  label: Text(entry.value),
                ),
            ],
          ),
          if (_busyLabel != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                _busyLabel!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.primary,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _checksPanel(Map<String, dynamic> current) {
    final format = _formatResult;
    final claims = _claimResult;
    return Panel(
      title: '格式与引用检查',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: _busy ? null : _runFormatCheck,
                icon: const Icon(Icons.rule_outlined),
                label: const Text('运行格式检查'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : _runClaimCheck,
                icon: const Icon(Icons.fact_check_outlined),
                label: const Text('检查引用句'),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            '两项检查都是只读、确定性的，不调用模型，也不写入稿件。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (_checkError != null) ...[
            const SizedBox(height: 8),
            Text(_checkError!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
          ],
          if (format != null) ...[
            const SizedBox(height: 12),
            _formatResultView(format),
          ],
          if (claims != null) ...[
            const SizedBox(height: 12),
            _claimResultView(claims),
          ],
        ],
      ),
    );
  }

  Widget _formatResultView(Map<String, dynamic> data) {
    if (!boolOf(data['available'])) {
      return Text(textOf(data['reason'], '当前稿件无法检查。'));
    }
    final findings = _maps(data['findings']);
    final coverage = _maps(data['coverage']);
    final groups = <String, List<Map<String, dynamic>>>{};
    for (final finding in findings) {
      groups.putIfAbsent(textOf(finding['rule']), () => []).add(finding);
    }
    final labels = <String, String>{
      for (final row in coverage) textOf(row['rule']): textOf(row['label']),
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text('格式检查结果', style: TextStyle(fontWeight: FontWeight.w700)),
        if (findings.isEmpty) const Text('未发现格式问题'),
        for (final entry in groups.entries) ...[
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '${labels[entry.key] ?? entry.key}（${entry.value.length} 条）',
              style: const TextStyle(fontWeight: FontWeight.w600),
            ),
          ),
          for (final finding in entry.value)
            Text(
              '${textOf(finding['severity']) == 'warning' ? '警告' : '提示'} · '
              '${jsonList(finding['path']).join(' / ')} · '
              '第 ${moduleInt(finding['paragraph_index']) + 1} 段\n'
              '${textOf(finding['message'])}'
              '${textOf(finding['excerpt']).isEmpty ? '' : '\n${textOf(finding['excerpt'])}'}',
              style: const TextStyle(height: 1.4),
            ),
        ],
        if (boolOf(data['truncated']))
          Text(
            '仅显示前 ${findings.length} 条，共 ${moduleInt(data['total_findings'])} 条。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        if (coverage.isNotEmpty) ...[
          const SizedBox(height: 6),
          const Text('规则覆盖', style: TextStyle(fontWeight: FontWeight.w600)),
          for (final row in coverage)
            Text(
              '${textOf(row['label'])}：'
              '${textOf(row['status']) == 'ran' ? '已检查' : '无法检查'}'
              '${textOf(row['note']).isEmpty ? '' : '（${textOf(row['note'])}）'}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
        ],
      ],
    );
  }

  Widget _claimResultView(Map<String, dynamic> data) {
    if (!boolOf(data['available'])) {
      return Text(textOf(data['reason'], '当前稿件无法检查。'));
    }
    final claims = _maps(data['claims']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Text('引用论断检查', style: TextStyle(fontWeight: FontWeight.w700)),
        Text(
          textOf(data['note']),
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: 4),
        if (claims.isEmpty)
          const Text('没有带 [[cite:键]] 的引用句。')
        else
          for (final claim in claims)
            Container(
              margin: const EdgeInsets.only(top: 6),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      StatusBadge(
                        label: _claimStatusLabel(textOf(claim['status'])),
                        tone: switch (textOf(claim['status'])) {
                          'supported' => BadgeTone.success,
                          'weak' => BadgeTone.warning,
                          _ => BadgeTone.danger,
                        },
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          '${textOf(claim['section_title'])} · '
                          '第 ${moduleInt(claim['sentence_index']) + 1} 句 · '
                          '[[cite:${textOf(claim['key'])}]]',
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(textOf(claim['sentence'])),
                  Text(
                    '词项覆盖 ${(moduleDouble(claim['coverage']) * 100).toStringAsFixed(0)}% '
                    '（${jsonList(claim['matched_terms']).length}/'
                    '${moduleInt(claim['claim_term_count'])}）'
                    '${textOf(claim['reason']).isEmpty ? '' : ' · ${textOf(claim['reason'])}'}',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                  if (jsonList(claim['evidence']).isNotEmpty)
                    Text(
                      '证据词：${_maps(claim['evidence']).map((item) => '「${textOf(item['term'])}」').join(' ')}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                ],
              ),
            ),
        if (boolOf(data['truncated']))
          Text(
            '仅显示前 ${claims.length} 条，共 ${moduleInt(data['total_claims'])} 条。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
      ],
    );
  }

  Widget _comparePanel(Map<String, dynamic> latest) {
    final current = _current;
    final currentNumber = current == null ? 0 : moduleInt(current['version_no']);
    final choices = <int>{
      for (final row in _versions) moduleInt(row['version_no']),
      moduleInt(latest['version_no']),
    }.where((value) => value != currentNumber).toList()..sort();
    return Panel(
      title: '版本比较',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DropdownButtonFormField<int>(
            initialValue: choices.contains(_compareWith) ? _compareWith : null,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '与另一版本比较',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final number in choices)
                DropdownMenuItem<int>(value: number, child: Text('第 $number 版')),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _compareWith = value;
                    _diff = null;
                  }),
          ),
          const SizedBox(height: 8),
          OutlinedButton(
            onPressed: _busy || _compareWith == null ? null : _compare,
            child: const Text('生成差异'),
          ),
          if (_diff != null) ...[
            const SizedBox(height: 8),
            if (jsonList(_diff!['lines']).isEmpty)
              const Text('大纲与草稿没有变化。')
            else
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.surfaceContainerLow,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: SelectableText(
                  jsonList(_diff!['lines']).map((line) => '$line').join('\n'),
                  style: _monoStyle,
                ),
              ),
            if (boolOf(_diff!['truncated']))
              Text(
                '只显示前 500 行差异。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
          ],
        ],
      ),
    );
  }

  String _citationStatusLabel(String status) => switch (status) {
    'current' => '当前可用',
    'superseded_version' => 'PDF 已换版',
    'superseded_parse' => 'PDF 已重新解析',
    'missing' => '来源已不可用',
    _ => status,
  };

  String _claimStatusLabel(String status) => switch (status) {
    'supported' => '有词项支持',
    'weak' => '支持较弱',
    'unsupported' => '未找到支持',
    _ => status,
  };
}

// ---------------------------------------------------------------------------------------------
// Manuscript revision editor (title / plan / outline / draft / chapters / citations / suggest).
// ---------------------------------------------------------------------------------------------

class _ChapterDraft {
  _ChapterDraft({required this.id, required this.title, required this.confirmed});

  final int id;
  String title;
  bool confirmed;
}

class _SelectionRange {
  const _SelectionRange({
    required this.field,
    required this.start,
    required this.end,
    required this.text,
  });

  final String field;
  final int start;
  final int end;
  final String text;
}

class _ManuscriptEditorDialog extends StatefulWidget {
  const _ManuscriptEditorDialog({
    required this.api,
    required this.base,
    required this.projectId,
    required this.version,
    required this.canRun,
  });

  final ApiClient api;
  final String base;
  final String projectId;
  final Map<String, dynamic>? version;
  final bool canRun;

  @override
  State<_ManuscriptEditorDialog> createState() => _ManuscriptEditorDialogState();
}

class _ManuscriptEditorDialogState extends State<_ManuscriptEditorDialog> {
  late final TextEditingController _title;
  late final TextEditingController _outline;
  late final TextEditingController _draft;
  late final TextEditingController _plan;
  late List<_ChapterDraft> _chapters;
  late List<Map<String, String>> _citations;
  int _staleCitations = 0;
  int _chapterSeq = 0;
  bool _busy = false;
  String? _error;
  String? _notice;
  String _targetLanguage = 'en';
  Map<String, dynamic>? _suggestion;
  _SelectionRange? _suggestionSelection;
  String _lastTouchedField = 'outline';
  void _outlineListener() => _selectionChanged('outline');
  void _draftListener() => _selectionChanged('draft');

  @override
  void initState() {
    super.initState();
    final version = widget.version;
    _title = TextEditingController(text: version == null ? '' : textOf(version['title']));
    _outline = TextEditingController(
      text: version == null ? '' : textOf(version['outline']),
    );
    _draft = TextEditingController(text: version == null ? '' : textOf(version['draft']));
    _plan = TextEditingController(
      text: version == null ? '' : (optionalInt(version['plan_version'])?.toString() ?? ''),
    );
    _chapters = [
      for (final chapter in _maps(version == null ? null : version['chapters']))
        _ChapterDraft(
          id: _chapterSeq++,
          title: textOf(chapter['title']),
          confirmed: textOf(chapter['status']) == 'confirmed',
        ),
    ];
    final versionCitations = _maps(
      version == null ? null : version['citations'],
    );
    _citations = [
      for (final citation in versionCitations)
        if (textOf(citation['status']) == 'current')
          {
            'key': textOf(citation['key']),
            'block_id': textOf(citation['block_id']),
          },
    ];
    _staleCitations = versionCitations.length - _citations.length;
    _outline.addListener(_outlineListener);
    _draft.addListener(_draftListener);
  }

  @override
  void dispose() {
    _outline.removeListener(_outlineListener);
    _draft.removeListener(_draftListener);
    _title.dispose();
    _outline.dispose();
    _draft.dispose();
    _plan.dispose();
    super.dispose();
  }

  void _selectionChanged(String field) {
    if (!mounted) return;
    _lastTouchedField = field;
    setState(() {});
  }

  _SelectionRange? get _selection {
    final order = _lastTouchedField == 'draft'
        ? [('draft', _draft), ('outline', _outline)]
        : [('outline', _outline), ('draft', _draft)];
    for (final entry in order) {
      final selection = entry.$2.selection;
      if (!selection.isValid || selection.isCollapsed) continue;
      final start = min(selection.start, selection.end);
      final end = max(selection.start, selection.end);
      final text = entry.$2.text.substring(start, end);
      if (text.trim().isEmpty) continue;
      return _SelectionRange(field: entry.$1, start: start, end: end, text: text);
    }
    return null;
  }

  void _resetConfirmations() {
    for (final chapter in _chapters) {
      chapter.confirmed = false;
    }
  }

  Future<void> _addCitation() async {
    final added = await showDialog<Map<String, String>>(
      context: context,
      builder: (context) => _AddCitationDialog(
        api: widget.api,
        projectId: widget.projectId,
      ),
    );
    if (added == null || !mounted) return;
    setState(() {
      _citations
        ..removeWhere((row) => row['key'] == added['key'])
        ..add(added);
      _resetConfirmations();
    });
  }

  Future<void> _requestSuggestion(String operation) async {
    final selection = _selection;
    final version = widget.version;
    if (version == null) {
      setState(() => _error = '请先保存一次稿件，再对所选文本使用润色或翻译。');
      return;
    }
    if (selection == null) {
      setState(() => _error = '请在大纲或草稿中选中一段文本。');
      return;
    }
    if (selection.text.length > _maxSuggestionChars) {
      setState(() => _error = '所选文本超过 $_maxSuggestionChars 字，请缩短范围。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
      _suggestion = null;
      _suggestionSelection = selection;
    });
    try {
      final payload = jsonMap(
        await widget.api.post(
          '${widget.base}/suggestions',
          body: {
            'operation': operation,
            'text': selection.text,
            if (operation == 'translate') 'target_language': _targetLanguage,
            'version_no': moduleInt(version['version_no']),
          },
        ),
      );
      if (!mounted) return;
      setState(() => _suggestion = payload);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _applySuggestion() {
    final result = _suggestion;
    final selection = _suggestionSelection;
    if (result == null || selection == null) return;
    final controller = selection.field == 'draft' ? _draft : _outline;
    if (controller.text.substring(selection.start, selection.end) != selection.text) {
      setState(() {
        _error = '所选文本已变化，请重新选择后再应用。';
        _suggestion = null;
      });
      return;
    }
    final replacement = textOf(result['suggestion']);
    final next = controller.text.replaceRange(
      selection.start,
      selection.end,
      replacement,
    );
    controller.value = TextEditingValue(
      text: next,
      selection: TextSelection.collapsed(offset: selection.start + replacement.length),
    );
    setState(() {
      _suggestion = null;
      _suggestionSelection = null;
      _notice = '建议已应用到本地编辑内容；保存新版本后才会成为正式稿。';
      _resetConfirmations();
    });
  }

  String? _validate() {
    final title = _title.text.trim();
    if (title.isEmpty) return '请填写稿件标题';
    if (title.length > _maxTitle) return '稿件标题最多 $_maxTitle 字';
    if (_outline.text.trim().isEmpty && _draft.text.trim().isEmpty) {
      return '大纲或草稿至少填写一项';
    }
    if (_outline.text.length > _maxOutline) return '大纲最多 $_maxOutline 字';
    if (_draft.text.length > _maxDraft) return '草稿最多 $_maxDraft 字';
    if (_citations.length > _maxCitations) return '引用绑定最多 $_maxCitations 条';
    final text = '${_outline.text}\n${_draft.text}';
    if (_hasMalformedCite(text)) {
      return '引用标记格式不正确，应为 [[cite:键]]，键只能包含字母、数字、下划线和连字符。';
    }
    final cited = _citeKeysIn(text);
    final bound = _citations.map((row) => row['key']!).toList();
    if (bound.toSet().length != bound.length) return '同一个引用键只能绑定一次';
    if (cited.length != bound.length ||
        !cited.containsAll(bound) ||
        !bound.toSet().containsAll(cited)) {
      return '正文中的每个 [[cite:键]] 必须与引用绑定一一对应。';
    }
    if (_chapters.length > _maxChapters) return '章节最多 $_maxChapters 个';
    final titles = _chapters.map((chapter) => chapter.title.trim()).toList();
    if (titles.any((value) => value.isEmpty)) return '章节标题不能为空';
    if (titles.map((value) => value.toLowerCase()).toSet().length != titles.length) {
      return '章节标题必须各不相同';
    }
    if (_chapters.any((chapter) => chapter.title.trim().length > _maxChapterTitle)) {
      return '章节标题最多 $_maxChapterTitle 字';
    }
    final planText = _plan.text.trim();
    if (planText.isNotEmpty) {
      final plan = int.tryParse(planText);
      if (plan == null || plan < 1) return '研究方案版本必须是大于 0 的整数';
    }
    return null;
  }

  Future<void> _save() async {
    final validation = _validate();
    if (validation != null) {
      setState(() => _error = validation);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final planText = _plan.text.trim();
      final payload = jsonMap(
        await widget.api.put(
          widget.base,
          {
            'title': _title.text.trim(),
            'outline': _outline.text,
            'draft': _draft.text,
            'plan_version': planText.isEmpty ? null : int.parse(planText),
            'citations': [
              for (final citation in _citations)
                {'key': citation['key'], 'block_id': citation['block_id']},
            ],
            'chapters': [
              for (final chapter in _chapters)
                {
                  'title': chapter.title.trim(),
                  'status': chapter.confirmed ? 'confirmed' : 'planned',
                },
            ],
            'expected_version': widget.version == null
                ? 0
                : moduleInt(widget.version!['version_no']),
          },
        ),
      );
      if (!mounted) return;
      Navigator.pop(context, payload);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final selection = _selection;
    final version = widget.version;
    return AlertDialog(
      title: Text(version == null ? '新建稿件' : '修订稿件'),
      content: SizedBox(
        width: double.maxFinite,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _title,
                maxLength: _maxTitle,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '稿件标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 4),
              TextField(
                controller: _plan,
                keyboardType: TextInputType.number,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '关联研究方案版本（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _outline,
                minLines: 5,
                maxLines: 12,
                maxLength: _maxOutline,
                enabled: !_busy,
                onChanged: (_) => setState(() {
                  _resetConfirmations();
                }),
                decoration: const InputDecoration(
                  labelText: '大纲',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _draft,
                minLines: 8,
                maxLines: 18,
                maxLength: _maxDraft,
                enabled: !_busy,
                onChanged: (_) => setState(() {
                  _resetConfirmations();
                }),
                decoration: const InputDecoration(
                  labelText: '草稿',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 6),
              Text(
                '在大纲或草稿中用 [[cite:引用键]] 标记出处。',
                style: theme.textTheme.bodySmall,
              ),
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: theme.colorScheme.surfaceContainerLow,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text('润色与翻译', style: TextStyle(fontWeight: FontWeight.w700)),
                    Text(
                      version == null
                          ? '请先保存一次稿件，再对所选文本使用润色或翻译。'
                          : selection == null
                          ? '请在大纲或草稿中拖选一段文本。'
                          : '已选 ${selection.text.length} 字'
                                '（${selection.field == 'draft' ? '草稿' : '大纲'}）',
                      style: theme.textTheme.bodySmall,
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        OutlinedButton(
                          onPressed: _busy || !widget.canRun || selection == null || version == null
                              ? null
                              : () => _requestSuggestion('polish'),
                          child: const Text('润色所选文本'),
                        ),
                        DropdownButton<String>(
                          value: _targetLanguage,
                          onChanged: _busy
                              ? null
                              : (value) => setState(
                                  () => _targetLanguage = value ?? 'en',
                                ),
                          items: const [
                            DropdownMenuItem(value: 'en', child: Text('英文')),
                            DropdownMenuItem(value: 'zh', child: Text('中文')),
                          ],
                        ),
                        OutlinedButton(
                          onPressed: _busy || !widget.canRun || selection == null || version == null
                              ? null
                              : () => _requestSuggestion('translate'),
                          child: const Text('翻译所选文本'),
                        ),
                      ],
                    ),
                    if (!widget.canRun)
                      Text(
                        '当前工作区没有模型运行能力。',
                        style: theme.textTheme.bodySmall,
                      ),
                    const SizedBox(height: 8),
                    Text(
                      '在正文中按 [[cite:引用键]] 书写标记，再从下方绑定真实原文片段。',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                children: [
                  OutlinedButton.icon(
                    onPressed: _busy || _citations.length >= _maxCitations
                        ? null
                        : _addCitation,
                    icon: const Icon(Icons.link),
                    label: const Text('添加原文引用'),
                  ),
                ],
              ),
              for (final citation in _citations)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          '[[cite:${citation['key']}]] · 原文块 '
                          '${truncate(citation['block_id']!, 8)}',
                          style: _monoStyle,
                        ),
                      ),
                      IconButton(
                        tooltip: '移除绑定',
                        onPressed: _busy
                            ? null
                            : () => setState(() {
                                _citations.remove(citation);
                                _resetConfirmations();
                              }),
                        icon: const Icon(Icons.remove_circle_outline),
                      ),
                    ],
                  ),
                ),
              if (_staleCitations > 0)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '这个版本有 $_staleCitations 条原文引用已失效（PDF 换版或重新解析），需要重新绑定后才能保存。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ),
              const SizedBox(height: 12),
              const Text('章节确认', style: TextStyle(fontWeight: FontWeight.w700)),
              Text(
                '有草稿后可确认章节。修改大纲、草稿或引用后会自动取消确认。',
                style: theme.textTheme.bodySmall,
              ),
              for (var index = 0; index < _chapters.length; index++)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: TextFormField(
                          key: ValueKey('chapter-${_chapters[index].id}'),
                          initialValue: _chapters[index].title,
                          enabled: !_busy,
                          maxLength: _maxChapterTitle,
                          onChanged: (value) {
                            _chapters[index].title = value;
                            _chapters[index].confirmed = false;
                          },
                          decoration: InputDecoration(
                            labelText: '第 ${index + 1} 章标题',
                            border: const OutlineInputBorder(),
                          ),
                        ),
                      ),
                      const SizedBox(width: 6),
                      Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Checkbox(
                            value: _chapters[index].confirmed,
                            onChanged: !_busy &&
                                    _draft.text.trim().isNotEmpty &&
                                    _chapters[index].title.trim().isNotEmpty
                                ? (value) => setState(
                                    () => _chapters[index].confirmed = value ?? false,
                                  )
                                : null,
                          ),
                          Text('已确认', style: theme.textTheme.bodySmall),
                        ],
                      ),
                      IconButton(
                        tooltip: '移除章节',
                        onPressed: _busy
                            ? null
                            : () => setState(() {
                                _chapters.removeAt(index);
                              }),
                        icon: const Icon(Icons.delete_outline),
                      ),
                    ],
                  ),
                ),
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _busy || _chapters.length >= _maxChapters
                      ? null
                      : () => setState(() {
                          _chapters.add(
                            _ChapterDraft(
                              id: _chapterSeq++,
                              title: '',
                              confirmed: false,
                            ),
                          );
                        }),
                  icon: const Icon(Icons.add),
                  label: const Text('添加章节'),
                ),
              ),
              if (_suggestion != null) ...[
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.secondaryContainer,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      const Text('建议', style: TextStyle(fontWeight: FontWeight.w700)),
                      Text(
                        textOf(_suggestion!['suggestion']),
                        style: const TextStyle(height: 1.4),
                      ),
                      if (jsonList(_suggestion!['notes']).isNotEmpty)
                        Text(
                          jsonList(_suggestion!['notes']).join('；'),
                          style: theme.textTheme.bodySmall,
                        ),
                      if (jsonList(_suggestion!['glossary']).isNotEmpty)
                        Text(
                          '术语：${_maps(_suggestion!['glossary']).map((row) => '${textOf(row['source'])} → ${textOf(row['target'])}').join('、')}',
                          style: theme.textTheme.bodySmall,
                        ),
                      Row(
                        children: [
                          TextButton(
                            onPressed: _applySuggestion,
                            child: const Text('应用建议'),
                          ),
                          TextButton(
                            onPressed: () => setState(() {
                              _suggestion = null;
                              _suggestionSelection = null;
                            }),
                            child: const Text('放弃建议'),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ],
              if (_notice != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(_notice!, style: theme.textTheme.bodySmall),
                ),
              if (_error != null) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.errorContainer,
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    _error!,
                    style: TextStyle(color: theme.colorScheme.onErrorContainer),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _busy ? null : _save,
          child: _busy
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(version == null ? '保存稿件' : '保存新版本'),
        ),
      ],
    );
  }
}

class _AddCitationDialog extends StatefulWidget {
  const _AddCitationDialog({required this.api, required this.projectId});

  final ApiClient api;
  final String projectId;

  @override
  State<_AddCitationDialog> createState() => _AddCitationDialogState();
}

class _AddCitationDialogState extends State<_AddCitationDialog> {
  final List<Map<String, dynamic>> _papers = [];
  final List<Map<String, dynamic>> _blocks = [];
  final TextEditingController _page = TextEditingController(text: '1');
  final TextEditingController _key = TextEditingController();
  String? _paperId;
  String? _blockId;
  bool _loadingPapers = true;
  bool _loadingBlocks = false;
  String? _error;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_loadingPapers && _papers.isEmpty) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadPapers();
      });
    }
  }

  @override
  void dispose() {
    _page.dispose();
    _key.dispose();
    super.dispose();
  }

  Future<void> _loadPapers() async {
    try {
      final payload = jsonMap(
        await widget.api.get('/projects/${widget.projectId}/papers?limit=200'),
      );
      if (!mounted) return;
      setState(() {
        _papers
          ..clear()
          ..addAll(
            _maps(payload['items']).where((paper) {
              final version = paper['current_version'];
              return version is Map && version['current_parse_job_id'] != null;
            }),
          );
        _loadingPapers = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loadingPapers = false;
        _error = error.message;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _loadingPapers = false;
          _error = error.toString();
        });
      }
    }
  }

  Map<String, dynamic>? get _paper {
    for (final paper in _papers) {
      if (textOf(paper['id']) == _paperId) return paper;
    }
    return null;
  }

  Future<void> _loadBlocks() async {
    final paper = _paper;
    if (paper == null) return;
    final version = paper['current_version'];
    if (version is! Map) return;
    final page = int.tryParse(_page.text.trim());
    if (page == null || page < 1) {
      setState(() {
        _blocks.clear();
        _error = '页码必须是大于 0 的整数';
      });
      return;
    }
    setState(() {
      _loadingBlocks = true;
      _error = null;
      _blockId = null;
    });
    try {
      final payload = jsonMap(
        await widget.api.get(
          '/projects/${widget.projectId}/papers/${textOf(paper['id'])}/versions/'
          '${textOf(version['id'])}/blocks?page=$page&offset=0&limit=100',
        ),
      );
      if (!mounted) return;
      setState(() {
        _blocks
          ..clear()
          ..addAll(_maps(payload['items']));
        _loadingBlocks = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loadingBlocks = false;
        _error = error.message;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _loadingBlocks = false;
          _error = error.toString();
        });
      }
    }
  }

  bool get _canAdd {
    final key = _key.text.trim();
    return _blockId != null && RegExp(r'^[a-zA-Z0-9_-]{1,32}$').hasMatch(key);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('添加原文引用'),
      content: SizedBox(
        width: double.maxFinite,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_loadingPapers)
                const LoadingView(label: '正在加载已解析文献…')
              else if (_papers.isEmpty)
                const Text('项目还没有已解析文献，无法绑定原文引用。')
              else
                DropdownButtonFormField<String>(
                  initialValue: _paperId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '已解析文献',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final paper in _papers)
                      DropdownMenuItem<String>(
                        value: textOf(paper['id']),
                        child: Text(
                          truncate(textOf(paper['title'], '未命名文献'), 60),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: (value) {
                    setState(() {
                      _paperId = value;
                      _blocks.clear();
                      _blockId = null;
                    });
                    _loadBlocks();
                  },
                ),
              const SizedBox(height: 8),
              TextField(
                controller: _page,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: '引用页码',
                  border: OutlineInputBorder(),
                ),
                onSubmitted: (_) => _loadBlocks(),
              ),
              if (_paperId != null) ...[
                const SizedBox(height: 8),
                OutlinedButton(
                  onPressed: _loadingBlocks ? null : _loadBlocks,
                  child: Text(_loadingBlocks ? '正在加载原文…' : '加载该页原文片段'),
                ),
                const SizedBox(height: 8),
                if (_blocks.isNotEmpty)
                  DropdownButtonFormField<String>(
                    initialValue: _blockId,
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: '引用原文片段',
                      border: OutlineInputBorder(),
                    ),
                    items: [
                      for (final block in _blocks)
                        DropdownMenuItem<String>(
                          value: textOf(block['id']),
                          child: Text(
                            truncate(textOf(block['text']), 100),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                    ],
                    onChanged: (value) => setState(() => _blockId = value),
                  )
                else if (!_loadingBlocks)
                  const Text('该页没有可用的原文片段。'),
              ],
              const SizedBox(height: 8),
              TextField(
                controller: _key,
                maxLength: 32,
                decoration: const InputDecoration(
                  labelText: '引用键',
                  helperText: '字母、数字、下划线或连字符',
                  border: OutlineInputBorder(),
                ),
                onChanged: (_) => setState(() {}),
              ),
              if (_error != null)
                Text(
                  _error!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _canAdd
              ? () => Navigator.pop(context, {
                  'key': _key.text.trim(),
                  'block_id': _blockId!,
                })
              : null,
          child: const Text('绑定引用键'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Structured rich document blocks.
// ---------------------------------------------------------------------------------------------

const _blockLabels = <String, String>{
  'heading': '标题',
  'paragraph': '段落',
  'table': '表格',
  'image': '图片',
  'formula': '公式',
  'citation': '引用',
  'evidence': '证据',
};

class _RichDocTab extends StatefulWidget {
  const _RichDocTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.canWrite,
  });

  final Project project;
  final String questionId;
  final bool canWrite;

  @override
  State<_RichDocTab> createState() => _RichDocTabState();
}

class _RichDocTabState extends State<_RichDocTab> {
  String get _manuscriptBase =>
      '/projects/${widget.project.id}/research-questions/${widget.questionId}/manuscript';

  Map<String, dynamic>? _latest;
  int _versionNo = 0;
  int _baseVersion = 0;
  List<Map<String, dynamic>> _blocks = [];
  List<String> _citationKeys = [];
  bool _loading = true;
  Object? _error;
  bool _busy = false;
  bool _preview = false;
  bool _started = false;
  String? _notice;
  String _addType = 'paragraph';
  int _revision = 0;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final listing = jsonMap(
        await api.get('$_manuscriptBase?offset=0&limit=1'),
      );
      if (!mounted) return;
      final latest = listing['latest'] == null ? null : jsonMap(listing['latest']);
      if (latest == null) {
        setState(() {
          _latest = null;
          _blocks = [];
          _loading = false;
        });
        return;
      }
      final versionNo = moduleInt(latest['version_no'], 1);
      final data = jsonMap(
        await api.get('$_manuscriptBase/versions/$versionNo/rich-doc'),
      );
      final papersPayload = jsonMap(
        await api.get('/projects/${widget.project.id}/papers?limit=200'),
      );
      if (!mounted) return;
      final doc = data['rich_doc'] is Map ? jsonMap(data['rich_doc']) : null;
      final blocks = doc == null
          ? <Map<String, dynamic>>[]
          : _maps(doc['blocks'])
                .map((block) => _copyMap(block))
                .toList();
      final papers = _maps(papersPayload['items']);
      setState(() {
        _latest = latest;
        _versionNo = versionNo;
        _baseVersion = moduleInt(data['version_no'], versionNo);
        _blocks = blocks;
        _citationKeys = [
          for (final paper in papers)
            if (textOf(paper['citation_key']).isNotEmpty &&
                textOf(paper['title']).isNotEmpty)
              textOf(paper['citation_key']),
        ];
        _loading = false;
        _preview = !widget.canWrite;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  void _addBlock(String type) {
    if (_blocks.length >= _maxRichBlocks) return;
    final id = _newBlockId();
    final block = switch (type) {
      'heading' => <String, dynamic>{
          'id': id,
          'type': 'heading',
          'level': 2,
          'text': '',
        },
      'table' => <String, dynamic>{
          'id': id,
          'type': 'table',
          'caption': '',
          'rows': [
            ['', ''],
            ['', ''],
          ],
        },
      'formula' => <String, dynamic>{
          'id': id,
          'type': 'formula',
          'latex': '',
          'caption': '',
        },
      'citation' => <String, dynamic>{
          'id': id,
          'type': 'citation',
          'key': '',
        },
      _ => <String, dynamic>{'id': id, 'type': 'paragraph', 'text': ''},
    };
    setState(() => _blocks.add(block));
  }

  void _moveBlock(int index, int delta) {
    final target = index + delta;
    if (target < 0 || target >= _blocks.length) return;
    setState(() {
      final block = _blocks.removeAt(index);
      _blocks.insert(target, block);
    });
  }

  bool _blockComplete(Map<String, dynamic> block) {
    return switch (textOf(block['type'])) {
      'heading' => textOf(block['text']).trim().isNotEmpty,
      'paragraph' => textOf(block['text']).trim().isNotEmpty,
      'table' => jsonList(block['rows']).isNotEmpty &&
          jsonList(block['rows']).every((row) => jsonList(row).isNotEmpty),
      'image' => textOf(block['reference_id']).isNotEmpty,
      'formula' => textOf(block['latex']).trim().isNotEmpty,
      'citation' => textOf(block['key']).trim().isNotEmpty,
      'evidence' => textOf(block['paper_id']).isNotEmpty &&
          textOf(block['block_id']).isNotEmpty &&
          textOf(block['quote']).trim().isNotEmpty,
      _ => false,
    };
  }

  Map<String, dynamic> _normalizeBlock(Map<String, dynamic> block) {
    final type = textOf(block['type']);
    // Keep server-echoed metadata (such as evidence snapshot fields or an
    // image's paper/version/run binding) instead of dropping it on round-trip.
    final normalized = Map<String, dynamic>.from(block);
    normalized['id'] = textOf(block['id']);
    normalized['type'] = type;
    switch (type) {
      case 'heading':
        normalized['level'] = moduleInt(block['level'], 2);
        normalized['text'] = textOf(block['text']);
      case 'paragraph':
        normalized['text'] = textOf(block['text']);
      case 'table':
        normalized['caption'] = textOf(block['caption']);
        normalized['rows'] = [
          for (final row in jsonList(block['rows']))
            [for (final cell in jsonList(row)) '$cell'],
        ];
      case 'image':
        normalized['source'] = textOf(block['source'], 'artifact');
        normalized['reference_id'] = textOf(block['reference_id']);
        normalized['caption'] = textOf(block['caption']);
        for (final key in ['paper_id', 'version_id', 'run_id']) {
          final value = optionalText(block[key]);
          if (value != null) normalized[key] = value;
        }
      case 'formula':
        normalized['latex'] = textOf(block['latex']);
        normalized['caption'] = textOf(block['caption']);
      case 'citation':
        normalized['key'] = textOf(block['key']);
      case 'evidence':
        normalized['paper_id'] = textOf(block['paper_id']);
        normalized['block_id'] = textOf(block['block_id']);
        normalized['quote'] = textOf(block['quote']);
        for (final key in ['version_id']) {
          final value = optionalText(block[key]);
          if (value != null) normalized[key] = value;
        }
        final page = optionalInt(block['page_no']);
        if (page != null) normalized['page_no'] = page;
        final hash = optionalText(block['content_hash']);
        if (hash != null) normalized['content_hash'] = hash;
    }
    return normalized;
  }

  Future<void> _save() async {
    if (!widget.canWrite) return;
    if (_blocks.any((block) => !_blockComplete(block))) {
      showErrorSnack(context, '请补全每个块的必填内容后再保存');
      return;
    }
    setState(() {
      _busy = true;
      _notice = null;
    });
    try {
      final saved = jsonMap(
        await AppScope.read(context).api.put(
          '$_manuscriptBase/versions/$_baseVersion/rich-doc',
          {
            'expected_version': _baseVersion,
            'rich_doc': {
              'schema_version': 1,
              'blocks': [for (final block in _blocks) _normalizeBlock(block)],
            },
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _baseVersion = moduleInt(saved['version_no'], _baseVersion + 1);
        _versionNo = _baseVersion;
        _notice = '富文本已保存为第 $_baseVersion 版。';
        _busy = false;
      });
      showSuccessSnack(context, '富文本已保存为新版本');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _busy = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      showErrorSnack(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载富文本稿件…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    if (_latest == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '还没有保存的稿件版本，无法编辑富文本。',
              icon: Icons.article_outlined,
            ),
          ),
        ],
      );
    }
    final theme = Theme.of(context);
    final editing = widget.canWrite && !_preview;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '富文本稿件',
          subtitle: '第 $_versionNo 版 · 保存会创建新的不可变稿件版本',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
            if (widget.canWrite)
              SegmentedButton<bool>(
                segments: const [
                  ButtonSegment(value: false, label: Text('编辑')),
                  ButtonSegment(value: true, label: Text('预览')),
                ],
                selected: {_preview},
                onSelectionChanged: (value) =>
                    setState(() => _preview = value.first),
              ),
          ],
        ),
        Text(
          '富文本由结构化块组成；保存不会出现在 DOCX/PDF/TEX 导出中，也不承诺 Word 精确排版。',
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 12),
        if (!editing)
          _RichDocPreview(blocks: _blocks, projectId: widget.project.id)
        else ...[
          Panel(
            title: '添加块',
            child: Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                DropdownButton<String>(
                  value: _addType,
                  items: [
                    for (final type in ['heading', 'paragraph', 'table', 'formula', 'citation'])
                      DropdownMenuItem(
                        value: type,
                        child: Text(_blockLabels[type] ?? type),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _addType = value ?? 'paragraph'),
                ),
                OutlinedButton(
                  onPressed: _busy || _blocks.length >= _maxRichBlocks
                      ? null
                      : () => _addBlock(_addType),
                  child: const Text('添加块'),
                ),
                Text(
                  '${_blocks.length} / $_maxRichBlocks',
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          if (_blocks.isEmpty)
            const Panel(child: Text('还没有富文本内容。选择块类型后点击“添加块”。'))
          else
            for (var index = 0; index < _blocks.length; index++)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: _blockEditor(index, _blocks[index]),
              ),
          if (!widget.canWrite)
            const Padding(
              padding: EdgeInsets.only(top: 4),
              child: ModuleNotice(message: '只读角色可以查看富文本，但不能保存。'),
            ),
          if (_notice != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(_notice!, style: theme.textTheme.bodySmall),
            ),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: _busy ? null : _save,
            icon: const Icon(Icons.save_outlined),
            label: Text(_busy ? '正在保存…' : '保存富文本新版本'),
          ),
          if (_blocks.any((block) => !_blockComplete(block)))
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '请补全每个块的必填内容后再保存。',
                style: theme.textTheme.bodySmall,
              ),
            ),
        ],
      ],
    );
  }

  Widget _blockEditor(int index, Map<String, dynamic> block) {
    final type = textOf(block['type']);
    final id = textOf(block['id']);
    final theme = Theme.of(context);
    return Panel(
      title: '${index + 1}. ${_blockLabels[type] ?? type}',
      trailing: Wrap(
        spacing: 4,
        children: [
          IconButton(
            tooltip: '上移',
            onPressed: _busy || index == 0 ? null : () => _moveBlock(index, -1),
            icon: const Icon(Icons.arrow_upward, size: 18),
          ),
          IconButton(
            tooltip: '下移',
            onPressed: _busy || index == _blocks.length - 1
                ? null
                : () => _moveBlock(index, 1),
            icon: const Icon(Icons.arrow_downward, size: 18),
          ),
          IconButton(
            tooltip: '移除',
            onPressed: _busy ? null : () => setState(() => _blocks.removeAt(index)),
            icon: const Icon(Icons.delete_outline, size: 18),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (type == 'heading') ...[
            DropdownButtonFormField<int>(
              initialValue: moduleInt(block['level'], 2),
              decoration: const InputDecoration(
                labelText: '标题级别',
                border: OutlineInputBorder(),
              ),
              items: [
                for (var level = 1; level <= 6; level++)
                  DropdownMenuItem(value: level, child: Text('$level 级')),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() => block['level'] = value ?? 2),
            ),
            const SizedBox(height: 8),
            TextFormField(
              key: ValueKey('$id-heading'),
              initialValue: textOf(block['text']),
              maxLength: 300,
              enabled: !_busy,
              onChanged: (value) => block['text'] = value,
              decoration: const InputDecoration(
                labelText: '标题文字',
                border: OutlineInputBorder(),
              ),
            ),
          ] else if (type == 'paragraph') ...[
            TextFormField(
              key: ValueKey('$id-paragraph'),
              initialValue: textOf(block['text']),
              minLines: 4,
              maxLines: 12,
              maxLength: 4000,
              enabled: !_busy,
              onChanged: (value) => block['text'] = value,
              decoration: const InputDecoration(
                labelText: '段落文字',
                border: OutlineInputBorder(),
              ),
            ),
          ] else if (type == 'formula') ...[
            TextFormField(
              key: ValueKey('$id-formula'),
              initialValue: textOf(block['latex']),
              minLines: 3,
              maxLines: 8,
              maxLength: 2000,
              enabled: !_busy,
              style: _monoStyle,
              onChanged: (value) => block['latex'] = value,
              decoration: const InputDecoration(
                labelText: '公式 LaTeX（仅保存文本，不编译）',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 8),
            TextFormField(
              key: ValueKey('$id-formula-caption'),
              initialValue: textOf(block['caption']),
              maxLength: 500,
              enabled: !_busy,
              onChanged: (value) => block['caption'] = value,
              decoration: const InputDecoration(
                labelText: '公式说明',
                border: OutlineInputBorder(),
              ),
            ),
          ] else if (type == 'citation') ...[
            if (_citationKeys.isEmpty)
              Text(
                '项目文献还没有可用的引用键，请先在文献页设置引用键。',
                style: theme.textTheme.bodySmall,
              )
            else
              DropdownButtonFormField<String>(
                initialValue: textOf(block['key']).isEmpty ? null : textOf(block['key']),
                isExpanded: true,
                decoration: const InputDecoration(
                  labelText: '引用键',
                  border: OutlineInputBorder(),
                ),
                items: [
                  for (final key in {
                    ..._citationKeys,
                    if (textOf(block['key']).isNotEmpty) textOf(block['key']),
                  })
                    DropdownMenuItem(value: key, child: Text(key)),
                ],
                onChanged: _busy
                    ? null
                    : (value) => setState(() => block['key'] = value ?? ''),
              ),
            Text(
              '引用键来自项目文献的导出元数据；服务端会拒绝其他项目的键。',
              style: theme.textTheme.bodySmall,
            ),
          ] else if (type == 'table') ...[
            TextFormField(
              key: ValueKey('$id-table-caption'),
              initialValue: textOf(block['caption']),
              maxLength: 500,
              enabled: !_busy,
              onChanged: (value) => block['caption'] = value,
              decoration: const InputDecoration(
                labelText: '表格说明',
                border: OutlineInputBorder(),
              ),
            ),
            Wrap(
              spacing: 6,
              children: [
                OutlinedButton(
                  onPressed: _busy || _tableRows(block).length >= 20
                      ? null
                      : () => setState(() {
                          final rows = _tableRows(block);
                          final width = rows.isEmpty ? 2 : rows.first.length;
                          block['rows'] = [
                            ...rows.map((row) => List<String>.from(row)),
                            List<String>.filled(width, ''),
                          ];
                          _revision++;
                        }),
                  child: const Text('增加行'),
                ),
                OutlinedButton(
                  onPressed: _busy || _tableRows(block).length <= 1
                      ? null
                      : () => setState(() {
                          final rows = _tableRows(block);
                          block['rows'] = [
                            ...rows.take(rows.length - 1).map(
                              (row) => List<String>.from(row),
                            ),
                          ];
                          _revision++;
                        }),
                  child: const Text('删除行'),
                ),
                OutlinedButton(
                  onPressed: _busy || _tableWidth(block) >= 10
                      ? null
                      : () => setState(() {
                          block['rows'] = [
                            for (final row in _tableRows(block))
                              [...row, ''],
                          ];
                          _revision++;
                        }),
                  child: const Text('增加列'),
                ),
                OutlinedButton(
                  onPressed: _busy || _tableWidth(block) <= 1
                      ? null
                      : () => setState(() {
                          block['rows'] = [
                            for (final row in _tableRows(block))
                              row.take(row.length - 1).toList(),
                          ];
                          _revision++;
                        }),
                  child: const Text('删除列'),
                ),
              ],
            ),
            const SizedBox(height: 6),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (var r = 0; r < _tableRows(block).length; r++)
                    Row(
                      children: [
                        for (var c = 0; c < _tableWidth(block); c++)
                          SizedBox(
                            width: 130,
                            child: Padding(
                              padding: const EdgeInsets.all(2),
                              child: TextFormField(
                                key: ValueKey('$id-cell-$r-$c-$_revision'),
                                initialValue: _tableCell(block, r, c),
                                maxLength: 300,
                                enabled: !_busy,
                                onChanged: (value) {
                                  final rows = _tableRows(block);
                                  if (r < rows.length && c < rows[r].length) {
                                    rows[r][c] = value;
                                  }
                                },
                                decoration: InputDecoration(
                                  isDense: true,
                                  border: const OutlineInputBorder(),
                                  labelText: '${r + 1},${c + 1}',
                                ),
                              ),
                            ),
                          ),
                      ],
                    ),
                ],
              ),
            ),
            Text(
              '单元格是纯文本；最多 20 行 × 10 列。',
              style: theme.textTheme.bodySmall,
            ),
          ] else if (type == 'image') ...[
            Text(
              '来源：${textOf(block['source'])} · 引用 ID ${textOf(block['reference_id'])}'
              '${textOf(block['paper_id']).isEmpty ? '' : ' · 文献 ${truncate(textOf(block['paper_id']), 8)}'}'
              '${textOf(block['run_id']).isEmpty ? '' : ' · 实验运行 ${truncate(textOf(block['run_id']), 8)}'}',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: 8),
            TextFormField(
              key: ValueKey('$id-image-caption'),
              initialValue: textOf(block['caption']),
              maxLength: 500,
              enabled: !_busy,
              onChanged: (value) => block['caption'] = value,
              decoration: const InputDecoration(
                labelText: '图片说明',
                border: OutlineInputBorder(),
              ),
            ),
            Text(
              '移动端只编辑图片说明。新增文献图表或实验附件块请在网页端完成。',
              style: theme.textTheme.bodySmall,
            ),
          ] else if (type == 'evidence') ...[
            Text(
              '证据文献 ${truncate(textOf(block['paper_id']), 8)} · '
              '原文块 ${truncate(textOf(block['block_id']), 8)} · '
              '第 ${moduleInt(block['page_no'])} 页',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: 6),
            SelectableText(textOf(block['quote'])),
            const SizedBox(height: 6),
            Text(
              '证据块在移动端只读；新增证据请使用网页端或绑定引用。',
              style: theme.textTheme.bodySmall,
            ),
          ],
        ],
      ),
    );
  }

  List<List<String>> _tableRows(Map<String, dynamic> block) => [
    for (final row in jsonList(block['rows']))
      [for (final cell in jsonList(row)) '$cell'],
  ];

  int _tableWidth(Map<String, dynamic> block) {
    final rows = _tableRows(block);
    return rows.isEmpty ? 0 : rows.first.length;
  }

  String _tableCell(Map<String, dynamic> block, int row, int column) {
    final rows = _tableRows(block);
    if (row >= rows.length || column >= rows[row].length) return '';
    return rows[row][column];
  }
}

class _RichDocPreview extends StatelessWidget {
  const _RichDocPreview({required this.blocks, required this.projectId});

  final List<Map<String, dynamic>> blocks;
  final String projectId;

  @override
  Widget build(BuildContext context) {
    if (blocks.isEmpty) {
      return const Panel(
        child: EmptyView(message: '预览为空，请添加块。', icon: Icons.preview_outlined),
      );
    }
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < blocks.length; index++)
          Panel(
            title: '${index + 1}. ${_blockLabels[textOf(blocks[index]['type'])] ?? ''}',
            child: _blockView(context, blocks[index], theme),
          ),
      ],
    );
  }

  Widget _blockView(
    BuildContext context,
    Map<String, dynamic> block,
    ThemeData theme,
  ) {
    switch (textOf(block['type'])) {
      case 'heading':
        return Text(
          textOf(block['text']),
          style: switch (moduleInt(block['level'], 2)) {
            1 => theme.textTheme.headlineSmall,
            2 => theme.textTheme.titleLarge,
            3 => theme.textTheme.titleMedium,
            _ => theme.textTheme.titleSmall,
          }?.copyWith(fontWeight: FontWeight.w700),
        );
      case 'paragraph':
        return SelectableText(
          textOf(block['text']),
          style: const TextStyle(height: 1.5),
        );
      case 'table':
        final rows = [
          for (final row in jsonList(block['rows']))
            [for (final cell in jsonList(row)) '$cell'],
        ];
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (textOf(block['caption']).isNotEmpty)
              Text(textOf(block['caption']), style: theme.textTheme.bodySmall),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: DataTable(
                columns: [
                  for (var c = 0; c < (rows.isEmpty ? 0 : rows.first.length); c++)
                    DataColumn(label: Text('${c + 1}')),
                ],
                rows: [
                  for (final row in rows)
                    DataRow(
                      cells: [for (final cell in row) DataCell(Text(cell))],
                    ),
                ],
              ),
            ),
          ],
        );
      case 'formula':
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (textOf(block['caption']).isNotEmpty)
              Text(textOf(block['caption']), style: theme.textTheme.bodySmall),
            SelectableText(textOf(block['latex']), style: _monoStyle),
            Text(
              '公式仅以 LaTeX 文本预览，不执行、不渲染。',
              style: theme.textTheme.bodySmall,
            ),
          ],
        );
      case 'image':
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (textOf(block['source']) == 'figure')
              Text(
                '文献图表 ${truncate(textOf(block['reference_id']), 8)} '
                '（图片预览请使用网页端）',
              )
            else
              Text('实验附件 · ${truncate(textOf(block['reference_id']), 8)}'),
            if (textOf(block['caption']).isNotEmpty)
              Text(textOf(block['caption']), style: theme.textTheme.bodySmall),
          ],
        );
      case 'citation':
        return Text('引用：[${textOf(block['key'])}]');
      case 'evidence':
        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SelectableText(textOf(block['quote'])),
            Text(
              '第 ${moduleInt(block['page_no'])} 页 · '
              '原文块 ${truncate(textOf(block['block_id']), 8)}',
              style: theme.textTheme.bodySmall,
            ),
          ],
        );
      default:
        return Text('未知块类型：${textOf(block['type'])}');
    }
  }
}

// ---------------------------------------------------------------------------------------------
// Versioned LaTeX source, templates, lint and explicit compiler-unavailable state.
// ---------------------------------------------------------------------------------------------

class _LatexTab extends StatefulWidget {
  const _LatexTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.canWrite,
  });

  final Project project;
  final String questionId;
  final bool canWrite;

  @override
  State<_LatexTab> createState() => _LatexTabState();
}

class _LatexTabState extends State<_LatexTab> {
  static const _limit = 10;
  static const _maxSource = 200000;

  String get _base =>
      '/projects/${widget.project.id}/research-questions/${widget.questionId}/manuscript/latex';

  final TextEditingController _source = TextEditingController();
  Map<String, dynamic>? _listing;
  Map<String, dynamic>? _completions;
  List<Map<String, dynamic>> _versions = [];
  int _offset = 0;
  bool _hasMore = false;
  bool _loading = true;
  Object? _error;
  String? _busy;
  String? _notice;
  String? _loadedLatestId;
  String _templateId = '';
  String _switchTargetId = '';
  Map<String, String> _parameters = {};
  int _historyNumber = 0;
  Map<String, dynamic>? _history;
  Map<String, dynamic>? _lint;
  Map<String, dynamic>? _compiled;
  Map<String, dynamic>? _preview;
  Map<String, dynamic>? _switched;
  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void dispose() {
    _source.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final listing = jsonMap(await api.get('$_base?offset=$_offset&limit=$_limit'));
      final completions = jsonMap(await api.get('$_base/completions'));
      if (!mounted) return;
      final latest = listing['latest'] == null ? null : jsonMap(listing['latest']);
      setState(() {
        _listing = listing;
        _completions = completions;
        _versions = _maps(listing['versions']);
        _hasMore = boolOf(listing['has_more']);
        _loading = false;
        if (_historyNumber != 0 &&
            !_versions.any(
              (version) => moduleInt(version['version_no']) == _historyNumber,
            )) {
          _historyNumber = 0;
          _history = null;
        }
      });
      _applyLatest(latest);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  void _applyLatest(Map<String, dynamic>? latest) {
    if (latest == null) return;
    final id = textOf(latest['id']);
    if (id.isEmpty || id == _loadedLatestId) return;
    _loadedLatestId = id;
    final templates = _templates;
    var templateId = textOf(latest['template_id']);
    if (templateId.isEmpty && templates.isNotEmpty) {
      templateId = textOf(templates.first['id']);
    }
    final parameters = <String, String>{
      for (final entry in jsonMap(latest['parameters']).entries)
        entry.key: '${entry.value}',
    };
    if (templates.isNotEmpty) {
      final template = _templateById(templateId);
      if (template != null && parameters.isEmpty) {
        for (final parameter in _maps(template['parameters'])) {
          parameters[textOf(parameter['name'])] = textOf(parameter['default']);
        }
      }
    }
    setState(() {
      _source.text = textOf(latest['source']);
      _templateId = templateId;
      _parameters = parameters;
      _historyNumber = 0;
      _history = null;
      _lint = null;
      _compiled = null;
    });
  }

  List<Map<String, dynamic>> get _templates =>
      _completions == null ? const [] : _maps(_completions!['templates']);

  Map<String, dynamic>? _templateById(String id) {
    for (final template in _templates) {
      if (textOf(template['id']) == id) return template;
    }
    return null;
  }

  Map<String, dynamic>? get _latestVersion =>
      _listing == null ? null : (_listing!['latest'] is Map ? jsonMap(_listing!['latest']) : null);

  Future<void> _run(String label, Future<void> Function() action) async {
    if (_busy != null) return;
    setState(() {
      _busy = label;
      _error = null;
      _notice = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  void _chooseTemplate(String? id) {
    if (id == null) return;
    final template = _templateById(id);
    setState(() {
      _templateId = id;
      _switchTargetId = '';
      _parameters = {
        if (template != null)
          for (final parameter in _maps(template['parameters']))
            textOf(parameter['name']): textOf(parameter['default']),
      };
      _preview = null;
      _switched = null;
    });
  }

  void _insertText(String text) {
    final selection = _source.selection;
    final start = selection.isValid ? min(selection.start, selection.end) : _source.text.length;
    final end = selection.isValid ? max(selection.start, selection.end) : _source.text.length;
    final next = _source.text.replaceRange(start, end, text);
    _source.value = TextEditingValue(
      text: next,
      selection: TextSelection.collapsed(offset: start + text.length),
    );
    setState(() {
      _notice = null;
      _preview = null;
      _lint = null;
      _compiled = null;
    });
  }

  Future<void> _save() async {
    if (!widget.canWrite) return;
    if (_source.text.trim().isEmpty) {
      showErrorSnack(context, 'LaTeX 源文件不能为空');
      return;
    }
    await _run('save', () async {
      final saved = jsonMap(
        await AppScope.read(context).api.put(
          _base,
          {
            'source': _source.text,
            'template_id': _templateId,
            'parameters': _parameters,
            'expected_version': moduleInt(_latestVersion?['version_no']),
          },
        ),
      );
      if (!mounted) return;
      _loadedLatestId = textOf(saved['id']);
      setState(() {
        _source.text = textOf(saved['source']);
        _templateId = textOf(saved['template_id'], _templateId);
        _parameters = {
          for (final entry in jsonMap(saved['parameters']).entries)
            entry.key: '${entry.value}',
        };
        _historyNumber = 0;
        _history = null;
        _lint = null;
        _compiled = null;
        _notice = '已保存为新的 LaTeX 版本；旧版本保持不变。';
      });
      await _load();
      if (mounted) showSuccessSnack(context, 'LaTeX 新版本已保存');
    });
  }

  Future<void> _lintSource() async {
    if (_source.text.trim().isEmpty) return;
    await _run('lint', () async {
      final result = jsonMap(
        await AppScope.read(context).api.post(
          '$_base/lint',
          body: {
            'source': _source.text,
            'template_id': _templateId,
            'parameters': _parameters,
          },
        ),
      );
      if (mounted) setState(() => _lint = result);
    });
  }

  Future<void> _compileSource() async {
    if (_source.text.trim().isEmpty) return;
    await _run('compile', () async {
      final result = jsonMap(
        await AppScope.read(context).api.post(
          '$_base/compile',
          body: {
            'source': _source.text,
            'template_id': _templateId,
            'parameters': _parameters,
          },
        ),
      );
      if (mounted) setState(() => _compiled = result);
    });
  }

  Future<void> _previewPreamble() async {
    await _run('preview', () async {
      final result = jsonMap(
        await AppScope.read(context).api.post(
          '$_base/templates/preview',
          body: {'template_id': _templateId, 'parameters': _parameters},
        ),
      );
      if (mounted) setState(() => _preview = result);
    });
  }

  Future<void> _previewSwitch() async {
    final target = textOf(_targetTemplateId);
    if (target.isEmpty || target == _templateId) return;
    await _run('switch', () async {
      final result = jsonMap(
        await AppScope.read(context).api.post(
          '$_base/templates/switch',
          body: {
            'from_template': _templateId,
            'template_id': target,
            'parameters': _parameters,
          },
        ),
      );
      if (mounted) setState(() => _switched = result);
    });
  }

  String get _targetTemplateId {
    if (_switchTargetId.isNotEmpty && _switchTargetId != _templateId) {
      return _switchTargetId;
    }
    for (final template in _templates) {
      final id = textOf(template['id']);
      if (id.isNotEmpty && id != _templateId) return id;
    }
    return '';
  }

  Future<void> _loadHistory(int number) async {
    setState(() {
      _historyNumber = number;
      _history = null;
    });
    if (number == 0) return;
    await _run('history', () async {
      final result = jsonMap(
        await AppScope.read(context).api.get('$_base/versions/$number'),
      );
      if (!mounted || _historyNumber != number) return;
      setState(() => _history = result);
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载 LaTeX 版本…');
    if (_error != null && _listing == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    final listing = _listing;
    final latest = _latestVersion;
    final hasManuscript = listing != null && listing['manuscript_id'] != null;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: 'LaTeX 源码',
          subtitle: latest == null
              ? '还没有保存的 LaTeX 版本'
              : '当前第 ${moduleInt(latest['version_no'])} 版 · ${textOf(latest['template_id'])}',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _busy != null ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (!hasManuscript)
          const Panel(
            child: EmptyView(
              message: '请先保存一次稿件草稿，LaTeX 版本归属于该稿件。',
              icon: Icons.description_outlined,
            ),
          )
        else ...[
          Text(
            '保存会新建版本，不覆盖旧版本。检查是离线、确定性的；未配置沙箱编译器时不会生成 PDF。',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          if (latest != null) ...[
            DropdownButtonFormField<int>(
              initialValue: _historyNumber == 0 ||
                      _versions.any(
                        (version) =>
                            moduleInt(version['version_no']) == _historyNumber,
                      )
                  ? _historyNumber
                  : 0,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: '查看历史版本',
                border: OutlineInputBorder(),
              ),
              items: [
                const DropdownMenuItem(value: 0, child: Text('当前编辑内容')),
                for (final version in _versions)
                  DropdownMenuItem(
                    value: moduleInt(version['version_no']),
                    child: Text(
                      '第 ${moduleInt(version['version_no'])} 版 · '
                      '${textOf(version['template_id'])}',
                    ),
                  ),
              ],
              onChanged: _busy != null
                  ? null
                  : (value) => _loadHistory(value ?? 0),
            ),
            const SizedBox(height: 12),
          ],
          if (_historyNumber != 0)
            _history == null
                ? (_error == null
                      ? const LoadingView(label: '正在加载历史版本…')
                      : ErrorView(
                          error: _error!,
                          onRetry: () => _loadHistory(_historyNumber),
                        ))
                : Panel(
                    title: '第 ${moduleInt(_history!['version_no'])} 版',
                    subtitle:
                        '模板 ${textOf(_history!['template_id'])} · '
                        '${formatTime(dateOf(_history!['created_at']))}',
                    child: SelectableText(
                      textOf(_history!['source']),
                      style: _monoStyle,
                    ),
                  )
          else ...[
            TextField(
              controller: _source,
              minLines: 16,
              maxLines: 30,
              maxLength: _maxSource,
              enabled: _busy == null,
              style: _monoStyle,
              onChanged: (_) => setState(() {
                _notice = null;
                _preview = null;
                _lint = null;
                _compiled = null;
              }),
              decoration: const InputDecoration(
                labelText: 'LaTeX 源文件',
                alignLabelWithHint: true,
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 4),
            _templatePanel(),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton(
                  onPressed: _busy != null || !widget.canWrite || _source.text.trim().isEmpty
                      ? null
                      : _save,
                  child: Text(_busy == 'save' ? '正在保存…' : '保存 LaTeX 新版本'),
                ),
                OutlinedButton(
                  onPressed: _busy != null || _source.text.trim().isEmpty
                      ? null
                      : _lintSource,
                  child: Text(_busy == 'lint' ? '正在检查…' : '检查 LaTeX'),
                ),
                OutlinedButton(
                  onPressed: _busy != null || _source.text.trim().isEmpty
                      ? null
                      : _compileSource,
                  child: Text(_busy == 'compile' ? '正在请求编译…' : '编译预览'),
                ),
              ],
            ),
            if (!widget.canWrite)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  '只读成员可以查看和检查，但不能保存。',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            if (_notice != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_notice!, style: theme.textTheme.bodySmall),
              ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: ErrorView(error: _error!),
              ),
            if (_lint != null) ...[
              const SizedBox(height: 12),
              _diagnosticsPanel(
                title: '检查结果 · ${moduleInt(_lint!['total'])} 条',
                data: _lint!,
              ),
            ],
            if (_compiled != null) ...[
              const SizedBox(height: 12),
              Panel(
                title: '编译状态',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      textOf(_compiled!['status']) == 'compiler_unavailable'
                          ? '编译器不可用'
                          : textOf(_compiled!['status']),
                      style: const TextStyle(fontWeight: FontWeight.w600),
                    ),
                    Text(
                      textOf(_compiled!['reason']),
                      style: theme.textTheme.bodySmall,
                    ),
                    _diagnostics(
                      _maps(_compiled!['diagnostics']),
                      boolOf(_compiled!['truncated']),
                    ),
                  ],
                ),
              ),
            ],
            const SizedBox(height: 12),
            _completionPanel(),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                if (_offset > 0)
                  OutlinedButton(
                    onPressed: _busy != null
                        ? null
                        : () {
                            setState(() => _offset = max(0, _offset - _limit));
                            _load();
                          },
                    child: const Text('上一批 LaTeX 版本'),
                  ),
                if (_hasMore)
                  OutlinedButton(
                    onPressed: _busy != null
                        ? null
                        : () {
                            setState(() => _offset += _limit);
                            _load();
                          },
                    child: const Text('下一批 LaTeX 版本'),
                  ),
              ],
            ),
          ],
        ],
      ],
    );
  }

  Widget _templatePanel() {
    final templates = _templates;
    final current = _templateById(_templateId);
    return Panel(
      title: '模板与前导',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (templates.isEmpty)
            const Text('模板目录为空。')
          else ...[
            DropdownButtonFormField<String>(
              initialValue: current == null ? null : _templateId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: '当前模板',
                border: OutlineInputBorder(),
              ),
              items: [
                for (final template in templates)
                  DropdownMenuItem(
                    value: textOf(template['id']),
                    child: Text(textOf(template['label'], textOf(template['id']))),
                  ),
              ],
              onChanged: _busy != null ? null : _chooseTemplate,
            ),
            if (current != null)
              for (final parameter in _maps(current['parameters']))
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: DropdownButtonFormField<String>(
                    initialValue: _parameters[textOf(parameter['name'])] ??
                        textOf(parameter['default']),
                    isExpanded: true,
                    decoration: InputDecoration(
                      labelText: _parameterLabel(textOf(parameter['name'])),
                      border: const OutlineInputBorder(),
                    ),
                    items: [
                      for (final value in {
                        for (final item in jsonList(parameter['values'])) '$item',
                        _parameters[textOf(parameter['name'])] ??
                            textOf(parameter['default']),
                      })
                        DropdownMenuItem(value: value, child: Text(value)),
                    ],
                    onChanged: _busy != null
                        ? null
                        : (value) => setState(() {
                            _parameters[textOf(parameter['name'])] = value ?? '';
                            _preview = null;
                            _switched = null;
                          }),
                  ),
                ),
            if (templates.length > 1)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: DropdownButtonFormField<String>(
                  initialValue: _targetTemplateId.isEmpty ? null : _targetTemplateId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '预览切换到模板',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final template in templates)
                      if (textOf(template['id']) != _templateId)
                        DropdownMenuItem(
                          value: textOf(template['id']),
                          child: Text(
                            textOf(template['label'], textOf(template['id'])),
                          ),
                        ),
                  ],
                  onChanged: _busy != null
                      ? null
                      : (value) => setState(() {
                          _switchTargetId = value ?? '';
                          _switched = null;
                        }),
                ),
              ),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton(
                  onPressed: _busy != null ? null : _previewPreamble,
                  child: Text(_busy == 'preview' ? '正在生成前导…' : '预览当前模板前导'),
                ),
                OutlinedButton(
                  onPressed: _busy != null || _targetTemplateId.isEmpty
                      ? null
                      : _previewSwitch,
                  child: Text(_busy == 'switch' ? '正在映射参数…' : '预览模板切换'),
                ),
              ],
            ),
            if (_switched != null)
              Container(
                margin: const EdgeInsets.only(top: 8),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.surfaceContainerLow,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      '${textOf(_switched!['from_template'])} → '
                      '${textOf(_switched!['to_template'])}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    for (final note in jsonList(_switched!['notes']))
                      Text('· $note', style: Theme.of(context).textTheme.bodySmall),
                    SelectableText(
                      textOf(_switched!['preamble']),
                      style: _monoStyle,
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton(
                        onPressed: () => setState(() {
                          _templateId = textOf(_switched!['to_template']);
                          _switchTargetId = '';
                          _parameters = {
                            for (final entry in jsonMap(_switched!['parameters']).entries)
                              entry.key: '${entry.value}',
                          };
                          _switched = null;
                          _notice = '模板参数已应用；保存新版本后才会成为正式稿。源文件内容不变。';
                        }),
                        child: const Text('应用目标模板参数'),
                      ),
                    ),
                  ],
                ),
              ),
            if (_preview != null)
              Container(
                margin: const EdgeInsets.only(top: 8),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.surfaceContainerLow,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      '${textOf(_preview!['label'])} · 参数映射结果',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                    SelectableText(
                      textOf(_preview!['preamble']),
                      style: _monoStyle,
                    ),
                  ],
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _completionPanel() {
    final completions = _completions;
    if (completions == null) return const SizedBox.shrink();
    final bibliography = _maps(completions['bibliography']);
    final formulas = _maps(completions['formulas']);
    return Panel(
      title: '补全',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text('BibTeX 引用键', style: TextStyle(fontWeight: FontWeight.w600)),
          if (bibliography.isEmpty)
            Text(
              '项目还没有带引用键的文献；先导入文献并设置引用键。',
              style: Theme.of(context).textTheme.bodySmall,
            )
          else
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final item in bibliography)
                  OutlinedButton(
                    onPressed: () => _insertText(textOf(item['insert_text'])),
                    child: Text(textOf(item['key'])),
                  ),
              ],
            ),
          if (boolOf(completions['bibliography_truncated']))
            Text(
              '只显示前 ${bibliography.length} 个引用键。',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          const SizedBox(height: 8),
          const Text('公式片段', style: TextStyle(fontWeight: FontWeight.w600)),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final item in formulas)
                OutlinedButton(
                  onPressed: () => _insertText(textOf(item['snippet'])),
                  child: Text(textOf(item['label'])),
                ),
            ],
          ),
          Text(
            '点击片段会插入到源文件当前光标处。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ],
      ),
    );
  }

  Widget _diagnosticsPanel({required String title, required Map<String, dynamic> data}) {
    return Panel(
      title: title,
      child: _diagnostics(
        _maps(data['diagnostics']),
        boolOf(data['truncated']),
      ),
    );
  }

  Widget _diagnostics(List<Map<String, dynamic>> items, bool truncated) {
    if (items.isEmpty) {
      return const Text('未发现问题。');
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final item in items)
          Text(
            '${textOf(item['severity']) == 'error' ? '错误' : '警告'} · '
            '第 ${moduleInt(item['line'])} 行第 ${moduleInt(item['column'])} 列 · '
            '${textOf(item['message'])}',
            style: const TextStyle(height: 1.4),
          ),
        if (truncated)
          Text(
            '只显示前 ${items.length} 条问题。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
      ],
    );
  }

  String _parameterLabel(String name) => switch (name) {
    'fontsize' => '字号',
    'paper' => '纸张',
    'mode' => '模式',
    _ => name,
  };
}

// ---------------------------------------------------------------------------------------------
// Version-scoped comments, collaboration snapshots and HTTP collaboration status.
// ---------------------------------------------------------------------------------------------

class _CollaborationTab extends StatefulWidget {
  const _CollaborationTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.canWrite,
  });

  final Project project;
  final String questionId;
  final bool canWrite;

  @override
  State<_CollaborationTab> createState() => _CollaborationTabState();
}

class _CollaborationTabState extends State<_CollaborationTab> {
  String get _manuscriptBase =>
      '/projects/${widget.project.id}/research-questions/${widget.questionId}/manuscript';

  Map<String, dynamic>? _latest;
  String _manuscriptId = '';
  int _versionNo = 0;
  bool _loading = true;
  Object? _error;
  String _field = 'draft';
  final TextEditingController _source = TextEditingController();
  final TextEditingController _body = TextEditingController();
  bool _settingSource = false;
  ({int start, int end, String quote})? _selection;
  List<Map<String, dynamic>> _threads = [];
  int _total = 0;
  bool _threadsLoading = false;
  bool _appending = false;
  bool _creating = false;
  List<Map<String, dynamic>> _snapshots = [];
  int _snapshotLatest = 0;
  bool _snapshotsLoading = false;
  Map<String, dynamic>? _collabStatus;
  bool _started = false;

  String get _commentsBase => '/projects/${widget.project.id}/manuscripts/$_manuscriptId';

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    _source.addListener(_trackSelection);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void dispose() {
    _source.removeListener(_trackSelection);
    _source.dispose();
    _body.dispose();
    super.dispose();
  }

  void _trackSelection() {
    if (!mounted || _settingSource) return;
    final selection = _source.selection;
    if (!selection.isValid || selection.isCollapsed) {
      if (_selection != null) setState(() => _selection = null);
      return;
    }
    final start = min(selection.start, selection.end);
    final end = max(selection.start, selection.end);
    final text = _source.text;
    if (end > text.length) return;
    final quote = text.substring(start, end);
    if (quote.trim().isEmpty) {
      if (_selection != null) setState(() => _selection = null);
      return;
    }
    setState(() {
      _selection = (
        start: _codePointOffset(text, start),
        end: _codePointOffset(text, end),
        quote: quote,
      );
    });
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final listing = jsonMap(
        await api.get('$_manuscriptBase?offset=0&limit=1'),
      );
      if (!mounted) return;
      final latest = listing['latest'] == null ? null : jsonMap(listing['latest']);
      if (latest == null) {
        setState(() {
          _latest = null;
          _loading = false;
        });
        return;
      }
      final manuscriptId = textOf(latest['manuscript_id']);
      final versionNo = moduleInt(latest['version_no']);
      setState(() {
        _latest = latest;
        _manuscriptId = manuscriptId;
        _versionNo = versionNo;
        _loading = false;
      });
      _setField(_field);
      await _loadThreads();
      await _loadSnapshots();
      await _loadStatus();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  void _setField(String field) {
    final latest = _latest;
    if (latest == null) return;
    _settingSource = true;
    _source.text = textOf(latest[field]);
    _source.selection = const TextSelection.collapsed(offset: 0);
    _settingSource = false;
    setState(() {
      _field = field;
      _selection = null;
    });
  }

  Future<void> _loadThreads({bool append = false}) async {
    if (_manuscriptId.isEmpty) return;
    setState(() {
      _threadsLoading = true;
      _appending = append;
    });
    try {
      final offset = append ? _threads.length : 0;
      final payload = jsonMap(
        await AppScope.read(context).api.get(
          '$_commentsBase/comments?version_no=$_versionNo&limit=100&offset=$offset',
        ),
      );
      if (!mounted) return;
      final items = _maps(payload['items']);
      setState(() {
        if (append) {
          _threads.addAll(items);
        } else {
          _threads = items;
        }
        _total = moduleInt(payload['total']);
        _threadsLoading = false;
        _appending = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _threadsLoading = false;
        _appending = false;
      });
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _threadsLoading = false;
        _appending = false;
      });
      showErrorSnack(context, error);
    }
  }

  Future<void> _loadSnapshots() async {
    if (_manuscriptId.isEmpty) return;
    setState(() => _snapshotsLoading = true);
    try {
      final payload = jsonMap(
        await AppScope.read(context).api.get('$_commentsBase/collab/snapshots'),
      );
      if (!mounted) return;
      setState(() {
        _snapshots = _maps(payload['items']);
        _snapshotLatest = moduleInt(payload['latest_version']);
        _snapshotsLoading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _snapshotsLoading = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _snapshotsLoading = false);
      showErrorSnack(context, error);
    }
  }

  Future<void> _loadStatus() async {
    if (_manuscriptId.isEmpty) return;
    try {
      final payload = jsonMap(
        await AppScope.read(context).api.get('$_commentsBase/collab'),
      );
      if (mounted) setState(() => _collabStatus = payload);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) await AppScope.read(context).expireSession();
    } catch (_) {
      // Status is informational; a failed read does not hide the comments.
    }
  }

  Future<void> _createThread() async {
    final selection = _selection;
    final body = _body.text.trim();
    if (!widget.canWrite) return;
    if (selection == null) {
      showErrorSnack(context, '请先在正文中选择要批注的文字');
      return;
    }
    if (body.isEmpty) {
      showErrorSnack(context, '请填写批注内容');
      return;
    }
    setState(() => _creating = true);
    try {
      await AppScope.read(context).api.post(
        '$_commentsBase/comments',
        body: {
          'version_no': _versionNo,
          'field': _field,
          'start': selection.start,
          'end': selection.end,
          'quote': selection.quote,
          'body': body,
        },
      );
      if (!mounted) return;
      setState(() {
        _body.clear();
        _selection = null;
        _creating = false;
      });
      _source.selection = const TextSelection.collapsed(offset: 0);
      await _loadThreads();
      if (mounted) showSuccessSnack(context, '批注已添加');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _creating = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _creating = false);
      showErrorSnack(context, error);
    }
  }

  Future<void> _restoreSnapshot(int versionNo) async {
    if (!widget.canWrite) return;
    final confirmed = await confirmAction(
      context,
      title: '恢复协作快照',
      message: '把第 $versionNo 版快照复制为新的快照版本？不会覆盖稿件版本。',
      confirmLabel: '恢复快照',
    );
    if (!confirmed || !mounted) return;
    try {
      await AppScope.read(context).api.post(
        '$_commentsBase/collab/snapshots/$versionNo/restore',
      );
      if (!mounted) return;
      await _loadSnapshots();
      if (mounted) showSuccessSnack(context, '已恢复为新的快照版本');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }

  Widget _highlightedPreview(ThemeData theme) {
    final text = _source.text;
    if (text.isEmpty) {
      return const Text('该字段为空。');
    }
    final ranges = [
      for (final thread in _threads)
        if (textOf(thread['field']) == _field &&
            moduleInt(thread['end']) <= text.runes.length)
          (start: moduleInt(thread['start']), end: moduleInt(thread['end'])),
    ];
    if (ranges.isEmpty) {
      return SelectableText(text, style: const TextStyle(height: 1.5));
    }
    final spans = <TextSpan>[];
    final runes = text.runes.toList();
    var start = 0;
    bool marked(int index) => ranges.any(
      (range) => index >= range.start && index < range.end,
    );
    while (start < runes.length) {
      final current = marked(start);
      var end = start;
      while (end < runes.length && marked(end) == current) {
        end++;
      }
      spans.add(
        TextSpan(
          text: String.fromCharCodes(runes.sublist(start, end)),
          style: current
              ? TextStyle(
                  backgroundColor: theme.colorScheme.tertiaryContainer,
                  height: 1.5,
                )
              : const TextStyle(height: 1.5),
        ),
      );
      start = end;
    }
    return SelectableText.rich(TextSpan(children: spans));
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载版本批注…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    if (_latest == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '还没有保存的稿件版本，无法添加版本批注。',
              icon: Icons.comment_outlined,
            ),
          ),
        ],
      );
    }
    final theme = Theme.of(context);
    final currentUserId = AppScope.read(context).user?.id;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '协作与批注',
          subtitle: '绑定第 $_versionNo 版的原文区间',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _threadsLoading || _creating ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (!widget.canWrite)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(
              message: '当前角色或项目归档状态为只读，可以查看但不能新增或修改批注。',
            ),
          ),
        Panel(
          title: '批注正文',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DropdownButtonFormField<String>(
                initialValue: _field,
                decoration: const InputDecoration(
                  labelText: '批注所在字段',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'title', child: Text('标题')),
                  DropdownMenuItem(value: 'outline', child: Text('大纲')),
                  DropdownMenuItem(value: 'draft', child: Text('草稿')),
                ],
                onChanged: _creating ? null : (value) => _setField(value ?? 'draft'),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _source,
                readOnly: true,
                minLines: 6,
                maxLines: 14,
                decoration: InputDecoration(
                  labelText: '在${_field == 'title' ? '标题' : _field == 'outline' ? '大纲' : '草稿'}中选择要批注的文字（只读）',
                  alignLabelWithHint: true,
                  border: const OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              Text(
                _selection == null
                    ? '请在上方文本中拖选一段文字。'
                    : '已选 ${_selection!.quote.length} 字：“${truncate(_selection!.quote, 60)}”',
                style: theme.textTheme.bodySmall,
              ),
              const SizedBox(height: 6),
              _highlightedPreview(theme),
              if (widget.canWrite) ...[
                const SizedBox(height: 8),
                TextField(
                  controller: _body,
                  maxLength: 5000,
                  minLines: 3,
                  maxLines: 6,
                  enabled: !_creating,
                  decoration: const InputDecoration(
                    labelText: '批注内容',
                    border: OutlineInputBorder(),
                  ),
                ),
                Align(
                  alignment: Alignment.centerRight,
                  child: FilledButton(
                    onPressed: _creating ? null : _createThread,
                    child: _creating
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Text('添加批注'),
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '批注线程',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_threads.isEmpty)
                const EmptyView(
                  message: '这个版本还没有批注。',
                  icon: Icons.comment_outlined,
                )
              else
                for (final thread in _threads)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: _CommentThreadCard(
                      key: ValueKey(textOf(thread['id'])),
                      thread: thread,
                      commentsBase: _commentsBase,
                      canWrite: widget.canWrite,
                      currentUserId: currentUserId,
                      onChanged: _loadThreads,
                    ),
                  ),
              if (_total > _threads.length)
                Align(
                  alignment: Alignment.centerLeft,
                  child: OutlinedButton(
                    onPressed: _threadsLoading ? null : () => _loadThreads(append: true),
                    child: Text(
                      _appending
                          ? '加载中…'
                          : '加载更多（${_threads.length} / $_total）',
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '协作快照',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '快照保存的是客户端编码的 Yjs 状态。移动端没有 Yjs 编辑器，无法新建快照，'
                '但可查看并恢复已有快照。',
                style: theme.textTheme.bodySmall,
              ),
              const SizedBox(height: 6),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: _snapshotsLoading ? null : _loadSnapshots,
                  icon: const Icon(Icons.refresh),
                  label: const Text('刷新快照'),
                ),
              ),
              if (_snapshotsLoading)
                const Padding(
                  padding: EdgeInsets.all(8),
                  child: LinearProgressIndicator(),
                )
              else if (_snapshots.isEmpty)
                const Text('还没有协作快照。')
              else
                for (final snapshot in _snapshots)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(
                      '第 ${moduleInt(snapshot['version_no'])} 版 · '
                      '${moduleInt(snapshot['size_bytes'])} 字节',
                    ),
                    subtitle: Text(
                      '${formatTime(dateOf(snapshot['created_at']))} · '
                      '${textOf(snapshot['created_by_name'], '未知作者')}',
                    ),
                    trailing: widget.canWrite
                        ? TextButton(
                            onPressed: () => _restoreSnapshot(
                              moduleInt(snapshot['version_no']),
                            ),
                            child: const Text('恢复为新快照'),
                          )
                        : null,
                  ),
              Text(
                '最新快照版本：$_snapshotLatest',
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
        ),
        if (_collabStatus != null) ...[
          const SizedBox(height: 12),
          Panel(
            title: '协作通道',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                InfoRow('传输', textOf(_collabStatus!['transport'])),
                InfoRow('事件游标', '${moduleInt(_collabStatus!['cursor'])}'),
                InfoRow(
                  '快照版本',
                  '${moduleInt(_collabStatus!['snapshot_version'])}',
                ),
                Text(
                  '在线成员状态只通过 WebSocket 推送；移动端当前使用 HTTP 协作接口，'
                  '因此这里不显示虚构的在线列表。',
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }
}

class _CommentThreadCard extends StatefulWidget {
  const _CommentThreadCard({
    super.key,
    required this.thread,
    required this.commentsBase,
    required this.canWrite,
    required this.currentUserId,
    required this.onChanged,
  });

  final Map<String, dynamic> thread;
  final String commentsBase;
  final bool canWrite;
  final String? currentUserId;
  final Future<void> Function() onChanged;

  @override
  State<_CommentThreadCard> createState() => _CommentThreadCardState();
}

class _CommentThreadCardState extends State<_CommentThreadCard> {
  final TextEditingController _reply = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _reply.dispose();
    super.dispose();
  }

  bool get _resolved => textOf(widget.thread['status']) == 'resolved';

  Future<void> _run(Future<void> Function(ApiClient api) action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action(AppScope.read(context).api);
      if (!mounted) return;
      await widget.onChanged();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _sendReply() async {
    final body = _reply.text.trim();
    if (body.isEmpty) return;
    await _run((api) async {
      await api.post(
        '${widget.commentsBase}/comments/${textOf(widget.thread['id'])}/replies',
        body: {'body': body},
      );
      if (mounted) _reply.clear();
    });
  }

  Future<void> _toggleStatus() async {
    await _run((api) async {
      await api.patch(
        '${widget.commentsBase}/comments/${textOf(widget.thread['id'])}',
        {
          'status': _resolved ? 'open' : 'resolved',
          'expected_version': moduleInt(widget.thread['version'], 1),
        },
      );
    });
  }

  Future<void> _editComment(Map<String, dynamic> comment) async {
    final controller = TextEditingController(text: textOf(comment['body']));
    final value = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('编辑批注'),
        content: TextField(
          controller: controller,
          maxLength: 5000,
          minLines: 3,
          maxLines: 8,
          decoration: const InputDecoration(border: OutlineInputBorder()),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text),
            child: const Text('保存修改'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (!mounted) return;
    final body = value?.trim() ?? '';
    if (body.isEmpty) return;
    await _run((api) async {
      await api.patch(
        '${widget.commentsBase}/comments/${textOf(widget.thread['id'])}/comments/'
        '${textOf(comment['id'])}',
        {'body': body, 'expected_version': moduleInt(comment['version'], 1)},
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final thread = widget.thread;
    final comments = _maps(thread['comments']);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '“${textOf(thread['quote'])}”',
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          Text(
            '${textOf(thread['created_by_name'], '未知作者')} · '
            '${formatTime(dateOf(thread['created_at']))} · '
            '${_resolved ? '已解决' : '未解决'} · '
            '第 ${moduleInt(thread['version_no'])} 版',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 6),
          for (final comment in comments) ...[
            Row(
              children: [
                Expanded(
                  child: Text(
                    textOf(comment['author_name'], '未知作者'),
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                ),
                Text(
                  '${formatTime(dateOf(comment['created_at']))}'
                  '${comment['edited_at'] == null ? '' : ' · 已编辑'}',
                  style: theme.textTheme.bodySmall,
                ),
                if (widget.canWrite &&
                    !_resolved &&
                    textOf(comment['author_id']) == widget.currentUserId)
                  IconButton(
                    tooltip: '编辑这条批注',
                    onPressed: _busy ? null : () => _editComment(comment),
                    icon: const Icon(Icons.edit_outlined, size: 16),
                  ),
              ],
            ),
            SelectableText(
              textOf(comment['body']),
              style: const TextStyle(height: 1.4),
            ),
            const SizedBox(height: 6),
          ],
          if (widget.canWrite)
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton(
                  onPressed: _busy ? null : _toggleStatus,
                  child: Text(_resolved ? '重新打开' : '标记已解决'),
                ),
              ],
            ),
          if (widget.canWrite && !_resolved) ...[
            const SizedBox(height: 6),
            TextField(
              controller: _reply,
              maxLength: 5000,
              minLines: 2,
              maxLines: 4,
              enabled: !_busy,
              decoration: const InputDecoration(
                labelText: '回复这条批注',
                border: OutlineInputBorder(),
              ),
            ),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                onPressed: _busy ? null : _sendReply,
                child: Text(_busy ? '正在发送…' : '发送回复'),
              ),
            ),
          ],
          if (_error != null)
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Version-bound quality report (deterministic rules, optional model-assisted review).
// ---------------------------------------------------------------------------------------------

const _qualityCategoryOrder = [
  'structure',
  'logic',
  'innovation',
  'consistency',
  'expression',
];
const _qualityCategoryLabels = {
  'structure': '结构',
  'logic': '逻辑',
  'innovation': '创新论证',
  'consistency': '全文一致性',
  'expression': '表达',
};
const _qualitySeverityLabels = {'high': '高', 'medium': '中', 'low': '低'};
const _qualityTriageLabels = {'open': '待处理', 'fixed': '已修复', 'ignored': '已忽略'};

class _QualityReportTab extends StatefulWidget {
  const _QualityReportTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.workspace,
  });

  final Project project;
  final String questionId;
  final Workspace workspace;

  @override
  State<_QualityReportTab> createState() => _QualityReportTabState();
}

class _QualityReportTabState extends State<_QualityReportTab> {
  String get _manuscriptBase =>
      '/projects/${widget.project.id}/research-questions/${widget.questionId}/manuscript';

  Map<String, dynamic>? _latest;
  List<Map<String, dynamic>> _versions = [];
  int _version = 0;
  bool _loading = true;
  Object? _error;
  bool _includeModel = false;
  bool _busy = false;
  Map<String, dynamic>? _report;
  Object? _reportError;
  final Map<String, String> _triage = {};
  bool _started = false;

  bool get _modelAllowed => widget.workspace.canRun && widget.project.active;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    final api = AppScope.read(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final payload = jsonMap(
        await api.get('$_manuscriptBase?offset=0&limit=30'),
      );
      if (!mounted) return;
      final latest = payload['latest'] == null ? null : jsonMap(payload['latest']);
      final versions = _maps(payload['versions']);
      setState(() {
        _latest = latest;
        _versions = versions;
        _version = latest == null ? 0 : moduleInt(latest['version_no']);
        _report = null;
        _reportError = null;
        _triage.clear();
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _runReport() async {
    final latest = _latest;
    if (latest == null || _version < 1) return;
    final includeModel = _includeModel && _modelAllowed;
    setState(() {
      _busy = true;
      _reportError = null;
      _report = null;
    });
    try {
      final report = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/manuscripts/'
          '${textOf(latest['manuscript_id'])}/quality-report',
          body: {'version': _version, 'include_model': includeModel},
        ),
      );
      if (!mounted) return;
      if (boolOf(report['available']) && moduleInt(report['version_no']) != _version) {
        setState(() {
          _busy = false;
          _reportError = '稿件版本在生成报告期间已变化，请重新选择版本后再试。';
        });
        return;
      }
      setState(() {
        _report = report;
        _busy = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _busy = false;
        _reportError = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _reportError = error;
      });
    }
  }

  Set<int> get _versionChoices => {
    _version,
    if (_latest != null) moduleInt(_latest!['version_no']),
    for (final version in _versions) moduleInt(version['version_no']),
  };

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载稿件版本…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    final report = _report;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '论文质量报告',
          subtitle: _latest == null ? '还没有可检查的稿件' : '绑定当前稿件版本；报告不写入服务器',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        Text(
          '确定性规则检查不改动稿件。启用 AI 辅助后，当前版本的大纲与草稿会发送给'
          'Anthropic 的模型服务；AI 意见是模拟和辅助判断，不是真实审稿结论，'
          '也不提供录用概率或分数。',
          style: theme.textTheme.bodySmall,
        ),
        if (widget.project.archived)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: ModuleNotice(message: '项目已归档：仍可生成确定性规则报告，但不能启用模型辅助。'),
          ),
        if (_latest == null)
          const Panel(
            child: EmptyView(
              message: '还没有可检查的稿件。',
              icon: Icons.assessment_outlined,
            ),
          )
        else ...[
          const SizedBox(height: 12),
          Panel(
            title: '生成设置',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DropdownButtonFormField<int>(
                  initialValue: _version,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '检查版本',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final number in (_versionChoices.toList()..sort()))
                      DropdownMenuItem(
                        value: number,
                        child: Text('第 $number 版'),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => setState(() {
                          _version = value ?? _version;
                          _report = null;
                          _reportError = null;
                          _triage.clear();
                        }),
                ),
                const SizedBox(height: 8),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('包含 AI 辅助的逻辑与创新论证审查'),
                  subtitle: Text(
                    _modelAllowed
                        ? '会调用已配置的模型服务。'
                        : '当前工作区没有模型运行能力或项目已归档。',
                  ),
                  value: _includeModel,
                  onChanged: _busy || !_modelAllowed
                      ? null
                      : (value) => setState(() {
                          _includeModel = value;
                          _report = null;
                        }),
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    onPressed: _busy ? null : _runReport,
                    icon: const Icon(Icons.assessment_outlined),
                    label: Text(_busy ? '正在生成质量报告…' : '生成质量报告'),
                  ),
                ),
                if (_busy)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: LinearProgressIndicator(),
                  ),
                if (_reportError != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: ErrorView(error: _reportError!, onRetry: _runReport),
                  ),
              ],
            ),
          ),
          if (report != null) ...[
            const SizedBox(height: 12),
            if (!boolOf(report['available']))
              Panel(
                title: '报告不可用',
                child: Text(
                  '${textOf(report['reason'], '当前稿件无法检查。')} 本版本没有可核对的正文，报告不可生成。',
                ),
              )
            else
              _reportView(report),
          ],
        ],
      ],
    );
  }

  Widget _reportView(Map<String, dynamic> report) {
    final theme = Theme.of(context);
    final issues = _maps(report['issues']);
    final coverage = _maps(report['coverage']);
    final groups = <String, List<Map<String, dynamic>>>{};
    for (final issue in issues) {
      groups.putIfAbsent(textOf(issue['category']), () => []).add(issue);
    }
    final severityCounts = jsonMap(report['severity_counts']);
    final usage = report['usage'] is Map ? jsonMap(report['usage']) : null;
    final orderedCategories = [
      for (final category in _qualityCategoryOrder)
        if (groups.containsKey(category)) category,
      for (final category in groups.keys)
        if (!_qualityCategoryOrder.contains(category)) category,
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Panel(
          title: '报告概览',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                boolOf(report['ai_assisted'])
                    ? '本报告包含 AI 模拟/辅助审查意见；每条引文已由服务端在当前版本核对，不能当作真实审稿结论。'
                    : '本报告只包含确定性规则检查，未启用 AI 辅助。',
                style: apiWarningStyle(theme, boolOf(report['ai_assisted'])),
              ),
              Text(
                '第 ${moduleInt(report['version_no'])} 版 · '
                '生成于 ${formatTime(dateOf(report['generated_at']))}'
                '${textOf(report['model']).isEmpty ? '' : ' · 模型 ${textOf(report['model'])}'}',
                style: theme.textTheme.bodySmall,
              ),
              if (usage != null)
                Text(
                  '模型用量：输入 ${moduleInt(usage['input_tokens'])} tokens / '
                  '输出 ${moduleInt(usage['output_tokens'])} tokens',
                  style: theme.textTheme.bodySmall,
                ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 12,
                children: [
                  Text('高 ${moduleInt(severityCounts['high'])}'),
                  Text('中 ${moduleInt(severityCounts['medium'])}'),
                  Text('低 ${moduleInt(severityCounts['low'])}'),
                  Text(
                    '共 ${moduleInt(report['total_issues'])} 条',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
              if (moduleInt(report['dropped_model_claims']) > 0)
                Text(
                  '已丢弃 ${moduleInt(report['dropped_model_claims'])} 条无法在本版本原文中核对的模型意见。',
                  style: theme.textTheme.bodySmall,
                ),
            ],
          ),
        ),
        if (issues.isEmpty)
          const Panel(child: Text('未发现可报告的质量问题。'))
        else
          for (final category in orderedCategories)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Panel(
                title:
                    '${_qualityCategoryLabels[category] ?? category}'
                    '（${groups[category]!.length} 条）',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final issue in groups[category]!)
                      _issueCard(issue, theme),
                  ],
                ),
              ),
            ),
        if (boolOf(report['truncated']))
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '仅显示前 ${issues.length} 条，共 ${moduleInt(report['total_issues'])} 条。',
              style: theme.textTheme.bodySmall,
            ),
          ),
        const SizedBox(height: 10),
        Panel(
          title: '检查覆盖',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final row in coverage)
                Text(
                  '${textOf(row['label'])}：'
                  '${textOf(row['status']) == 'ran' ? '已检查' : '未检查'}'
                  '（${moduleInt(row['issues'])} 条）'
                  '${textOf(row['note']).isEmpty ? '' : ' · ${textOf(row['note'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
              const SizedBox(height: 6),
              Text(
                '复查状态只保存在本页面内存中，不会写入服务器；离开页面或版本变化后会丢失。',
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
        ),
      ],
    );
  }

  TextStyle apiWarningStyle(ThemeData theme, bool ai) => ai
      ? theme.textTheme.bodyMedium?.copyWith(
              color: theme.colorScheme.onTertiaryContainer,
              fontWeight: FontWeight.w600,
            ) ??
            const TextStyle()
      : theme.textTheme.bodySmall ?? const TextStyle();

  Widget _issueCard(Map<String, dynamic> issue, ThemeData theme) {
    final status = _triage[textOf(issue['id'])] ?? 'open';
    final location = jsonMap(issue['location']);
    final evidence = _maps(issue['evidence']);
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              StatusBadge(
                label: _qualitySeverityLabels[textOf(issue['severity'])] ??
                    textOf(issue['severity']),
                tone: switch (textOf(issue['severity'])) {
                  'high' => BadgeTone.danger,
                  'medium' => BadgeTone.warning,
                  _ => BadgeTone.info,
                },
              ),
              const SizedBox(width: 8),
              Text(
                textOf(issue['source']) == 'model' ? 'AI 辅助（模拟）' : '规则检查',
                style: theme.textTheme.bodySmall,
              ),
              const Spacer(),
              Expanded(
                child: Text(
                  '${jsonList(location['path']).join(' / ')} · '
                  '第 ${moduleInt(location['paragraph_index']) + 1} 段'
                  '${location['offset_start'] == null ? '' : ' · 字符 ${moduleInt(location['offset_start'])}–${moduleInt(location['offset_end'])}'}',
                  textAlign: TextAlign.right,
                  style: theme.textTheme.bodySmall,
                ),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(textOf(issue['reason'])),
          if (evidence.isNotEmpty) ...[
            const SizedBox(height: 4),
            for (final item in evidence)
              Text(
                '${textOf(item['section_title'])}：'
                '「${truncate(textOf(item['quote']), 120)}」'
                '${textOf(item['note']).isEmpty ? '' : '（${textOf(item['note'])}）'}',
                style: theme.textTheme.bodySmall,
              ),
          ],
          const SizedBox(height: 4),
          Text(
            '建议修改：${textOf(issue['suggested_fix'])}',
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          Row(
            children: [
              const Text('复查状态'),
              const SizedBox(width: 8),
              DropdownButton<String>(
                value: status,
                items: [
                  for (final entry in _qualityTriageLabels.entries)
                    DropdownMenuItem(value: entry.key, child: Text(entry.value)),
                ],
                onChanged: (value) => setState(
                  () => _triage[textOf(issue['id'])] = value ?? 'open',
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Mock review committee (manuscript version scoped, mirrors web MockReview).
// ---------------------------------------------------------------------------------------------

const _mockPersonas = <String, String>{
  'innovation': '创新性',
  'method': '方法严谨性',
  'experiment': '实验充分性',
  'writing': '写作表达',
  'ethics': '伦理/可复现性',
};

const _mockRecommendations = <String, String>{
  'reject': '拒稿',
  'major_revision': '大修',
  'minor_revision': '小修',
  'accept': '接受',
};

const _mockSeverities = <String, String>{
  'blocking': '阻断',
  'major': '重大',
  'minor': '轻微',
  'none': '无',
};

class _MockReviewTab extends StatefulWidget {
  const _MockReviewTab({
    super.key,
    required this.project,
    required this.questionId,
    required this.canRun,
  });

  final Project project;
  final String questionId;
  final bool canRun;

  @override
  State<_MockReviewTab> createState() => _MockReviewTabState();
}

class _MockReviewTabState extends State<_MockReviewTab> {
  final Set<String> _selected = {..._mockPersonas.keys};
  int? _version;
  Map<String, dynamic>? _result;
  Object? _error;
  bool _loading = true;
  bool _busy = false;

  String get _base =>
      '/projects/${widget.project.id}/research-questions/'
      '${widget.questionId}/manuscript';

  bool get _canGenerate =>
      widget.canRun && _version != null && _selected.isNotEmpty && !_busy;

  @override
  void initState() {
    super.initState();
    _loadVersion();
  }

  Future<void> _loadVersion() async {
    try {
      final payload = moduleMap(await AppScope.read(context).api.get(_base));
      if (!mounted) return;
      final latest = moduleMap(payload['latest']);
      setState(() {
        _version = optionalInt(latest['version_no']);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _error = error;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _generate() async {
    final version = _version;
    if (version == null || _selected.isEmpty || !_canGenerate) return;
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
    });
    try {
      final data = moduleMap(
        await AppScope.read(context).api.post(
          '$_base/mock-review',
          body: {
            'version': version,
            'reviewers': _selected.toList(growable: false),
          },
        ),
      );
      if (!mounted) return;
      setState(() => _result = data);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在读取稿件版本…');
    final reviewers = moduleListOfMaps(_result?['reviewers']);
    final severityCounts = moduleMap(_result?['severity_counts']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        const ModuleNotice(
          message: '生成时，所选稿件版本的大纲与草稿会发送给模型服务。结果是 AI 模拟意见，'
              '不是真实审稿结论，也不会写回稿件。切换研究问题会清空当前结果。',
        ),
        const SizedBox(height: 12),
        Panel(
          title: '模拟审稿委员会',
          subtitle: _version == null
              ? '还没有可审阅的稿件版本。'
              : '本次评审绑定稿件第 $_version 版。',
          child: _version == null
              ? const EmptyView(
                  message: '还没有可审阅的稿件，请先在“稿件”标签页创建版本。',
                  icon: Icons.rate_review_outlined,
                )
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text('审稿角色', style: theme.textTheme.titleSmall),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final entry in _mockPersonas.entries)
                          FilterChip(
                            label: Text(entry.value),
                            selected: _selected.contains(entry.key),
                            onSelected: _busy
                                ? null
                                : (selected) => setState(() {
                                    if (selected) {
                                      _selected.add(entry.key);
                                    } else {
                                      _selected.remove(entry.key);
                                    }
                                  }),
                          ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    if (!widget.canRun)
                      const ModuleNotice(
                        message: '当前角色没有运行模型的能力，无法生成模拟审稿。',
                        icon: Icons.lock_outline,
                      )
                    else
                      FilledButton.icon(
                        onPressed: _canGenerate ? _generate : null,
                        icon: const Icon(Icons.rate_review_outlined),
                        label: Text(_busy ? '生成中…' : '生成模拟审稿意见'),
                      ),
                  ],
                ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _error!),
        ],
        if (_result != null) ...[
          const SizedBox(height: 12),
          Panel(
            title: '委员会结论',
            trailing: StatusBadge(
              label: _mockRecommendations[moduleText(_result!['recommendation'])] ??
                  moduleText(_result!['recommendation'], '无结论'),
              tone: _result!['recommendation'] == 'accept'
                  ? BadgeTone.success
                  : _result!['recommendation'] == 'reject'
                  ? BadgeTone.danger
                  : BadgeTone.warning,
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (moduleBool(_result!['disagreement']))
                  const Padding(
                    padding: EdgeInsets.only(bottom: 8),
                    child: ModuleNotice(
                      message: '审稿人之间存在明显分歧，请结合逐条意见判断。',
                      icon: Icons.warning_amber_outlined,
                    ),
                  ),
                ModuleFacts(
                  values: {
                    '稿件版本': _result!['version_no'],
                    '模型': _result!['model'],
                    '阻断': severityCounts['blocking'],
                    '重大': severityCounts['major'],
                    '轻微': severityCounts['minor'],
                    '无': severityCounts['none'],
                  },
                ),
                if (reviewers.isEmpty)
                  const Padding(
                    padding: EdgeInsets.only(top: 12),
                    child: EmptyView(
                      message: '模型没有返回可用的评审意见。',
                      icon: Icons.rate_review_outlined,
                    ),
                  ),
              ],
            ),
          ),
          for (final reviewer in reviewers) ...[
            const SizedBox(height: 12),
            _ReviewerCard(reviewer: reviewer),
          ],
        ],
      ],
    );
  }
}

class _ReviewerCard extends StatelessWidget {
  const _ReviewerCard({required this.reviewer});

  final Map<String, dynamic> reviewer;

  @override
  Widget build(BuildContext context) {
    final severity = moduleText(reviewer['severity']);
    return Panel(
      title: moduleText(reviewer['persona_label'], _mockPersonas[moduleText(reviewer['persona'])] ?? '审稿人'),
      trailing: StatusBadge(
        label: _mockSeverities[severity] ?? severity,
        tone: severity == 'blocking'
            ? BadgeTone.danger
            : severity == 'major'
            ? BadgeTone.warning
            : BadgeTone.neutral,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (moduleText(reviewer['summary']).isNotEmpty) ...[
            SelectableText(moduleText(reviewer['summary'])),
            const SizedBox(height: 8),
          ],
          _ReviewList(title: '优点', values: reviewer['strengths']),
          _ReviewList(title: '不足', values: reviewer['weaknesses']),
          _ReviewList(title: '具体问题', values: reviewer['questions']),
          const SizedBox(height: 6),
          Text('稿件锚点', style: Theme.of(context).textTheme.titleSmall),
          if (moduleListOfMaps(reviewer['anchors']).isEmpty)
            const Text('没有能在本版本中核对的锚点。')
          else
            for (final anchor in moduleListOfMaps(reviewer['anchors']))
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '${moduleText(anchor['section_title'])}：“${moduleText(anchor['quote'])}”',
                ),
              ),
          if (moduleInt(reviewer['dropped_anchors']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '另有 ${moduleInt(reviewer['dropped_anchors'])} 条锚点无法在本版本中核对，已丢弃。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );
  }
}

class _ReviewList extends StatelessWidget {
  const _ReviewList({required this.title, required this.values});

  final String title;
  final dynamic values;

  @override
  Widget build(BuildContext context) {
    final items = [for (final item in jsonList(values)) textOf(item)].where((item) => item.isNotEmpty);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: Theme.of(context).textTheme.titleSmall),
          if (items.isEmpty)
            const Text('未列出。')
          else
            for (final item in items)
              Padding(
                padding: const EdgeInsets.only(left: 8, top: 2),
                child: Text('· $item'),
              ),
        ],
      ),
    );
  }
}
