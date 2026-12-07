import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Web components covered here: LiteratureMatrix, MatrixTrend, LiteratureComparison,
/// RelatedWorkPanel, RelatedResearchPanel, ConflictsPanel, CitationNetworkPanel, CitationFlow.
///
/// Every value rendered comes from a real `/api/v1` response. Writes are gated by
/// [canWrite]; model/run/search actions additionally require `workspace.canRun` and an
/// active project. Each tab owns its own scrolling list so the TabBarView stays bounded.

const _fixedDimensions = <Map<String, String>>[
  {'key': 'question', 'label': '研究问题'},
  {'key': 'method', 'label': '方法'},
  {'key': 'dataset', 'label': '数据集'},
  {'key': 'innovation', 'label': '创新'},
  {'key': 'limitations', 'label': '局限'},
];

const _defaultRelatedWorkDimensions = <String>[
  'question',
  'method',
  'dataset',
  'innovation',
  'limitations',
];

const _staleLabels = <String, String>{
  'superseded_version': 'PDF 已换版',
  'superseded_parse': 'PDF 已重新解析',
  'missing': '来源已不可用',
};

const _sentenceReasonLabels = <String, String>{
  'no_source': '该单元格没有附原文来源。',
  'invalid_source': '来源记录无效。',
  'source_block_missing': '来源原文块已不存在，无法定位句子。',
  'cell_text_not_found': '单元格文字没有逐字出现在来源原文中，无法定位。',
  'no_sentences': '来源中没有可拆分的句子。',
  'no_claims': '项目里还没有可映射的研究问题或假设。',
  'no_term_overlap': '该句与研究问题或假设没有可识别的词项重叠。',
  'no_content_terms': '该句没有足够的内容词可用于映射。',
};

const _findingTypeLabels = <String, String>{
  'numeric_claim': '数字核对',
  'table_reference': '表格引用',
  'figure_reference': '图引用',
  'missing_citation': '无引用',
  'unsupported_citation': '有引用但证据不足',
  'run_conflict': '结果冲突',
  'run_incomparable': '不可比',
};

const _findingStatusLabels = <String, String>{
  'match': '一致',
  'mismatch': '不一致',
  'unverifiable': '无法核对',
  'missing_citation': '无引用',
  'unsupported_citation': '证据不足',
  'conflict': '冲突',
  'incomparable': '不可比',
};

const _severityLabels = <String, String>{
  'info': '提示',
  'warning': '需核查',
  'high': '高优先级',
};

const _conflictEmptyLabels = <String, String>{
  'no_manuscript': '项目还没有稿件',
  'no_experiment_runs': '项目还没有实验记录',
  'no_claims_extracted': '稿件里没有可核对的数字或图表引用',
  'no_run_pairs': '没有可比较的实验运行对',
  'no_findings': '未发现需要人工核查的冲突',
};

const _relatedWorkEmptyLabels = <String, String>{
  'no_cells': '所选文献在这些维度上还没有矩阵单元格。',
  'empty_cells': '所选矩阵单元格都没有内容。',
  'no_citation_key': '所选文献缺少引用键，无法生成可核对的引用。',
};

const _relatedWorkUnavailableLabels = <String, String>{
  'no_cells': '所选维度没有已填写的单元格',
  'no_citation_key': '缺少引用键（也没有 DOI 或 arXiv ID）',
};

const _relatedWorkFallbackLabels = <String, String>{
  'model_not_configured': '未配置模型，使用确定性模板',
  'model_error': '模型不可用，已回退到确定性模板',
  'invalid_output': '模型输出不可用，已回退到确定性模板',
};

const _trendDimensionLabels = <String, String>{
  'method': '方法',
  'dataset': '数据集',
  'innovation': '创新',
};

final _citePattern = RegExp(r'\[\[cite:([a-zA-Z0-9_-]{1,32})\]\]');
final _openAlexUrlPattern = RegExp(r'^https?://openalex\.org/(W[1-9][0-9]*)/?$');

Future<T> _withSession<T>(
  BuildContext context,
  Future<T> Function() action,
) async {
  try {
    return await action();
  } on ApiException catch (error) {
    if (error.status == 401 && context.mounted) {
      await AppScope.read(context).expireSession();
    }
    rethrow;
  }
}

BadgeTone _verdictTone(String status) => switch (status) {
  'comparable' => BadgeTone.success,
  'not_comparable' => BadgeTone.danger,
  'needs_manual_review' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

BadgeTone _severityTone(String severity) => switch (severity) {
  'high' => BadgeTone.danger,
  'warning' => BadgeTone.warning,
  'info' => BadgeTone.info,
  _ => BadgeTone.neutral,
};

class _Muted extends StatelessWidget {
  const _Muted(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Text(
      text,
      style: theme.textTheme.bodySmall?.copyWith(
        color: theme.colorScheme.onSurfaceVariant,
      ),
    );
  }
}

class _Target {
  const _Target({required this.key, required this.label, this.customId});

  /// Full dimension key: a fixed key (`method`) or `custom:<dimension_id>`.
  final String key;
  final String label;
  final String? customId;

  /// Path used by the matrix PUT endpoint after the paper id.
  String get writePath => customId == null ? key : 'custom/$customId';
}

class LiteratureMatrixModulesPage extends StatelessWidget {
  const LiteratureMatrixModulesPage({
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
    final canRun = workspace.canRun && project.active;
    return ModuleGroupScaffold(
      title: '文献矩阵与对比',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: '矩阵',
          child: _MatrixTab(projectId: project.id, canWrite: canWrite),
        ),
        ModuleTab(label: '对比', child: _ComparisonTab(projectId: project.id)),
        ModuleTab(
          label: '相关工作',
          child: _RelatedWorkTab(
            projectId: project.id,
            canWrite: canWrite,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '矛盾检查',
          child: _ConflictsTab(
            projectId: project.id,
            canWrite: canWrite,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '引文网络',
          child: _CitationNetworkTab(projectId: project.id, canRun: canRun),
        ),
        ModuleTab(
          label: '相关研究',
          child: _RelatedResearchTab(projectId: project.id, canRun: canRun),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// LiteratureMatrix + MatrixTrend
// ---------------------------------------------------------------------------

class _MatrixTab extends StatefulWidget {
  const _MatrixTab({required this.projectId, required this.canWrite});

  final String projectId;
  final bool canWrite;

  @override
  State<_MatrixTab> createState() => _MatrixTabState();
}

class _MatrixTabState extends State<_MatrixTab> {
  static const _limit = 10;

  int _offset = 0;
  bool _loading = true;
  Object? _error;
  Map<String, dynamic> _data = const {};
  List<Map<String, dynamic>> _rows = const [];
  List<Map<String, dynamic>> _dimensions = const [];
  bool _busy = false;
  final _newDimension = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _newDimension.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/literature-matrix'
          '?offset=$_offset&limit=$_limit',
        ),
      );
      if (!mounted) return;
      final map = moduleMap(payload);
      setState(() {
        _data = map;
        _rows = moduleListOfMaps(map['rows']);
        _dimensions = moduleListOfMaps(map['dimensions']);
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

  List<_Target> get _targets => [
    for (final item in _fixedDimensions)
      _Target(key: item['key']!, label: item['label']!),
    for (final item in _dimensions)
      _Target(
        key: 'custom:${moduleText(item['id'])}',
        label: moduleText(item['name'], '未命名维度'),
        customId: moduleText(item['id']),
      ),
  ];

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await action();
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
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在加载文献矩阵…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final targets = _targets;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                '文献矩阵',
                style: theme.textTheme.titleLarge?.copyWith(
                  fontWeight: FontWeight.w800,
                ),
              ),
            ),
            IconButton(
              tooltip: '刷新矩阵',
              onPressed: _busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        _Muted('固定维度始终排在最前；自定义维度按顺序追加到矩阵右侧。'),
        if (widget.canWrite) ...[
          const SizedBox(height: 12),
          _dimensionManager(context),
        ],
        const SizedBox(height: 16),
        if (_rows.isEmpty)
          const EmptyView(
            message: '这一页没有文献。',
            icon: Icons.grid_on_outlined,
          )
        else
          for (final row in _rows) _paperMatrixCard(context, row, targets),
        const SizedBox(height: 8),
        Row(
          children: [
            if (_offset > 0)
              OutlinedButton(
                onPressed: _busy
                    ? null
                    : () {
                        _offset = math.max(0, _offset - _limit);
                        _load();
                      },
                child: const Text('上一页'),
              ),
            const Spacer(),
            if (moduleBool(_data['has_more']))
              OutlinedButton(
                onPressed: _busy
                    ? null
                    : () {
                        _offset += _limit;
                        _load();
                      },
                child: const Text('下一页'),
              ),
          ],
        ),
        const SizedBox(height: 20),
        _MatrixTrendSection(projectId: widget.projectId),
      ],
    );
  }

  Widget _dimensionManager(BuildContext context) {
    final theme = Theme.of(context);
    return Panel(
      title: '自定义维度',
      subtitle: '这里的维度按顺序追加到矩阵右侧，固定五个维度不在此列。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _newDimension,
                  maxLength: 40,
                  decoration: const InputDecoration(
                    labelText: '新维度名称',
                    hintText: '例如：可复现性',
                    counterText: '',
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton(
                onPressed: _busy ? null : _addDimension,
                child: const Text('添加'),
              ),
            ],
          ),
          if (_dimensions.isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: _Muted('还没有自定义维度。'),
            )
          else
            for (var index = 0; index < _dimensions.length; index++)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(_dimensions[index]['name'], '未命名维度'),
                        style: theme.textTheme.bodyMedium,
                      ),
                    ),
                    IconButton(
                      tooltip: '上移',
                      visualDensity: VisualDensity.compact,
                      onPressed: index == 0 || _busy
                          ? null
                          : () => _moveDimension(index, -1),
                      icon: const Icon(Icons.arrow_upward, size: 18),
                    ),
                    IconButton(
                      tooltip: '下移',
                      visualDensity: VisualDensity.compact,
                      onPressed: index == _dimensions.length - 1 || _busy
                          ? null
                          : () => _moveDimension(index, 1),
                      icon: const Icon(Icons.arrow_downward, size: 18),
                    ),
                    IconButton(
                      tooltip: '重命名',
                      visualDensity: VisualDensity.compact,
                      onPressed: _busy
                          ? null
                          : () => _renameDimension(_dimensions[index]),
                      icon: const Icon(Icons.edit_outlined, size: 18),
                    ),
                    IconButton(
                      tooltip: '删除',
                      visualDensity: VisualDensity.compact,
                      onPressed: _busy
                          ? null
                          : () => _deleteDimension(_dimensions[index]),
                      icon: const Icon(Icons.delete_outline, size: 18),
                    ),
                  ],
                ),
              ),
        ],
      ),
    );
  }

  Future<void> _addDimension() async {
    final name = _newDimension.text.trim();
    if (name.isEmpty) {
      showErrorSnack(context, '维度名称不能为空');
      return;
    }
    if (name.length > 40) {
      showErrorSnack(context, '维度名称最多 40 个字符');
      return;
    }
    await _run(() async {
      final api = AppScope.read(context).api;
      await api.post(
        '/projects/${widget.projectId}/matrix-dimensions',
        body: {'name': name},
      );
      _newDimension.clear();
      await _load();
    });
  }

  Future<void> _renameDimension(Map<String, dynamic> item) async {
    final controller = TextEditingController(
      text: moduleText(item['name']),
    );
    final name = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('重命名维度'),
        content: TextField(
          controller: controller,
          autofocus: true,
          maxLength: 40,
          decoration: const InputDecoration(labelText: '维度名称'),
          onSubmitted: (value) => Navigator.pop(dialogContext, value),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text),
            child: const Text('保存'),
          ),
        ],
      ),
    );
    controller.dispose();
    final next = name?.trim() ?? '';
    if (next.isEmpty) return;
    if (next.length > 40) {
      if (mounted) showErrorSnack(context, '维度名称最多 40 个字符');
      return;
    }
    await _run(() async {
      final api = AppScope.read(context).api;
      await api.patch(
        '/projects/${widget.projectId}/matrix-dimensions/${moduleText(item['id'])}',
        {
          'name': next,
          'expected_version': moduleInt(item['version'], 1),
        },
      );
      await _load();
    });
  }

  Future<void> _moveDimension(int index, int delta) async {
    final target = index + delta;
    if (target < 0 || target >= _dimensions.length) return;
    final ids = [for (final item in _dimensions) moduleText(item['id'])];
    final moved = ids.removeAt(index);
    ids.insert(target, moved);
    await _run(() async {
      final api = AppScope.read(context).api;
      await api.put(
        '/projects/${widget.projectId}/matrix-dimensions/order',
        {'ordered_ids': ids},
      );
      await _load();
    });
  }

  Future<void> _deleteDimension(Map<String, dynamic> item) async {
    final name = moduleText(item['name'], '未命名维度');
    final confirmed = await confirmAction(
      context,
      title: '删除维度',
      message: '删除维度「$name」？该维度下所有文献的对照内容会一起删除，不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed) return;
    await _run(() async {
      final api = AppScope.read(context).api;
      await api.delete(
        '/projects/${widget.projectId}/matrix-dimensions/${moduleText(item['id'])}',
      );
      await _load();
    });
  }

  Widget _paperMatrixCard(
    BuildContext context,
    Map<String, dynamic> row,
    List<_Target> targets,
  ) {
    final theme = Theme.of(context);
    final cells = moduleListOfMaps(row['cells']);
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        title: Text(
          moduleText(row['title'], '（标题未知）'),
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        subtitle: _Muted(
          '${cells.length} 个维度有记录'
          '${optionalInt(row['page_count']) != null ? ' · ${row['page_count']} 页' : ''}',
        ),
        childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
        children: [
          for (final target in targets) _cellCard(context, row, target),
        ],
      ),
    );
  }

  Map<String, dynamic>? _cellFor(Map<String, dynamic> row, String key) {
    for (final cell in moduleListOfMaps(row['cells'])) {
      if (moduleText(cell['dimension']) == key) return cell;
    }
    return null;
  }

  Widget _cellCard(
    BuildContext context,
    Map<String, dynamic> row,
    _Target target,
  ) {
    final theme = Theme.of(context);
    final cell = _cellFor(row, target.key);
    final text = cell == null ? '' : moduleText(cell['text']);
    final source = cell != null && cell['source'] is Map
        ? moduleMap(cell['source'])
        : null;
    final status = moduleText(source?['status']);
    final page = optionalInt(source?['page_no']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  target.label,
                  style: theme.textTheme.labelLarge?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (cell != null)
                _Muted('v${moduleInt(cell['version'])}'),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            text.isEmpty ? '未记录' : text,
            style: theme.textTheme.bodyMedium,
          ),
          if (source != null) ...[
            const SizedBox(height: 6),
            OutlinedButton.icon(
              onPressed: () => _openSentences(row, target),
              icon: const Icon(Icons.article_outlined, size: 16),
              label: Text(
                status == 'current'
                    ? '查看原文来源${page != null ? ' · 第 $page 页' : ''}'
                    : '查看来源（可能过期）${page != null ? ' · 第 $page 页' : ''}',
              ),
            ),
            if (status != 'current' && _staleLabels[status] != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: _Muted(_staleLabels[status]!),
              ),
          ] else if (text.isNotEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 4),
              child: _Muted('未附证据'),
            ),
          if (widget.canWrite)
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: () => _editCell(row, target, cell),
                icon: const Icon(Icons.edit_outlined, size: 16),
                label: Text('编辑${target.label}'),
              ),
            ),
        ],
      ),
    );
  }

  Future<void> _openSentences(
    Map<String, dynamic> row,
    _Target target,
  ) async {
    final paperId = moduleText(row['paper_id']);
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/literature-matrix/'
          '$paperId/${Uri.encodeComponent(target.key)}/sentences',
        ),
      );
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => _SentenceDialog(
          title: '${moduleText(row['title'], '（标题未知）')} · ${target.label}',
          data: moduleMap(payload),
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    }
  }

  Future<void> _editCell(
    Map<String, dynamic> row,
    _Target target,
    Map<String, dynamic>? current,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _CellEditorDialog(
        projectId: widget.projectId,
        paperId: moduleText(row['paper_id']),
        versionId: moduleText(row['version_id']),
        pageCount: optionalInt(row['page_count']),
        target: target,
        current: current,
      ),
    );
    if (saved == true && mounted) await _load();
  }
}

