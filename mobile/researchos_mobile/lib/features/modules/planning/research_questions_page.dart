import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../core/api.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

const _questionStatusLabels = <String, String>{
  'open': '开放',
  'closed': '关闭',
};
const _hypothesisStatusLabels = <String, String>{
  'draft': '草案',
  'pending': '待验证',
  'dropped': '不再跟进',
};
const _planPaperStatusLabels = <String, String>{
  'current': '当前版本',
  'superseded': 'PDF 已换版',
  'missing': '来源已删除',
  'metadata_only': '仅元数据',
};
const _gapKindLabels = <String, String>{
  'stated_limitation': '作者陈述的局限',
  'missing_comparison': '矩阵缺少的比较',
};
const _scoreReasonLabels = <String, String>{
  'no_linked_gap': '未关联到已校验的空白',
  'no_parsed_evidence': '没有可用的解析证据',
};
const _scoreInputLabels = <String, String>{
  'gap_evidence_papers': '空白证据论文',
  'support_papers': '证据论文',
  'corpus_papers': '纳入论文',
  'parsed_support_papers': '已解析证据论文',
  'matrix_cells_filled': '已填矩阵字段',
  'matrix_cells_total': '矩阵字段总数',
  'limitation_cells': '写了局限的论文',
};

Map<String, dynamic>? _maybeMap(dynamic value) {
  if (value is Map<String, dynamic>) return value;
  if (value is Map) return Map<String, dynamic>.from(value);
  return null;
}

String _shortId(dynamic value) {
  final id = textOf(value);
  return id.length <= 8 ? id : id.substring(0, 8);
}

String _paperRefTitle(Map<String, dynamic> paper) {
  final title = textOf(paper['title']).trim();
  if (title.isNotEmpty) return title;
  return '未命名文献（${_shortId(paper['paper_id'])}）';
}

String _paperRefYear(Map<String, dynamic> paper) {
  final year = optionalInt(paper['year']);
  return year == null ? '' : ' · $year';
}

BadgeTone _questionTone(String status) =>
    status == 'closed' ? BadgeTone.neutral : BadgeTone.info;

