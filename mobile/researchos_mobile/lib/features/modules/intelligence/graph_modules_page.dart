import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Group of the Web project page's graph / insight panels.
///
/// Every tab reads the same `/api/v1` endpoints as its Web counterpart, and
/// nothing on screen is invented: node graphs are laid out client-side from the
/// real payload, charts are drawn from real counts, and a missing value is shown
/// as the server's empty/error state.
///
/// Covered Web components: BrainGraph, BrainStarMap, ResearchDna,
/// DigitalTwinPanel, IdeaGalaxy, MindmapPanel, DebatePanel, AnalysisPanel.
class GraphModulesPage extends StatelessWidget {
  const GraphModulesPage({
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
    final write = canWrite && project.active;
    final run = workspace.canRun && project.active;
    return ModuleGroupScaffold(
      title: '图谱与思维工具',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: '科研图谱',
          child: _BrainGraphTab(project: project, canRun: run),
        ),
        ModuleTab(
          label: '研究 DNA',
          child: _ResearchDnaTab(project: project, canWrite: write),
        ),
        ModuleTab(
          label: '数字孪生',
          child: _DigitalTwinTab(project: project),
        ),
        ModuleTab(
          label: '灵感星系',
          child: _IdeaGalaxyTab(project: project),
        ),
        ModuleTab(
          label: '结构导图',
          child: _MindmapTab(project: project),
        ),
        ModuleTab(
          label: '研究辩论',
          child: _DebateTab(project: project, canRun: run),
        ),
        ModuleTab(
          label: '文献分析',
          child: _AnalysisTab(
            project: project,
            canWrite: write,
            canRun: run,
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

const _objectTypeLabels = <String, String>{
  'paper': '论文',
  'research_question': '研究问题',
  'research_hypothesis': '研究假设',
  'research_plan_version': '研究方案版本',
  'note': '笔记',
  'decision': '决策',
  'meeting': '会议',
  'experiment_run': '实验运行',
  'experiment_input_version': '实验输入版本',
  'literature_matrix_cell': '文献矩阵单元格',
  'manuscript_version': '稿件版本',
  'project': '项目',
  'paper_block': '原文块',
};

const _brainDroppedReasonLabels = <String, String>{
  'missing_target': '目标已删除或不属于本项目',
  'unsupported_entity_type': '节点类型不在词表中',
  'invalid_reference': '引用格式无效',
};

const _nodeTypeLabels = <String, String>{
  'paper': '论文',
  'author': '作者',
  'direction': '方向',
  'method': '方法',
  'experiment': '实验',
  'dataset': '数据集',
  'note': '笔记',
  'decision': '决策',
  'meeting': '会议',
  'question': '问题',
  'hypothesis': '假设',
  'technique': '技术',
  'draft': '草稿',
  'problem': '问题',
  'technology': '技术',
};

const _nodeTypeColors = <String, Color>{
  'paper': Color(0xFF62C9CF),
  'author': Color(0xFFD49A6A),
  'direction': Color(0xFF7FBF9A),
  'method': Color(0xFFB18CF2),
  'experiment': Color(0xFFE7B874),
  'dataset': Color(0xFF7FC97F),
  'note': Color(0xFFE49A9A),
  'decision': Color(0xFFD6C36A),
  'meeting': Color(0xFF8FB3E8),
  'question': Color(0xFF6EE7D2),
  'hypothesis': Color(0xFFF0A6CA),
  'technique': Color(0xFFA0A8B8),
  'draft': Color(0xFFC9A3FF),
  'problem': Color(0xFF8FB3E8),
  'technology': Color(0xFF7FC97F),
};

Color _nodeColor(String type) =>
    _nodeTypeColors[type] ?? const Color(0xFF9AA5BD);

String _typeLabel(String type) => _nodeTypeLabels[type] ?? type;

String _objectLabel(String type) => _objectTypeLabels[type] ?? type;

List<Map<String, dynamic>> _list(dynamic value) => moduleListOfMaps(value);

Map<String, dynamic> _map(dynamic value) => moduleMap(value);

String _s(dynamic value, [String fallback = '']) => moduleText(value, fallback);

int _i(dynamic value, [int fallback = 0]) => moduleInt(value, fallback);

int? _ni(dynamic value) => optionalInt(value);

bool _b(dynamic value, [bool fallback = false]) => moduleBool(value, fallback);

String _percentText(int? percent) =>
    percent == null ? '不计占比' : '$percent%';

String _windowBasis(String basis) => switch (basis) {
  'current_pdfs' => '当前 PDF',
  'current_manuscripts' => '当前稿件与近 90 天版本',
  'last_90_days' => '近 90 天',
  _ => basis,
};

// ---------------------------------------------------------------------------
// BRAIN-01/03/04/05: BrainGraph + BrainStarMap (same read-only endpoint)
// ---------------------------------------------------------------------------

class _BrainGraphTab extends StatelessWidget {
  const _BrainGraphTab({required this.project, required this.canRun});

  final Project project;
  final bool canRun;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在加载科研图谱…',
      load: () async {
        final state = AppScope.read(context);
        try {
          return _map(
            await state.api.get('/projects/${project.id}/brain-graph'),
          );
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, data, reload) => _BrainGraphBody(
        project: project,
        canRun: canRun,
        base: data,
        reload: reload,
      ),
    );
  }
}

class _BrainGraphBody extends StatefulWidget {
  const _BrainGraphBody({
    required this.project,
    required this.canRun,
    required this.base,
    required this.reload,
  });

  final Project project;
  final bool canRun;
  final Map<String, dynamic> base;
  final Future<void> Function() reload;

  @override
  State<_BrainGraphBody> createState() => _BrainGraphBodyState();
}

class _BrainGraphBodyState extends State<_BrainGraphBody> {
  static const _typeOrder = <String>[
    'paper',
    'author',
    'direction',
    'method',
    'experiment',
    'dataset',
    'note',
    'decision',
    'meeting',
    'question',
    'hypothesis',
    'technique',
    'draft',
  ];

  final _search = TextEditingController();
  Map<String, dynamic>? _searchResults;
  Map<String, dynamic>? _expanded;
  String? _selected;
  bool _searching = false;
  bool _expanding = false;
  bool _table = false;
  int _depth = 1;
  Object? _searchError;
  Object? _expandError;

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Map<String, dynamic> get _view =>
      _expanded ?? _searchResults ?? widget.base;

  Future<void> _runSearch() async {
    final query = _search.text.trim();
    if (query.isEmpty) {
      setState(() {
        _searchResults = null;
        _searchError = null;
      });
      return;
    }
    if (!widget.canRun) return;
    setState(() {
      _searching = true;
      _searchError = null;
    });
    try {
      final data = _map(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/brain-graph/search'
          '?q=${Uri.encodeQueryComponent(query)}',
        ),
      );
      if (!mounted) return;
      setState(() {
        _searchResults = data;
        _expanded = null;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _searchError = error);
    } finally {
      if (mounted) setState(() => _searching = false);
    }
  }

  Future<void> _expand() async {
    final selected = _selected;
    if (selected == null) return;
    setState(() {
      _expanding = true;
      _expandError = null;
    });
    try {
      final data = _map(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/brain-graph'
          '?node_id=${Uri.encodeQueryComponent(selected)}&depth=$_depth',
        ),
      );
      if (!mounted) return;
      setState(() => _expanded = data);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _expandError = error);
    } finally {
      if (mounted) setState(() => _expanding = false);
    }
  }

  Future<void> _refresh() async {
    _search.clear();
    setState(() {
      _expanded = null;
      _searchResults = null;
      _searchError = null;
      _expandError = null;
      _selected = null;
    });
    await widget.reload();
  }

  Map<String, dynamic>? _findNode(
    List<Map<String, dynamic>> nodes,
    String? id,
  ) {
    if (id == null) return null;
    for (final node in nodes) {
      if (_s(node['id']) == id) return node;
    }
    return null;
  }

  @override
  Widget build(BuildContext context) {
    final view = _view;
    final nodes = _list(view['nodes']);
    final edges = _list(view['edges']);
    final table = _list(view['table']);
    final counts = _map(view['counts']);
    final coverage = _map(view['coverage']);
    final expansion = view['expansion'] == null
        ? null
        : _map(view['expansion']);
    final sourceObjects = _map(coverage['source_objects']);
    final droppedReasons = _map(coverage['dropped_by_reason']);
    final empty = _b(view['empty']) || nodes.isEmpty;
    final selectedNode = _findNode(nodes, _selected);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '科研图谱',
          subtitle: 'BRAIN 图谱 · 3D 星图共用同一份只读节点/关系数据',
          actions: [
            IconButton(
              tooltip: '刷新图谱',
              onPressed: _refresh,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        Panel(
          title: '数据说明',
          child: Text(
            '节点与关系只来自本项目已保存的对象和引用；模型推断、文本相似度与'
            '未持久化的外部引文边不会出现。节点上限 '
            '${_i(coverage['node_cap'], 300)}，关系上限 '
            '${_i(coverage['edge_cap'], 600)}。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '搜索图谱',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _search,
                      enabled: widget.canRun && !_searching,
                      textInputAction: TextInputAction.search,
                      maxLength: 200,
                      onSubmitted: (_) => _runSearch(),
                      decoration: const InputDecoration(
                        labelText: '按节点标题或详情搜索',
                        border: OutlineInputBorder(),
                        counterText: '',
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    onPressed: widget.canRun && !_searching
                        ? _runSearch
                        : null,
                    child: Text(_searching ? '搜索中…' : '搜索'),
                  ),
                ],
              ),
              if (!widget.canRun) ...[
                const SizedBox(height: 8),
                const ModuleNotice(
                  message: '图谱搜索需要“运行”权限，且项目未归档。',
                ),
              ],
              if (_searchResults != null) ...[
                const SizedBox(height: 8),
                Align(
                  alignment: Alignment.centerRight,
                  child: TextButton(
                    onPressed: () {
                      _search.clear();
                      setState(() {
                        _searchResults = null;
                        _searchError = null;
                        _expanded = null;
                      });
                    },
                    child: const Text('清除搜索'),
                  ),
                ),
              ],
            ],
          ),
        ),
        if (_searchError != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _searchError!, onRetry: _runSearch),
        ],
        if (_searchResults != null) ...[
          const SizedBox(height: 12),
          Panel(
            title: '搜索结果',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  _list(_searchResults!['nodes']).isEmpty
                      ? '没有匹配的节点。'
                      : '找到 ${_i(_map(_searchResults!['counts'])['nodes'])} 个匹配节点。',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
                for (final node in _list(_searchResults!['nodes']))
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    leading: CircleAvatar(
                      radius: 6,
                      backgroundColor: _nodeColor(_s(node['type'])),
                    ),
                    title: Text(
                      '${_s(node['type_label'], _typeLabel(_s(node['type'])))}'
                      ' · ${_s(node['title'], '（未命名）')}',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                    onTap: () => setState(() {
                      _selected = _s(node['id']);
                      _table = false;
                    }),
                  ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 12),
        if (empty)
          Panel(
            child: EmptyView(
              message: '这个项目还没有可组成图谱的科研对象。',
              icon: Icons.hub_outlined,
            ),
          )
        else ...[
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              MetricTile(
                label: '节点',
                value: '${_i(counts['nodes'])}',
                icon: Icons.circle_outlined,
              ),
              MetricTile(
                label: '关系',
                value: '${_i(counts['edges'])}',
                icon: Icons.share_outlined,
              ),
              MetricTile(
                label: '表格行',
                value: '${_i(counts['table_rows'])}',
                icon: Icons.table_rows_outlined,
              ),
              MetricTile(
                label: '来源论文',
                value: '${_i(sourceObjects['papers'])}',
                icon: Icons.menu_book_outlined,
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (_i(coverage['dropped_edges']) > 0)
            Text(
              '未建立 ${_i(coverage['dropped_edges'])} 条关系（'
              '${droppedReasons.entries.map((entry) => '${_brainDroppedReasonLabels[entry.key] ?? entry.key} ${entry.value}').join('；')}）',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          if (_b(coverage['truncated'])) ...[
            const SizedBox(height: 6),
            const Align(
              alignment: Alignment.centerLeft,
              child: StatusBadge(label: '已达到显示上限', tone: BadgeTone.warning),
            ),
          ],
          if (expansion != null) ...[
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: Text(
                    '已展开 ${_s(_findNode(nodes, _s(expansion['root']))?['title'], '所选节点')}'
                    ' · 深度 ${_i(expansion['depth'])}'
                    ' · 访问 ${_i(expansion['visited'])} 个节点'
                    '${_b(expansion['truncated']) ? '（已截断）' : ''}',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ),
                TextButton(
                  onPressed: () => setState(() {
                    _expanded = null;
                    _expandError = null;
                  }),
                  child: const Text('返回全图'),
                ),
              ],
            ),
          ],
          if (_expandError != null) ...[
            const SizedBox(height: 8),
            ErrorView(error: _expandError!, onRetry: _expand),
          ],
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            children: [
              ChoiceChip(
                label: const Text('图谱视图'),
                selected: !_table,
                onSelected: (_) => setState(() => _table = false),
              ),
              ChoiceChip(
                label: const Text('列表视图'),
                selected: _table,
                onSelected: (_) => setState(() => _table = true),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              for (final spec in _list(view['node_types']))
                if (nodes.any(
                  (node) => _s(node['type']) == _s(spec['type']),
                ))
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      CircleAvatar(
                        radius: 5,
                        backgroundColor: _nodeColor(_s(spec['type'])),
                      ),
                      const SizedBox(width: 4),
                      Text(
                        _s(spec['label'], _typeLabel(_s(spec['type']))),
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ],
                  ),
              Text(
                '关系：${_list(view['relation_types']).map((item) => _s(item['label'], _s(item['relation']))).join(' / ')}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (_table)
            _BrainTable(
              rows: table,
              onSelect: (nodeId) => setState(() {
                _selected = nodeId;
                _table = false;
              }),
            )
          else
            _GraphCanvas(
              nodes: nodes,
              edges: edges,
              selectedId: _selected,
              onSelect: (nodeId) => setState(() => _selected = nodeId),
              typeOrder: _typeOrder,
              idOf: (node) => _s(node['id']),
              typeOf: (node) => _s(node['type']),
              titleOf: (node) => _s(node['title'], '（未命名）'),
              typeLabelOf: (node) => _s(
                node['type_label'],
                _typeLabel(_s(node['type'])),
              ),
              colorOf: (node) => _nodeColor(_s(node['type'])),
              edgeLabelOf: (edge) => _s(edge['relation']),
            ),
          if (!_table && nodes.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '双指缩放 / 拖动浏览；点按节点查看出处与相邻关系。画布只绘制 API 返回的节点与边。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          if (selectedNode != null) ...[
            const SizedBox(height: 12),
            _BrainNodeDetail(
              node: selectedNode,
              nodes: nodes,
              edges: edges,
              expanding: _expanding,
              depth: _depth,
              onDepth: (value) => setState(() => _depth = value),
              onExpand: _expand,
              onClose: () => setState(() => _selected = null),
            ),
          ] else if (!_table)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '选择节点查看类型、出处、引文与相邻关系；可展开有界深度的邻居。',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
        ],
      ],
    );
  }
}

class _BrainTable extends StatelessWidget {
  const _BrainTable({required this.rows, required this.onSelect});

  final List<Map<String, dynamic>> rows;
  final ValueChanged<String> onSelect;

  @override
  Widget build(BuildContext context) {
    if (rows.isEmpty) {
      return const EmptyView(message: '没有可列出的图谱行。');
    }
    final theme = Theme.of(context);
    return Panel(
      title: '图谱列表',
      subtitle: '与图谱同一份数据；来源不可用时会标出字段。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var index = 0; index < rows.length; index++) ...[
            if (index > 0) const Divider(height: 1),
            InkWell(
              onTap: () => onSelect(_s(rows[index]['node_id'])),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        CircleAvatar(
                          radius: 5,
                          backgroundColor: _nodeColor(
                            _s(rows[index]['type']),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            _s(
                              rows[index]['title'],
                              '（未命名）',
                            ),
                            style: theme.textTheme.bodyMedium?.copyWith(
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ),
                        Text(
                          _s(
                            rows[index]['type_label'],
                            _typeLabel(_s(rows[index]['type'])),
                          ),
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(
                      rows[index]['relation'] == null
                          ? '—'
                          : '${_s(rows[index]['relation'])} → '
                                '${_s(rows[index]['target_title'], _s(rows[index]['target_id']))}',
                      style: theme.textTheme.bodySmall,
                    ),
                    _BrainProvenance(source: _map(rows[index]['source'])),
                  ],
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _BrainNodeDetail extends StatelessWidget {
  const _BrainNodeDetail({
    required this.node,
    required this.nodes,
    required this.edges,
    required this.expanding,
    required this.depth,
    required this.onDepth,
    required this.onExpand,
    required this.onClose,
  });

  final Map<String, dynamic> node;
  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;
  final bool expanding;
  final int depth;
  final ValueChanged<int> onDepth;
  final VoidCallback onExpand;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final id = _s(node['id']);
    final titles = {
      for (final item in nodes) _s(item['id']): _s(item['title']),
    };
    final related = [
      for (final edge in edges)
        if (_s(edge['source']) == id || _s(edge['target']) == id) edge,
    ];
    final detail = _s(node['detail']);
    return Panel(
      title:
          '${_s(node['type_label'], _typeLabel(_s(node['type'])))} · ${_s(node['title'], '（未命名）')}',
      trailing: IconButton(
        tooltip: '关闭详情',
        onPressed: onClose,
        icon: const Icon(Icons.close),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (detail.isNotEmpty) ...[
            Text(detail, style: theme.textTheme.bodySmall),
            const SizedBox(height: 8),
          ],
          Text('出处', style: theme.textTheme.labelLarge),
          for (final item in _list(node['provenance']))
            _BrainProvenance(source: _map(item)),
          if (related.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text('相关关系', style: theme.textTheme.labelLarge),
            for (final edge in related)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '${_s(edge['source']) == id ? '→' : '←'} '
                  '${_s(edge['relation'])}：'
                  '${titles[_s(edge['source']) == id ? _s(edge['target']) : _s(edge['source'])] ?? '（对象未包含在本次结果中）'}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              DropdownButton<int>(
                value: depth,
                onChanged: (value) {
                  if (value != null) onDepth(value);
                },
                items: [
                  for (final value in [1, 2, 3])
                    DropdownMenuItem(value: value, child: Text('$value 层')),
                ],
              ),
              FilledButton.icon(
                onPressed: expanding ? null : onExpand,
                icon: const Icon(Icons.account_tree_outlined, size: 18),
                label: Text(expanding ? '正在展开…' : '展开邻居'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _BrainProvenance extends StatelessWidget {
  const _BrainProvenance({required this.source});

  final Map<String, dynamic> source;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final quote = _s(source['quote']);
    return Padding(
      padding: const EdgeInsets.only(top: 3),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${_objectLabel(_s(source['object_type']))} · 字段 ${_s(source['field'])}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (quote.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '“$quote”',
                style: theme.textTheme.bodySmall?.copyWith(
                  fontStyle: FontStyle.italic,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Client-side graph canvas (equivalent of the Web ReactFlow / force graph)
// ---------------------------------------------------------------------------

class _GraphCanvas extends StatelessWidget {
  const _GraphCanvas({
    required this.nodes,
    required this.edges,
    required this.selectedId,
    required this.onSelect,
    required this.typeOrder,
    required this.idOf,
    required this.typeOf,
    required this.titleOf,
    required this.typeLabelOf,
    required this.colorOf,
    required this.edgeLabelOf,
  });

  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;
  final String? selectedId;
  final ValueChanged<String> onSelect;
  final List<String> typeOrder;
  final String Function(Map<String, dynamic>) idOf;
  final String Function(Map<String, dynamic>) typeOf;
  final String Function(Map<String, dynamic>) titleOf;
  final String Function(Map<String, dynamic>) typeLabelOf;
  final Color Function(Map<String, dynamic>) colorOf;
  final String Function(Map<String, dynamic>) edgeLabelOf;

  static const double _nodeWidth = 184;
  static const double _nodeHeight = 64;
  static const double _gapX = 42;
  static const double _gapY = 22;
  static const double _pad = 24;

  Map<String, Offset> _layout() {
    final groups = <String, List<Map<String, dynamic>>>{};
    for (final type in typeOrder) {
      groups[type] = [];
    }
    for (final node in nodes) {
      groups.putIfAbsent(typeOf(node), () => []).add(node);
    }
    final columns = [
      for (final entry in groups.entries)
        if (entry.value.isNotEmpty) entry.value,
    ];
    final positions = <String, Offset>{};
    for (var column = 0; column < columns.length; column++) {
      final group = columns[column];
      for (var row = 0; row < group.length; row++) {
        positions[idOf(group[row])] = Offset(
          _pad + column * (_nodeWidth + _gapX),
          _pad + row * (_nodeHeight + _gapY),
        );
      }
    }
    return positions;
  }

  @override
  Widget build(BuildContext context) {
    final positions = _layout();
    var rows = 0;
    var columns = 0;
    for (final position in positions.values) {
      columns = math.max(columns, ((position.dx - _pad) / (_nodeWidth + _gapX)).round() + 1);
      rows = math.max(rows, ((position.dy - _pad) / (_nodeHeight + _gapY)).round() + 1);
    }
    final width = math.max(
      240.0,
      _pad * 2 + columns * (_nodeWidth + _gapX) - _gapX,
    );
    final height = math.max(
      240.0,
      _pad * 2 + rows * (_nodeHeight + _gapY) - _gapY,
    );

    return SizedBox(
      height: 440,
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: Theme.of(context).colorScheme.surfaceContainerLow,
          borderRadius: BorderRadius.circular(12),
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(12),
          child: InteractiveViewer(
            constrained: false,
            boundaryMargin: const EdgeInsets.all(300),
            minScale: 0.2,
            maxScale: 2.5,
            child: SizedBox(
              width: width,
              height: height,
              child: Stack(
                children: [
                  Positioned.fill(
                    child: CustomPaint(
                      painter: _GraphEdgePainter(
                        edges: edges,
                        positions: positions,
                        edgeLabelOf: edgeLabelOf,
                        nodeSize: const Size(_nodeWidth, _nodeHeight),
                      ),
                    ),
                  ),
                  for (final node in nodes)
                    if (positions.containsKey(idOf(node)))
                      Positioned(
                        left: positions[idOf(node)]!.dx,
                        top: positions[idOf(node)]!.dy,
                        width: _nodeWidth,
                        height: _nodeHeight,
                        child: _GraphNodeCard(
                          label: typeLabelOf(node),
                          title: titleOf(node),
                          color: colorOf(node),
                          selected: idOf(node) == selectedId,
                          onTap: () => onSelect(idOf(node)),
                        ),
                      ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _GraphNodeCard extends StatelessWidget {
  const _GraphNodeCard({
    required this.label,
    required this.title,
    required this.color,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final String title;
  final Color color;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      margin: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(10),
        side: BorderSide(
          color: selected ? color : Colors.transparent,
          width: 2,
        ),
      ),
      child: InkWell(
        onTap: onTap,
        child: Row(
          children: [
            Container(width: 5, height: double.infinity, color: color),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 8,
                  vertical: 6,
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(
                      label,
                      style: theme.textTheme.labelSmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _GraphEdgePainter extends CustomPainter {
  _GraphEdgePainter({
    required this.edges,
    required this.positions,
    required this.edgeLabelOf,
    required this.nodeSize,
  });

  final List<Map<String, dynamic>> edges;
  final Map<String, Offset> positions;
  final String Function(Map<String, dynamic>) edgeLabelOf;
  final Size nodeSize;

  @override
  void paint(Canvas canvas, Size size) {
    final line = Paint()
      ..color = const Color(0xFF5B7A96)
      ..strokeWidth = 1
      ..style = PaintingStyle.stroke;
    for (final edge in edges) {
      final source = positions[_s(edge['source'])];
      final target = positions[_s(edge['target'])];
      if (source == null || target == null) continue;
      final start = source + Offset(nodeSize.width, nodeSize.height / 2);
      final end = target + Offset(0, nodeSize.height / 2);
      canvas.drawLine(start, end, line);
      _arrow(canvas, start, end, line);
      final label = edgeLabelOf(edge);
      if (label.isEmpty) continue;
      final painter = TextPainter(
        text: TextSpan(
          text: label,
          style: const TextStyle(
            color: Color(0xFFB9CDE0),
            fontSize: 10,
          ),
        ),
        textDirection: TextDirection.ltr,
      )..layout();
      painter.paint(
        canvas,
        Offset(
          (start.dx + end.dx) / 2 - painter.width / 2,
          (start.dy + end.dy) / 2 - painter.height / 2,
        ),
      );
    }
  }

  void _arrow(Canvas canvas, Offset start, Offset end, Paint paint) {
    final angle = math.atan2(end.dy - start.dy, end.dx - start.dx);
    const length = 7.0;
    const spread = 0.5;
    final a = Offset(
      end.dx - length * math.cos(angle - spread),
      end.dy - length * math.sin(angle - spread),
    );
    final b = Offset(
      end.dx - length * math.cos(angle + spread),
      end.dy - length * math.sin(angle + spread),
    );
    canvas.drawLine(end, a, paint);
    canvas.drawLine(end, b, paint);
  }

  @override
  bool shouldRepaint(covariant _GraphEdgePainter oldDelegate) =>
      oldDelegate.edges != edges ||
      oldDelegate.positions != positions ||
      oldDelegate.nodeSize != nodeSize;
}

// ---------------------------------------------------------------------------
// EXTRA-04: Research DNA
// ---------------------------------------------------------------------------

class _ResearchDnaTab extends StatelessWidget {
  const _ResearchDnaTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在计算 Research DNA…',
      load: () async {
        final state = AppScope.read(context);
        try {
          return _map(
            await state.api.get('/projects/${project.id}/research-dna'),
          );
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, data, reload) => _ResearchDnaBody(
        project: project,
        canWrite: canWrite,
        data: data,
        reload: reload,
      ),
    );
  }
}

class _ResearchDnaBody extends StatelessWidget {
  const _ResearchDnaBody({
    required this.project,
    required this.canWrite,
    required this.data,
    required this.reload,
  });

  final Project project;
  final bool canWrite;
  final Map<String, dynamic> data;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final dimensions = _list(data['dimensions']);
    final measured = [
      for (final item in dimensions)
        if (_b(item['data_coverage'])) item,
    ];
    final summary = _map(data['summary']);
    final scope = _s(data['scope']);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: 'Research DNA',
          subtitle: '解释性活动指标，不是能力评分或排名',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: reload,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        Panel(
          title: '摘要',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                _s(summary['headline'], '—'),
                style: theme.textTheme.bodyLarge,
              ),
              const SizedBox(height: 6),
              Text(
                '${scope == 'workspace' ? '工作区' : '项目'}视角 · '
                '共 ${_i(summary['total'])} 个维度 · '
                '有记录 ${_i(summary['measured'])} · '
                '无记录 ${_i(summary['no_data'])} · '
                '生成于 ${displayTime(data['generated_at'])}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              if (_s(data['disclaimer']).isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(
                  _s(data['disclaimer']),
                  style: theme.textTheme.bodySmall,
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (measured.isEmpty)
          Panel(
            child: EmptyView(
              message: '当前范围没有可用于计算的活动记录；七个维度保持“无记录”，'
                  '不显示 0 分或雷达图。',
              icon: Icons.radar_outlined,
            ),
          )
        else
          Panel(
            title: '活动雷达',
            subtitle: '只包含有真实记录的 ${measured.length} 个维度',
            child: measured.length < 3
                ? Text(
                    '有记录的维度少于 3 个，暂不绘制雷达图，避免把少量记录画成'
                    '能力形状。以下列表列出全部七个维度。',
                    style: theme.textTheme.bodySmall,
                  )
                : SizedBox(
                    height: 320,
                    child: Center(
                      child: AspectRatio(
                        aspectRatio: 1,
                        child: CustomPaint(
                          painter: _RadarPainter(items: measured),
                        ),
                      ),
                    ),
                  ),
          ),
        const SizedBox(height: 12),
        Panel(
          title: '七个维度',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final item in dimensions)
                _DnaDimensionTile(dimension: item),
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (canWrite)
          _DnaSelfAssessment(project: project, data: data, reload: reload)
        else
          const ModuleNotice(
            message: '自评需要编辑权限；项目归档或只读角色下不可提交。',
          ),
      ],
    );
  }
}

class _DnaDimensionTile extends StatelessWidget {
  const _DnaDimensionTile({required this.dimension});

  final Map<String, dynamic> dimension;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final covered = _b(dimension['data_coverage']);
    final window = _map(dimension['window']);
    final value = _ni(dimension['value']);
    final cap = _i(dimension['cap']);
    final since = dateOf(window['since']);
    final until = dateOf(window['until']);
    final basis = _windowBasis(_s(window['basis']));
    final evidence = _list(dimension['evidence']);
    final emptyReason = _s(dimension['empty_reason']);
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      childrenPadding: const EdgeInsets.only(left: 4, bottom: 8),
      title: Row(
        children: [
          Expanded(
            child: Text(
              _s(dimension['label'], _s(dimension['key'])),
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
          const SizedBox(width: 6),
          StatusBadge(
            label: covered ? '有记录' : '无记录',
            tone: covered ? BadgeTone.success : BadgeTone.neutral,
          ),
        ],
      ),
      subtitle: Text(
        value != null ? '$value / $cap' : '无记录，不显示数值',
        style: theme.textTheme.bodySmall,
      ),
      children: [
        Text(
          _s(dimension['definition']),
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 4),
        Text(
          '公式：${_s(dimension['formula'])}（上限 $cap）',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 4),
        Text(
          '数据窗口：${since == null ? '' : '${formatTime(since)} 至 '}'
          '$basis（${formatTime(until)}）',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (emptyReason.isNotEmpty) ...[
          const SizedBox(height: 4),
          Text(
            '无记录原因：$emptyReason',
            style: theme.textTheme.bodySmall,
          ),
        ],
        const SizedBox(height: 6),
        Text('证据（id 最多返回 50 个）：', style: theme.textTheme.bodySmall),
        if (evidence.isEmpty)
          Text('无证据记录', style: theme.textTheme.bodySmall)
        else
          for (final entry in evidence)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '${_s(entry['label'], _s(entry['key']))}：'
                    '${_i(entry['count'])}'
                    '${_b(entry['truncated']) ? '（已截断）' : ''}',
                    style: theme.textTheme.bodySmall,
                  ),
                  if (_list(entry['ids']).isNotEmpty)
                    Text(
                      _list(entry['ids']).map((id) => _s(id)).join('、'),
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontFamily: 'monospace',
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                ],
              ),
            ),
      ],
    );
  }
}

class _DnaSelfAssessment extends StatefulWidget {
  const _DnaSelfAssessment({
    required this.project,
    required this.data,
    required this.reload,
  });

  final Project project;
  final Map<String, dynamic> data;
  final Future<void> Function() reload;

  @override
  State<_DnaSelfAssessment> createState() => _DnaSelfAssessmentState();
}

class _DnaSelfAssessmentState extends State<_DnaSelfAssessment> {
  final Map<String, int?> _scores = {};
  final Map<String, TextEditingController> _notes = {};
  bool _saving = false;
  String? _formError;
  Object? _error;
  Map<String, dynamic>? _applied;

  List<Map<String, dynamic>> get _dimensions =>
      _list(widget.data['dimensions']);

  @override
  void initState() {
    super.initState();
    for (final item in _dimensions) {
      final key = _s(item['key']);
      _notes[key] = TextEditingController();
    }
  }

  @override
  void dispose() {
    for (final controller in _notes.values) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _apply() async {
    final assessments = <Map<String, dynamic>>[];
    for (final item in _dimensions) {
      final key = _s(item['key']);
      final score = _scores[key];
      if (score == null) continue;
      assessments.add({
        'key': key,
        'score': score,
        'note': _notes[key]?.text.trim() ?? '',
      });
    }
    if (assessments.isEmpty) {
      setState(() => _formError = '请至少填写一个维度的自评。');
      return;
    }
    setState(() {
      _saving = true;
      _formError = null;
      _error = null;
    });
    try {
      final response = _map(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/research-dna/self-assessment',
          body: {'assessments': assessments},
        ),
      );
      if (!mounted) return;
      setState(() => _applied = response);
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
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final policy = _map(widget.data['self_assessment']);
    final labels = {
      for (final item in _dimensions) _s(item['key']): _s(item['label']),
    };
    return Panel(
      title: '自评（可选，0–5）',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            _s(policy['note'], '自评只用于本次展示，不写入数据库。'),
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          for (final item in _dimensions)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    _s(item['label'], _s(item['key'])),
                    style: theme.textTheme.bodySmall,
                  ),
                  const SizedBox(height: 4),
                  DropdownButtonFormField<int>(
                    initialValue: _scores[_s(item['key'])],
                    decoration: const InputDecoration(
                      labelText: '自评分',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    items: [
                      const DropdownMenuItem<int>(
                        value: -1,
                        child: Text('未填'),
                      ),
                      for (final value in [0, 1, 2, 3, 4, 5])
                        DropdownMenuItem<int>(
                          value: value,
                          child: Text('$value'),
                        ),
                    ],
                    onChanged: _saving
                        ? null
                        : (value) => setState(() {
                            final key = _s(item['key']);
                            _scores[key] = value == null || value < 0
                                ? null
                                : value;
                          }),
                  ),
                  const SizedBox(height: 6),
                  TextField(
                    controller: _notes[_s(item['key'])],
                    maxLength: 500,
                    enabled: !_saving,
                    decoration: const InputDecoration(
                      labelText: '备注（可选，最多 500 字）',
                      border: OutlineInputBorder(),
                      isDense: true,
                      counterText: '',
                    ),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 4),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              onPressed: _saving ? null : _apply,
              icon: const Icon(Icons.check),
              label: Text(_saving ? '应用中…' : '应用自评（仅本次展示）'),
            ),
          ),
          if (_formError != null) ...[
            const SizedBox(height: 8),
            Text(
              _formError!,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.error,
              ),
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 8),
            ErrorView(error: _error!),
          ],
          if (_applied != null) ...[
            const SizedBox(height: 8),
            Text(
              '已应用自评：'
              '${_list(_applied!['assessments']).isEmpty ? '未填写' : _list(_applied!['assessments']).map((item) => '${labels[_s(item['key'])] ?? _s(item['key'])} ${_i(item['score'])}${_s(item['note']).isEmpty ? '' : '（${_s(item['note'])}）'}').join('；')}',
              style: theme.textTheme.bodySmall,
            ),
            Text(
              _b(_applied!['persisted'])
                  ? '已保存。'
                  : '未写入数据库；刷新后丢失，也不会并入任何计算指标。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _RadarPainter extends CustomPainter {
  _RadarPainter({required this.items});

  final List<Map<String, dynamic>> items;

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final radius = math.min(size.width, size.height) / 2 * 0.66;
    final grid = Paint()
      ..color = const Color(0x558A9BB0)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1;
    final axis = Paint()
      ..color = const Color(0x338A9BB0)
      ..strokeWidth = 1;
    final area = Paint()
      ..color = const Color(0x5562C9CF)
      ..style = PaintingStyle.fill;
    final border = Paint()
      ..color = const Color(0xFF62C9CF)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2;

    for (final ring in [0.25, 0.5, 0.75, 1.0]) {
      final path = Path();
      for (var index = 0; index < items.length; index++) {
        final point = _point(center, radius * ring, index);
        if (index == 0) {
          path.moveTo(point.dx, point.dy);
        } else {
          path.lineTo(point.dx, point.dy);
        }
      }
      path.close();
      canvas.drawPath(path, grid);
    }
    for (var index = 0; index < items.length; index++) {
      canvas.drawLine(center, _point(center, radius, index), axis);
    }

    final polygon = Path();
    for (var index = 0; index < items.length; index++) {
      final value = (_ni(items[index]['value']) ?? 0).clamp(0, 100) / 100;
      final point = _point(center, radius * value, index);
      if (index == 0) {
        polygon.moveTo(point.dx, point.dy);
      } else {
        polygon.lineTo(point.dx, point.dy);
      }
    }
    polygon.close();
    canvas.drawPath(polygon, area);
    canvas.drawPath(polygon, border);

    for (var index = 0; index < items.length; index++) {
      final value = (_ni(items[index]['value']) ?? 0).clamp(0, 100) / 100;
      final point = _point(center, radius * value, index);
      canvas.drawCircle(point, 3, Paint()..color = const Color(0xFF62C9CF));
      final labelPoint = _point(center, radius * 1.2, index);
      _drawLabel(
        canvas,
        labelPoint,
        _s(items[index]['label'], _s(items[index]['key'])),
        center.dx,
        bold: true,
      );
      _drawLabel(
        canvas,
        labelPoint + const Offset(0, 14),
        '${_ni(items[index]['value']) ?? 0}',
        center.dx,
      );
    }
  }

  Offset _point(Offset center, double radius, int index) {
    final angle =
        -math.pi / 2 + index * 2 * math.pi / items.length;
    return Offset(
      center.dx + math.cos(angle) * radius,
      center.dy + math.sin(angle) * radius,
    );
  }

  void _drawLabel(
    Canvas canvas,
    Offset point,
    String text,
    double centerX, {
    bool bold = false,
  }) {
    if (text.isEmpty) return;
    final painter = TextPainter(
      text: TextSpan(
        text: text,
        style: TextStyle(
          color: const Color(0xFFDBE4F3),
          fontSize: bold ? 11 : 10,
          fontWeight: bold ? FontWeight.w600 : FontWeight.w400,
        ),
      ),
      textDirection: TextDirection.ltr,
    )..layout();
    var x = point.dx - painter.width / 2;
    if (point.dx > centerX + 4) {
      x = point.dx - painter.width;
    } else if (point.dx < centerX - 4) {
      x = point.dx;
    }
    painter.paint(canvas, Offset(x, point.dy - painter.height / 2));
  }

  @override
  bool shouldRepaint(covariant _RadarPainter oldDelegate) =>
      oldDelegate.items != items;
}

// ---------------------------------------------------------------------------
// EXTRA-09: Digital Twin
// ---------------------------------------------------------------------------

class _DigitalTwinTab extends StatelessWidget {
  const _DigitalTwinTab({required this.project});

  final Project project;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在计算学术数字孪生…',
      load: () async {
        final state = AppScope.read(context);
        try {
          return _map(
            await state.api.get('/projects/${project.id}/digital-twin'),
          );
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, data, reload) =>
          _DigitalTwinBody(data: data, reload: reload),
    );
  }
}

const _activityReasonLabels = <String, String>{
  'no_recorded_activity': '近 90 天没有你创建或署名的记录',
  'insufficient_activity': '记录少于最小样本，不计算占比',
};
const _coverageReasonLabels = <String, String>{
  'no_papers': '作用域内还没有文献',
  'small_sample': '文献少于最小样本，不计算占比',
};
const _rhythmReasonLabels = <String, String>{
  'no_events': '近 90 天没有你操作的项目事件',
  'small_sample': '事件少于最小样本，不计算占比',
};
const _twinKindLabels = <String, String>{
  'paper_version': '文献版本',
  'paper': '文献',
  'note': '笔记',
  'experiment_run': '实验运行',
  'task': '任务',
  'manuscript_version': '稿件版本',
  'meeting': '组会',
  'research_event': '事件',
};

String _reasonText(String? reason, Map<String, String> messages) =>
    (reason != null && messages[reason] != null)
    ? messages[reason]!
    : '数据不足';

class _DigitalTwinBody extends StatelessWidget {
  const _DigitalTwinBody({required this.data, required this.reload});

  final Map<String, dynamic> data;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final projects = _map(data['projects']);
    final readOnlyProject =
        _s(data['scope']) == 'project' && _i(projects['archived']) > 0;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '学术数字孪生',
          subtitle: '根据已记录活动生成的只读描述',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: reload,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (readOnlyProject)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '项目已归档：这是只读描述。'),
          ),
        ModuleNotice(
          message: _s(
            data['disclaimer'],
            '这是根据已记录活动生成的只读描述，不是能力评分、排名或预测；'
                '不调用模型，不推断没有记录的信息。',
          ),
        ),
        const SizedBox(height: 8),
        Text(
          '${_s(data['researcher_name'], '研究者')} · '
          '${_s(data['scope']) == 'workspace' ? '工作区' : '项目'}'
          '「${_s(data['scope_name'], '—')}」 · '
          '活跃项目 ${_i(projects['active'])} · '
          '已归档项目 ${_i(projects['archived'])} · '
          '生成于 ${displayTime(data['generated_at'])}',
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 12),
        _TwinActivity(data: _map(data['activity'])),
        const SizedBox(height: 12),
        _TwinCoverage(data: _map(data['coverage'])),
        const SizedBox(height: 12),
        _TwinRhythm(data: _map(data['rhythm'])),
        const SizedBox(height: 12),
        Panel(
          title: '证据',
          trailing: Text(
            '最多 ${_i(_map(data['limits'])['evidence_total'])} 条',
            style: theme.textTheme.bodySmall,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_list(data['evidence']).isEmpty)
                Text(
                  '没有可引用的记录',
                  style: theme.textTheme.bodySmall,
                )
              else
                for (final ref in _list(data['evidence']))
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 4),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        StatusBadge(
                          label: _twinKindLabels[_s(ref['kind'])] ??
                              _s(ref['kind']),
                          tone: BadgeTone.neutral,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            _s(ref['label'], '（无标题）'),
                            style: theme.textTheme.bodySmall,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          formatTime(dateOf(ref['occurred_at'])),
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
      ],
    );
  }
}

class _TwinActivity extends StatelessWidget {
  const _TwinActivity({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final window = _map(data['window']);
    final status = _s(data['status']);
    return Panel(
      title: '行为模式',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '近 ${_i(window['days'])} 天（'
            '${formatTime(dateOf(window['since']))} 至 '
            '${formatTime(dateOf(window['until']))}，UTC）· '
            '共 ${_i(data['total'])} 条 · '
            '${status == 'ok' ? '有足够数据' : '数据不足'}'
            '${status == 'ok' ? '' : '：${_reasonText(_s(data['reason']), _activityReasonLabels)}'}',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          for (final source in _list(data['sources']))
            _BarRow(
              label: _s(source['label'], _s(source['key'])),
              count: _i(source['count']),
              percent: _ni(source['percent']),
            ),
          const SizedBox(height: 6),
          Text(
            _s(data['rule']),
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _TwinCoverage extends StatelessWidget {
  const _TwinCoverage({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = _s(data['status']);
    final reason = _s(data['reason']);
    return Panel(
      title: '专长与覆盖图',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '扫描 ${_i(data['total_papers'])} 篇文献 · '
            '最小样本 ${_i(data['minimum_sample'])} · '
            '${status == 'ok' ? '有足够数据' : '数据不足'}'
            '${status == 'ok' ? '' : '：${_reasonText(reason, _coverageReasonLabels)}'}'
            '${_b(data['truncated']) ? ' · 已达到扫描上限，数字不是全量' : ''}',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          _GroupBars(
            title: '按来源',
            groups: _list(data['by_venue']),
            emptyReason: reason,
          ),
          const SizedBox(height: 8),
          _GroupBars(
            title: '按年份',
            groups: _list(data['by_year']),
            emptyReason: reason,
          ),
          const SizedBox(height: 6),
          Text(
            _s(data['rule']),
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _GroupBars extends StatelessWidget {
  const _GroupBars({
    required this.title,
    required this.groups,
    required this.emptyReason,
  });

  final String title;
  final List<Map<String, dynamic>> groups;
  final String emptyReason;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(title, style: theme.textTheme.labelLarge),
        if (groups.isEmpty)
          Text(
            _reasonText(emptyReason, _coverageReasonLabels),
            style: theme.textTheme.bodySmall,
          )
        else
          for (final group in groups)
            _BarRow(
              label: _s(group['label'], _s(group['key'])),
              count: _i(group['count']),
              percent: _ni(group['percent']),
            ),
      ],
    );
  }
}

class _TwinRhythm extends StatelessWidget {
  const _TwinRhythm({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = _s(data['status']);
    final reason = _s(data['reason']);
    final peakWeekday = _s(data['peak_weekday']);
    final peakHour = _s(data['peak_hour']);
    String peakLabel = '暂无峰值';
    if (peakWeekday.isNotEmpty && peakHour.isNotEmpty) {
      final weekdayLabel = _list(data['weekday'])
          .where((item) => _s(item['key']) == peakWeekday)
          .map((item) => _s(item['label'], _s(item['key'])))
          .firstOrNull;
      peakLabel =
          '峰值：${weekdayLabel ?? peakWeekday} · $peakHour 时';
    }
    return Panel(
      title: '工作节奏（UTC）',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '共 ${_i(data['total_events'])} 条事件 · '
            '${_i(data['active_days'])} 个活跃日 · '
            '${_i(data['active_weeks'])} 个活跃周 · '
            '${status == 'ok' ? '有足够数据' : '数据不足'}'
            '${status == 'ok' ? '' : '：${_reasonText(reason, _rhythmReasonLabels)}'}'
            '${_b(data['truncated']) ? ' · 已达到扫描上限，数字不是全量' : ''}',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 4),
          Text(peakLabel, style: theme.textTheme.bodySmall),
          const SizedBox(height: 8),
          _RhythmBuckets(
            title: '按星期',
            buckets: _list(data['weekday']),
            emptyReason: reason,
          ),
          const SizedBox(height: 8),
          _RhythmBuckets(
            title: '按小时',
            buckets: _list(data['hour']),
            emptyReason: reason,
          ),
          const SizedBox(height: 6),
          Text(
            _s(data['rule']),
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _RhythmBuckets extends StatelessWidget {
  const _RhythmBuckets({
    required this.title,
    required this.buckets,
    required this.emptyReason,
  });

  final String title;
  final List<Map<String, dynamic>> buckets;
  final String emptyReason;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final max = buckets.fold<int>(0, (best, bucket) {
      final count = _i(bucket['count']);
      return count > best ? count : best;
    });
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(title, style: theme.textTheme.labelLarge),
        if (max == 0)
          Text(
            _reasonText(emptyReason, _rhythmReasonLabels),
            style: theme.textTheme.bodySmall,
          )
        else
          for (final bucket in buckets)
            _BarRow(
              label: _s(bucket['label'], _s(bucket['key'])),
              count: _i(bucket['count']),
              percent: _ni(bucket['percent']),
            ),
      ],
    );
  }
}

class _BarRow extends StatelessWidget {
  const _BarRow({
    required this.label,
    required this.count,
    required this.percent,
  });

  final String label;
  final int count;
  final int? percent;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(label, style: theme.textTheme.bodySmall),
              ),
              Text(
                '$count · ${_percentText(percent)}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
          const SizedBox(height: 3),
          ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: percent == null
                  ? 0
                  : (percent! / 100).clamp(0, 1).toDouble(),
              minHeight: 6,
            ),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// EXTRA-05: Idea Galaxy
// ---------------------------------------------------------------------------

class _IdeaGalaxyTab extends StatelessWidget {
  const _IdeaGalaxyTab({required this.project});

  final Project project;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在组装灵感星系…',
      load: () async {
        final state = AppScope.read(context);
        try {
          return _map(
            await state.api.get('/projects/${project.id}/idea-galaxy'),
          );
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, data, reload) => _IdeaGalaxyBody(
        project: project,
        base: data,
        reload: reload,
      ),
    );
  }
}

class _IdeaGalaxyBody extends StatefulWidget {
  const _IdeaGalaxyBody({
    required this.project,
    required this.base,
    required this.reload,
  });

  final Project project;
  final Map<String, dynamic> base;
  final Future<void> Function() reload;

  @override
  State<_IdeaGalaxyBody> createState() => _IdeaGalaxyBodyState();
}

class _IdeaGalaxyBodyState extends State<_IdeaGalaxyBody> {
  static const _typeOrder = ['hypothesis', 'problem', 'method', 'technology'];

  Map<String, dynamic>? _expanded;
  String? _selected;
  bool _table = false;
  bool _expanding = false;
  Object? _expandError;

  Map<String, dynamic> get _base => widget.base;

  Map<String, dynamic>? _findNode(String? id) {
    if (id == null) return null;
    for (final node in _list(_base['nodes'])) {
      if (_s(node['id']) == id) return node;
    }
    final expanded = _expanded;
    if (expanded != null) {
      for (final node in _list(expanded['nodes'])) {
        if (_s(node['id']) == id) return node;
      }
    }
    return null;
  }

  Future<void> _expand(int depth) async {
    final selected = _selected;
    if (selected == null) return;
    setState(() {
      _expanding = true;
      _expandError = null;
    });
    try {
      final data = _map(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/idea-galaxy/expand'
          '?node_id=${Uri.encodeQueryComponent(selected)}&depth=$depth',
        ),
      );
      if (!mounted) return;
      setState(() => _expanded = data);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _expandError = error);
    } finally {
      if (mounted) setState(() => _expanding = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final data = _base;
    final nodes = _list(data['nodes']);
    final edges = _list(data['edges']);
    final counts = _map(data['counts']);
    final dropped = _map(data['dropped']);
    final limits = _map(data['limits']);
    final total = _i(counts['total']);
    final selected = _findNode(_selected);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '灵感星系（Idea Galaxy）',
          subtitle: '只读展示项目里已记录的问题、假设、方法和技术',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: widget.reload,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        Panel(
          child: Text(
            '只读展示项目里已记录的问题、假设、方法和环境/链接，不调用模型，'
            '不生成推测节点。',
            style: theme.textTheme.bodySmall,
          ),
        ),
        const SizedBox(height: 12),
        if (total == 0)
          Panel(
            child: EmptyView(
              message: '这个项目还没有可追溯的问题、假设、方法或技术记录；'
                  '图谱不会凭空生成节点。',
              icon: Icons.auto_awesome_outlined,
            ),
          )
        else ...[
          Text(
            '问题 ${_i(counts['problem'])} · 假设 ${_i(counts['hypothesis'])} · '
            '方法组合 ${_i(counts['method'])} · 技术 ${_i(counts['technology'])} · '
            '共 $total 个节点，${edges.length} 条边。',
            style: theme.textTheme.bodySmall,
          ),
          if (_b(data['truncated'])) ...[
            const SizedBox(height: 6),
            const ModuleNotice(
              message: '图谱已达上限并截断；部分来源未显示。',
              icon: Icons.warning_amber_outlined,
            ),
          ],
          if (_i(dropped['nodes']) > 0 ||
              _i(dropped['edges']) > 0 ||
              _i(dropped['evidence']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '已丢弃无法核对的节点 ${_i(dropped['nodes'])} 个、'
                '边 ${_i(dropped['edges'])} 条、过期引文 '
                '${_i(dropped['evidence'])} 条。',
                style: theme.textTheme.bodySmall,
              ),
            ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: [
              ChoiceChip(
                label: const Text('图谱视图'),
                selected: !_table,
                onSelected: (_) => setState(() => _table = false),
              ),
              ChoiceChip(
                label: const Text('表格视图'),
                selected: _table,
                onSelected: (_) => setState(() => _table = true),
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (_table)
            _IdeaTables(nodes: nodes, edges: edges, onSelect: (id) {
              setState(() {
                _selected = id;
                _table = false;
              });
            })
          else
            _GraphCanvas(
              nodes: nodes,
              edges: edges,
              selectedId: _selected,
              onSelect: (id) => setState(() => _selected = id),
              typeOrder: _typeOrder,
              idOf: (node) => _s(node['id']),
              typeOf: (node) => _s(node['type']),
              titleOf: (node) =>
                  _s(node['claim'], _s(node['label'], '（未命名）')),
              typeLabelOf: (node) =>
                  _typeLabel(_s(node['type'])),
              colorOf: (node) => _nodeColor(_s(node['type'])),
              edgeLabelOf: (edge) => _s(edge['label']),
            ),
          const SizedBox(height: 4),
          Text(
            '上限：节点 ${_i(limits['nodes'])} · 边 ${_i(limits['edges'])} · '
            '展开深度 ${_i(limits['depth'])}。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (selected != null) ...[
            const SizedBox(height: 12),
            _IdeaNodeDetail(
              node: selected,
              expanding: _expanding,
              expanded: _expanded,
              error: _expandError,
              onExpand: _expand,
              onSelect: (id) => setState(() {
                _selected = id;
                _expandError = null;
              }),
              onCollapse: () => setState(() {
                _expanded = null;
                _expandError = null;
              }),
              onClose: () => setState(() => _selected = null),
            ),
          ],
        ],
      ],
    );
  }
}

class _IdeaTables extends StatelessWidget {
  const _IdeaTables({
    required this.nodes,
    required this.edges,
    required this.onSelect,
  });

  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;
  final ValueChanged<String> onSelect;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    String labelOf(String id) {
      for (final node in nodes) {
        if (_s(node['id']) == id) return _s(node['label'], '（未命名）');
      }
      return id;
    }

    return Panel(
      title: '节点与关系',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final node in nodes)
            InkWell(
              onTap: () => onSelect(_s(node['id'])),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 6),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    StatusBadge(
                      label: _typeLabel(_s(node['type'])),
                      tone: BadgeTone.neutral,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            _s(node['label'], '（未命名）'),
                            style: theme.textTheme.bodySmall?.copyWith(
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                          if (_list(node['evidence']).isNotEmpty)
                            Text(
                              _s(_list(node['evidence']).first['quote'], '—'),
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: theme.colorScheme.onSurfaceVariant,
                              ),
                            ),
                        ],
                      ),
                    ),
                    Text(
                      '来源 ${_list(node['provenance']).length}',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
            ),
          if (edges.isNotEmpty) ...[
            const Divider(),
            Text('关系', style: theme.textTheme.labelLarge),
            for (final edge in edges)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Text(
                  '${_s(edge['label'])}：'
                  '${labelOf(_s(edge['source']))} → '
                  '${labelOf(_s(edge['target']))}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
          ],
        ],
      ),
    );
  }
}

class _IdeaNodeDetail extends StatelessWidget {
  const _IdeaNodeDetail({
    required this.node,
    required this.expanding,
    required this.expanded,
    required this.error,
    required this.onExpand,
    required this.onSelect,
    required this.onCollapse,
    required this.onClose,
  });

  final Map<String, dynamic> node;
  final bool expanding;
  final Map<String, dynamic>? expanded;
  final Object? error;
  final ValueChanged<int> onExpand;
  final ValueChanged<String> onSelect;
  final VoidCallback onCollapse;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final evidence = _list(node['evidence']);
    final provenance = _list(node['provenance']);
    return Panel(
      title: '${_typeLabel(_s(node['type']))}：${_s(node['label'], '（未命名）')}',
      trailing: IconButton(
        tooltip: '关闭详情',
        onPressed: onClose,
        icon: const Icon(Icons.close),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_s(node['claim']).isNotEmpty)
            Text(
              _s(node['claim']),
              style: theme.textTheme.bodyMedium,
            ),
          if (_s(node['detail']).isNotEmpty)
            Text(
              '详细记录：${_s(node['detail'])}',
              style: theme.textTheme.bodySmall,
            ),
          const SizedBox(height: 6),
          Text('来源对象', style: theme.textTheme.labelLarge),
          for (final ref in provenance)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 2),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _s(ref['label'], '（无标题）'),
                    style: theme.textTheme.bodySmall,
                  ),
                  Text(
                    '${_s(ref['object_type'])}'
                    '${_s(ref['detail']).isEmpty ? '' : ' · ${_s(ref['detail'])}'}'
                    '${_s(ref['url']).isEmpty ? '' : ' · ${_s(ref['url'])}'}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 6),
          Text('原文证据', style: theme.textTheme.labelLarge),
          if (evidence.isEmpty)
            Text(
              '这个节点没有可核对的逐字引文。',
              style: theme.textTheme.bodySmall,
            )
          else
            for (final item in evidence)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _s(item['quote']).isEmpty
                          ? '引文不可用：${_evidenceStatusLabel(_s(item['status']))}'
                          : '“${_s(item['quote'])}”',
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontStyle: _s(item['quote']).isEmpty
                            ? FontStyle.normal
                            : FontStyle.italic,
                      ),
                    ),
                    Text(
                      '第 ${_i(item['page_no'])} 页 · '
                      '${_evidenceStatusLabel(_s(item['status']))}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            children: [
              OutlinedButton(
                onPressed: expanding ? null : () => onExpand(1),
                child: const Text('展开邻居（1 层）'),
              ),
              OutlinedButton(
                onPressed: expanding ? null : () => onExpand(2),
                child: const Text('展开邻居（2 层）'),
              ),
              if (expanded != null)
                TextButton(
                  onPressed: onCollapse,
                  child: const Text('收起邻居'),
                ),
            ],
          ),
          if (expanding)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '正在读取邻居…',
                style: theme.textTheme.bodySmall,
              ),
            ),
          if (error != null) ...[
            const SizedBox(height: 8),
            ErrorView(error: error!, onRetry: () => onExpand(1)),
          ],
          if (expanded != null) ...[
            const SizedBox(height: 8),
            Text(
              '邻居：${_list(expanded!['nodes']).length} 个节点、'
              '${_list(expanded!['edges']).length} 条边',
              style: theme.textTheme.labelLarge,
            ),
            for (final item in _list(expanded!['nodes']))
              if (_s(item['id']) != _s(node['id']))
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  title: Text(
                    '〔${_typeLabel(_s(item['type']))}〕'
                    '${_s(item['label'], '（未命名）')}',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                  subtitle: Text(
                    '来源 ${_list(item['provenance']).length} 项'
                    '${_list(item['evidence']).isNotEmpty ? ' · 含原文引文' : ''}',
                  ),
                  onTap: () => onSelect(_s(item['id'])),
                ),
          ],
        ],
      ),
    );
  }

  static String _evidenceStatusLabel(String status) => switch (status) {
    'current' => '当前来源',
    'superseded_version' => '论文已换版',
    'superseded_parse' => '解析已更新',
    'missing' => '来源缺失',
    _ => status,
  };
}

// ---------------------------------------------------------------------------
// MindmapPanel: deterministic client-side mind map from a paper version
// ---------------------------------------------------------------------------

class _MindmapTab extends StatelessWidget {
  const _MindmapTab({required this.project});

  final Project project;

  @override
  Widget build(BuildContext context) {
    return ResourceView<List<Paper>>(
      loadingLabel: '正在读取文献列表…',
      load: () async {
        final state = AppScope.read(context);
        try {
          final payload = _map(
            await state.api.get('/projects/${project.id}/papers?limit=100'),
          );
          return [
            for (final item in _list(payload['items']))
              Paper.fromJson(item, projectId: project.id),
          ];
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, papers, reload) => _MindmapBody(
        project: project,
        papers: papers,
        reload: reload,
      ),
    );
  }
}

class _MindmapBody extends StatefulWidget {
  const _MindmapBody({
    required this.project,
    required this.papers,
    required this.reload,
  });

  final Project project;
  final List<Paper> papers;
  final Future<void> Function() reload;

  @override
  State<_MindmapBody> createState() => _MindmapBodyState();
}

class _MindmapBodyState extends State<_MindmapBody> {
  Paper? _paper;
  _MindmapResult? _mindmap;
  bool _generating = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    for (final paper in widget.papers) {
      if (paper.currentVersion != null) {
        _paper = paper;
        break;
      }
    }
    _paper ??= widget.papers.isEmpty ? null : widget.papers.first;
  }

  Future<List<Map<String, dynamic>>> _loadBlocks(String base) async {
    final api = AppScope.read(context).api;
    final items = <Map<String, dynamic>>[];
    var total = 1;
    while (items.length < total) {
      final page = _map(
        await api.get('$base/blocks?limit=2000&offset=${items.length}'),
      );
      total = _i(page['total']);
      final pageItems = _list(page['items']);
      if (pageItems.isEmpty) break;
      items.addAll(pageItems);
    }
    return items;
  }

  Future<void> _generate() async {
    final paper = _paper;
    final version = paper?.currentVersion;
    if (paper == null || version == null) return;
    setState(() {
      _generating = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final base =
          '/projects/${widget.project.id}/papers/${paper.id}/versions/${version.id}';
      final structure = _map(await api.get('$base/structure'));
      final parseJobId = _s(version.raw['current_parse_job_id']);
      final current = _s(structure['version_id']) == version.id &&
          _s(structure['parse_job_id']) == parseJobId;
      final headings = current
          ? [
              for (final item in _list(structure['items']))
                if (_s(item['kind']) == 'section_header') item,
            ]
          : <Map<String, dynamic>>[];
      final blocks = await _loadBlocks(base);
      final map = _buildMindmap(
        title: paper.title,
        filename: version.filename,
        headings: headings,
        blocks: blocks,
      );
      if (!mounted) return;
      setState(() => _mindmap = map);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _mindmap = null;
        _error = error;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _mindmap = null;
          _error = error;
        });
      }
    } finally {
      if (mounted) setState(() => _generating = false);
    }
  }

  void _select(Paper? paper) {
    setState(() {
      _paper = paper;
      _mindmap = null;
      _error = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final paper = _paper;
    final version = paper?.currentVersion;
    final map = _mindmap;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '结构导图',
          subtitle: '从当前 PDF 版本的章节或文本块生成，节点可回到原文',
          actions: [
            IconButton(
              tooltip: '刷新文献列表',
              onPressed: widget.reload,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (widget.papers.isEmpty)
          Panel(
            child: EmptyView(
              message: '项目里还没有文献，无法生成结构导图。',
              icon: Icons.menu_book_outlined,
            ),
          )
        else ...[
          Panel(
            title: '选择文献版本',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DropdownButtonFormField<String>(
                  initialValue: paper?.id,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '文献',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                  items: [
                    for (final item in widget.papers)
                      DropdownMenuItem(
                        value: item.id,
                        child: Text(
                          item.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: (id) {
                    if (id == null) return;
                    for (final item in widget.papers) {
                      if (item.id == id) {
                        _select(item);
                        return;
                      }
                    }
                  },
                ),
                if (version != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    '当前版本 v${version.versionNo} · '
                    '${version.filename} · ${formatBytes(version.sizeBytes)}'
                    '${version.pageCount != null ? ' · ${version.pageCount} 页' : ''}',
                    style: theme.textTheme.bodySmall,
                  ),
                ] else ...[
                  const SizedBox(height: 8),
                  Text(
                    '这篇文献没有 PDF 版本，无法生成结构导图。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ],
                const SizedBox(height: 8),
                Text(
                  '从当前 PDF 版本的章节或文本块生成，最多 8 个顶层分组、'
                  '40 个节点、3 层；节点可查看原文。',
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 8),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    onPressed: version == null || _generating
                        ? null
                        : _generate,
                    icon: const Icon(Icons.account_tree_outlined),
                    label: Text(_generating ? '正在生成…' : '生成结构导图'),
                  ),
                ),
              ],
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: 12),
            ErrorView(error: _error!, onRetry: _generate),
          ],
          if (map != null) ...[
            const SizedBox(height: 12),
            if (map.source == 'empty')
              Panel(
                child: EmptyView(
                  message: '这个版本没有可用于生成结构导图的章节或文本块。',
                  icon: Icons.account_tree_outlined,
                ),
              )
            else
              Panel(
                title: '导图',
                subtitle: map.source == 'structure'
                    ? '已按章节结构生成。共 ${map.nodes.length} 个节点。'
                    : '此版本没有可用的章节结构，已按页分组。共 ${map.nodes.length} 个节点。',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (map.truncated)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 8),
                        child: ModuleNotice(
                          message: '已截断：最多显示 8 个顶层分组、40 个节点、3 层。'
                              '${map.truncatedSections > 0 ? ' 省略 ${map.truncatedSections} 个顶层分组。' : ''}'
                              '${map.truncatedChildren > 0 ? ' 省略 ${map.truncatedChildren} 个文本块。' : ''}',
                          icon: Icons.warning_amber_outlined,
                        ),
                      ),
                    for (final node in map.nodes)
                      InkWell(
                        onTap: node.fullText == null || node.fullText!.isEmpty
                            ? null
                            : () => _showText(context, node.fullText!),
                        borderRadius: BorderRadius.circular(8),
                        child: Padding(
                          padding: EdgeInsets.only(
                            left: (node.depth - 1) * 20,
                            top: 5,
                            bottom: 5,
                            right: 4,
                          ),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Icon(
                                _mindKindIcon(node.kind),
                                size: 16,
                                color: theme.colorScheme.primary,
                              ),
                              const SizedBox(width: 6),
                              Expanded(
                                child: Text(
                                  node.label,
                                  style: theme.textTheme.bodySmall?.copyWith(
                                    fontWeight: node.kind == 'root'
                                        ? FontWeight.w700
                                        : FontWeight.w400,
                                  ),
                                ),
                              ),
                              if (node.pageNo != null)
                                Text(
                                  '第 ${node.pageNo} 页',
                                  style: theme.textTheme.bodySmall?.copyWith(
                                    color: theme.colorScheme.onSurfaceVariant,
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                  ],
                ),
              ),
          ],
        ],
      ],
    );
  }

  static IconData _mindKindIcon(String kind) => switch (kind) {
    'root' => Icons.menu_book_outlined,
    'section' => Icons.article_outlined,
    'page' => Icons.description_outlined,
    _ => Icons.notes_outlined,
  };

  Future<void> _showText(BuildContext context, String text) async {
    await showDialog<void>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('原文片段'),
        content: ConstrainedBox(
          constraints: const BoxConstraints(maxHeight: 420),
          child: SingleChildScrollView(child: SelectableText(text)),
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

// --- Mindmap builder (faithful port of web/src/lib/mindmap.ts) ---------------

const _mindMaxTopLevel = 8;
const _mindMaxNodes = 40;
const _mindMaxDepth = 3;
const _mindLabelChars = 60;

const _mindSkipKinds = {
  'section_header',
  'table',
  'page_header',
  'page_footer',
};

class _MiniBlock {
  const _MiniBlock({
    required this.id,
    required this.seq,
    required this.pageNo,
    required this.kind,
    required this.text,
  });

  final String id;
  final int seq;
  final int pageNo;
  final String kind;
  final String text;
}

class _MiniHeading {
  const _MiniHeading({
    required this.id,
    required this.seq,
    required this.pageNo,
    required this.title,
  });

  final String id;
  final int seq;
  final int pageNo;
  final String title;
}

class _MindNode {
  const _MindNode({
    required this.id,
    required this.kind,
    required this.depth,
    required this.parentId,
    required this.label,
    this.fullText,
    this.blockId,
    this.pageNo,
  });

  final String id;
  final String kind;
  final int depth;
  final String? parentId;
  final String label;
  final String? fullText;
  final String? blockId;
  final int? pageNo;
}

class _MindmapResult {
  const _MindmapResult({
    required this.nodes,
    required this.rootId,
    required this.source,
    required this.truncated,
    required this.truncatedSections,
    required this.truncatedChildren,
  });

  final List<_MindNode> nodes;
  final String? rootId;
  final String source;
  final bool truncated;
  final int truncatedSections;
  final int truncatedChildren;
}

String _flatText(dynamic value) {
  final text = (value ?? '').toString();
  final buffer = StringBuffer();
  for (final rune in text.runes) {
    if (rune <= 0x1f ||
        rune == 0x7f ||
        (rune >= 0x200b && rune <= 0x200d) ||
        rune == 0xfeff) {
      continue;
    }
    buffer.writeCharCode(rune);
  }
  return buffer.toString().replaceAll(RegExp(r'\s+'), ' ').trim();
}

({String label, bool truncated}) _labelOf(String text) {
  final chars = text.runes.toList();
  if (chars.length <= _mindLabelChars) {
    return (label: text, truncated: false);
  }
  final label = String.fromCharCodes(chars.take(_mindLabelChars));
  return (label: '$label…', truncated: true);
}

_MindmapResult _buildMindmap({
  required String? title,
  required String? filename,
  required List<Map<String, dynamic>> headings,
  required List<Map<String, dynamic>> blocks,
}) {
  final flatBlocks = [
    for (final block in blocks)
      _MiniBlock(
        id: _s(block['id']),
        seq: _i(block['seq']),
        pageNo: _i(block['page_no']),
        kind: _s(block['kind']),
        text: _flatText(block['text']),
      ),
  ]..removeWhere((block) => block.text.isEmpty);
  flatBlocks.sort(
    (a, b) =>
        a.pageNo != b.pageNo
        ? a.pageNo - b.pageNo
        : a.seq - b.seq,
  );

  final flatHeadings = [
    for (final heading in headings)
      _MiniHeading(
        id: _s(heading['id']),
        seq: _i(heading['seq']),
        pageNo: _i(heading['page_no']),
        title: _flatText(heading['title']),
      ),
  ]..removeWhere((heading) => heading.title.isEmpty);
  flatHeadings.sort(
    (a, b) =>
        a.pageNo != b.pageNo
        ? a.pageNo - b.pageNo
        : a.seq - b.seq,
  );

  if (flatBlocks.isEmpty && flatHeadings.isEmpty) {
    return const _MindmapResult(
      nodes: [],
      rootId: null,
      source: 'empty',
      truncated: false,
      truncatedSections: 0,
      truncatedChildren: 0,
    );
  }

  final rootText = _flatText(title).isNotEmpty
      ? _flatText(title)
      : _flatText(filename).isNotEmpty
      ? _flatText(filename)
      : '未命名文献';
  final root = _MindNode(
    id: 'root',
    kind: 'root',
    depth: 1,
    parentId: null,
    label: _labelOf(rootText).label,
    fullText: rootText,
  );
  final nodes = <_MindNode>[root];

  if (flatHeadings.isNotEmpty) {
    final bySeq = [...flatHeadings]
      ..sort(
        (a, b) =>
            a.seq != b.seq ? a.seq - b.seq : a.pageNo - b.pageNo,
      );
    final kept = flatHeadings.take(_mindMaxTopLevel).toList();
    final truncatedSections = flatHeadings.length - kept.length;
    final groups = <List<_MiniBlock>>[];
    for (final heading in kept) {
      _MiniHeading? next;
      for (final candidate in bySeq) {
        if (candidate.seq > heading.seq) {
          next = candidate;
          break;
        }
      }
      final children = [
        for (final block in flatBlocks)
          if (!_mindSkipKinds.contains(block.kind) &&
              block.seq > heading.seq &&
              (next == null || block.seq < next.seq))
            block,
      ]..sort(
        (a, b) =>
            a.pageNo != b.pageNo
            ? a.pageNo - b.pageNo
            : a.seq - b.seq,
      );
      groups.add(children);
    }
    for (final heading in kept) {
      nodes.add(
        _MindNode(
          id: 'section:${heading.id}',
          kind: 'section',
          depth: 2,
          parentId: root.id,
          label: _labelOf(heading.title).label,
          fullText: heading.title,
          blockId: heading.id,
          pageNo: heading.pageNo,
        ),
      );
    }
    final parents = [for (final heading in kept) 'section:${heading.id}'];
    final truncatedChildren = _appendChildren(
      nodes,
      groups,
      parents,
    );
    return _MindmapResult(
      nodes: nodes,
      rootId: root.id,
      source: 'structure',
      truncated: truncatedSections > 0 || truncatedChildren > 0,
      truncatedSections: truncatedSections,
      truncatedChildren: truncatedChildren,
    );
  }

  final byPage = <int, List<_MiniBlock>>{};
  for (final block in flatBlocks) {
    byPage.putIfAbsent(block.pageNo, () => []).add(block);
  }
  final pages = byPage.keys.toList()..sort();
  final kept = pages.take(_mindMaxTopLevel).toList();
  final truncatedSections = pages.length - kept.length;
  final groups = [
    for (final pageNo in kept) byPage[pageNo]!,
  ];
  for (final pageNo in kept) {
    nodes.add(
      _MindNode(
        id: 'page:$pageNo',
        kind: 'page',
        depth: 2,
        parentId: root.id,
        label: '第 $pageNo 页',
        pageNo: pageNo,
      ),
    );
  }
  final parents = [for (final pageNo in kept) 'page:$pageNo'];
  final truncatedChildren = _appendChildren(nodes, groups, parents);
  return _MindmapResult(
    nodes: nodes,
    rootId: root.id,
    source: 'pages',
    truncated: truncatedSections > 0 || truncatedChildren > 0,
    truncatedSections: truncatedSections,
    truncatedChildren: truncatedChildren,
  );
}

int _appendChildren(
  List<_MindNode> nodes,
  List<List<_MiniBlock>> groups,
  List<String> parents,
) {
  final cursor = List<int>.filled(groups.length, 0);
  var remaining = _mindMaxNodes - nodes.length;
  var added = true;
  while (remaining > 0 && added) {
    added = false;
    for (var index = 0; index < groups.length && remaining > 0; index++) {
      final group = groups[index];
      if (cursor[index] >= group.length) continue;
      final block = group[cursor[index]];
      nodes.add(
        _MindNode(
          id: 'block:${block.id}',
          kind: 'block',
          depth: _mindMaxDepth,
          parentId: parents[index],
          label: _labelOf(block.text).label,
          fullText: block.text,
          blockId: block.id,
          pageNo: block.pageNo,
        ),
      );
      cursor[index]++;
      remaining--;
      added = true;
    }
  }
  var omitted = 0;
  for (var index = 0; index < groups.length; index++) {
    omitted += groups[index].length - cursor[index];
  }
  return omitted;
}

// ---------------------------------------------------------------------------
// EXTRA-07: Debate
// ---------------------------------------------------------------------------

class _DebateTab extends StatefulWidget {
  const _DebateTab({required this.project, required this.canRun});

  final Project project;
  final bool canRun;

  @override
  State<_DebateTab> createState() => _DebateTabState();
}

class _DebateTabState extends State<_DebateTab> {
  final _question = TextEditingController();
  bool _busy = false;
  Object? _error;
  Map<String, dynamic>? _result;

  @override
  void dispose() {
    _question.dispose();
    super.dispose();
  }

  Future<void> _generate() async {
    final question = _question.text.trim();
    if (question.isEmpty) {
      setState(() => _error = '请先填写辩论问题。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
    });
    try {
      final result = _map(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/debate',
          body: {'question': question},
        ),
      );
      if (!mounted) return;
      setState(() => _result = result);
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
    final result = _result;
    final sourceCounts = result == null
        ? null
        : {
            'paper': _list(result['sources'])
                .where((item) => _s(item['kind']) == 'paper')
                .length,
            'note': _list(result['sources'])
                .where((item) => _s(item['kind']) == 'note')
                .length,
            'claim': _list(result['sources'])
                .where((item) => _s(item['kind']) == 'claim')
                .length,
          };
    final emptyContext =
        _error is ApiException &&
        (_error as ApiException).code == 'no_debate_evidence';
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '研究辩论',
          subtitle: 'AI 模拟辩论，非真实同行评审',
        ),
        Panel(
          child: Text(
            'AI 模拟辩论，非真实同行评审。角色发言由模型基于本项目证据生成，'
            '引文经服务端逐字核对；结果不构成评审结论，也不代表任何真实评审人。',
            style: theme.textTheme.bodySmall,
          ),
        ),
        const SizedBox(height: 12),
        if (!widget.canRun)
          const ModuleNotice(
            message: '辩论需要“运行”权限，且项目未归档。',
          )
        else
          Panel(
            title: '辩论问题',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: _question,
                  minLines: 3,
                  maxLines: 6,
                  maxLength: 500,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    hintText: '例如：这个方法在我们的数据上还成立吗？',
                    border: OutlineInputBorder(),
                  ),
                  onChanged: (_) => setState(() {
                    _error = null;
                    _result = null;
                  }),
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    onPressed: _busy ? null : _generate,
                    icon: const Icon(Icons.forum_outlined),
                    label: Text(_busy ? '正在辩论…' : '开始辩论'),
                  ),
                ),
              ],
            ),
          ),
        if (_busy) ...[
          const SizedBox(height: 12),
          const LoadingView(label: '正在组织多角色辩论…'),
        ],
        if (_error != null && !emptyContext) ...[
          const SizedBox(height: 12),
          ErrorView(error: _error!, onRetry: _generate),
        ],
        if (emptyContext) ...[
          const SizedBox(height: 12),
          Panel(
            child: EmptyView(
              message: (_error as ApiException).message,
              icon: Icons.forum_outlined,
            ),
          ),
        ],
        if (result != null && _list(result['turns']).isEmpty) ...[
          const SizedBox(height: 12),
          Text(
            '模型没有返回可用的辩论内容，请重试。',
            style: theme.textTheme.bodySmall,
          ),
        ],
        if (result != null && sourceCounts != null && _list(result['turns']).isNotEmpty) ...[
          const SizedBox(height: 12),
          Text(
            '证据池：已解析原文 ${sourceCounts['paper']} 处 · '
            '笔记 ${sourceCounts['note']} 条 · '
            '研究假设 ${sourceCounts['claim']} 条，共 '
            '${_list(result['sources']).length} 条；服务端已逐条核对引文。',
            style: theme.textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          for (var index = 0; index < _list(result['turns']).length; index++)
            _DebateTurn(turn: _list(result['turns'])[index], index: index),
          if (_i(result['dropped_turns']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '有 ${_i(result['dropped_turns'])} 个角色的发言因没有可核对的证据被整段舍弃。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
            ),
          if (_i(result['dropped_evidence']) > 0)
            Text(
              '共丢弃 ${_i(result['dropped_evidence'])} 条无法核对的引文。',
              style: theme.textTheme.bodySmall,
            ),
          if (_list(result['warnings']).isNotEmpty)
            for (final warning in _list(result['warnings']))
              Text(
                _s(warning),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
          const SizedBox(height: 6),
          Text(
            '模型：${_s(result['model'], '未知')}'
            '（输入 ${_s(_map(result['usage'])['input_tokens'], '未知')} / '
            '输出 ${_s(_map(result['usage'])['output_tokens'], '未知')} tokens）',
            style: theme.textTheme.bodySmall,
          ),
        ],
      ],
    );
  }
}

class _DebateTurn extends StatelessWidget {
  const _DebateTurn({required this.turn, required this.index});

  final Map<String, dynamic> turn;
  final int index;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final openQuestions = _list(turn['open_questions']);
    final evidence = _list(turn['evidence']);
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    _s(turn['role_label'], _s(turn['role'], '角色 $index')),
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                StatusBadge(
                  label: '不确定度：${_s(turn['uncertainty_label'])}（模型自评）',
                  tone: BadgeTone.info,
                ),
              ],
            ),
            const SizedBox(height: 6),
            SelectableText(
              _s(turn['text']),
              style: theme.textTheme.bodyMedium,
            ),
            const SizedBox(height: 6),
            Text('证据', style: theme.textTheme.labelLarge),
            if (evidence.isEmpty)
              Text(
                '没有可核对的证据。',
                style: theme.textTheme.bodySmall,
              )
            else
              for (final item in evidence)
                Padding(
                  padding: const EdgeInsets.only(top: 3),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${_s(item['label'], '来源')}：'
                        '“${_s(item['quote'])}”',
                        style: theme.textTheme.bodySmall,
                      ),
                      if (_ni(item['page_no']) != null)
                        Text(
                          '第 ${_i(item['page_no'])} 页',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                    ],
                  ),
                ),
            if (_i(turn['dropped_evidence']) > 0)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '本回合有 ${_i(turn['dropped_evidence'])} 条引文未能在来源中逐字核对，已丢弃。',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            if (openQuestions.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text('仍待确认', style: theme.textTheme.labelLarge),
              for (final question in openQuestions)
                Text('· ${_s(question)}', style: theme.textTheme.bodySmall),
            ],
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// AnalysisPanel: literature analysis executions
// ---------------------------------------------------------------------------

const _analysisPageSize = 8;

const _analysisStatusLabels = <String, String>{
  'queued': '排队中',
  'running': '分析中',
  'succeeded': '已完成',
  'failed': '分析失败',
  'cancelled': '已取消',
};

const _analysisReasonLabels = <String, String>{
  'no_readable_papers': '项目中没有已解析的可读文献。',
  'insufficient_evidence': '材料不足，没有生成结论。',
  'source_changed': '分析期间文献有变更，请发起新的分析。',
  'model_outcome_unknown': '模型请求结果未知，未自动补发。',
  'model_not_configured': '服务器没有配置模型。',
  'model_rate_limited': '已达到模型调用额度。',
  'project_archived': '项目已归档。',
  'report_published': '报告已保存。',
  'user_cancelled': '已取消；不会发布后续结果。',
  'step_limit': '已用完分析轮次。',
  'invalid_external_decision': '模型请求了未授权或不可用的公开搜索。',
  'access_changed': '分析期间权限或项目状态发生变化。',
};

const _externalStatusLabels = <String, String>{
  'pending': '等待 Crossref 结果',
  'results': '已获取 Crossref 阅读线索',
  'no_match': 'Crossref 未找到匹配的文献',
  'search_rate_limited': '已达到搜索额度，未发送公开检索',
  'outcome_unknown': '公开检索结果未知，未重新发送',
  'cancelled': '公开检索结果已停止接收',
};

const _evidenceStatusLabels = <String, String>{
  'current': '当前',
  'superseded_version': 'PDF 已换版',
  'superseded_parse': 'PDF 已重新解析',
  'missing': '来源已不可用',
};

class _AnalysisTab extends StatefulWidget {
  const _AnalysisTab({
    required this.project,
    required this.canWrite,
    required this.canRun,
  });

  final Project project;
  final bool canWrite;
  final bool canRun;

  @override
  State<_AnalysisTab> createState() => _AnalysisTabState();
}

class _AnalysisTabState extends State<_AnalysisTab> {
  final _question = TextEditingController();
  final _keywords = TextEditingController();
  late Future<List<Map<String, dynamic>>> _future;
  int _offset = 0;
  String? _selected;
  bool _publicSearch = false;
  bool _submitting = false;
  String? _formError;
  Object? _submitError;

  @override
  void initState() {
    super.initState();
    _future = _loadRuns();
  }

  @override
  void dispose() {
    _question.dispose();
    _keywords.dispose();
    super.dispose();
  }

  Future<List<Map<String, dynamic>>> _loadRuns() async {
    final state = AppScope.read(context);
    try {
      return _list(
        await state.api.get(
          '/projects/${widget.project.id}/agent-executions'
          '?automatic=true&offset=$_offset&limit=${_analysisPageSize + 1}',
        ),
      );
    } on ApiException catch (error) {
      if (error.status == 401) await state.expireSession();
      rethrow;
    }
  }

  Future<void> _submit() async {
    final question = _question.text.trim();
    final keywords = _keywords.text.trim();
    if (question.isEmpty) {
      setState(() => _formError = '请填写研究问题。');
      return;
    }
    if (_publicSearch && keywords.isEmpty) {
      setState(() => _formError = '允许公开检索时必须填写可公开关键词。');
      return;
    }
    setState(() {
      _submitting = true;
      _formError = null;
      _submitError = null;
    });
    try {
      final response = _map(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/agent-executions/analysis',
          body: {
            'question': question,
            'automatic': true,
            if (_publicSearch) 'public_keywords': keywords,
          },
        ),
      );
      if (!mounted) return;
      final executionId = _s(_map(response['execution'])['id']);
      setState(() {
        _selected = executionId.isEmpty ? null : executionId;
        _offset = 0;
        _future = _loadRuns();
        _question.clear();
        _keywords.clear();
        _publicSearch = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _submitError = error);
    } catch (error) {
      if (mounted) setState(() => _submitError = error);
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  void _changePage(int offset) {
    setState(() {
      _offset = offset;
      _selected = null;
      _future = _loadRuns();
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final page = _offset ~/ _analysisPageSize + 1;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '项目文献分析',
          subtitle: '后台分析进度与报告出处',
        ),
        if (widget.canRun)
          Panel(
            title: '开始后台分析',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: _question,
                  minLines: 3,
                  maxLines: 6,
                  maxLength: 1000,
                  enabled: !_submitting,
                  decoration: const InputDecoration(
                    labelText: '研究问题',
                    border: OutlineInputBorder(),
                  ),
                ),
                Text(
                  '分析会将项目内相关 PDF 摘录发给已配置的模型服务。'
                  '取消不能撤销已发调用或其费用。',
                  style: theme.textTheme.bodySmall,
                ),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _publicSearch,
                  onChanged: _submitting
                      ? null
                      : (value) =>
                            setState(() => _publicSearch = value ?? false),
                  title: const Text('允许公开文献检索'),
                  dense: true,
                ),
                if (_publicSearch)
                  TextField(
                    controller: _keywords,
                    maxLength: 120,
                    enabled: !_submitting,
                    decoration: const InputDecoration(
                      labelText: '可公开关键词',
                      helperText: '只有这里填写的关键词会发给 Crossref，请勿输入未公开内容。结果仅是阅读线索。',
                      border: OutlineInputBorder(),
                    ),
                  ),
                if (_formError != null)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 6),
                    child: Text(
                      _formError!,
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                  ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    onPressed: _submitting ? null : _submit,
                    icon: const Icon(Icons.play_arrow_outlined),
                    label: Text(_submitting ? '正在提交…' : '开始后台分析'),
                  ),
                ),
              ],
            ),
          )
        else
          const ModuleNotice(
            message: '开始分析需要“运行”权限，且项目未归档。',
          ),
        if (_submitError != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _submitError!),
        ],
        const SizedBox(height: 12),
        FutureBuilder<List<Map<String, dynamic>>>(
          future: _future,
          builder: (context, snapshot) {
            if (snapshot.connectionState != ConnectionState.done) {
              return const LoadingView(label: '正在读取分析历史…');
            }
            if (snapshot.hasError) {
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ErrorView(
                    error: snapshot.error!,
                    onRetry: () => setState(() => _future = _loadRuns()),
                  ),
                  Text(
                    '分析历史暂时无法读取；已保存的运行不会因此丢失。',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              );
            }
            final data = snapshot.data ?? const [];
            final pageRuns = data.take(_analysisPageSize).toList();
            final hasMore = data.length > _analysisPageSize;
            String? current;
            if (_selected != null &&
                pageRuns.any((run) => _s(run['id']) == _selected)) {
              current = _selected;
            } else if (pageRuns.isNotEmpty) {
              current = _s(pageRuns.first['id']);
            }
            if (pageRuns.isEmpty) {
              return Panel(
                child: EmptyView(
                  message: widget.canRun
                      ? '还没有后台分析。填写研究问题后即可开始，进度会在后台推进。'
                      : '这个项目还没有后台分析记录。',
                  icon: Icons.analytics_outlined,
                ),
              );
            }
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DropdownButtonFormField<String>(
                  initialValue: current,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '选择分析记录',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                  items: [
                    for (final run in pageRuns)
                      DropdownMenuItem(
                        value: _s(run['id']),
                        child: Text(
                          '${formatTime(dateOf(run['created_at']))} · '
                          '${_analysisStatusLabels[_s(run['status'])] ?? _s(run['status'])}',
                        ),
                      ),
                  ],
                  onChanged: (id) => setState(() => _selected = id),
                ),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    OutlinedButton.icon(
                      onPressed: () =>
                          setState(() => _future = _loadRuns()),
                      icon: const Icon(Icons.refresh, size: 18),
                      label: const Text('刷新分析历史'),
                    ),
                    if (_offset > 0)
                      TextButton(
                        onPressed: () =>
                            _changePage(_offset - _analysisPageSize),
                        child: const Text('上一页分析'),
                      ),
                    if (_offset > 0 || hasMore)
                      Text('第 $page 页', style: theme.textTheme.bodySmall),
                    if (hasMore)
                      TextButton(
                        onPressed: () =>
                            _changePage(_offset + _analysisPageSize),
                        child: const Text('下一页分析'),
                      ),
                  ],
                ),
                const SizedBox(height: 8),
                if (current != null)
                  _AnalysisDetail(
                    key: ValueKey(current),
                    projectId: widget.project.id,
                    executionId: current,
                    canWrite: widget.canWrite,
                    canRun: widget.canRun,
                    onChanged: () async {
                      if (mounted) {
                        setState(() => _future = _loadRuns());
                      }
                    },
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}

class _AnalysisDetail extends StatefulWidget {
  const _AnalysisDetail({
    super.key,
    required this.projectId,
    required this.executionId,
    required this.canWrite,
    required this.canRun,
    required this.onChanged,
  });

  final String projectId;
  final String executionId;
  final bool canWrite;
  final bool canRun;
  final Future<void> Function() onChanged;

  @override
  State<_AnalysisDetail> createState() => _AnalysisDetailState();
}

class _AnalysisDetailState extends State<_AnalysisDetail> {
  Map<String, dynamic>? _data;
  Object? _error;
  bool _loading = true;
  bool _busy = false;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load({bool silent = false}) async {
    _timer?.cancel();
    if (!silent && mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final data = _map(
        await AppScope.read(context).api.get(
          '/projects/${widget.projectId}/agent-executions/'
          '${widget.executionId}',
        ),
      );
      if (!mounted) return;
      setState(() {
        _data = data;
        _loading = false;
        _error = null;
      });
      final status = _s(_map(data['execution'])['status']);
      if ((status == 'queued' || status == 'running') && mounted) {
        _timer = Timer(const Duration(seconds: 5), () {
          if (mounted) _load(silent: true);
        });
      }
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _cancel() async {
    final confirmed = await confirmAction(
      context,
      title: '取消分析',
      message: '取消这次后台分析？已发出的模型调用不会被撤销。',
      confirmLabel: '取消分析',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.projectId}/agent-executions/'
        '${widget.executionId}/cancel',
      );
      await _load(silent: true);
      await widget.onChanged();
      if (mounted) showSuccessSnack(context, '分析已取消');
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

  Future<void> _download(Map<String, dynamic> artifact) async {
    setState(() => _busy = true);
    try {
      final result = await AppScope.read(context).api.fetchBytes(
        '/projects/${widget.projectId}/agent-executions/'
        '${widget.executionId}/artifacts/${_s(artifact['id'])}/file',
      );
      if (!mounted) return;
      final text = utf8.decode(result.bytes, allowMalformed: true);
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text('分析报告 · 版本 ${_i(artifact['version_no'])}'),
          content: ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 460),
            child: SingleChildScrollView(child: SelectableText(text)),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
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
    if (_loading) return const LoadingView(label: '正在读取分析详情…');
    if (_error != null) {
      return ErrorView(error: _error!, onRetry: _load);
    }
    final data = _data;
    if (data == null) {
      return const EmptyView(message: '没有分析详情。');
    }
    final execution = _map(data['execution']);
    final analysis = data['analysis'] == null
        ? null
        : _map(data['analysis']);
    final status = _s(execution['status']);
    final active = status == 'queued' || status == 'running';
    final ownerId = _s(execution['created_by']);
    final currentUserId = AppScope.read(context).user?.id;
    final isOwner = currentUserId != null && ownerId == currentUserId;
    final evidence = _list(data['evidence']);
    final artifacts = _list(data['artifacts']);
    final leads = analysis == null ? <Map<String, dynamic>>[] : _list(analysis['external_leads']);
    final reason = analysis == null ? '' : _s(analysis['reason']);
    final externalStatus = analysis == null ? '' : _s(analysis['external_status']);
    final phase = analysis == null ? '' : _s(analysis['phase']);
    final externalInFlight = analysis != null && _b(analysis['external_in_flight']);

    return Panel(
      title: '分析详情',
      trailing: Text(
        _analysisStatusLabels[status] ?? status,
        style: theme.textTheme.bodySmall,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '已预留 ${analysis == null ? 0 : _i(analysis['step'])} / '
            '${_i(execution['step_budget'])} 轮'
            '${phase == 'in_flight' && !externalInFlight ? ' · 等待模型结果' : ''}'
            '${externalStatus.isEmpty ? '' : ' · ${_externalStatusLabels[externalStatus] ?? '公开检索未能完成'}'}',
            style: theme.textTheme.bodySmall,
          ),
          if (reason.isNotEmpty)
            Text(
              _analysisReasonLabels[reason] ?? '原因：$reason',
              style: theme.textTheme.bodySmall,
            ),
          if (widget.canWrite &&
              widget.canRun &&
              isOwner &&
              active) ...[
            const SizedBox(height: 6),
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton.icon(
                onPressed: _busy ? null : _cancel,
                icon: const Icon(Icons.stop_circle_outlined, size: 18),
                label: const Text('取消分析'),
              ),
            ),
          ],
          if (artifacts.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text('报告', style: theme.textTheme.labelLarge),
            for (final artifact in artifacts)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _busy ? null : () => _download(artifact),
                  icon: const Icon(Icons.download_outlined, size: 18),
                  label: Text('查看分析报告（版本 ${_i(artifact['version_no'])}）'),
                ),
              ),
          ],
          if (evidence.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text('报告出处', style: theme.textTheme.labelLarge),
            for (final item in evidence)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        '第 ${_i(item['page_no'])} 页',
                        style: theme.textTheme.bodySmall,
                      ),
                    ),
                    StatusBadge(
                      label: _evidenceStatusLabels[_s(item['status'])] ??
                          _s(item['status']),
                      tone: _s(item['status']) == 'current'
                          ? BadgeTone.success
                          : BadgeTone.neutral,
                    ),
                  ],
                ),
              ),
          ],
          if (leads.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              '公开阅读线索（不作为报告证据）',
              style: theme.textTheme.labelLarge,
            ),
            for (final lead in leads)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Text(
                  '${_s(lead['title'], '无标题')}'
                  ' · Crossref'
                  '${_ni(lead['year']) == null ? '' : ' · ${_i(lead['year'])}'}'
                  '${_s(lead['doi']).isEmpty ? '' : ' · DOI ${_s(lead['doi'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
          ],
          const SizedBox(height: 6),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () => _load(),
              icon: const Icon(Icons.refresh, size: 18),
              label: const Text('刷新详情'),
            ),
          ),
        ],
      ),
    );
  }
}