class _SentenceDialog extends StatelessWidget {
  const _SentenceDialog({required this.title, required this.data});

  final String title;
  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = moduleText(data['source_status']);
    final reason = moduleText(data['reason']);
    final sentences = moduleListOfMaps(data['sentences']);
    return AlertDialog(
      title: Text(title),
      content: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _Muted(
              status == 'located'
                  ? '来源块第 ${moduleInt(data['page_no'])} 页 · '
                        '单元格起始字符 ${moduleInt(data['block_start'])}'
                  : '来源状态：${moduleText(data['source_reason'], '已过期')}',
            ),
            if (reason.isNotEmpty) _Muted(_sentenceReasonLabels[reason] ?? reason),
            if (moduleBool(data['truncated']))
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: _Muted('结果已按上限截断。'),
              ),
            const SizedBox(height: 8),
            for (final sentence in sentences)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${moduleText(sentence['text'])} · 字符 '
                      '${moduleInt(sentence['start'])}–${moduleInt(sentence['end'])}',
                      style: theme.textTheme.bodyMedium,
                    ),
                    for (final claim in moduleListOfMaps(sentence['claims']))
                      Padding(
                        padding: const EdgeInsets.only(left: 8, top: 3),
                        child: Text(
                          '${moduleText(claim['kind']) == 'question' ? '研究问题' : '研究假设'}：'
                          '${moduleText(claim['text'])}',
                          style: theme.textTheme.bodySmall,
                        ),
                      ),
                    if (moduleListOfMaps(sentence['claims']).isEmpty)
                      Padding(
                        padding: const EdgeInsets.only(left: 8, top: 3),
                        child: _Muted(
                          moduleText(sentence['claim_reason']).isEmpty
                              ? '没有可映射的论断。'
                              : (_sentenceReasonLabels[moduleText(
                                        sentence['claim_reason'],
                                      )] ??
                                    moduleText(sentence['claim_reason'])),
                        ),
                      ),
                  ],
                ),
              ),
            if (sentences.isEmpty && reason.isEmpty) const _Muted('没有可展示的句子。'),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('关闭'),
        ),
      ],
    );
  }
}

class _CellEditorDialog extends StatefulWidget {
  const _CellEditorDialog({
    required this.projectId,
    required this.paperId,
    required this.versionId,
    required this.pageCount,
    required this.target,
    required this.current,
  });

  final String projectId;
  final String paperId;
  final String versionId;
  final int? pageCount;
  final _Target target;
  final Map<String, dynamic>? current;

  @override
  State<_CellEditorDialog> createState() => _CellEditorDialogState();
}

class _CellEditorDialogState extends State<_CellEditorDialog> {
  late final Map<String, dynamic> _current;
  late final TextEditingController _text;
  late final TextEditingController _pageController;

  int _pageNo = 1;
  int _offset = 0;
  String? _blockId;
  bool _loading = false;
  Object? _error;
  List<Map<String, dynamic>> _blocks = const [];
  int _total = 0;
  bool _saving = false;
  String? _saveError;

  bool get _canPickEvidence =>
      widget.versionId.isNotEmpty && widget.pageCount != null;

  @override
  void initState() {
    super.initState();
    _current = moduleMap(widget.current);
    _text = TextEditingController(text: moduleText(_current['text']));
    final source = _current['source'] is Map
        ? moduleMap(_current['source'])
        : null;
    if (moduleText(source?['status']) == 'current') {
      _blockId = moduleText(source?['block_id']);
    }
    _pageNo = optionalInt(source?['page_no']) ?? 1;
    _pageController = TextEditingController(text: '$_pageNo');
    if (_canPickEvidence) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadBlocks();
      });
    }
  }

  @override
  void dispose() {
    _text.dispose();
    _pageController.dispose();
    super.dispose();
  }

  Future<void> _loadBlocks() async {
    if (!_canPickEvidence || _loading) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/papers/${widget.paperId}'
          '/versions/${widget.versionId}/blocks'
          '?page=$_pageNo&offset=$_offset&limit=100',
        ),
      );
      if (!mounted) return;
      final map = moduleMap(payload);
      setState(() {
        _blocks = moduleListOfMaps(map['items']);
        _total = moduleInt(map['total']);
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

  void _applyPage() {
    final next = int.tryParse(_pageController.text.trim());
    if (next == null || next < 1) {
      showErrorSnack(context, '请输入 1 到 ${widget.pageCount} 之间的页码');
      return;
    }
    final max = widget.pageCount ?? next;
    if (next > max) {
      showErrorSnack(context, '页码不能超过 $max');
      return;
    }
    setState(() {
      _pageNo = next;
      _offset = 0;
    });
    _loadBlocks();
  }

  Future<void> _save() async {
    final text = _text.text.trim();
    final blockId = text.isEmpty ? null : _blockId;
    setState(() {
      _saving = true;
      _saveError = null;
    });
    try {
      final api = AppScope.read(context).api;
      await api.put(
        '/projects/${widget.projectId}/literature-matrix/'
        '${widget.paperId}/${widget.target.writePath}',
        {
          'text': text,
          'block_id': blockId == null || blockId.isEmpty ? null : blockId,
          'expected_version': moduleInt(_current['version']),
        },
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _saveError = error.message);
    } catch (error) {
      if (mounted) setState(() => _saveError = error.toString());
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final items = <DropdownMenuItem<String>>[
      const DropdownMenuItem(value: '', child: Text('未附证据')),
    ];
    if (_blockId != null &&
        _blockId!.isNotEmpty &&
        !_blocks.any((block) => moduleText(block['id']) == _blockId)) {
      items.add(
        const DropdownMenuItem(value: '__keep__', child: Text('保留已选片段')),
      );
    }
    for (final block in _blocks) {
      final value = moduleText(block['id']);
      items.add(
        DropdownMenuItem(
          value: value,
          child: Text(
            truncate(moduleText(block['text']), 80),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ),
      );
    }
    final selectedValue =
        _blockId == null || _blockId!.isEmpty
            ? ''
            : (!_blocks.any((block) => moduleText(block['id']) == _blockId)
                  ? '__keep__'
                  : _blockId);
    return AlertDialog(
      title: Text('${widget.target.label} · 编辑单元格'),
      content: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: _text,
              maxLength: 2000,
              maxLines: 6,
              decoration: const InputDecoration(labelText: '对照内容'),
            ),
            if (_current['source'] is Map &&
                moduleText(moduleMap(_current['source'])['status']) != 'current')
              const Padding(
                padding: EdgeInsets.only(bottom: 6),
                child: _Muted('旧出处已过期；保存前可重新选择原文，或保存为未附证据。'),
              ),
            if (_canPickEvidence) ...[
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _pageController,
                      keyboardType: TextInputType.number,
                      decoration: InputDecoration(
                        labelText: '证据页码（1-${widget.pageCount}）',
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  TextButton(
                    onPressed: _loading ? null : _applyPage,
                    child: const Text('加载该页'),
                  ),
                ],
              ),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 8),
                  child: LinearProgressIndicator(minHeight: 2),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: ErrorView(error: _error!, onRetry: _loadBlocks),
                ),
              DropdownButtonFormField<String>(
                initialValue: selectedValue,
                isExpanded: true,
                decoration: const InputDecoration(labelText: '原文片段'),
                items: items,
                onChanged: _loading
                    ? null
                    : (value) {
                        setState(() {
                          if (value == '__keep__') {
                            // Keep the previously selected block id.
                          } else {
                            _blockId = value;
                          }
                        });
                      },
              ),
              if (_total > 0)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Row(
                    children: [
                      if (_offset > 0)
                        TextButton(
                          onPressed: _loading
                              ? null
                              : () {
                                  setState(
                                    () => _offset = math.max(
                                      0,
                                      _offset - 100,
                                    ),
                                  );
                                  _loadBlocks();
                                },
                          child: const Text('上一批片段'),
                        ),
                      const Spacer(),
                      if (_total > _offset + 100)
                        TextButton(
                          onPressed: _loading
                              ? null
                              : () {
                                  setState(() => _offset += 100);
                                  _loadBlocks();
                                },
                          child: const Text('下一批片段'),
                        ),
                    ],
                  ),
                ),
            ],
            if (!_canPickEvidence)
              const Padding(
                padding: EdgeInsets.only(top: 4),
                child: _Muted('这篇文献没有可用页码，只能编辑文字内容。'),
              ),
            if (_saveError != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  _saveError!,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context),
          child: const Text('取消编辑'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: Text(_saving ? '保存中…' : '保存矩阵内容'),
        ),
      ],
    );
  }
}