BadgeTone _hypothesisTone(String status) => switch (status) {
  'pending' => BadgeTone.info,
  'dropped' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

/// Research questions, their hypotheses and versioned plans, plus the
/// on-demand lab opportunity report. Every value is rendered from a real
/// `/api/v1` response; no demo rows or optimistic writes.
class ResearchQuestionsPage extends StatelessWidget {
  const ResearchQuestionsPage({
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
    final writable = canWrite && workspace.canWrite && project.active;
    return ModuleGroupScaffold(
      title: '研究问题与方案',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: '研究问题',
          child: _QuestionsTab(project: project, canWrite: writable),
        ),
        ModuleTab(
          label: '机会报告',
          child: _OpportunityTab(
            project: project,
            workspace: workspace,
            canWrite: writable,
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Questions tab
// ---------------------------------------------------------------------------

class _QuestionsTab extends StatefulWidget {
  const _QuestionsTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_QuestionsTab> createState() => _QuestionsTabState();
}

class _QuestionsTabState extends State<_QuestionsTab> {
  static const _pageSize = 10;

  int _offset = 0;
  int _requestId = 0;
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _items = [];
  bool _hasMore = false;
  List<Paper> _papers = [];
  final Set<String> _openPlans = {};

  String get _base => '/projects/${widget.project.id}/research-questions';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load({bool resetOffset = false}) async {
    if (resetOffset) _offset = 0;
    final request = ++_requestId;
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final api = AppScope.read(context).api;
      final payload = await api.get('$_base?offset=$_offset&limit=$_pageSize');
      var papers = _papers;
      try {
        final papersPayload = await api.get(
          '/projects/${widget.project.id}/papers?limit=200',
        );
        papers = moduleItems(papersPayload)
            .map((item) => Paper.fromJson(item, projectId: widget.project.id))
            .toList();
      } catch (_) {
        // Titles are decoration; the question list must still render.
      }
      if (!mounted || request != _requestId) return;
      final data = moduleMap(payload);
      setState(() {
        _items = moduleItems(payload);
        _hasMore = boolOf(data['has_more']);
        _papers = papers;
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted || request != _requestId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) setState(() => _loading = false);
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted || request != _requestId) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  void _previousPage() {
    if (_offset == 0 || _loading) return;
    _offset = (_offset - _pageSize).clamp(0, 1 << 30);
    _load();
  }

  void _nextPage() {
    if (!_hasMore || _loading) return;
    _offset += _pageSize;
    _load();
  }

  Future<void> _openQuestionEditor(Map<String, dynamic>? record) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _QuestionDialog(
        api: AppScope.read(context).api,
        base: _base,
        record: record,
        papers: _papers,
      ),
    );
    if (saved != true || !mounted) return;
    await _load(resetOffset: record == null);
    if (mounted) {
      showSuccessSnack(context, record == null ? '研究问题已创建' : '研究问题已更新');
    }
  }

  Future<void> _openHypothesisEditor(
    Map<String, dynamic> question,
    Map<String, dynamic>? record,
  ) async {
    final questionId = textOf(question['id']);
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _HypothesisDialog(
        api: AppScope.read(context).api,
        base: '$_base/$questionId/hypotheses',
        question: textOf(question['question']),
        record: record,
      ),
    );
    if (saved != true || !mounted) return;
    await _load();
    if (mounted) {
      showSuccessSnack(context, record == null ? '假设已添加' : '假设已更新');
    }
  }

  String _paperTitleById(String id) {
    for (final paper in _papers) {
      if (paper.id == id) return paper.title;
    }
    return '未命名文献（${_shortId(id)}）';
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _items.isEmpty) {
      return const LoadingView(label: '正在加载研究问题…');
    }
    if (_error != null && _items.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: () => _load())],
      );
    }
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: () => _load(),
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          if (!widget.project.active)
            const ModuleNotice(message: '项目已归档：研究问题与方案只读。'),
          if (widget.project.active && !widget.canWrite)
            const ModuleNotice(message: '你的角色无权创建或修改研究问题与方案。'),
          if (_loading) const LinearProgressIndicator(minHeight: 2),
          Row(
            children: [
              Expanded(
                child: Text(
                  '当前第 ${_offset ~/ _pageSize + 1} 页 · ${_items.length} 条'
                  '${_hasMore ? '（还有更多）' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
              if (widget.canWrite)
                FilledButton.icon(
                  onPressed: _loading
                      ? null
                      : () => _openQuestionEditor(null),
                  icon: const Icon(Icons.add, size: 18),
                  label: const Text('新建研究问题'),
                ),
            ],
          ),
          const SizedBox(height: 12),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: ErrorView(error: _error!, onRetry: () => _load()),
            ),
          if (_items.isEmpty)
            const Panel(
              child: EmptyView(
                message: '没有研究问题。',
                icon: Icons.help_outline,
              ),
            ),
          for (final row in _items) _questionCard(context, row),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            alignment: WrapAlignment.center,
            children: [
              IconButton(
                tooltip: '刷新研究问题',
                onPressed: _loading ? null : () => _load(),
                icon: const Icon(Icons.refresh),
              ),
              if (_offset > 0)
                OutlinedButton(
                  onPressed: _loading ? null : _previousPage,
                  child: const Text('上一页问题'),
                ),
              if (_hasMore)
                OutlinedButton(
                  onPressed: _loading ? null : _nextPage,
                  child: const Text('下一页问题'),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _questionCard(BuildContext context, Map<String, dynamic> row) {
    final theme = Theme.of(context);
    final id = textOf(row['id']);
    final status = textOf(row['status'], 'open');
    final scope = textOf(row['scope']).trim();
    final paperIds = jsonList(row['paper_ids']).map((id) => id.toString()).toList();
    final hypotheses = moduleListOfMaps(row['hypotheses']);
    final planOpen = _openPlans.contains(id);

    return Panel(
      title: textOf(row['question'], '未命名研究问题'),
      trailing: StatusBadge(
        label: _questionStatusLabels[status] ?? status,
        tone: _questionTone(status),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            scope.isEmpty ? '尚未记录范围' : scope,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (paperIds.isNotEmpty) ...[
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final paperId in paperIds)
                  Chip(
                    label: Text(
                      _paperTitleById(paperId),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    visualDensity: VisualDensity.compact,
                  ),
              ],
            ),
          ],
          if (hypotheses.isNotEmpty) ...[
            const SizedBox(height: 6),
            for (final hypothesis in hypotheses)
              _hypothesisRow(context, row, hypothesis),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              if (widget.canWrite) ...[
                OutlinedButton.icon(
                  onPressed: () => _openQuestionEditor(row),
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('编辑研究问题'),
                ),
                TextButton.icon(
                  onPressed: () => _openHypothesisEditor(row, null),
                  icon: const Icon(Icons.add_circle_outline, size: 18),
                  label: const Text('添加假设'),
                ),
              ],
              TextButton.icon(
                onPressed: () {
                  setState(() {
                    if (planOpen) {
                      _openPlans.remove(id);
                    } else {
                      _openPlans.add(id);
                    }
                  });
                },
                icon: Icon(
                  planOpen ? Icons.expand_less : Icons.expand_more,
                  size: 18,
                ),
                label: Text(planOpen ? '收起研究方案' : '查看研究方案'),
              ),
            ],
          ),
          if (planOpen)
            _PlanSection(
              key: ValueKey('plan-$id'),
              projectId: widget.project.id,
              question: row,
              canWrite: widget.canWrite,
              papers: _papers,
            ),
        ],
      ),
    );
  }

  Widget _hypothesisRow(
    BuildContext context,
    Map<String, dynamic> question,
    Map<String, dynamic> hypothesis,
  ) {
    final theme = Theme.of(context);
    final status = textOf(hypothesis['status'], 'draft');
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Divider(height: 1),
          const SizedBox(height: 10),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  textOf(hypothesis['statement'], '未命名假设'),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: _hypothesisStatusLabels[status] ?? status,
                tone: _hypothesisTone(status),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '可证伪条件：${textOf(hypothesis['falsification'], '未记录')}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (widget.canWrite)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: () => _openHypothesisEditor(question, hypothesis),
                icon: const Icon(Icons.edit_outlined, size: 16),
                label: const Text('编辑假设'),
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Question editor
// ---------------------------------------------------------------------------

class _QuestionDialog extends StatefulWidget {
  const _QuestionDialog({
    required this.api,
    required this.base,
    required this.record,
    required this.papers,
  });

  final ApiClient api;
  final String base;
  final Map<String, dynamic>? record;
  final List<Paper> papers;

  @override
  State<_QuestionDialog> createState() => _QuestionDialogState();
}

class _QuestionDialogState extends State<_QuestionDialog> {
  late final TextEditingController _question;
  late final TextEditingController _scope;
  late String _status;
  late List<String> _paperIds;
  bool _saving = false;
  String? _error;

  bool get _editing => widget.record != null;

  @override
  void initState() {
    super.initState();
    final record = widget.record;
    _question = TextEditingController(
      text: record == null ? '' : textOf(record['question']),
    );
    _scope = TextEditingController(
      text: record == null ? '' : textOf(record['scope']),
    );
    _status = record == null ? 'open' : textOf(record['status'], 'open');
    _paperIds = record == null
        ? <String>[]
        : jsonList(record['paper_ids']).map((id) => id.toString()).toList();
  }

  @override
  void dispose() {
    _question.dispose();
    _scope.dispose();
    super.dispose();
  }

  String _paperLabel(String id) {
    for (final paper in widget.papers) {
      if (paper.id == id) return paper.title;
    }
    return '未命名文献（${_shortId(id)}）';
  }

  Future<void> _pickPapers() async {
    final result = await showModalBottomSheet<List<String>>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => _PaperSelectionSheet(
        papers: widget.papers,
        initial: _paperIds,
      ),
    );
    if (result != null && mounted) setState(() => _paperIds = result);
  }

  Future<void> _submit() async {
    final question = _question.text.trim();
    if (question.isEmpty) {
      setState(() => _error = '请填写研究问题');
      return;
    }
    if (_paperIds.length > 10) {
      setState(() => _error = '关联文献最多十篇');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final body = <String, dynamic>{
      'question': question,
      'scope': _scope.text.trim(),
      'status': _status,
      'paper_ids': _paperIds,
    };
    if (_editing) {
      body['expected_version'] = optionalInt(widget.record!['version']) ?? 1;
    }
    try {
      if (_editing) {
        await widget.api.put(
          '${widget.base}/${textOf(widget.record!['id'])}',
          body,
        );
      } else {
        await widget.api.post(widget.base, body: body);
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = error.status == 409
            ? '${error.message}（内容已变化；取消编辑后刷新再试）'
            : error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = error.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(_editing ? '编辑研究问题' : '新建研究问题'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _question,
                maxLength: 500,
                maxLines: 4,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '问题 *',
                  hintText: '必填，最多 500 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _scope,
                maxLength: 2000,
                maxLines: 3,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '范围',
                  hintText: '可选，最多 2000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 4),
              _LabeledDropdown<String>(
                label: '问题状态',
                value: _status,
                enabled: !_saving,
                items: [
                  for (final entry in _questionStatusLabels.entries)
                    (entry.key, entry.value),
                ],
                onChanged: (value) {
                  if (value != null) setState(() => _status = value);
                },
              ),
              const SizedBox(height: 12),
              if (_paperIds.isNotEmpty) ...[
                const Text('关联文献（最多十篇）'),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final id in _paperIds)
                      InputChip(
                        label: Text(
                          _paperLabel(id),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        onDeleted: _saving
                            ? null
                            : () => setState(() => _paperIds.remove(id)),
                      ),
                  ],
                ),
                const SizedBox(height: 6),
              ],
              if (widget.papers.isNotEmpty)
                OutlinedButton.icon(
                  onPressed: _saving || _paperIds.length >= 10
                      ? null
                      : _pickPapers,
                  icon: const Icon(Icons.link, size: 18),
                  label: Text(
                    _paperIds.length >= 10 ? '已选满十篇文献' : '选择关联文献',
                  ),
                )
              else
                Text(
                  '文献列表不可用；已有文献关联会保留，但暂时无法新增。',
                  style: Theme.of(context).textTheme.bodySmall?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
              if (_error != null) ...[
                const SizedBox(height: 12),
                _ErrorBox(_error!),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消编辑'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存研究问题'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Hypothesis editor
// ---------------------------------------------------------------------------

class _HypothesisDialog extends StatefulWidget {
  const _HypothesisDialog({
    required this.api,
    required this.base,
    required this.question,
    required this.record,
  });

  final ApiClient api;
  final String base;
  final String question;
  final Map<String, dynamic>? record;

  @override
  State<_HypothesisDialog> createState() => _HypothesisDialogState();
}

class _HypothesisDialogState extends State<_HypothesisDialog> {
  late final TextEditingController _statement;
  late final TextEditingController _falsification;
  late String _status;
  bool _saving = false;
  String? _error;

  bool get _editing => widget.record != null;

  @override
  void initState() {
    super.initState();
    final record = widget.record;
    _statement = TextEditingController(
      text: record == null ? '' : textOf(record['statement']),
    );
    _falsification = TextEditingController(
      text: record == null ? '' : textOf(record['falsification']),
    );
    _status = record == null ? 'draft' : textOf(record['status'], 'draft');
  }

  @override
  void dispose() {
    _statement.dispose();
    _falsification.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final statement = _statement.text.trim();
    final falsification = _falsification.text.trim();
    if (statement.isEmpty) {
      setState(() => _error = '请填写假设陈述');
      return;
    }
    if (falsification.isEmpty) {
      setState(() => _error = '请填写可证伪条件');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final body = <String, dynamic>{
      'statement': statement,
      'falsification': falsification,
      'status': _status,
    };
    if (_editing) {
      body['expected_version'] = optionalInt(widget.record!['version']) ?? 1;
    }
    try {
      if (_editing) {
        await widget.api.put(
          '${widget.base}/${textOf(widget.record!['id'])}',
          body,
        );
      } else {
        await widget.api.post(widget.base, body: body);
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = error.status == 409
            ? '${error.message}（内容已变化；取消编辑后刷新再试）'
            : error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = error.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(_editing ? '编辑假设' : '添加假设'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (widget.question.trim().isNotEmpty) ...[
                Text(
                  '问题：${widget.question}',
                  style: Theme.of(context).textTheme.bodySmall?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 12),
              ],
              TextField(
                controller: _statement,
                maxLength: 1000,
                maxLines: 3,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '假设陈述 *',
                  hintText: '必填，最多 1000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _falsification,
                maxLength: 2000,
                maxLines: 3,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '可证伪条件 *',
                  hintText: '必填，最多 2000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 4),
              _LabeledDropdown<String>(
                label: '假设状态',
                value: _status,
                enabled: !_saving,
                items: [
                  for (final entry in _hypothesisStatusLabels.entries)
                    (entry.key, entry.value),
                ],
                onChanged: (value) {
                  if (value != null) setState(() => _status = value);
                },
              ),
              if (_error != null) ...[
                const SizedBox(height: 12),
                _ErrorBox(_error!),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消编辑'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存假设'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Research plan section (child of a question card)
// ---------------------------------------------------------------------------

class _PlanSection extends StatefulWidget {
  const _PlanSection({
    super.key,
    required this.projectId,
    required this.question,
    required this.canWrite,
    required this.papers,
  });

  final String projectId;
  final Map<String, dynamic> question;
  final bool canWrite;
  final List<Paper> papers;

  @override
  State<_PlanSection> createState() => _PlanSectionState();
}

class _PlanSectionState extends State<_PlanSection> {
  static const _versionPageSize = 10;

  Map<String, dynamic>? _plan;
  bool _loading = true;
  Object? _error;
  int _versionOffset = 0;
  int? _selectedVersion;
  Map<String, dynamic>? _historical;
  bool _historicalLoading = false;
  Object? _historicalError;
  int _requestId = 0;

  String get _base =>
      '/projects/${widget.projectId}/research-questions/'
      '${textOf(widget.question['id'])}/plan';

  @override
  void initState() {
    super.initState();
    _loadPlan();
  }

  Future<void> _loadPlan({bool resetVersions = false}) async {
    if (resetVersions) {
      _versionOffset = 0;
      _selectedVersion = null;
      _historical = null;
      _historicalError = null;
      _historicalLoading = false;
    }
    final request = ++_requestId;
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final payload = await AppScope.read(context).api.get(
        '$_base?offset=$_versionOffset&limit=$_versionPageSize',
      );
      if (!mounted || request != _requestId) return;
      setState(() {
        _plan = moduleMap(payload);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted || request != _requestId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) setState(() => _loading = false);
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted || request != _requestId) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _selectVersion(int? value, int latestNo) async {
    if (value == null) return;
    final number = value == latestNo ? null : value;
    setState(() {
      _selectedVersion = number;
      _historical = null;
      _historicalError = null;
      _historicalLoading = number != null;
    });
    if (number == null) return;
    try {
      final payload = await AppScope.read(context).api.get(
        '$_base/versions/$number',
      );
      if (!mounted || _selectedVersion != number) return;
      setState(() {
        _historical = moduleMap(payload);
        _historicalLoading = false;
      });
    } on ApiException catch (error) {
      if (!mounted || _selectedVersion != number) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) {
          setState(() {
            _historicalLoading = false;
            _selectedVersion = null;
          });
        }
        return;
      }
      setState(() {
        _historicalLoading = false;
        _historicalError = error;
      });
    } catch (error) {
      if (!mounted || _selectedVersion != number) return;
      setState(() {
        _historicalLoading = false;
        _historicalError = error;
      });
    }
  }

  Future<void> _openEditor(Map<String, dynamic>? latest) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _PlanDialog(
        api: AppScope.read(context).api,
        url: _base,
        latest: latest,
        hypotheses: moduleListOfMaps(widget.question['hypotheses']),
        papers: widget.papers,
        initialPaperIds: jsonList(
          widget.question['paper_ids'],
        ).map((id) => id.toString()).toList(),
      ),
    );
    if (saved != true || !mounted) return;
    await _loadPlan(resetVersions: true);
    if (mounted) {
      showSuccessSnack(context, latest == null ? '研究方案已创建' : '研究方案已保存新版本');
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '研究方案',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              IconButton(
                tooltip: '刷新方案',
                onPressed: _loading ? null : () => _loadPlan(),
                icon: const Icon(Icons.refresh, size: 20),
              ),
            ],
          ),
          if (_loading)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 16),
              child: Center(child: CircularProgressIndicator()),
            ),
          if (!_loading && _error != null)
            ErrorView(error: _error!, onRetry: () => _loadPlan()),
          if (!_loading && _error == null && _plan != null)
            ..._content(context, theme),
        ],
      ),
    );
  }

  List<Widget> _content(BuildContext context, ThemeData theme) {
    final plan = _plan!;
    final latest = _maybeMap(plan['latest']);
    final versions = moduleListOfMaps(plan['versions']);
    final latestNo = latest == null ? null : optionalInt(latest['version_no']);
    final historical = _selectedVersion == null ? null : _historical;

    return [
      if (latest != null && latestNo != null)
        _LabeledDropdown<int>(
          label: '查看方案版本',
          value: _selectedVersion ?? latestNo,
          enabled: !_historicalLoading,
          items: [
            (latestNo, '当前（第 $latestNo 版）'),
            for (final version in versions)
              if (optionalInt(version['version_no']) != null &&
                  optionalInt(version['version_no']) != latestNo)
                (optionalInt(version['version_no'])!, '第 ${version['version_no']} 版'),
            if (_selectedVersion != null &&
                _selectedVersion != latestNo &&
                !versions.any(
                  (version) => optionalInt(version['version_no']) == _selectedVersion,
                ))
              (_selectedVersion!, '第 $_selectedVersion 版'),
          ],
          onChanged: (value) => _selectVersion(value, latestNo),
        ),
      const SizedBox(height: 10),
      if (latest == null)
        Text(
          '尚未记录研究方案。',
          style: theme.textTheme.bodyMedium?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        )
      else if (_historicalLoading)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 12),
          child: Center(child: CircularProgressIndicator()),
        )
      else if (_historicalError != null)
        ErrorView(
          error: _historicalError!,
          onRetry: latestNo == null
              ? null
              : () => _selectVersion(_selectedVersion, latestNo),
        )
      else
        _PlanVersionBody(version: historical ?? latest),
      const SizedBox(height: 6),
      Wrap(
        spacing: 8,
        runSpacing: 4,
        children: [
          if (widget.canWrite)
            FilledButton.tonalIcon(
              onPressed: _loading ? null : () => _openEditor(latest),
              icon: const Icon(Icons.save_outlined, size: 18),
              label: Text(latest == null ? '新建研究方案' : '修订当前方案'),
            ),
          if (_versionOffset > 0)
            OutlinedButton(
              onPressed: _loading
                  ? null
                  : () {
                      _versionOffset =
                          (_versionOffset - _versionPageSize).clamp(0, 1 << 30);
                      _loadPlan();
                    },
              child: const Text('上一批版本'),
            ),
          if (boolOf(plan['has_more']))
            OutlinedButton(
              onPressed: _loading
                  ? null
                  : () {
                      _versionOffset += _versionPageSize;
                      _loadPlan();
                    },
              child: const Text('下一批版本'),
            ),
        ],
      ),
    ];
  }
}

class _PlanVersionBody extends StatelessWidget {
  const _PlanVersionBody({required this.version});

  final Map<String, dynamic> version;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final versionNo = textOf(version['version_no'], '—');
    final questionVersion = textOf(version['question_version'], '—');
    final hypotheses = moduleListOfMaps(version['hypotheses']);
    final papers = moduleListOfMaps(version['papers']);
    final fields = <(String, String)>[
      ('研究方法', textOf(version['method'])),
      ('验证标准', textOf(version['validation'])),
      ('检索范围', textOf(version['search_scope'])),
      ('未解决事项', textOf(version['unknowns'])),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '${textOf(version['title'], '未命名方案')} · 第 $versionNo 版',
          style: theme.textTheme.bodyLarge?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        const SizedBox(height: 4),
        Text(
          '原问题（修订 $questionVersion）：${textOf(version['question'], '—')}',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 8),
        for (final field in fields) ...[
          Text(
            field.$1,
            style: theme.textTheme.bodySmall?.copyWith(
              fontWeight: FontWeight.w700,
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 2),
          Text(field.$2.trim().isEmpty ? '未记录' : field.$2),
          const SizedBox(height: 8),
        ],
        Text(
          '采用的假设',
          style: theme.textTheme.bodySmall?.copyWith(
            fontWeight: FontWeight.w700,
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (hypotheses.isEmpty)
          const Text('未关联假设。')
        else
          for (final hypothesis in hypotheses)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '• ${textOf(hypothesis['statement'], '未命名假设')}'
                '（修订 ${textOf(hypothesis['version'], '—')}）'
                ' · 可证伪条件：${textOf(hypothesis['falsification'], '未记录')}',
              ),
            ),
        const SizedBox(height: 8),
        Text(
          '文献来源',
          style: theme.textTheme.bodySmall?.copyWith(
            fontWeight: FontWeight.w700,
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (papers.isEmpty)
          const Text('未关联文献。')
        else
          for (final paper in papers)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '• ${textOf(paper['title'], '未命名文献')}'
                ' · ${_planPaperStatusLabels[textOf(paper['status'])] ?? textOf(paper['status'], '—')}',
              ),
            ),
        const SizedBox(height: 4),
        Text(
          '历史版本只读；方案快照中的文献版本状态按当前项目实时校验。',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Plan editor
// ---------------------------------------------------------------------------

class _PlanDialog extends StatefulWidget {
  const _PlanDialog({
    required this.api,
    required this.url,
    required this.latest,
    required this.hypotheses,
    required this.papers,
    required this.initialPaperIds,
  });

  final ApiClient api;
  final String url;
  final Map<String, dynamic>? latest;
  final List<Map<String, dynamic>> hypotheses;
  final List<Paper> papers;
  final List<String> initialPaperIds;

  @override
  State<_PlanDialog> createState() => _PlanDialogState();
}

class _PlanDialogState extends State<_PlanDialog> {
  late final TextEditingController _title;
  late final TextEditingController _method;
  late final TextEditingController _validation;
  late final TextEditingController _searchScope;
  late final TextEditingController _unknowns;
  late List<String> _paperIds;
  late List<String> _hypothesisIds;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final latest = widget.latest;
    _title = TextEditingController(
      text: latest == null ? '' : textOf(latest['title']),
    );
    _method = TextEditingController(
      text: latest == null ? '' : textOf(latest['method']),
    );
    _validation = TextEditingController(
      text: latest == null ? '' : textOf(latest['validation']),
    );
    _searchScope = TextEditingController(
      text: latest == null ? '' : textOf(latest['search_scope']),
    );
    _unknowns = TextEditingController(
      text: latest == null ? '' : textOf(latest['unknowns']),
    );
    if (latest == null) {
      _paperIds = List<String>.of(widget.initialPaperIds);
      _hypothesisIds = <String>[];
    } else {
      _paperIds = moduleListOfMaps(latest['papers'])
          .where((paper) => textOf(paper['status'], 'current') != 'missing')
          .map((paper) => textOf(paper['id']))
          .where((id) => id.isNotEmpty)
          .toList();
      _hypothesisIds = moduleListOfMaps(latest['hypotheses'])
          .map((hypothesis) => textOf(hypothesis['id']))
          .where((id) => id.isNotEmpty)
          .toList();
    }
  }

  @override
  void dispose() {
    _title.dispose();
    _method.dispose();
    _validation.dispose();
    _searchScope.dispose();
    _unknowns.dispose();
    super.dispose();
  }

  String _paperLabel(String id) {
    for (final paper in widget.papers) {
      if (paper.id == id) return paper.title;
    }
    return '未命名文献（${_shortId(id)}）';
  }

  Future<void> _pickPapers() async {
    final result = await showModalBottomSheet<List<String>>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      builder: (_) => _PaperSelectionSheet(
        papers: widget.papers,
        initial: _paperIds,
      ),
    );
    if (result != null && mounted) setState(() => _paperIds = result);
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    final method = _method.text.trim();
    final validation = _validation.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写方案标题');
      return;
    }
    if (method.isEmpty) {
      setState(() => _error = '请填写研究方法');
      return;
    }
    if (validation.isEmpty) {
      setState(() => _error = '请填写验证标准');
      return;
    }
    if (_paperIds.length > 10) {
      setState(() => _error = '方案采用的文献最多十篇');
      return;
    }
    if (_hypothesisIds.length > 10) {
      setState(() => _error = '方案采用的假设最多十条');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    final body = <String, dynamic>{
      'title': title,
      'method': method,
      'validation': validation,
      'search_scope': _searchScope.text.trim(),
      'unknowns': _unknowns.text.trim(),
      'expected_version': optionalInt(widget.latest?['version_no']) ?? 0,
      'hypothesis_ids': _hypothesisIds,
      'paper_ids': _paperIds,
    };
    try {
      await widget.api.put(widget.url, body);
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = error.status == 409
            ? '${error.message}（其他人已保存新版本；取消编辑并刷新方案）'
            : error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = error.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: Text(widget.latest == null ? '新建研究方案' : '修订研究方案'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 620),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _title,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '方案标题 *',
                  hintText: '最多 200 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _method,
                maxLength: 4000,
                minLines: 3,
                maxLines: 6,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '研究方法 *',
                  hintText: '最多 4000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _validation,
                maxLength: 4000,
                minLines: 3,
                maxLines: 6,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '验证标准 *',
                  hintText: '最多 4000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _searchScope,
                maxLength: 2000,
                maxLines: 3,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '检索范围',
                  hintText: '可选，最多 2000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _unknowns,
                maxLength: 2000,
                maxLines: 3,
                minLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '未解决事项',
                  hintText: '可选，最多 2000 字',
                  border: OutlineInputBorder(),
                ),
              ),
              if (widget.hypotheses.isNotEmpty) ...[
                const SizedBox(height: 12),
                Text('方案采用的假设（最多十条）'),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final hypothesis in widget.hypotheses)
                      FilterChip(
                        label: Text(
                          textOf(hypothesis['statement'], '未命名假设'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        selected: _hypothesisIds.contains(textOf(hypothesis['id'])),
                        onSelected: _saving
                            ? null
                            : (selected) {
                                final id = textOf(hypothesis['id']);
                                if (selected && _hypothesisIds.length >= 10) return;
                                setState(() {
                                  if (selected) {
                                    _hypothesisIds.add(id);
                                  } else {
                                    _hypothesisIds.remove(id);
                                  }
                                });
                              },
                      ),
                  ],
                ),
              ],
              const SizedBox(height: 12),
              if (_paperIds.isNotEmpty) ...[
                Text('方案采用的文献（最多十篇）'),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final id in _paperIds)
                      InputChip(
                        label: Text(
                          _paperLabel(id),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        onDeleted: _saving
                            ? null
                            : () => setState(() => _paperIds.remove(id)),
                      ),
                  ],
                ),
                const SizedBox(height: 6),
              ],
              if (widget.papers.isNotEmpty)
                OutlinedButton.icon(
                  onPressed: _saving || _paperIds.length >= 10
                      ? null
                      : _pickPapers,
                  icon: const Icon(Icons.link, size: 18),
                  label: Text(
                    _paperIds.length >= 10 ? '已选满十篇文献' : '选择方案采用的文献',
                  ),
                )
              else
                Text(
                  '文献列表不可用；已有文献关联会保留，但暂时无法新增。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              if (_error != null) ...[
                const SizedBox(height: 12),
                _ErrorBox(_error!),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消方案编辑'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存方案新版本'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared paper multi-select
// ---------------------------------------------------------------------------

class _PaperSelectionSheet extends StatefulWidget {
  const _PaperSelectionSheet({
    required this.papers,
    required this.initial,
  });

  final List<Paper> papers;
  final List<String> initial;

  @override
  State<_PaperSelectionSheet> createState() => _PaperSelectionSheetState();
}

class _PaperSelectionSheetState extends State<_PaperSelectionSheet> {
  static const _max = 10;

  late final Set<String> _selected;
  String _query = '';

  @override
  void initState() {
    super.initState();
    _selected = widget.initial.toSet();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final query = _query.trim().toLowerCase();
    final visible = widget.papers
        .where(
          (paper) =>
              query.isEmpty ||
              paper.title.toLowerCase().contains(query) ||
              paper.id.toLowerCase().contains(query),
        )
        .toList();
    return SizedBox(
      height: MediaQuery.of(context).size.height * 0.78,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    '选择文献（${_selected.length}/$_max）',
                    style: theme.textTheme.titleMedium,
                  ),
                ),
                if (_selected.length >= _max)
                  Text(
                    '已达上限',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: TextField(
              decoration: const InputDecoration(
                prefixIcon: Icon(Icons.search),
                hintText: '按标题或 ID 筛选',
                border: OutlineInputBorder(),
                isDense: true,
              ),
              onChanged: (value) => setState(() => _query = value),
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: visible.isEmpty
                ? const EmptyView(message: '没有匹配的文献。')
                : ListView.builder(
                    itemCount: visible.length,
                    itemBuilder: (context, index) {
                      final paper = visible[index];
                      final selected = _selected.contains(paper.id);
                      return CheckboxListTile(
                        value: selected,
                        title: Text(
                          paper.title,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                        subtitle: Text(
                          [
                            if (paper.year != null) '${paper.year}',
                            if (paper.venue.trim().isNotEmpty) paper.venue,
                          ].join(' · '),
                        ),
                        onChanged: (value) {
                          if (value == true && _selected.length >= _max) {
                            return;
                          }
                          setState(() {
                            if (value == true) {
                              _selected.add(paper.id);
                            } else {
                              _selected.remove(paper.id);
                            }
                          });
                        },
                      );
                    },
                  ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: () => Navigator.of(context).pop(null),
                      child: const Text('取消'),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: FilledButton(
                      onPressed: () => Navigator.of(context).pop(
                        _selected.toList(),
                      ),
                      child: const Text('确定选择'),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Lab opportunity tab
// ---------------------------------------------------------------------------

class _OpportunityTab extends StatefulWidget {
  const _OpportunityTab({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_OpportunityTab> createState() => _OpportunityTabState();
}

class _OpportunityTabState extends State<_OpportunityTab> {
  bool _loading = true;
  Object? _error;
  Map<String, dynamic>? _corpus;
  bool _generating = false;
  Object? _generateError;
  Map<String, dynamic>? _report;
  int _corpusRequest = 0;

  String get _base => '/projects/${widget.project.id}/lab';

  bool get _canGenerate =>
      widget.canWrite && widget.workspace.canRun && widget.project.active;

  @override
  void initState() {
    super.initState();
    _loadCorpus();
  }

  Future<void> _loadCorpus() async {
    final request = ++_corpusRequest;
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final payload = await AppScope.read(context).api.get('$_base/corpus');
      if (!mounted || request != _corpusRequest) return;
      setState(() {
        _corpus = moduleMap(payload);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted || request != _corpusRequest) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) setState(() => _loading = false);
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted || request != _corpusRequest) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _generate() async {
    if (_generating || !_canGenerate) return;
    setState(() {
      _generating = true;
      _generateError = null;
    });
    try {
      final payload = await AppScope.read(context).api.post(
        '$_base/opportunity-report',
        body: const <String, dynamic>{},
      );
      if (!mounted) return;
      setState(() {
        _report = moduleMap(payload);
        _generating = false;
      });
      await _loadCorpus();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) setState(() => _generating = false);
        return;
      }
      setState(() {
        _generating = false;
        _generateError = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _generating = false;
        _generateError = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading && _corpus == null) {
      return const LoadingView(label: '正在读取语料就绪度…');
    }
    if (_error != null && _corpus == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          ErrorView(error: _error!, onRetry: _loadCorpus),
        ],
      );
    }
    final corpus = _corpus;
    if (corpus == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [EmptyView(message: '服务器没有返回语料状态。')],
      );
    }
    final ready = boolOf(corpus['ready']);
    final empty = _maybeMap(corpus['empty']);
    final unavailable = moduleListOfMaps(corpus['unavailable']);
    return RefreshIndicator(
      onRefresh: _loadCorpus,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          if (!widget.project.active)
            const Padding(
              padding: EdgeInsets.only(bottom: 12),
              child: ModuleNotice(message: '项目已归档：可以查看语料状态，但不能生成报告。'),
            ),
          if (_loading) const LinearProgressIndicator(minHeight: 2),
          Panel(
            title: '研究方向与机会报告',
            subtitle: '只使用本项目的文献与矩阵；论文引用和引文按当前解析文本校验。分数是启发式排序，需人工判断。',
            trailing: IconButton(
              tooltip: '刷新语料',
              onPressed: _loading ? null : _loadCorpus,
              icon: const Icon(Icons.refresh),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                LayoutBuilder(
                  builder: (context, constraints) {
                    final width = (constraints.maxWidth - 8) / 2;
                    return Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        SizedBox(
                          width: width,
                          child: MetricTile(
                            label: '文献',
                            value: formatCount(corpus['paper_count']),
                            icon: Icons.menu_book_outlined,
                          ),
                        ),
                        SizedBox(
                          width: width,
                          child: MetricTile(
                            label: '已解析',
                            value: formatCount(corpus['parsed_paper_count']),
                            icon: Icons.text_snippet_outlined,
                          ),
                        ),
                        SizedBox(
                          width: width,
                          child: MetricTile(
                            label: '矩阵字段',
                            value: formatCount(corpus['matrix_cell_count']),
                            icon: Icons.grid_on_outlined,
                          ),
                        ),
                        SizedBox(
                          width: width,
                          child: MetricTile(
                            label: '有矩阵的论文',
                            value: formatCount(corpus['papers_with_matrix']),
                            icon: Icons.table_chart_outlined,
                          ),
                        ),
                      ],
                    );
                  },
                ),
                const SizedBox(height: 10),
                Text(
                  '至少需要 ${formatCount(corpus['minimum_parsed_papers'])} 篇已解析文献'
                  '${boolOf(corpus['truncated']) ? '；只分析前 40 篇' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                if (unavailable.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  ExpansionTile(
                    tilePadding: EdgeInsets.zero,
                    childrenPadding: EdgeInsets.zero,
                    title: Text(
                      '${unavailable.length} 篇没有可用解析文本',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    children: [
                      for (final item in unavailable)
                        ListTile(
                          dense: true,
                          contentPadding: EdgeInsets.zero,
                          title: Text(
                            textOf(item['title'], '未命名文献（${_shortId(item['paper_id'])}）'),
                          ),
                          subtitle: Text(
                            textOf(item['reason']) == 'no_file'
                                ? '没有 PDF'
                                : '尚未解析',
                          ),
                        ),
                    ],
                  ),
                ],
                if (!ready) ...[
                  const SizedBox(height: 8),
                  EmptyView(
                    message:
                        empty?['message']?.toString().trim().isNotEmpty == true
                        ? textOf(empty!['message'])
                        : '语料不足，无法生成报告。',
                    icon: Icons.science_outlined,
                  ),
                  Text(
                    '当前 ${formatCount(corpus['parsed_paper_count'])} 篇已解析文献。此状态不会调用模型。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ] else if (!_canGenerate)
                  ModuleNotice(
                    message: widget.project.active
                        ? '当前角色或工作区没有运行权限；可以查看语料状态，生成报告需要编辑权限与运行能力。'
                        : '项目已归档，不能生成报告。',
                  )
                else
                  Align(
                    alignment: Alignment.centerLeft,
                    child: FilledButton.icon(
                      onPressed: _generating ? null : _generate,
                      icon: const Icon(Icons.auto_awesome_outlined, size: 18),
                      label: Text(
                        _generating
                            ? '正在生成…'
                            : _report == null
                            ? '生成研究机会报告'
                            : '重新生成研究机会报告',
                      ),
                    ),
                  ),
              ],
            ),
          ),
          if (_generating)
            const Padding(
              padding: EdgeInsets.only(top: 12),
              child: LoadingView(label: '正在调用模型生成报告…'),
            ),
          if (_generateError != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: ErrorView(
                error: _generateError!,
                onRetry: _canGenerate ? _generate : null,
              ),
            ),
          if (_report != null) ...[
            const SizedBox(height: 12),
            _ReportView(report: _report!, projectId: widget.project.id),
          ],
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Opportunity report
// ---------------------------------------------------------------------------

class _ReportView extends StatelessWidget {
  const _ReportView({required this.report, required this.projectId});

  final Map<String, dynamic> report;
  final String projectId;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (textOf(report['status']) == 'insufficient_corpus') {
      final empty = _maybeMap(report['empty']);
      return Panel(
        title: '研究机会报告',
        child: EmptyView(
          message: empty?['message']?.toString().trim().isNotEmpty == true
              ? textOf(empty!['message'])
              : '语料不足，无法生成报告。',
          icon: Icons.science_outlined,
        ),
      );
    }
    final scope = moduleMap(report['scope']);
    final usage = _maybeMap(report['usage']);
    final directions = moduleListOfMaps(report['directions']);
    final gaps = moduleListOfMaps(report['gaps']);
    final candidates = moduleListOfMaps(report['candidate_questions']);
    final risks = jsonList(report['risks']).map((item) => item.toString()).toList();
    final nextActions = jsonList(
      report['next_actions'],
    ).map((item) => item.toString()).toList();
    final rubric = moduleMap(report['rubric']);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ModuleNotice(
          message:
              '模型生成，已校验引用，请人工核对。'
              '纳入 ${formatCount(scope['included_papers'])} 篇'
              '（已解析 ${formatCount(scope['parsed_paper_count'])} 篇，'
              '矩阵字段 ${formatCount(scope['matrix_cell_count'])} 个）'
              '${boolOf(scope['truncated']) ? '；只分析了前 40 篇' : ''}'
              '${moduleInt(report['dropped_references']) > 0 ? '；已丢弃 ${moduleInt(report['dropped_references'])} 条无法校验的引用或年份' : ''}',
          icon: Icons.verified_outlined,
        ),
        const SizedBox(height: 8),
        Text(
          '${displayTime(report['generated_at'])} · ${textOf(report['model'], '模型未知')}'
          '${usage == null ? '' : ' · 输入 ${usage['input_tokens'] ?? '—'} / 输出 ${usage['output_tokens'] ?? '—'} tokens'}',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerLeft,
          child: OutlinedButton.icon(
            onPressed: () => _showMarkdown(context),
            icon: const Icon(Icons.description_outlined, size: 18),
            label: const Text('查看 / 复制 Markdown'),
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '研究方向',
          child: directions.isEmpty
              ? const EmptyView(message: '报告没有列出研究方向。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < directions.length; index++) ...[
                      if (index > 0) const Divider(),
                      _directionView(context, directions[index]),
                    ],
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '空白与开放问题',
          child: gaps.isEmpty
              ? const EmptyView(message: '报告没有列出空白或开放问题。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < gaps.length; index++) ...[
                      if (index > 0) const Divider(),
                      _gapView(context, gaps[index]),
                    ],
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '候选研究问题（按 Rubric 排名）',
          child: candidates.isEmpty
              ? const EmptyView(message: '报告没有列出候选研究问题。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (
                      var index = 0;
                      index < candidates.length;
                      index++
                    ) ...[
                      if (index > 0) const Divider(),
                      _candidateView(context, candidates[index]),
                    ],
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '风险',
          child: risks.isEmpty
              ? Text(
                  '模型未列出风险，请自行评估。',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                )
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [for (final risk in risks) Text('• $risk')],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '下一步',
          child: nextActions.isEmpty
              ? Text(
                  '模型未列出下一步。',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                )
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final action in nextActions) Text('• $action'),
                  ],
                ),
        ),
        const SizedBox(height: 8),
        ExpansionTile(
          tilePadding: EdgeInsets.zero,
          title: Text('评分规则（${textOf(rubric['version'], '—')}）'),
          children: [
            Align(
              alignment: Alignment.centerLeft,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('创新性：${textOf(rubric['novelty_formula'], '—')}'),
                  Text('可行性：${textOf(rubric['feasibility_formula'], '—')}'),
                  Text(
                    textOf(rubric['note']),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _directionView(BuildContext context, Map<String, dynamic> direction) {
    final theme = Theme.of(context);
    final representatives = moduleListOfMaps(direction['representative_papers']);
    final evolution = moduleListOfMaps(direction['evolution']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          textOf(direction['name'], '未命名方向'),
          style: theme.textTheme.bodyLarge?.copyWith(fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 4),
        Text(textOf(direction['summary'])),
        const SizedBox(height: 8),
        Text(
          '代表论文',
          style: theme.textTheme.bodySmall?.copyWith(
            fontWeight: FontWeight.w700,
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (representatives.isEmpty)
          const Text('未列出代表论文。')
        else
          for (final paper in representatives)
            Text(
              '• ${_paperRefTitle(paper)}${_paperRefYear(paper)}：${textOf(paper['reason'])}',
            ),
        if (evolution.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text(
            '技术演进（按真实年份）',
            style: theme.textTheme.bodySmall?.copyWith(
              fontWeight: FontWeight.w700,
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          for (final item in evolution)
            Text(
              '• ${textOf(item['year'], '—')} · ${_paperRefTitle(item)}：${textOf(item['contribution'])}',
            ),
        ],
      ],
    );
  }

  Widget _gapView(BuildContext context, Map<String, dynamic> gap) {
    final theme = Theme.of(context);
    final evidence = moduleListOfMaps(gap['evidence']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        StatusBadge(
          label:
              _gapKindLabels[textOf(gap['kind'])] ?? textOf(gap['kind'], '未知类型'),
          tone: BadgeTone.info,
        ),
        const SizedBox(height: 6),
        Text(textOf(gap['description'])),
        const SizedBox(height: 6),
        Text(
          '证据',
          style: theme.textTheme.bodySmall?.copyWith(
            fontWeight: FontWeight.w700,
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        for (final item in evidence) ...[
          Text(
            '• ${_paperRefTitle(item)}'
            '${optionalInt(item['page_no']) == null ? '' : '（第 ${item['page_no']} 页）'}',
          ),
          Padding(
            padding: const EdgeInsets.only(left: 12, bottom: 4),
            child: Text(
              '「${textOf(item['quote'])}」',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
                fontStyle: FontStyle.italic,
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _candidateView(
    BuildContext context,
    Map<String, dynamic> candidate,
  ) {
    final theme = Theme.of(context);
    final evidence = moduleListOfMaps(candidate['evidence']);
    final unknowns = jsonList(
      candidate['unknowns'],
    ).map((item) => item.toString()).toList();
    final novelty = moduleMap(candidate['novelty']);
    final feasibility = moduleMap(candidate['feasibility']);
    final gapDescription = textOf(candidate['gap_description']).trim();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '#${textOf(candidate['rank'], '—')} ${textOf(candidate['question'], '未命名问题')}',
          style: theme.textTheme.bodyLarge?.copyWith(fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 4),
        Text(textOf(candidate['rationale'])),
        if (gapDescription.isNotEmpty)
          Text(
            '关联空白：$gapDescription',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        const SizedBox(height: 6),
        Text(
          '排序分：${candidate['rank_score'] ?? '—'} · 证据论文：'
          '${evidence.isEmpty ? '未列出' : evidence.map(_paperRefTitle).join(' · ')}',
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 6),
        _ScoreBlock(label: '创新性', score: novelty),
        const SizedBox(height: 6),
        _ScoreBlock(label: '可行性', score: feasibility),
        const SizedBox(height: 6),
        Text('未知项：${unknowns.isEmpty ? '未记录' : unknowns.join('；')}'),
        Text('验证路径：${textOf(candidate['validation_path'], '未记录')}'),
      ],
    );
  }

  Future<void> _showMarkdown(BuildContext context) async {
    final markdown = _buildReportMarkdown(report, projectId);
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('研究机会报告 Markdown'),
        content: SizedBox(
          width: 640,
          child: SingleChildScrollView(
            child: ModuleMarkdown(data: markdown),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text('关闭'),
          ),
          FilledButton.icon(
            onPressed: () async {
              await Clipboard.setData(ClipboardData(text: markdown));
              if (!dialogContext.mounted) return;
              Navigator.of(dialogContext).pop();
              showSuccessSnack(context, '已复制 Markdown 到剪贴板');
            },
            icon: const Icon(Icons.copy, size: 18),
            label: const Text('复制 Markdown'),
          ),
        ],
      ),
    );
  }
}

class _ScoreBlock extends StatelessWidget {
  const _ScoreBlock({required this.label, required this.score});

  final String label;
  final Map<String, dynamic> score;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final value = optionalInt(score['score']);
    final reason = textOf(score['reason']);
    final inputs = moduleMap(score['inputs']);
    final rationale = textOf(score['rationale']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '$label：${value == null ? '证据不足' : '$value / 5'}'
          '${reason.isEmpty ? '' : ' · ${_scoreReasonLabels[reason] ?? reason}'}',
          style: theme.textTheme.bodyMedium?.copyWith(fontWeight: FontWeight.w600),
        ),
        if (rationale.isNotEmpty)
          Text(
            rationale,
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        if (inputs.isNotEmpty)
          Text(
            inputs.entries
                .map(
                  (entry) =>
                      '${_scoreInputLabels[entry.key] ?? entry.key}：'
                      '${entry.value is num ? entry.value : '—'}',
                )
                .join(' · '),
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
      ],
    );
  }
}

String _buildReportMarkdown(Map<String, dynamic> report, String projectId) {
  final scope = moduleMap(report['scope']);
  final lines = <String>[
    '# Research Opportunity Report',
    '',
    '生成时间：${textOf(report['generated_at'])}（UTC）',
    '纳入论文：${scope['included_papers'] ?? '—'}；已解析：${scope['parsed_paper_count'] ?? '—'}；矩阵字段：${scope['matrix_cell_count'] ?? '—'}',
    if (boolOf(scope['truncated'])) '注意：只分析了前 40 篇论文。',
    '',
    '## 研究方向',
  ];
  for (final direction in moduleListOfMaps(report['directions'])) {
    lines.add('### ${textOf(direction['name'])}');
    lines.add('');
    lines.add(textOf(direction['summary']));
    lines.add('');
    lines.add('代表论文：');
    for (final paper in moduleListOfMaps(direction['representative_papers'])) {
      lines.add(
        '- ${_paperRefTitle(paper)}${_paperRefYear(paper)}：${textOf(paper['reason'])}',
      );
    }
    final evolution = moduleListOfMaps(direction['evolution']);
    if (evolution.isNotEmpty) {
      lines.add('');
      lines.add('技术演进：');
      for (final item in evolution) {
        lines.add(
          '- ${textOf(item['year'], '—')} · ${_paperRefTitle(item)}：${textOf(item['contribution'])}',
        );
      }
    }
    lines.add('');
  }
  lines.add('## 空白与开放问题');
  for (final gap in moduleListOfMaps(report['gaps'])) {
    lines.add('### ${_gapKindLabels[textOf(gap['kind'])] ?? textOf(gap['kind'])}');
    lines.add('');
    lines.add(textOf(gap['description']));
    lines.add('');
    lines.add('证据：');
    for (final item in moduleListOfMaps(gap['evidence'])) {
      final page = optionalInt(item['page_no']);
      lines.add(
        '- ${_paperRefTitle(item)}${page == null ? '' : '（第 $page 页）'}：「${textOf(item['quote'])}」',
      );
    }
  }
  lines.add('');
  lines.add('## 候选研究问题');
  for (final candidate in moduleListOfMaps(report['candidate_questions'])) {
    lines.add('### ${textOf(candidate['rank'], '—')}. ${textOf(candidate['question'])}');
    lines.add('');
    lines.add(textOf(candidate['rationale']));
    lines.add('');
    lines.add(
      '创新性：${_scoreText(moduleMap(candidate['novelty']))}；'
      '可行性：${_scoreText(moduleMap(candidate['feasibility']))}；'
      '排序分：${candidate['rank_score'] ?? '—'}',
    );
    final unknowns = jsonList(
      candidate['unknowns'],
    ).map((item) => item.toString()).toList();
    lines.add('未知项：${unknowns.isEmpty ? '未记录' : unknowns.join('；')}');
    lines.add('验证路径：${textOf(candidate['validation_path'])}');
    lines.add('');
  }
  lines.add('## 风险');
  for (final risk in jsonList(report['risks'])) {
    lines.add('- ${risk.toString()}');
  }
  lines.add('');
  lines.add('## 下一步');
  for (final action in jsonList(report['next_actions'])) {
    lines.add('- ${action.toString()}');
  }
  lines.add('');
  lines.add('## 评分说明');
  final rubric = moduleMap(report['rubric']);
  lines.add(textOf(rubric['novelty_formula']));
  lines.add(textOf(rubric['feasibility_formula']));
  lines.add(textOf(rubric['note']));
  return lines.where((line) => line.isNotEmpty).join('\n');
}

String _scoreText(Map<String, dynamic> score) {
  final value = optionalInt(score['score']);
  return value == null ? '证据不足' : '$value / 5';
}

// ---------------------------------------------------------------------------
// Small shared widgets
// ---------------------------------------------------------------------------

class _LabeledDropdown<T extends Object> extends StatelessWidget {
  const _LabeledDropdown({
    required this.label,
    required this.value,
    required this.items,
    required this.onChanged,
    this.enabled = true,
  });

  final String label;
  final T value;
  final List<(T, String)> items;
  final ValueChanged<T?>? onChanged;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    return InputDecorator(
      decoration: InputDecoration(
        labelText: label,
        border: const OutlineInputBorder(),
        enabled: enabled,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      ),
      child: DropdownButtonHideUnderline(
        child: DropdownButton<T>(
          isExpanded: true,
          value: value,
          onChanged: enabled ? onChanged : null,
          items: [
            for (final item in items)
              DropdownMenuItem<T>(value: item.$1, child: Text(item.$2)),
          ],
        ),
      ),
    );
  }
}

class _ErrorBox extends StatelessWidget {
  const _ErrorBox(this.message);

  final String message;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: scheme.errorContainer,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Text(message, style: TextStyle(color: scheme.onErrorContainer)),
    );
  }
}