class _MatrixTrendSection extends StatefulWidget {
  const _MatrixTrendSection({required this.projectId});

  final String projectId;

  @override
  State<_MatrixTrendSection> createState() => _MatrixTrendSectionState();
}

class _MatrixTrendSectionState extends State<_MatrixTrendSection> {
  bool _loading = true;
  Object? _error;
  Map<String, dynamic> _data = const {};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/literature-matrix/timeline',
        ),
      );
      if (!mounted) return;
      setState(() {
        _data = moduleMap(payload);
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

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final buckets = moduleListOfMaps(_data['buckets']);
    final known = [
      for (final bucket in buckets)
        if (optionalInt(bucket['year']) != null) bucket,
    ];
    final values = <String, double>{
      for (final bucket in known)
        '${optionalInt(bucket['year'])}': moduleInt(bucket['count']).toDouble(),
    };
    final emptyReason = moduleText(_data['empty_reason']);
    final first = moduleMap(_data['first_appearances']);
    return Panel(
      title: '趋势时间线',
      trailing: IconButton(
        tooltip: '刷新趋势',
        onPressed: _loading ? null : _load,
        icon: const Icon(Icons.refresh),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _Muted('按文献发表年份汇总，标签只取矩阵里已填写的方法、数据集和创新单元格，不推断趋势。'),
          if (_loading)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 12),
              child: LinearProgressIndicator(minHeight: 2),
            ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: ErrorView(error: _error!, onRetry: _load),
            ),
          if (!_loading && _error == null) ...[
            if (moduleBool(_data['truncated']))
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: ModuleNotice(
                  message:
                      '项目共有 ${moduleInt(_data['total_papers'])} 篇文献，'
                      '时间线只统计最早的 ${moduleInt(_data['included_papers'])} 篇'
                      '（上限 ${moduleInt(_data['limit'])} 篇）。',
                  icon: Icons.filter_alt_outlined,
                ),
              ),
            if (emptyReason == 'no_papers')
              const EmptyView(
                message: '矩阵里还没有文献',
                icon: Icons.timeline_outlined,
              )
            else if (emptyReason == 'no_years')
              const EmptyView(
                message: '矩阵里还没有带年份的文献',
                icon: Icons.timeline_outlined,
              ),
            if (known.isNotEmpty) ...[
              const SizedBox(height: 12),
              ModuleBarChart(values: values, height: 160),
              const SizedBox(height: 8),
              _appearanceLine(context, '方法首次出现', moduleListOfMaps(first['method'])),
              _appearanceLine(context, '数据集首次出现', moduleListOfMaps(first['dataset'])),
            ],
            const SizedBox(height: 4),
            for (final bucket in buckets)
              ExpansionTile(
                title: Text(
                  '${optionalInt(bucket['year']) ?? '年份未知'}'
                  '${optionalInt(bucket['year']) == null ? '' : ' 年'}'
                  '（${moduleInt(bucket['count'])}）',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                childrenPadding: const EdgeInsets.only(bottom: 8),
                children: [
                  for (final paper in moduleListOfMaps(bucket['papers']))
                    ListTile(
                      dense: true,
                      title: Text(moduleText(paper['title'], '（标题未知）')),
                      subtitle: _Muted(
                        [
                          moduleText(paper['venue']),
                          optionalInt(paper['year']) == null
                              ? '年份未知'
                              : '${paper['year']} 年',
                        ].where((part) => part.isNotEmpty).join(' · '),
                      ),
                      trailing: null,
                    ),
                  for (final paper in moduleListOfMaps(bucket['papers']))
                    if (moduleListOfMaps(paper['labels']).isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 0, 16, 6),
                        child: Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            for (final label
                                in moduleListOfMaps(paper['labels']))
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 8,
                                  vertical: 3,
                                ),
                                decoration: BoxDecoration(
                                  color: theme.colorScheme.surfaceContainerLow,
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  '${_trendDimensionLabels[moduleText(label['dimension'])] ?? moduleText(label['dimension'])}：'
                                  '${moduleText(label['text'])}'
                                  '${moduleBool(label['truncated']) ? '…' : ''}',
                                  style: theme.textTheme.bodySmall,
                                ),
                              ),
                          ],
                        ),
                      )
                    else
                      const Padding(
                        padding: EdgeInsets.fromLTRB(16, 0, 16, 6),
                        child: _Muted('矩阵里还没有方法、数据集或创新内容。'),
                      ),
                ],
              ),
          ],
        ],
      ),
    );
  }

  Widget _appearanceLine(
    BuildContext context,
    String label,
    List<Map<String, dynamic>> items,
  ) {
    if (items.isEmpty) return const SizedBox.shrink();
    final shown = items.take(6).toList();
    final text = shown
        .map((item) => '${moduleText(item['text'])}（${moduleInt(item['year'])}）')
        .join('；');
    final extra = items.length > shown.length
        ? '；还有 ${items.length - shown.length} 项'
        : '';
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: _Muted('$label：$text$extra'),
    );
  }
}

// ---------------------------------------------------------------------------
// LiteratureComparison
// ---------------------------------------------------------------------------

class _ComparisonTab extends StatefulWidget {
  const _ComparisonTab({required this.projectId});

  final String projectId;

  @override
  State<_ComparisonTab> createState() => _ComparisonTabState();
}

class _ComparisonTabState extends State<_ComparisonTab> {
  static const _minPapers = 2;
  static const _maxPapers = 5;

  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _papers = const [];
  final List<String> _selected = [];
  bool _generating = false;
  Map<String, dynamic>? _result;
  Object? _genError;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get('/projects/${widget.projectId}/papers?offset=0&limit=200'),
      );
      if (!mounted) return;
      setState(() {
        _papers = moduleListOfMaps(moduleMap(payload)['items']);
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

  void _toggle(String paperId) {
    setState(() {
      _result = null;
      _genError = null;
      if (_selected.contains(paperId)) {
        _selected.remove(paperId);
      } else if (_selected.length < _maxPapers) {
        _selected.add(paperId);
      }
    });
  }

  Future<void> _compare() async {
    if (_selected.length < _minPapers || _selected.length > _maxPapers) return;
    setState(() {
      _generating = true;
      _genError = null;
      _result = null;
    });
    try {
      final api = AppScope.read(context).api;
      final query = _selected
          .map((id) => 'paper_ids=${Uri.encodeQueryComponent(id)}')
          .join('&');
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/literature-comparison?$query',
        ),
      );
      if (!mounted) return;
      setState(() => _result = moduleMap(payload));
    } catch (error) {
      if (!mounted) return;
      setState(() => _genError = error);
    } finally {
      if (mounted) setState(() => _generating = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在加载文献…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final ready = _papers.isNotEmpty;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Text(
          '多篇论文对比',
          style: theme.textTheme.titleLarge?.copyWith(
            fontWeight: FontWeight.w800,
          ),
        ),
        _Muted(
          '只使用已保存的文献矩阵单元格与原文证据；矩阵没有的维度显示「未提取」。'
          '条件不同时标「不可比」或「需人工确认」，不排序、不打分、不做数值聚合。',
        ),
        const SizedBox(height: 12),
        if (!ready)
          const EmptyView(
            message: '这个项目还没有文献，无法对比。',
            icon: Icons.compare_arrows_outlined,
          )
        else ...[
          Panel(
            title: '选择 $_minPapers 至 $_maxPapers 篇文献',
            child: Column(
              children: [
                for (final paper in _papers)
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    value: _selected.contains(moduleText(paper['id'])),
                    onChanged:
                        !_selected.contains(moduleText(paper['id'])) &&
                            _selected.length >= _maxPapers
                        ? null
                        : (_) => _toggle(moduleText(paper['id'])),
                    title: Text(
                      moduleText(paper['title'], '（标题未知）'),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              FilledButton(
                onPressed:
                    _generating ||
                        _selected.length < _minPapers ||
                        _selected.length > _maxPapers
                    ? null
                    : _compare,
                child: Text(_generating ? '正在对比…' : '生成对比'),
              ),
              const SizedBox(width: 12),
              _Muted('${_selected.length} / $_maxPapers 篇'),
            ],
          ),
          if (_selected.length < _minPapers)
            const Padding(
              padding: EdgeInsets.only(top: 6),
              child: _Muted('请选择 2 至 5 篇不同文献'),
            ),
          if (_generating)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 10),
              child: LinearProgressIndicator(minHeight: 2),
            ),
          if (_genError != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: ErrorView(error: _genError!, onRetry: _compare),
            ),
          if (_result != null) ...[
            const SizedBox(height: 12),
            _resultView(context, _result!),
          ],
        ],
      ],
    );
  }

  Widget _resultView(BuildContext context, Map<String, dynamic> result) {
    final theme = Theme.of(context);
    final papers = moduleListOfMaps(result['papers']);
    final titleById = <String, String>{
      for (final paper in papers)
        moduleText(paper['paper_id']): moduleText(paper['title'], '（标题未知）'),
    };
    final dimensions = moduleListOfMaps(result['dimensions']);
    final conditions = moduleListOfMaps(result['conditions']);
    final state = moduleText(result['state']);
    final incompatible = [
      for (final dimension in dimensions)
        if (moduleText(moduleMap(dimension['comparability'])['status']) ==
            'not_comparable')
          dimension,
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _Muted(
          '${moduleText(result['state_label'])}，共 ${moduleInt(result['paper_count'])} 篇文献 · '
          '生成于 ${formatTime(dateOf(result['generated_at']))}',
        ),
        _Muted(moduleText(result['notice'])),
        if (state == 'no_cells')
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: _Muted('所选文献的矩阵还没有内容，请先在文献矩阵中填写。'),
          ),
        if (state == 'partial')
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: _Muted('部分维度未提取，已在对应位置标明。'),
          ),
        if (incompatible.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: theme.colorScheme.tertiaryContainer,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '条件不同，以下维度不可直接比较',
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                      color: theme.colorScheme.onTertiaryContainer,
                    ),
                  ),
                  Text(
                    incompatible
                        .map((item) => moduleText(item['label']))
                        .join('、'),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onTertiaryContainer,
                    ),
                  ),
                  Text(
                    '这里不提供排名或「更好」的判断，请对照各文献的条件与原文。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onTertiaryContainer,
                    ),
                  ),
                ],
              ),
            ),
          ),
        const SizedBox(height: 8),
        for (final dimension in dimensions)
          _comparisonDimensionCard(context, dimension, papers, titleById),
        if (conditions.isNotEmpty)
          ExpansionTile(
            title: const Text('识别到的实验条件'),
            children: [
              for (final condition in conditions)
                _conditionCard(context, condition, papers, titleById),
            ],
          ),
      ],
    );
  }

  Widget _comparisonDimensionCard(
    BuildContext context,
    Map<String, dynamic> dimension,
    List<Map<String, dynamic>> papers,
    Map<String, String> titleById,
  ) {
    final theme = Theme.of(context);
    final comparability = moduleMap(dimension['comparability']);
    final status = moduleText(comparability['status']);
    final cells = moduleListOfMaps(dimension['cells']);
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '${moduleText(dimension['label'])}'
                    '${moduleBool(dimension['is_condition']) ? '（条件）' : ''}',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                StatusBadge(
                  label: moduleText(comparability['status_label']),
                  tone: _verdictTone(status),
                ),
              ],
            ),
            _Muted(moduleText(comparability['reason'])),
            for (final paper in papers) ...[
              const Divider(height: 16),
              Row(
                children: [
                  Expanded(
                    child: Text(
                      titleById[moduleText(paper['paper_id'])] ?? '（标题未知）',
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                  if (optionalInt(paper['year']) != null)
                    _Muted('${paper['year']}'),
                ],
              ),
              const SizedBox(height: 2),
              Text(
                _comparisonCellText(cells, moduleText(paper['paper_id'])),
                style: theme.textTheme.bodyMedium,
              ),
              _evidenceLine(context, moduleText(paper['paper_id']), cells),
            ],
          ],
        ),
      ),
    );
  }

  Widget _conditionCard(
    BuildContext context,
    Map<String, dynamic> condition,
    List<Map<String, dynamic>> papers,
    Map<String, String> titleById,
  ) {
    final theme = Theme.of(context);
    final status = moduleText(condition['status']);
    final cells = moduleListOfMaps(condition['cells']);
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    moduleText(condition['label']),
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                StatusBadge(
                  label: moduleText(condition['status_label']),
                  tone: _verdictTone(status),
                ),
              ],
            ),
            _Muted(moduleText(condition['reason'])),
            for (final paper in papers) ...[
              const Divider(height: 16),
              Text(
                titleById[moduleText(paper['paper_id'])] ?? '（标题未知）',
                style: theme.textTheme.bodyMedium?.copyWith(
                  fontWeight: FontWeight.w600,
                ),
              ),
              Text(
                _comparisonCellText(cells, moduleText(paper['paper_id'])),
                style: theme.textTheme.bodyMedium,
              ),
              _evidenceLine(context, moduleText(paper['paper_id']), cells),
            ],
          ],
        ),
      ),
    );
  }

  String _comparisonCellText(
    List<Map<String, dynamic>> cells,
    String paperId,
  ) {
    for (final cell in cells) {
      if (moduleText(cell['paper_id']) != paperId) continue;
      if (moduleBool(cell['missing'])) return '未提取';
      final text = moduleText(cell['text']);
      return text.isEmpty ? '未提取' : text;
    }
    return '未提取';
  }

  Widget _evidenceLine(
    BuildContext context,
    String paperId,
    List<Map<String, dynamic>> cells,
  ) {
    for (final cell in cells) {
      if (moduleText(cell['paper_id']) != paperId) continue;
      if (moduleBool(cell['missing'])) return const SizedBox.shrink();
      final source = cell['source'] is Map
          ? moduleMap(cell['source'])
          : null;
      if (source == null) return const _Muted('未附证据');
      final status = moduleText(source['status']);
      if (status == 'current') {
        return _Muted('原文第 ${moduleInt(source['page_no'])} 页');
      }
      return _Muted(_staleLabels[status] ?? status);
    }
    return const SizedBox.shrink();
  }
}

// ---------------------------------------------------------------------------
// RelatedWorkPanel
// ---------------------------------------------------------------------------

class _RelatedWorkTab extends StatefulWidget {
  const _RelatedWorkTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_RelatedWorkTab> createState() => _RelatedWorkTabState();
}

class _RelatedWorkTabState extends State<_RelatedWorkTab> {
  static const _minPapers = 2;
  static const _maxPapers = 8;
  static const _maxDimensions = 8;
  static const _manuscriptDraftLimit = 16000;
  static const _maxCitations = 10;

  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _rows = const [];
  List<Map<String, dynamic>> _customDimensions = const [];

  final List<String> _selectedPapers = [];
  final List<String> _selectedDimensions = [..._defaultRelatedWorkDimensions];

  bool _generating = false;
  Map<String, dynamic>? _result;
  Object? _genError;

  List<Map<String, dynamic>> _questions = const [];
  bool _questionsLoading = false;
  Object? _questionsError;
  String? _targetQuestionId;

  bool _appendBusy = false;
  String? _appendError;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _load();
    if (widget.canWrite) _loadQuestions();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/literature-matrix?offset=0&limit=50',
        ),
      );
      if (!mounted) return;
      final map = moduleMap(payload);
      setState(() {
        _rows = moduleListOfMaps(map['rows']);
        _customDimensions = moduleListOfMaps(map['dimensions']);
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

  Future<void> _loadQuestions() async {
    setState(() {
      _questionsLoading = true;
      _questionsError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/research-questions?limit=20',
        ),
      );
      if (!mounted) return;
      setState(() {
        _questions = moduleListOfMaps(moduleMap(payload)['items']);
        _questionsLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _questionsError = error;
        _questionsLoading = false;
      });
    }
  }

  List<Map<String, dynamic>> get _available => [
    for (final row in _rows)
      if (moduleText(row['version_id']).isNotEmpty) row,
  ];

  List<_Target> get _dimensionTargets => [
    for (final item in _fixedDimensions)
      _Target(key: item['key']!, label: item['label']!),
    for (final item in _customDimensions)
      _Target(
        key: 'custom:${moduleText(item['id'])}',
        label: moduleText(item['name'], '未命名维度'),
        customId: moduleText(item['id']),
      ),
  ];

  void _resetResult() {
    setState(() {
      _result = null;
      _genError = null;
      _appendError = null;
      _notice = null;
    });
  }

  void _togglePaper(String paperId) {
    _resetResult();
    setState(() {
      if (_selectedPapers.contains(paperId)) {
        _selectedPapers.remove(paperId);
      } else if (_selectedPapers.length < _maxPapers) {
        _selectedPapers.add(paperId);
      }
    });
  }

  void _toggleDimension(String key) {
    _resetResult();
    setState(() {
      if (_selectedDimensions.contains(key)) {
        _selectedDimensions.remove(key);
      } else if (_selectedDimensions.length < _maxDimensions) {
        _selectedDimensions.add(key);
      }
    });
  }

  Future<void> _generate() async {
    if (_selectedPapers.length < _minPapers ||
        _selectedDimensions.isEmpty ||
        _generating) {
      return;
    }
    setState(() {
      _generating = true;
      _genError = null;
      _result = null;
      _appendError = null;
      _notice = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.post(
          '/projects/${widget.projectId}/literature-matrix/related-work',
          body: {
            'paper_ids': _selectedPapers,
            'dimensions': _selectedDimensions,
            'language': 'zh',
          },
        ),
      );
      if (!mounted) return;
      setState(() => _result = moduleMap(payload));
    } catch (error) {
      if (!mounted) return;
      setState(() => _genError = error);
    } finally {
      if (mounted) setState(() => _generating = false);
    }
  }

  Future<void> _copyDraft() async {
    final draft = _result?['draft'];
    if (draft is! Map) return;
    try {
      await Clipboard.setData(
        ClipboardData(text: _draftText(moduleMap(draft))),
      );
      if (mounted) showSuccessSnack(context, '初稿已复制到剪贴板。');
    } catch (_) {
      if (mounted) showErrorSnack(context, '复制失败，请在结果中手动选择文本。');
    }
  }

  String _referenceLine(Map<String, dynamic> reference) {
    final authors = jsonList(reference['authors']);
    final authorText = authors.isNotEmpty
        ? '${authors.map((item) => item.toString()).join('，')}. '
        : '';
    final year = optionalInt(reference['year']);
    final yearText = year == null ? '' : ' ($year).';
    final doi = moduleText(reference['doi']);
    final arxiv = moduleText(reference['arxiv_id']);
    final identifier = doi.isNotEmpty
        ? ' https://doi.org/$doi'
        : arxiv.isNotEmpty
        ? ' arXiv:$arxiv'
        : '';
    return '$authorText${moduleText(reference['paper_title'], '（标题未知）')}'
        '$yearText$identifier';
  }

  String _draftText(Map<String, dynamic> draft) {
    final lines = <String>[moduleText(draft['title']), ''];
    for (final section in moduleListOfMaps(draft['sections'])) {
      lines.add(moduleText(section['heading']));
      for (final paragraph in moduleListOfMaps(section['paragraphs'])) {
        lines.add(moduleText(paragraph['text']));
        lines.add('');
      }
    }
    final references = moduleListOfMaps(draft['references']);
    if (references.isNotEmpty) {
      lines.add('参考文献');
      for (final reference in references) {
        lines.add('[${moduleText(reference['key'])}] ${_referenceLine(reference)}');
      }
    }
    return lines.join('\n').trim();
  }

  Future<void> _appendDraft() async {
    final result = _result;
    final target = _targetQuestionId;
    if (!widget.canWrite ||
        result == null ||
        result['draft'] is! Map ||
        target == null ||
        target.isEmpty ||
        _appendBusy) {
      return;
    }
    final draft = moduleMap(result['draft']);
    final base =
        '/projects/${widget.projectId}/research-questions/$target/manuscript';
    setState(() {
      _appendBusy = true;
      _appendError = null;
      _notice = null;
    });
    try {
      final api = AppScope.read(context).api;
      final listing = await _withSession(
        context,
        () => api.get('$base?limit=1'),
      );
      final listingMap = moduleMap(listing);
      final latest = listingMap['latest'] is Map
          ? moduleMap(listingMap['latest'])
          : null;
      final latestCitations = latest == null
          ? const <Map<String, dynamic>>[]
          : moduleListOfMaps(latest['citations']);
      final stale = [
        for (final citation in latestCitations)
          if (moduleText(citation['status']) != 'current') citation,
      ];
      if (latest != null && stale.isNotEmpty) {
        setState(() {
          _appendError = '现有稿件存在失效引用，请先在写作工作区处理后再追加。';
        });
        return;
      }
      final generated = _draftText(draft);
      final existingDraft = latest == null
          ? ''
          : moduleText(latest['draft']);
      final merged = existingDraft.isEmpty
          ? generated
          : '$existingDraft\n\n$generated';
      if (merged.length > _manuscriptDraftLimit) {
        setState(() {
          _appendError = '追加后草稿将超过 $_manuscriptDraftLimit 字，请先精简现有稿件。';
        });
        return;
      }
      final firstSource = <String, String>{};
      final references = moduleListOfMaps(draft['references']);
      for (final reference in references) {
        final key = moduleText(reference['key']);
        final paperId = moduleText(reference['paper_id']);
        if (key.isEmpty || paperId.isEmpty) continue;
        for (final section in moduleListOfMaps(draft['sections'])) {
          for (final paragraph in moduleListOfMaps(section['paragraphs'])) {
            for (final cell in moduleListOfMaps(paragraph['cells'])) {
              if (moduleText(cell['paper_id']) != paperId) continue;
              final source = cell['source'] is Map
                  ? moduleMap(cell['source'])
                  : null;
              if (moduleText(source?['status']) == 'current' &&
                  !firstSource.containsKey(key)) {
                firstSource[key] = moduleText(source?['block_id']);
              }
            }
          }
        }
      }
      final citations = <Map<String, dynamic>>[];
      for (final citation in latestCitations) {
        if (moduleText(citation['status']) == 'current') {
          citations.add({
            'key': moduleText(citation['key']),
            'block_id': moduleText(citation['block_id']),
          });
        }
      }
      for (final entry in firstSource.entries) {
        if (!citations.any(
          (citation) => moduleText(citation['key']) == entry.key,
        )) {
          citations.add({'key': entry.key, 'block_id': entry.value});
        }
      }
      if (citations.length > _maxCitations) {
        setState(() {
          _appendError = '追加后会超过 $_maxCitations 个引用键上限，请先在写作工作区精简。';
        });
        return;
      }
      final markers = <String>{
        for (final match in _citePattern.allMatches(merged)) match.group(1)!,
      };
      final citationKeys = <String>{
        for (final citation in citations) moduleText(citation['key']),
      };
      if (markers.length != citationKeys.length ||
          !markers.containsAll(citationKeys)) {
        setState(() {
          _appendError = '初稿里有引用标记无法绑定到当前原文，未追加。';
        });
        return;
      }
      final chosen = _questions.firstWhere(
        (question) => moduleText(question['id']) == target,
        orElse: () => const <String, dynamic>{},
      );
      if (!mounted) return;
      final confirmed = await confirmAction(
        context,
        title: '追加相关工作初稿',
        message:
            '将把这份初稿追加到「${moduleText(chosen['question'], '所选研究问题')}」'
            '的稿件并保存为新版本，是否继续？',
        confirmLabel: '追加',
      );
      if (!confirmed) return;
      if (!mounted) return;
      final saved = await _withSession(
        context,
        () => api.put(
          base,
          {
            'title': latest == null
                ? moduleText(draft['title'], '相关工作')
                : moduleText(latest['title'], moduleText(draft['title'], '相关工作')),
            'outline': latest == null ? '' : moduleText(latest['outline']),
            'draft': merged,
            'plan_version': latest?['plan_version'],
            'citations': citations,
            'expected_version': latest == null
                ? 0
                : moduleInt(latest['version_no']),
          },
        ),
      );
      if (!mounted) return;
      final versionNo = moduleInt(moduleMap(saved)['version_no']);
      setState(() => _notice = '已追加到稿件第 $versionNo 版。');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _appendError = error.message);
    } catch (error) {
      if (mounted) setState(() => _appendError = error.toString());
    } finally {
      if (mounted) setState(() => _appendBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在加载矩阵…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final available = _available;
    final dimensions = _dimensionTargets;
    final noSelection = _selectedPapers.length < _minPapers;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Text(
          '相关工作初稿',
          style: theme.textTheme.titleLarge?.copyWith(
            fontWeight: FontWeight.w800,
          ),
        ),
        _Muted(
          '只使用所选文献、所选维度的矩阵单元格生成初稿。每段都绑定到单元格和原文页码；'
          '引用键来自项目里保存的引用键，没有时由 DOI 或 arXiv ID 生成。'
          '生成只读，不会写入矩阵；追加会通过写作工作区保存为新的稿件版本。',
        ),
        const SizedBox(height: 12),
        if (available.length < _minPapers)
          const EmptyView(
            message: '项目里至少需要两篇有 PDF 版本的文献才能生成相关工作初稿。',
            icon: Icons.description_outlined,
          )
        else ...[
          Panel(
            title: '选择文献（已选 ${_selectedPapers.length} / '
                '$_minPapers–$_maxPapers 篇）',
            child: Column(
              children: [
                for (final row in available)
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    value: _selectedPapers.contains(moduleText(row['paper_id'])),
                    onChanged:
                        !_selectedPapers.contains(moduleText(row['paper_id'])) &&
                            _selectedPapers.length >= _maxPapers
                        ? null
                        : (_) => _togglePaper(moduleText(row['paper_id'])),
                    title: Text(
                      moduleText(row['title'], '（标题未知）'),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Panel(
            title: '选择维度（已选 ${_selectedDimensions.length} / 最多 $_maxDimensions 个）',
            child: Column(
              children: [
                for (final dimension in dimensions)
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    value: _selectedDimensions.contains(dimension.key),
                    onChanged:
                        !_selectedDimensions.contains(dimension.key) &&
                            _selectedDimensions.length >= _maxDimensions
                        ? null
                        : (_) => _toggleDimension(dimension.key),
                    title: Text(dimension.label),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              FilledButton(
                onPressed:
                    !widget.canRun ||
                        _generating ||
                        noSelection ||
                        _selectedDimensions.isEmpty
                    ? null
                    : _generate,
                child: Text(_generating ? '正在生成相关工作…' : '生成相关工作初稿'),
              ),
              const SizedBox(width: 12),
              OutlinedButton(
                onPressed: _generating ? null : _load,
                child: const Text('刷新矩阵'),
              ),
            ],
          ),
          if (!widget.canRun)
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: ModuleNotice(
                message: '你的角色或项目状态不允许运行生成操作（需要运行权且项目未归档）。',
                icon: Icons.lock_outline,
              ),
            ),
          if (noSelection)
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: _Muted('请选择至少 $_minPapers 篇文献。'),
            ),
          if (_generating)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 10),
              child: LinearProgressIndicator(minHeight: 2),
            ),
          if (_genError != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: ErrorView(
                error: _genError!,
                onRetry: noSelection ? null : _generate,
              ),
            ),
          if (_result != null) ...[
            const SizedBox(height: 12),
            _resultView(context),
          ],
        ],
      ],
    );
  }

  Widget _resultView(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result!;
    final status = moduleText(result['status']);
    final draft = result['draft'] is Map ? moduleMap(result['draft']) : null;
    final emptyReason = moduleText(result['empty_reason']);
    final mode = moduleText(result['mode']);
    final fallback = moduleText(result['fallback_reason']);
    if (status == 'empty' || draft == null) {
      return Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: theme.colorScheme.surfaceContainerLow,
          borderRadius: BorderRadius.circular(12),
        ),
        child: _Muted(
          _relatedWorkEmptyLabels[emptyReason] ??
              '所选矩阵暂时不能生成初稿。',
        ),
      );
    }
    final unavailable = moduleListOfMaps(result['unavailable']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: _Muted(
                mode == 'model'
                    ? '模型合成 · ${moduleText(result['model'], '未知模型')}'
                    : (_relatedWorkFallbackLabels[fallback] ?? '确定性模板组装'),
              ),
            ),
            if (result['generated_at'] != null)
              _Muted(formatTime(dateOf(result['generated_at']))),
          ],
        ),
        if (status == 'partial')
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: _Muted(
              '部分生成：缺少 ${moduleInt(result['missing_cells'])} 个所选单元格'
              '${unavailable.isNotEmpty ? '；未使用：${unavailable.map((item) => '${moduleText(item['paper_title'], '（标题未知）')}（${_relatedWorkUnavailableLabels[moduleText(item['reason'])] ?? moduleText(item['reason'])}）').join('，')}' : ''}',
            ),
          ),
        const SizedBox(height: 8),
        Text(
          moduleText(draft['title']),
          style: theme.textTheme.titleMedium?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        for (final section in moduleListOfMaps(draft['sections'])) ...[
          const SizedBox(height: 10),
          Text(
            moduleText(section['heading']),
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          for (final paragraph in moduleListOfMaps(section['paragraphs']))
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    moduleText(paragraph['text']),
                    style: theme.textTheme.bodyMedium,
                  ),
                  if (moduleListOfMaps(paragraph['citation_keys']).isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 3),
                      child: Wrap(
                        spacing: 6,
                        children: [
                          for (final key in jsonList(paragraph['citation_keys']))
                            Text(
                              '[[cite:${key.toString()}]]',
                              style: const TextStyle(
                                fontFamily: 'monospace',
                                fontSize: 12,
                              ),
                            ),
                        ],
                      ),
                    ),
                  for (final cell in moduleListOfMaps(paragraph['cells']))
                    Padding(
                      padding: const EdgeInsets.only(top: 4, left: 8),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          _Muted(
                            '矩阵单元格 · ${moduleText(cell['dimension_label'])} · '
                            '${moduleText(cell['paper_title'], '（标题未知）')}',
                          ),
                          _relatedWorkEvidence(context, cell),
                        ],
                      ),
                    ),
                ],
              ),
            ),
        ],
        if (moduleListOfMaps(draft['references']).isNotEmpty) ...[
          const SizedBox(height: 12),
          Text(
            '参考文献',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          for (final reference in moduleListOfMaps(draft['references']))
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    moduleText(reference['paper_title'], '（标题未知）'),
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  _Muted(
                    '[${moduleText(reference['key'])}] ${_referenceLine(reference)}',
                  ),
                  if (moduleText(reference['key_source']) != 'citation_key')
                    _Muted(
                      moduleText(reference['key_source']) == 'doi'
                          ? '引用键由 DOI 生成'
                          : '引用键由 arXiv ID 生成',
                    ),
                ],
              ),
            ),
        ],
        if (moduleInt(result['dropped_citations']) > 0)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: _Muted(
              '已移除 ${moduleInt(result['dropped_citations'])} 个无法对应所选文献的引用键。',
            ),
          ),
        if (moduleInt(result['dropped_claims']) > 0)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: _Muted(
              '已丢弃 ${moduleInt(result['dropped_claims'])} 段没有所选单元格支持的论断。',
            ),
          ),
        if (moduleBool(result['truncated']))
          const Padding(
            padding: EdgeInsets.only(top: 4),
            child: _Muted('初稿超过长度上限，后半部分已截断。'),
          ),
        if (result['usage'] is Map)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: _Muted(_usageText(moduleMap(result['usage']))),
          ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          children: [
            OutlinedButton.icon(
              onPressed: _copyDraft,
              icon: const Icon(Icons.copy, size: 16),
              label: const Text('复制初稿'),
            ),
            if (widget.canWrite)
              FilledButton(
                onPressed:
                    _appendBusy || (_targetQuestionId ?? '').isEmpty
                    ? null
                    : _appendDraft,
                child: Text(_appendBusy ? '正在追加…' : '追加到稿件'),
              ),
          ],
        ),
        if (widget.canWrite) ...[
          const SizedBox(height: 8),
          _questionsLoading
              ? const Padding(
                  padding: EdgeInsets.symmetric(vertical: 8),
                  child: LinearProgressIndicator(minHeight: 2),
                )
              : DropdownButtonFormField<String>(
                  initialValue: (_targetQuestionId ?? '').isEmpty
                      ? null
                      : _targetQuestionId,
                  decoration: const InputDecoration(labelText: '追加到研究问题'),
                  items: [
                    for (final question in _questions)
                      DropdownMenuItem(
                        value: moduleText(question['id']),
                        child: Text(
                          moduleText(question['question'], '未命名研究问题'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: _appendBusy
                      ? null
                      : (value) => setState(() {
                          _targetQuestionId = value;
                          _appendError = null;
                          _notice = null;
                        }),
                ),
          if (_questionsError != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: ErrorView(
                error: _questionsError!,
                onRetry: _loadQuestions,
              ),
            ),
          if (!_questionsLoading &&
              _questionsError == null &&
              _questions.isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 6),
              child: _Muted('还没有研究问题。请先在项目页创建研究问题，再回到这里追加。'),
            ),
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: _Muted('追加前会二次确认；追加会保存为新的稿件版本，不会修改矩阵单元格。'),
          ),
        ],
        if (_appendError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: theme.colorScheme.errorContainer.withValues(alpha: 0.5),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(
                _appendError!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onErrorContainer,
                ),
              ),
            ),
          ),
        if (_notice != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              _notice!,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
          ),
      ],
    );
  }

  Widget _relatedWorkEvidence(BuildContext context, Map<String, dynamic> cell) {
    final source = cell['source'] is Map ? moduleMap(cell['source']) : null;
    if (source == null) return const _Muted('未附原文证据');
    final status = moduleText(source['status']);
    if (status == 'current') {
      return _Muted(
        '可在阅读器中定位第 ${moduleInt(source['page_no'])} 页',
      );
    }
    return _Muted(_staleLabels[status] ?? status);
  }

  String _usageText(Map<String, dynamic> usage) {
    final parts = <String>[];
    final input = optionalInt(usage['input_tokens']);
    final output = optionalInt(usage['output_tokens']);
    if (input != null) parts.add('输入 $input token');
    if (output != null) parts.add('输出 $output token');
    return parts.join(' · ');
  }
}

// ---------------------------------------------------------------------------
// ConflictsPanel
// ---------------------------------------------------------------------------

class _ConflictsTab extends StatefulWidget {
  const _ConflictsTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_ConflictsTab> createState() => _ConflictsTabState();
}

class _ConflictsTabState extends State<_ConflictsTab> {
  bool _loading = true;
  Object? _error;
  Map<String, dynamic> _report = const {};

  bool _papersLoading = true;
  Object? _papersError;
  List<Map<String, dynamic>> _papers = const [];

  final List<String> _selected = [];
  bool _candidateBusy = false;
  Map<String, dynamic>? _candidateResult;
  Object? _candidateError;

  @override
  void initState() {
    super.initState();
    _loadReport();
    _loadPapers();
  }

  Future<void> _loadReport() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get('/projects/${widget.projectId}/conflicts'),
      );
      if (!mounted) return;
      setState(() {
        _report = moduleMap(payload);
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

  Future<void> _loadPapers() async {
    setState(() {
      _papersLoading = true;
      _papersError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get('/projects/${widget.projectId}/papers?limit=50'),
      );
      if (!mounted) return;
      setState(() {
        _papers = moduleListOfMaps(moduleMap(payload)['items']);
        _papersLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _papersError = error;
        _papersLoading = false;
      });
    }
  }

  List<Map<String, dynamic>> get _selectable => [
    for (final paper in _papers)
      if (moduleText(
            moduleMap(
              paper['current_version'] is Map
                  ? moduleMap(paper['current_version'])
                  : const {},
            )['current_parse_job_id'],
          ).isNotEmpty)
        paper,
  ];

  void _togglePaper(String paperId) {
    setState(() {
      if (_selected.contains(paperId)) {
        _selected.remove(paperId);
      } else if (_selected.length < 10) {
        _selected.add(paperId);
      }
    });
  }

  Future<void> _propose() async {
    if (!widget.canWrite ||
        !widget.canRun ||
        _selected.length < 2 ||
        _selected.length > 10 ||
        _candidateBusy) {
      return;
    }
    setState(() {
      _candidateBusy = true;
      _candidateError = null;
      _candidateResult = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.post(
          '/projects/${widget.projectId}/conflict-candidates',
          body: {'paper_ids': _selected},
        ),
      );
      if (!mounted) return;
      setState(() => _candidateResult = moduleMap(payload));
    } catch (error) {
      if (!mounted) return;
      setState(() => _candidateError = error);
    } finally {
      if (mounted) setState(() => _candidateBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                '矛盾与证据检查',
                style: theme.textTheme.titleLarge?.copyWith(
                  fontWeight: FontWeight.w800,
                ),
              ),
            ),
            IconButton(
              tooltip: '刷新',
              onPressed: _loading ? null : _loadReport,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        _Muted('按已保存的稿件版本和不可变实验记录计算，不落库；发现和候选都需要人工核对。'),
        const SizedBox(height: 10),
        if (_loading)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 18),
            child: LoadingView(label: '正在检查矛盾…'),
          )
        else if (_error != null)
          ErrorView(error: _error!, onRetry: _loadReport)
        else
          _reportView(context),
        const SizedBox(height: 20),
        _candidateSection(context),
      ],
    );
  }

  Widget _reportView(BuildContext context) {
    final theme = Theme.of(context);
    final counts = moduleMap(_report['counts']);
    final findings = moduleListOfMaps(_report['findings']);
    final emptyReasons = jsonListOfText(_report['empty_reasons']);
    final rounding = moduleMap(_report['rounding']);
    final emptyText = findings.isEmpty
        ? emptyReasons
              .map((reason) => _conflictEmptyLabels[reason] ?? reason)
              .join('；')
        : '';
    final groups = const <Map<String, String>>[
      {'key': 'manuscript_data', 'title': '稿件与数据'},
      {'key': 'citation', 'title': '引用与证据'},
      {'key': 'experiment_run', 'title': '实验之间'},
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '共 ${moduleInt(counts['total'])} 条 · '
          '稿件与数据 ${moduleInt(counts['manuscript_data'])} · '
          '引用与证据 ${moduleInt(counts['citation'])} · '
          '实验之间 ${moduleInt(counts['experiment_run'])}',
          style: theme.textTheme.bodyMedium,
        ),
        _Muted(
          '已提取数字/断言 ${moduleInt(_report['claims_extracted'])} 条，'
          '实验运行 ${moduleInt(_report['runs_considered'])} 条，'
          '可配对运行 ${moduleInt(_report['run_pairs_compared'])} 对；'
          '数字舍入 ${moduleText(rounding['method']) == 'half_up' ? '四舍五入' : moduleText(rounding['method'])}'
          '（按稿件小数位），运行冲突按 ${moduleInt(rounding['run_conflict_significant_digits'])} 位有效数字。'
          '${moduleBool(_report['truncated']) ? ' 结果已按上限截断。' : ''}',
        ),
        if (emptyText.isNotEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Container(
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(10),
              ),
              child: _Muted(emptyText.isEmpty ? '未发现需要人工核查的冲突' : emptyText),
            ),
          ),
        for (final group in groups)
          _groupSection(context, group['key']!, group['title']!, findings),
      ],
    );
  }

  Widget _groupSection(
    BuildContext context,
    String key,
    String title,
    List<Map<String, dynamic>> findings,
  ) {
    final theme = Theme.of(context);
    final items = [
      for (final finding in findings)
        if (moduleText(finding['category']) == key) finding,
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 12, bottom: 4),
          child: Text(
            '$title（${items.length}）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
        if (items.isEmpty)
          const _Muted('这一组没有发现。')
        else
          for (final finding in items) _findingCard(context, finding),
      ],
    );
  }

  Widget _findingCard(BuildContext context, Map<String, dynamic> finding) {
    final theme = Theme.of(context);
    final type = moduleText(finding['type']);
    final status = moduleText(finding['status']);
    final severity = moduleText(finding['severity']);
    final location = finding['location'] is Map
        ? moduleMap(finding['location'])
        : null;
    final manuscript = finding['manuscript'] is Map
        ? moduleMap(finding['manuscript'])
        : null;
    final claim = finding['claim'] is Map
        ? moduleMap(finding['claim'])
        : null;
    final recorded = moduleListOfMaps(finding['recorded']);
    final sourceIds = jsonListOfText(finding['source_ids']);
    final locationText = location == null
        ? null
        : '${moduleText(location['section']) == 'draft' ? '草稿' : '大纲'}'
              '第 ${moduleInt(location['paragraph']) + 1} 段 · '
              '字符 ${moduleInt(location['char_start'])}–${moduleInt(location['char_end'])}';
    final claimText = _claimText(claim);
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '${_findingTypeLabels[type] ?? type} · '
                    '${_findingStatusLabels[status] ?? status}',
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                StatusBadge(
                  label: _severityLabels[severity] ?? severity,
                  tone: _severityTone(severity),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              moduleText(finding['message']),
              style: theme.textTheme.bodyMedium,
            ),
            _Muted('为什么不确定：${moduleText(finding['why_uncertain'])}'),
            if (locationText != null && manuscript != null)
              _Muted(
                '稿件《${moduleText(manuscript['title'], '未命名')}》'
                'v${moduleInt(manuscript['version_no'])} · $locationText',
              ),
            if (location != null)
              _Muted('原文：${moduleText(location['sentence'])}'),
            if (claimText != null) _Muted('稿件值：$claimText'),
            if (recorded.isNotEmpty)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: Text(
                  '已登记记录（${recorded.length}）',
                  style: theme.textTheme.bodySmall,
                ),
                children: [
                  for (final item in recorded)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: _Muted(
                        '${moduleText(item['run_title'], moduleText(item['run_id']))}'
                        ' · ${moduleText(item['metric_name'])}'
                        '${moduleText(item['metric_unit']).isEmpty ? '' : '（${moduleText(item['metric_unit'])}）'}'
                        ' = ${_formatValue(item['value'])} · '
                        '随机种子 ${moduleInt(item['seed'])}',
                      ),
                    ),
                ],
              ),
            if (sourceIds.isNotEmpty)
              _Muted(
                moduleText(finding['category']) == 'citation'
                    ? '被引论文：${sourceIds.map((id) => id.length > 8 ? id.substring(0, 8) : id).join('、')}'
                    : '来源：${sourceIds.join('、')}',
              ),
          ],
        ),
      ),
    );
  }

  String? _claimText(Map<String, dynamic>? claim) {
    if (claim == null) return null;
    final kind = moduleText(claim['kind']);
    if (kind == 'metric' || kind == 'sample_size') {
      final name = kind == 'sample_size'
          ? '样本量'
          : moduleText(claim['metric_name'], '指标');
      return '$name = ${_formatValue(claim['value'])}${moduleText(claim['metric_unit'])}';
    }
    final label = switch (kind) {
      'table_ref' => '表格',
      'figure_ref' => '图',
      _ => kind,
    };
    return '$label ${_formatValue(claim['value'])}';
  }

  String _formatValue(dynamic value) {
    if (value == null) return '—';
    final number = value is num ? value.toDouble() : double.tryParse('$value');
    if (number == null) return '—';
    return number == number.roundToDouble()
        ? number.toStringAsFixed(0)
        : number.toString();
  }

  Widget _candidateSection(BuildContext context) {
    final theme = Theme.of(context);
    final selectable = _selectable;
    final allowed = widget.canWrite && widget.canRun;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                '跨论文矛盾候选（模型）',
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
            const StatusBadge(label: '仅候选'),
          ],
        ),
        _Muted(
          '选择 2–10 篇已解析论文。每条候选的引文由服务端逐字核对，无法核对的会被丢弃并计数；'
          '候选一律标“待人工确认”，不得当成事实。',
        ),
        const SizedBox(height: 8),
        if (!widget.canWrite)
          const ModuleNotice(
            message: '只读成员可以查看发现，但不能调用模型候选。',
            icon: Icons.visibility_outlined,
          )
        else if (!widget.canRun)
          const ModuleNotice(
            message: '你的角色或项目状态不允许请求模型候选（需要运行权且项目未归档）。',
            icon: Icons.lock_outline,
          )
        else if (_papersLoading)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 10),
            child: LinearProgressIndicator(minHeight: 2),
          )
        else if (_papersError != null)
          ErrorView(error: _papersError!, onRetry: _loadPapers)
        else if (selectable.length < 2)
          const EmptyView(
            message: '至少需要 2 篇已解析论文才能提出候选。',
            icon: Icons.science_outlined,
          )
        else ...[
          Panel(
            title: '选择论文（已选 ${_selected.length}/${selectable.length}）',
            child: Column(
              children: [
                for (final paper in selectable)
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    value: _selected.contains(moduleText(paper['id'])),
                    onChanged: _candidateBusy
                        ? null
                        : (_) => _togglePaper(moduleText(paper['id'])),
                    title: Text(
                      moduleText(
                        paper['title'],
                        moduleText(paper['id']).length > 8
                            ? moduleText(paper['id']).substring(0, 8)
                            : moduleText(paper['id']),
                      ),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              FilledButton(
                onPressed:
                    _candidateBusy ||
                        _selected.length < 2 ||
                        _selected.length > 10 ||
                        !allowed
                    ? null
                    : _propose,
                child: Text(
                  _candidateBusy ? '正在请求模型…' : '提出矛盾候选',
                ),
              ),
              const SizedBox(width: 12),
              const Expanded(child: _Muted('最多选择 10 篇；模型不会收到客户端文本。')),
            ],
          ),
          if (_candidateError != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: ErrorView(
                error: _candidateError!,
                onRetry: _selected.length >= 2 ? _propose : null,
              ),
            ),
          if (_candidateResult != null)
            _candidateResultView(context, _candidateResult!),
        ],
      ],
    );
  }

  Widget _candidateResultView(
    BuildContext context,
    Map<String, dynamic> result,
  ) {
    final theme = Theme.of(context);
    final candidates = moduleListOfMaps(result['candidates']);
    final status = moduleText(result['status']);
    if (status == 'empty' || candidates.isEmpty) {
      final reason = moduleText(result['empty_reason']);
      final message = switch (reason) {
        'not_enough_parsed_papers' => '所选的论文还没有足够的已解析文本。',
        'no_text' => '所选论文没有可用的原文。',
        _ => '模型没有给出可核对引文的候选。',
      };
      return Padding(
        padding: const EdgeInsets.only(top: 10),
        child: Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: theme.colorScheme.surfaceContainerLow,
            borderRadius: BorderRadius.circular(10),
          ),
          child: _Muted(message),
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 10),
        for (final candidate in candidates)
          Card(
            margin: const EdgeInsets.only(bottom: 8),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          moduleText(candidate['topic']),
                          style: theme.textTheme.bodyMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      const StatusBadge(label: '待人工确认'),
                    ],
                  ),
                  for (final label in const ['claim_a', 'claim_b'])
                    if (candidate[label] is Map)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            _Muted(
                              '${moduleText(moduleMap(candidate[label])['paper_title'], '（标题未知）')}'
                              ' · 第 ${moduleInt(moduleMap(candidate[label])['page_no'])} 页',
                            ),
                            Text(
                              '“${moduleText(moduleMap(candidate[label])['quote'])}”',
                              style: theme.textTheme.bodySmall,
                            ),
                          ],
                        ),
                      ),
                  _Muted('为什么不确定：${moduleText(candidate['why_uncertain'])}'),
                ],
              ),
            ),
          ),
        _Muted(
          '已丢弃无法核对的引文 ${moduleInt(result['dropped_quotes'])} 条，'
          '候选 ${moduleInt(result['dropped_candidates'])} 条。'
          '${moduleBool(result['truncated']) ? ' 结果已按上限截断。' : ''}',
        ),
      ],
    );
  }
}

List<String> jsonListOfText(dynamic value) => [
  for (final item in jsonList(value)) moduleText(item),
];

// ---------------------------------------------------------------------------
// CitationNetworkPanel + CitationFlow
// ---------------------------------------------------------------------------

class _CitationNetworkTab extends StatefulWidget {
  const _CitationNetworkTab({required this.projectId, required this.canRun});

  final String projectId;
  final bool canRun;

  @override
  State<_CitationNetworkTab> createState() => _CitationNetworkTabState();
}

class _CitationNetworkTabState extends State<_CitationNetworkTab> {
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _papers = const [];
  String? _selectedPaperId;

  bool _busy = false;
  Object? _networkError;
  Map<String, dynamic>? _network;
  String _yearFilter = 'all';

  @override
  void initState() {
    super.initState();
    _loadPapers();
  }

  Future<void> _loadPapers() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get('/projects/${widget.projectId}/papers?offset=0&limit=200'),
      );
      if (!mounted) return;
      setState(() {
        _papers = moduleListOfMaps(moduleMap(payload)['items']);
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

  Map<String, dynamic>? get _selectedPaper {
    final id = _selectedPaperId;
    if (id == null) return null;
    for (final paper in _papers) {
      if (moduleText(paper['id']) == id) return paper;
    }
    return null;
  }

  bool get _hasPublicId {
    final paper = _selectedPaper;
    if (paper == null) return false;
    return moduleText(paper['doi']).isNotEmpty ||
        moduleText(paper['arxiv_id']).isNotEmpty;
  }

  Future<void> _loadNetwork() async {
    final paper = _selectedPaper;
    if (paper == null || !_hasPublicId || _busy) return;
    setState(() {
      _busy = true;
      _networkError = null;
      _network = null;
      _yearFilter = 'all';
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.post(
          '/projects/${widget.projectId}/papers/${moduleText(paper['id'])}'
          '/citation-network',
        ),
      );
      if (!mounted) return;
      setState(() => _network = moduleMap(payload));
    } catch (error) {
      if (!mounted) return;
      setState(() => _networkError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在加载文献…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _loadPapers)],
      );
    }
    final paper = _selectedPaper;
    final network = _network;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Text(
          '引文网络',
          style: theme.textTheme.titleLarge?.copyWith(
            fontWeight: FontWeight.w800,
          ),
        ),
        _Muted('使用文献的公开 DOI 或 arXiv ID，查询 OpenAlex 的一跳引用关系。'),
        const SizedBox(height: 10),
        if (_papers.isEmpty)
          const EmptyView(
            message: '项目里还没有文献。',
            icon: Icons.menu_book_outlined,
          )
        else ...[
          DropdownButtonFormField<String>(
            initialValue: _selectedPaperId,
            isExpanded: true,
            decoration: const InputDecoration(labelText: '选择文献'),
            items: [
              for (final item in _papers)
                DropdownMenuItem(
                  value: moduleText(item['id']),
                  child: Text(
                    moduleText(item['title'], '（标题未知）'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _selectedPaperId = value;
                    _network = null;
                    _networkError = null;
                    _yearFilter = 'all';
                  }),
          ),
          const SizedBox(height: 8),
          if (!widget.canRun)
            const ModuleNotice(
              message: '你的角色或项目状态不允许发起引文查询（需要运行权且项目未归档）。',
              icon: Icons.lock_outline,
            )
          else if (paper != null && !_hasPublicId)
            const ModuleNotice(
              message: '该文献没有公开 DOI 或 arXiv ID，无法查询引文网络。',
              icon: Icons.link_off,
            )
          else if (paper != null)
            Row(
              children: [
                FilledButton(
                  onPressed: _busy ? null : _loadNetwork,
                  child: Text(_busy ? '正在查询 OpenAlex…' : '查询引文网络'),
                ),
              ],
            ),
          if (_busy)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 10),
              child: LinearProgressIndicator(minHeight: 2),
            ),
          if (_networkError != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: ErrorView(error: _networkError!, onRetry: _loadNetwork),
            ),
          if (network != null && network['root'] is! Map)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: _Muted(
                moduleText(network['message'], 'OpenAlex 未返回可核对的中心文献。'),
              ),
            ),
          if (network != null && network['root'] is Map)
            _networkView(context, network),
        ],
      ],
    );
  }

  Widget _networkView(BuildContext context, Map<String, dynamic> network) {
    final root = moduleMap(network['root']);
    final rootId = moduleText(root['id']);
    final allNodes = moduleListOfMaps(network['nodes']);
    final allEdges = moduleListOfMaps(network['edges']);
    final filtered = _yearFilter != 'all';
    final nodes = [
      for (final node in allNodes)
        if (!filtered ||
            moduleText(node['id']) == rootId ||
            _yearKey(node) == _yearFilter)
          node,
    ];
    final byId = {for (final node in nodes) moduleText(node['id']): node};
    final edges = [
      for (final edge in allEdges)
        if (moduleText(edge['source']) == 'openalex' &&
            byId.containsKey(moduleText(edge['from'])) &&
            byId.containsKey(moduleText(edge['to'])))
          edge,
    ];
    final references = <Map<String, dynamic>>[];
    final citations = <Map<String, dynamic>>[];
    for (final edge in edges) {
      if (moduleText(edge['from']) == rootId) {
        final node = byId[moduleText(edge['to'])];
        if (node != null) references.add(node);
      }
      if (moduleText(edge['to']) == rootId) {
        final node = byId[moduleText(edge['from'])];
        if (node != null) citations.add(node);
      }
    }
    final years = <String>{};
    for (final node in allNodes) {
      if (moduleText(node['id']) == rootId) continue;
      years.add(_yearKey(node));
    }
    final sortedYears = years.toList()
      ..sort((a, b) {
        if (a == 'unknown') return 1;
        if (b == 'unknown') return -1;
        return (int.tryParse(b) ?? 0).compareTo(int.tryParse(a) ?? 0);
      });
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 10),
        _Muted(
          '本次查询覆盖中心文献的一跳引用。中心文献：'
          '${moduleText(root['title'], moduleText(root['id']))}'
          '${moduleText(root['doi']).isEmpty ? '' : ' · DOI ${moduleText(root['doi'])}'}',
        ),
        if (sortedYears.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: DropdownButtonFormField<String>(
              initialValue: _yearFilter,
              decoration: const InputDecoration(labelText: '发表年份'),
              items: [
                const DropdownMenuItem(value: 'all', child: Text('全部年份')),
                for (final year in sortedYears)
                  DropdownMenuItem(
                    value: year,
                    child: Text(year == 'unknown' ? '年份未知' : '$year 年'),
                  ),
              ],
              onChanged: (value) =>
                  setState(() => _yearFilter = value ?? 'all'),
            ),
          ),
        if (edges.isNotEmpty) ...[
          const SizedBox(height: 10),
          _CitationGraph(
            root: root,
            references: references,
            citations: citations,
          ),
          const _CitationLegend(),
          if (nodes.length > 1) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                for (final node in nodes)
                  if (moduleText(node['id']) != rootId)
                    ActionChip(
                      label: Text(
                        truncate(
                          moduleText(node['title'], moduleText(node['id'])),
                          24,
                        ),
                      ),
                      onPressed: () => _showNodeDialog(context, node),
                    ),
              ],
            ),
          ],
        ],
        _directionSection(
          context,
          '本文引用 →',
          references,
          network['references'] is Map
              ? moduleMap(network['references'])
              : null,
          moduleInt(network['limit']),
          filtered,
        ),
        _directionSection(
          context,
          '← 引用本文',
          citations,
          network['citations'] is Map
              ? moduleMap(network['citations'])
              : null,
          moduleInt(network['limit']),
          filtered,
        ),
      ],
    );
  }

  String _yearKey(Map<String, dynamic> node) {
    final year = optionalInt(node['year']);
    return year == null ? 'unknown' : '$year';
  }

  Widget _directionSection(
    BuildContext context,
    String title,
    List<Map<String, dynamic>> rows,
    Map<String, dynamic>? coverage,
    int limit,
    bool filtered,
  ) {
    final theme = Theme.of(context);
    final byYear = <String, List<Map<String, dynamic>>>{};
    for (final row in rows) {
      byYear.putIfAbsent(_yearKey(row), () => []).add(row);
    }
    final yearKeys = byYear.keys.toList()
      ..sort((a, b) {
        if (a == 'unknown') return 1;
        if (b == 'unknown') return -1;
        return (int.tryParse(b) ?? 0).compareTo(int.tryParse(a) ?? 0);
      });
    final status = moduleText(coverage?['status']);
    final count = moduleInt(coverage?['count']);
    final total = optionalInt(coverage?['total']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 16, bottom: 4),
          child: Text(
            title,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
        if (coverage != null)
          _Muted(
            '返回 $count 条'
            '${total != null ? ' / OpenAlex $total 条' : ''}'
            '${moduleBool(coverage['truncated']) ? ' · 本次查看窗口最多 $limit 条' : ''}'
            '${filtered ? ' · 所选年份 ${rows.length} 条' : ''}',
          ),
        if (coverage != null && status != 'ok')
          _Muted(moduleText(coverage['message'], 'OpenAlex 暂未返回该方向的完整数据。')),
        if (coverage != null && status == 'ok' && count == 0)
          const _Muted('OpenAlex 在本次查询中未返回该方向的引用。'),
        for (final year in yearKeys)
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            initiallyExpanded: filtered,
            title: Text(
              year == 'unknown' ? '年份未知（${byYear[year]!.length}）' : '$year 年（${byYear[year]!.length}）',
              style: theme.textTheme.bodyMedium,
            ),
            children: [
              for (final row in byYear[year]!)
                ListTile(
                  dense: true,
                  title: Text(
                    moduleText(row['title'], moduleText(row['id'])),
                  ),
                  subtitle: _Muted(
                    [
                      'OpenAlex',
                      if (moduleText(row['doi']).isNotEmpty)
                        'DOI ${moduleText(row['doi'])}',
                    ].join(' · '),
                  ),
                  onTap: () => _showNodeDialog(context, row),
                ),
            ],
          ),
      ],
    );
  }

  void _showNodeDialog(BuildContext context, Map<String, dynamic> node) {
    showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(moduleText(node['title'], moduleText(node['id']))),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _Muted(
              '${optionalInt(node['year']) == null ? '年份未知' : '${node['year']} 年'}'
              '${moduleText(node['doi']).isEmpty ? '' : ' · DOI ${moduleText(node['doi'])}'}',
            ),
            const SizedBox(height: 4),
            SelectableText(moduleText(node['url'])),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('关闭'),
          ),
        ],
      ),
    );
  }
}

class _CitationLegend extends StatelessWidget {
  const _CitationLegend();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Wrap(
        spacing: 12,
        runSpacing: 4,
        children: [
          _legendEntry(theme, const Color(0xFF62C9CF), '引用本文 → 中心'),
          _legendEntry(theme, const Color(0xFFE7B874), '中心 → 本文引用'),
          _Muted('实线 · OpenAlex 已核对的引用关系'),
        ],
      ),
    );
  }

  Widget _legendEntry(ThemeData theme, Color color, String label) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 12,
          height: 3,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(2),
          ),
        ),
        const SizedBox(width: 5),
        Text(label, style: theme.textTheme.bodySmall),
      ],
    );
  }
}

class _CitationGraph extends StatelessWidget {
  const _CitationGraph({
    required this.root,
    required this.references,
    required this.citations,
  });

  final Map<String, dynamic> root;
  final List<Map<String, dynamic>> references;
  final List<Map<String, dynamic>> citations;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final count = math.max(references.length, citations.length);
    final height = math.max(360.0, count * 52.0 + 120.0);
    return SizedBox(
      height: height,
      width: double.infinity,
      child: CustomPaint(
        painter: _CitationGraphPainter(
          root: root,
          references: references,
          citations: citations,
          incomingColor: const Color(0xFF62C9CF),
          outgoingColor: const Color(0xFFE7B874),
          centerColor: theme.colorScheme.primaryContainer,
          centerTextColor: theme.colorScheme.onPrimaryContainer,
          nodeColor: theme.colorScheme.surfaceContainerHighest,
          nodeTextColor: theme.colorScheme.onSurface,
          borderColor: theme.colorScheme.outlineVariant,
          lineColor: theme.colorScheme.outline,
        ),
      ),
    );
  }
}

class _CitationGraphPainter extends CustomPainter {
  _CitationGraphPainter({
    required this.root,
    required this.references,
    required this.citations,
    required this.incomingColor,
    required this.outgoingColor,
    required this.centerColor,
    required this.centerTextColor,
    required this.nodeColor,
    required this.nodeTextColor,
    required this.borderColor,
    required this.lineColor,
  });

  final Map<String, dynamic> root;
  final List<Map<String, dynamic>> references;
  final List<Map<String, dynamic>> citations;
  final Color incomingColor;
  final Color outgoingColor;
  final Color centerColor;
  final Color centerTextColor;
  final Color nodeColor;
  final Color nodeTextColor;
  final Color borderColor;
  final Color lineColor;

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final leftPositions = _positions(size, citations.length, true);
    final rightPositions = _positions(size, references.length, false);
    final linePaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.6;

    for (var index = 0; index < citations.length; index++) {
      linePaint.color = incomingColor;
      canvas.drawLine(leftPositions[index], center, linePaint);
      _arrow(canvas, leftPositions[index], center, incomingColor);
    }
    for (var index = 0; index < references.length; index++) {
      linePaint.color = outgoingColor;
      canvas.drawLine(center, rightPositions[index], linePaint);
      _arrow(canvas, center, rightPositions[index], outgoingColor);
    }

    _node(canvas, center, 30, centerColor, centerTextColor, root, 118);
    for (var index = 0; index < citations.length; index++) {
      _node(
        canvas,
        leftPositions[index],
        21,
        nodeColor,
        nodeTextColor,
        citations[index],
        104,
      );
    }
    for (var index = 0; index < references.length; index++) {
      _node(
        canvas,
        rightPositions[index],
        21,
        nodeColor,
        nodeTextColor,
        references[index],
        104,
      );
    }
  }

  List<Offset> _positions(Size size, int count, bool leftSide) {
    if (count == 0) return const [];
    final x = leftSide ? 78.0 : size.width - 78.0;
    final top = 66.0;
    final bottom = size.height - 66.0;
    return [
      for (var index = 0; index < count; index++)
        Offset(
          x,
          count == 1
              ? size.height / 2
              : top + (bottom - top) * index / (count - 1),
        ),
    ];
  }

  void _node(
    Canvas canvas,
    Offset center,
    double radius,
    Color fill,
    Color textColor,
    Map<String, dynamic> node,
    double labelWidth,
  ) {
    final circle = Paint()..color = fill;
    final border = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2
      ..color = borderColor;
    canvas.drawCircle(center, radius, circle);
    canvas.drawCircle(center, radius, border);
    final label = moduleText(node['title'], moduleText(node['id']));
    final painter = TextPainter(
      text: TextSpan(
        text: label,
        style: TextStyle(color: textColor, fontSize: 10, height: 1.2),
      ),
      maxLines: 2,
      textAlign: TextAlign.center,
      textDirection: TextDirection.ltr,
      ellipsis: '…',
    )..layout(maxWidth: labelWidth);
    painter.paint(
      canvas,
      Offset(center.dx - painter.width / 2, center.dy + radius + 5),
    );
  }

  void _arrow(Canvas canvas, Offset from, Offset to, Color color) {
    final angle = math.atan2(to.dy - from.dy, to.dx - from.dx);
    const length = 9.0;
    const spread = 0.42;
    final p1 = Offset(
      to.dx - length * math.cos(angle - spread),
      to.dy - length * math.sin(angle - spread),
    );
    final p2 = Offset(
      to.dx - length * math.cos(angle + spread),
      to.dy - length * math.sin(angle + spread),
    );
    final path = Path()
      ..moveTo(to.dx, to.dy)
      ..lineTo(p1.dx, p1.dy)
      ..lineTo(p2.dx, p2.dy)
      ..close();
    canvas.drawPath(path, Paint()..color = color);
  }

  @override
  bool shouldRepaint(covariant _CitationGraphPainter oldDelegate) =>
      oldDelegate.references != references ||
      oldDelegate.citations != citations ||
      oldDelegate.root != root;
}

// ---------------------------------------------------------------------------
// RelatedResearchPanel
// ---------------------------------------------------------------------------

class _RelatedResearchTab extends StatefulWidget {
  const _RelatedResearchTab({required this.projectId, required this.canRun});

  final String projectId;
  final bool canRun;

  @override
  State<_RelatedResearchTab> createState() => _RelatedResearchTabState();
}

class _RelatedResearchTabState extends State<_RelatedResearchTab> {
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _papers = const [];
  String? _selectedPaperId;

  bool _busy = false;
  Object? _lookupError;
  Map<String, dynamic>? _data;

  @override
  void initState() {
    super.initState();
    _loadPapers();
  }

  Future<void> _loadPapers() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get('/projects/${widget.projectId}/papers?offset=0&limit=200'),
      );
      if (!mounted) return;
      setState(() {
        _papers = moduleListOfMaps(moduleMap(payload)['items']);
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

  Map<String, dynamic>? get _selectedPaper {
    final id = _selectedPaperId;
    if (id == null) return null;
    for (final paper in _papers) {
      if (moduleText(paper['id']) == id) return paper;
    }
    return null;
  }

  bool _hasPublicId(Map<String, dynamic> paper) {
    if (moduleText(paper['doi']).isNotEmpty) return true;
    final links = moduleMap(paper['source_links']);
    if (moduleText(links['openalex_id']).isNotEmpty) return true;
    return _openAlexUrlPattern.hasMatch(moduleText(links['landing_url']));
  }

  Future<void> _loadRelated() async {
    final paper = _selectedPaper;
    if (paper == null || !_hasPublicId(paper) || _busy) return;
    setState(() {
      _busy = true;
      _lookupError = null;
      _data = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _withSession(
        context,
        () => api.get(
          '/projects/${widget.projectId}/papers/${moduleText(paper['id'])}'
          '/related-research',
        ),
      );
      if (!mounted) return;
      setState(() => _data = moduleMap(payload));
    } catch (error) {
      if (!mounted) return;
      setState(() => _lookupError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) return const LoadingView(label: '正在加载文献…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _loadPapers)],
      );
    }
    final paper = _selectedPaper;
    final data = _data;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        Text(
          '相关研究',
          style: theme.textTheme.titleLarge?.copyWith(
            fontWeight: FontWeight.w800,
          ),
        ),
        _Muted('按 OpenAlex 作者、主题和参考文献推荐；使用公开 DOI 或 OpenAlex ID。'),
        const SizedBox(height: 10),
        if (_papers.isEmpty)
          const EmptyView(
            message: '项目里还没有文献。',
            icon: Icons.menu_book_outlined,
          )
        else ...[
          DropdownButtonFormField<String>(
            initialValue: _selectedPaperId,
            isExpanded: true,
            decoration: const InputDecoration(labelText: '选择文献'),
            items: [
              for (final item in _papers)
                DropdownMenuItem(
                  value: moduleText(item['id']),
                  child: Text(
                    moduleText(item['title'], '（标题未知）'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _selectedPaperId = value;
                    _data = null;
                    _lookupError = null;
                  }),
          ),
          const SizedBox(height: 8),
          if (!widget.canRun)
            const ModuleNotice(
              message: '你的角色或项目状态不允许发起检索（需要运行权且项目未归档）。',
              icon: Icons.lock_outline,
            )
          else if (paper != null && !_hasPublicId(paper))
            const ModuleNotice(
              message: '填写公开 DOI 或 OpenAlex ID 后可查找相关研究。',
              icon: Icons.link_off,
            )
          else if (paper != null)
            Row(
              children: [
                FilledButton(
                  onPressed: _busy ? null : _loadRelated,
                  child: Text(_busy ? '正在查找相关研究…' : '查找相关研究'),
                ),
              ],
            ),
          if (_busy)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 10),
              child: LinearProgressIndicator(minHeight: 2),
            ),
          if (_lookupError != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: ErrorView(error: _lookupError!, onRetry: _loadRelated),
            ),
          if (data != null && data['root'] is! Map)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: _Muted(
                moduleText(data['message'], 'OpenAlex 未返回可核对的中心文献。'),
              ),
            ),
          if (data != null && data['root'] is Map)
            _relatedView(context, data),
        ],
      ],
    );
  }

  Widget _relatedView(BuildContext context, Map<String, dynamic> data) {
    final root = moduleMap(data['root']);
    final topic = root['topic'] is Map ? moduleMap(root['topic']) : null;
    final items = moduleListOfMaps(data['items']);
    final buckets = moduleListOfMaps(data['buckets']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 10),
        _Muted(
          '本次查询基于 OpenAlex 公开元数据。中心文献：'
          '${moduleText(root['title'], moduleText(root['id']))}'
          '${moduleText(root['doi']).isEmpty ? '' : ' · DOI ${moduleText(root['doi'])}'}',
        ),
        if (topic != null && moduleText(topic['name']).isNotEmpty)
          _Muted('主题：${moduleText(topic['name'])}'),
        const SizedBox(height: 4),
        SelectableText(moduleText(root['url'])),
        if (items.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: _Muted('OpenAlex 未返回可展示的相关研究。'),
          ),
        for (final bucket in buckets)
          _bucketCard(context, bucket, moduleInt(data['limit'])),
      ],
    );
  }

  Widget _bucketCard(
    BuildContext context,
    Map<String, dynamic> bucket,
    int limit,
  ) {
    final theme = Theme.of(context);
    final status = moduleText(bucket['status']);
    final items = moduleListOfMaps(bucket['items']);
    return Card(
      margin: const EdgeInsets.only(top: 10),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              moduleText(bucket['label']),
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            _Muted(
              '返回 ${moduleInt(bucket['count'])} 条'
              '${optionalInt(bucket['total']) != null ? ' / OpenAlex ${bucket['total']} 条' : ''}'
              '${moduleBool(bucket['truncated']) ? ' · 本次查看窗口最多 $limit 条' : ''}',
            ),
            if (status != 'ok' && status != 'empty')
              _Muted(
                moduleText(bucket['message'], 'OpenAlex 暂未返回该组的完整数据。'),
              ),
            if (status == 'empty')
              _Muted(
                moduleText(bucket['message'], 'OpenAlex 未返回该组所需的公开标识。'),
              ),
            if (status == 'ok' && moduleInt(bucket['count']) == 0)
              const _Muted('OpenAlex 在本次查询中未返回该组候选。'),
            for (final item in items)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      moduleText(item['title'], moduleText(item['openalex_id'])),
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    _Muted(
                      [
                        jsonList(item['authors'])
                            .map((author) => author.toString())
                            .join('，'),
                        optionalInt(item['year']) == null
                            ? '年份未知'
                            : '${item['year']}',
                        moduleText(item['venue'], '期刊/会议未知'),
                      ].where((part) => part.isNotEmpty).join(' · '),
                    ),
                    if (jsonList(item['reasons']).isNotEmpty)
                      _Muted(
                        jsonList(item['reasons'])
                            .map((reason) => reason.toString())
                            .join(' · '),
                      ),
                    _Muted(
                      [
                        'OpenAlex',
                        if (moduleText(item['doi']).isNotEmpty)
                          'DOI ${moduleText(item['doi'])}',
                      ].join(' · '),
                    ),
                    SelectableText(
                      moduleText(item['url']),
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}
