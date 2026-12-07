import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Web experiments group: ExperimentProtocols, ExperimentRuns,
/// ExperimentMemory, ExperimentConsistencyPanel, ExperimentProgress,
/// ExperimentDesignPanel, ExperimentDataPanel, ExperimentTwin,
/// ExperimentMetricCharts and MeetingExperimentControls.
///
/// Every value comes from the live /api/v1 endpoints. Writes are gated by
/// [canWrite] plus, for model/run actions, the workspace run capability and an
/// active project. Nothing is demo data.
class ExperimentModulesPage extends StatelessWidget {
  const ExperimentModulesPage({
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
    final writable = canWrite && project.active;
    final runnable = writable && workspace.canRun;
    return ModuleGroupScaffold(
      title: '实验管理',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: '实验协议',
          child: _ProtocolsTab(project: project, writable: writable),
        ),
        ModuleTab(
          label: '运行记录',
          child: _RunsTab(
            project: project,
            writable: writable,
            runnable: runnable,
          ),
        ),
        ModuleTab(
          label: '实验记忆',
          child: _MemoryTab(project: project, writable: writable),
        ),
        ModuleTab(
          label: '论文分析',
          child: _PaperAnalysisTab(
            project: project,
            writable: writable,
            runnable: runnable,
          ),
        ),
        ModuleTab(
          label: '一致性',
          child: _ConsistencyTab(project: project, runnable: runnable),
        ),
        ModuleTab(
          label: '进度',
          child: _ProgressTab(workspace: workspace),
        ),
        ModuleTab(
          label: '数字孪生',
          child: _TwinTab(project: project, writable: writable),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared helpers

Future<T> _session<T>(BuildContext context, Future<T> Function() action) async {
  try {
    return await action();
  } on ApiException catch (error) {
    if (error.status == 401 && context.mounted) {
      await AppScope.read(context).expireSession();
    }
    rethrow;
  }
}

Future<void> _reportError(BuildContext context, Object error) async {
  if (!context.mounted) return;
  if (error is ApiException && error.status == 401) {
    await AppScope.read(context).expireSession();
    return;
  }
  showErrorSnack(context, error);
}

String _shortId(dynamic value, [int length = 8]) {
  final text = moduleText(value);
  return text.length <= length ? text : text.substring(0, length);
}

String _numText(dynamic value, {int digits = 6}) {
  if (value is num) {
    final number = value.toDouble();
    if (!number.isFinite) return '—';
    if (number == 0) return '0';
    final text = number.toStringAsPrecision(digits);
    if (text.contains('e') || text.contains('E')) return text;
    var trimmed = text;
    if (trimmed.contains('.')) {
      trimmed = trimmed.replaceFirst(RegExp(r'0+$'), '');
      trimmed = trimmed.replaceFirst(RegExp(r'\.$'), '');
    }
    return trimmed;
  }
  final text = moduleText(value);
  return text.isEmpty ? '—' : text;
}

String _pText(dynamic value) {
  if (value == null) return '—';
  if (value is num) {
    if (value < 0.001) return '< 0.001';
    return _numText(value, digits: 4);
  }
  return _numText(value, digits: 4);
}

String _meanSd(Map<String, dynamic> group) {
  final mean = group['mean'];
  if (mean == null) return '—';
  final sd = group['sd'];
  return sd == null ? _numText(mean) : '${_numText(mean)} ± ${_numText(sd)}';
}

String _ciText(dynamic low, dynamic high) =>
    low == null || high == null ? '—' : '${_numText(low)} ~ ${_numText(high)}';

String _joinList(dynamic value, [String separator = '、']) =>
    jsonList(value).map((item) => '$item').join(separator);

const _outcomeLabels = <String, String>{
  'pending': '待观察',
  'completed': '已完成',
  'failed': '失败',
};

const _memoryCategoryLabels = <String, String>{
  'tried': '尝试与配置',
  'outcome': '结果',
  'lesson': '经验教训',
  'decision': '决定与结论',
};

List<Map<String, String>> _templateOptions(
  List<Map<String, dynamic>> templates,
) => [
  for (final template in templates)
    if (moduleText(template['id']).isNotEmpty)
      {
        'id': moduleText(template['id']),
        'label': moduleText(template['label'], moduleText(template['id'])),
      },
];

List<String> _lines(String value) => value
    .split(RegExp(r'\r?\n'))
    .map((item) => item.trim())
    .where((item) => item.isNotEmpty)
    .toList();

List<double>? _numberList(String value) {
  final parts = value
      .split(RegExp(r'[\s,]+'))
      .map((item) => item.trim())
      .where((item) => item.isNotEmpty)
      .toList();
  final numbers = <double>[];
  for (final part in parts) {
    final number = double.tryParse(part);
    if (number == null || !number.isFinite) return null;
    numbers.add(number);
  }
  return numbers;
}

// ---------------------------------------------------------------------------
// ExperimentProtocols (LAB-04 / LAB-05)

class _ProtocolsTab extends StatefulWidget {
  const _ProtocolsTab({required this.project, required this.writable});

  final Project project;
  final bool writable;

  @override
  State<_ProtocolsTab> createState() => _ProtocolsTabState();
}

class _ProtocolsTabState extends State<_ProtocolsTab> {
  final List<Map<String, dynamic>> _items = [];
  final List<Map<String, dynamic>> _templates = [];
  Map<String, dynamic>? _detail;
  bool _loading = true;
  bool _detailLoading = false;
  Object? _error;
  Object? _detailError;

  String get _base => '/projects/${widget.project.id}/experiment-protocols';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        _session(context, () => api.get('$_base?limit=50&offset=0')),
        _session(context, () => api.get('$_base/evaluation-templates')),
      ]);
      if (!mounted) return;
      setState(() {
        _items
          ..clear()
          ..addAll(moduleItems(results[0]));
        _templates
          ..clear()
          ..addAll(moduleListOfMaps(results[1]));
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _select(Map<String, dynamic> item) async {
    final id = moduleText(item['id']);
    if (id.isEmpty) return;
    setState(() {
      _detailLoading = true;
      _detailError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(context, () => api.get('$_base/$id'));
      if (!mounted) return;
      setState(() {
        _detail = moduleMap(data);
        _detailLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _detailError = error;
        _detailLoading = false;
      });
    }
  }

  Future<void> _openEditor() async {
    final saved = await Navigator.of(context).push<bool>(
      MaterialPageRoute<bool>(
        builder: (_) => _ProtocolEditorPage(
          project: widget.project,
          templates: _templates,
          protocol: _detail,
        ),
      ),
    );
    if (saved == true && mounted) {
      await _load();
      final id = moduleText(_detail?['id']);
      if (id.isNotEmpty) await _select({'id': id});
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) {
      return const LoadingView(label: '正在加载实验协议…');
    }
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final templates = _templateOptions(_templates);
    final labels = {
      for (final entry in templates) entry['id']!: entry['label']!,
    };
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '实验协议',
          subtitle: '目标、变量、对照、划分、指标、统计、种子、资源、停止条件与消融；'
              '保存后不可修改，编辑会创建新版本。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _load,
              icon: const Icon(Icons.refresh),
            ),
            if (widget.writable)
              FilledButton.icon(
                onPressed: _openEditor,
                icon: const Icon(Icons.add),
                label: const Text('新建协议'),
              ),
          ],
        ),
        if (!widget.writable)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(
              message: '只读：你的角色或项目状态不允许写入实验协议。',
            ),
          ),
        if (_items.isEmpty)
          const Panel(
            child: EmptyView(
              message: '还没有实验协议。',
              icon: Icons.description_outlined,
            ),
          )
        else
          Panel(
            title: '已有协议',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (var index = 0; index < _items.length; index++) ...[
                  if (index > 0) const Divider(height: 1),
                  _protocolRow(_items[index]),
                ],
              ],
            ),
          ),
        if (_detailLoading) const LoadingView(label: '正在读取协议版本…'),
        if (_detailError != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: ErrorView(error: _detailError!, onRetry: () {
              final id = moduleText(_detail?['id']);
              if (id.isNotEmpty) _select({'id': id});
            }),
          ),
        if (_detail != null) _detailPanel(labels),
        const SizedBox(height: 12),
        Panel(
          title: '样例模板自检',
          subtitle: '只对两组有限数值数组运行固定公式；这是模板自检，不是实验运行，结果不会保存。',
          child: _ProtocolEvalForm(
            projectId: widget.project.id,
            templates: templates,
          ),
        ),
        if (_templates.isNotEmpty) ...[
          const SizedBox(height: 12),
          Panel(
            title: '固定指标定义',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final template in _templates) ...[
                  Text(
                    '${moduleText(template['label'])}（${moduleText(template['id'])}，'
                    '模板版本 ${moduleText(template['version'])}）',
                    style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    moduleText(template['definition']),
                    style: Theme.of(context).textTheme.bodySmall?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 10),
                ],
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _protocolRow(Map<String, dynamic> item) {
    final selected = moduleText(_detail?['id']) == moduleText(item['id']);
    return ListTile(
      contentPadding: EdgeInsets.zero,
      title: Text(moduleText(item['name'], '未命名协议')),
      subtitle: Text(
        '第 ${moduleInt(item['latest_version'], 1)} 版 · '
        '${formatTime(moduleDate(item['created_at']))}',
      ),
      trailing: selected
          ? const StatusBadge(label: '已选', tone: BadgeTone.info)
          : const Icon(Icons.chevron_right),
      onTap: () => _select(item),
    );
  }

  Widget _detailPanel(Map<String, String> labels) {
    final detail = _detail!;
    final versions = moduleListOfMaps(detail['versions']);
    final truncated = moduleBool(detail['versions_truncated']);
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Panel(
        title: '版本历史 · ${moduleText(detail['name'], '未命名协议')}',
        subtitle: '保存为新版本需要基于第 ${moduleInt(detail['latest_version'], 1)} 版。',
        trailing: widget.writable
            ? TextButton.icon(
                onPressed: _openEditor,
                icon: const Icon(Icons.edit_outlined, size: 18),
                label: const Text('保存为新版本'),
              )
            : null,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (versions.isEmpty)
              const EmptyView(message: '没有可显示的版本记录。')
            else
              for (final version in versions)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '第 ${moduleInt(version['version_no'], 1)} 版 · '
                        '${labels[moduleText(moduleMap(version['content'])['evaluation_template_id'])] ?? moduleText(moduleMap(version['content'])['evaluation_template_id'])} · '
                        '${formatTime(moduleDate(version['created_at']))}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        '假设：${moduleText(moduleMap(version['content'])['hypothesis']).isEmpty ? '（显式未知）' : moduleText(moduleMap(version['content'])['hypothesis'])}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
            if (truncated)
              Text(
                '只显示最近 50 个版本。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _ProtocolEvalForm extends StatefulWidget {
  const _ProtocolEvalForm({
    required this.projectId,
    required this.templates,
  });

  final String projectId;
  final List<Map<String, String>> templates;

  @override
  State<_ProtocolEvalForm> createState() => _ProtocolEvalFormState();
}

class _ProtocolEvalFormState extends State<_ProtocolEvalForm> {
  late String _templateId = widget.templates.isEmpty
      ? ''
      : widget.templates.first['id']!;
  final TextEditingController _yTrue = TextEditingController();
  final TextEditingController _yPred = TextEditingController();
  bool _busy = false;
  String? _error;
  Map<String, dynamic>? _result;

  @override
  void dispose() {
    _yTrue.dispose();
    _yPred.dispose();
    super.dispose();
  }

  Future<void> _run() async {
    final trueValues = _numberList(_yTrue.text);
    final predValues = _numberList(_yPred.text);
    if (trueValues == null || predValues == null) {
      setState(() {
        _error = '请输入用逗号或空格分隔的有限数值。';
        _result = null;
      });
      return;
    }
    if (trueValues.isEmpty || predValues.isEmpty) {
      setState(() {
        _error = '真实标签和预测值都不能为空。';
        _result = null;
      });
      return;
    }
    if (trueValues.length > 1000 || predValues.length > 1000) {
      setState(() {
        _error = '每组最多 1000 个数值。';
        _result = null;
      });
      return;
    }
    if (trueValues.length != predValues.length) {
      setState(() {
        _error = '真实标签和预测值必须等长。';
        _result = null;
      });
      return;
    }
    if (trueValues.any((value) => value.abs() > 1e100) ||
        predValues.any((value) => value.abs() > 1e100)) {
      setState(() {
        _error = '数值绝对值不能超过 1e100。';
        _result = null;
      });
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.post(
          '/projects/${widget.projectId}/experiment-protocols/evaluate',
          body: {
            'template_id': _templateId,
            'y_true': trueValues,
            'y_pred': predValues,
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _result = moduleMap(data);
        _busy = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = moduleFailureText(error);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result;
    if (widget.templates.isEmpty) {
      return const EmptyView(
        message: '服务器没有返回可用的评价模板，暂时无法运行模板自检。',
        icon: Icons.calculate_outlined,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DropdownButtonFormField<String>(
          initialValue: _templateId,
          decoration: const InputDecoration(
            labelText: '评价模板',
            border: OutlineInputBorder(),
          ),
          items: [
            for (final template in widget.templates)
              DropdownMenuItem(
                value: template['id'],
                child: Text(template['label']!),
              ),
          ],
          onChanged: _busy
              ? null
              : (value) {
                  if (value != null) setState(() => _templateId = value);
                },
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _yTrue,
          enabled: !_busy,
          maxLines: 2,
          decoration: const InputDecoration(
            labelText: '真实标签（逗号或空格分隔，最多 1000 个）',
            border: OutlineInputBorder(),
          ),
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _yPred,
          enabled: !_busy,
          maxLines: 2,
          decoration: const InputDecoration(
            labelText: '预测值（与真实标签等长）',
            border: OutlineInputBorder(),
          ),
        ),
        const SizedBox(height: 10),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.icon(
            onPressed: _busy ? null : _run,
            icon: _busy
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.calculate_outlined),
            label: Text(_busy ? '正在计算…' : '运行模板检查'),
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: Text(
              _error!,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.error,
              ),
            ),
          ),
        if (result != null)
          Container(
            margin: const EdgeInsets.only(top: 12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.secondaryContainer,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${moduleText(result['template_id'])} · '
                  '模板版本 ${moduleText(result['template_version'])}',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  moduleText(result['definition']),
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 8),
                for (final metric in moduleListOfMaps(result['metrics']))
                  Text(
                    '${moduleText(metric['label'])}：'
                    '${_numText(metric['value'])} ${moduleText(metric['unit'])}',
                    style: theme.textTheme.bodySmall,
                  ),
                if (moduleText(result['note']).isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Text(
                    moduleText(result['note']),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
                const SizedBox(height: 6),
                Text(
                  '这是模板自检，不是实验运行；结果未保存'
                  '（persisted=${moduleBool(result['persisted'])}）。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSecondaryContainer,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

class _MetricRow {
  _MetricRow({
    String nameText = '',
    String definitionText = '',
    this.direction = 'higher_is_better',
  }) : name = TextEditingController(text: nameText),
       definition = TextEditingController(text: definitionText);

  final TextEditingController name;
  final TextEditingController definition;
  String direction;

  void dispose() {
    name.dispose();
    definition.dispose();
  }
}

class _AblationRow {
  _AblationRow({
    String nameText = '',
    String changeText = '',
    String effectText = '',
  }) : name = TextEditingController(text: nameText),
       change = TextEditingController(text: changeText),
       expectedEffect = TextEditingController(text: effectText);

  final TextEditingController name;
  final TextEditingController change;
  final TextEditingController expectedEffect;

  void dispose() {
    name.dispose();
    change.dispose();
    expectedEffect.dispose();
  }
}

class _ProtocolEditorPage extends StatefulWidget {
  const _ProtocolEditorPage({
    required this.project,
    required this.templates,
    this.protocol,
  });

  final Project project;
  final List<Map<String, dynamic>> templates;
  final Map<String, dynamic>? protocol;

  @override
  State<_ProtocolEditorPage> createState() => _ProtocolEditorPageState();
}

class _ProtocolEditorPageState extends State<_ProtocolEditorPage> {
  static const _unknownOptions = <Map<String, String>>[
    {'key': 'objective', 'label': '研究目标'},
    {'key': 'hypothesis', 'label': '研究假设'},
    {'key': 'independent_variables', 'label': '自变量'},
    {'key': 'dependent_variables', 'label': '因变量'},
    {'key': 'controls', 'label': '对照或基线'},
    {'key': 'dataset', 'label': '数据集与划分'},
    {'key': 'metrics', 'label': '评价指标'},
    {'key': 'statistical_method', 'label': '统计方法'},
    {'key': 'seeds', 'label': '随机种子'},
    {'key': 'compute_resources', 'label': '计算资源'},
    {'key': 'stopping_conditions', 'label': '停止条件'},
    {'key': 'ablation_plan', 'label': '消融计划'},
  ];

  late final TextEditingController _name;
  late final TextEditingController _objective;
  late final TextEditingController _hypothesis;
  late final TextEditingController _independent;
  late final TextEditingController _dependent;
  late final TextEditingController _controls;
  late final TextEditingController _datasetName;
  late final TextEditingController _splitProtocol;
  late final TextEditingController _train;
  late final TextEditingController _validation;
  late final TextEditingController _test;
  late final TextEditingController _statisticalMethod;
  late final TextEditingController _seeds;
  late final TextEditingController _computeResources;
  late final TextEditingController _stopping;
  late final TextEditingController _epochs;
  late final TextEditingController _batchSize;
  late final TextEditingController _configSeed;
  late final TextEditingController _hyperparameters;

  final List<_MetricRow> _metrics = [];
  final List<_AblationRow> _ablations = [];
  final Set<String> _unknowns = {};

  late String _splitMethod;
  late String _optimizer;
  late String _templateId;
  late bool _futureFree;
  bool _saving = false;
  String? _error;

  bool get _editing => widget.protocol != null;

  @override
  void initState() {
    super.initState();
    final protocol = widget.protocol;
    final versions = protocol == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(protocol['versions']);
    final content = versions.isEmpty
        ? const <String, dynamic>{}
        : moduleMap(versions.first['content']);
    final dataset = moduleMap(content['dataset']);
    final split = moduleMap(dataset['split']);
    final ratios = moduleMap(split['ratios']);
    final config = moduleMap(content['config']);
    final options = _templateOptions(widget.templates);

    _name = TextEditingController(
      text: protocol == null ? '' : moduleText(protocol['name']),
    );
    _objective = TextEditingController(text: moduleText(content['objective']));
    _hypothesis = TextEditingController(text: moduleText(content['hypothesis']));
    _independent = TextEditingController(
      text: _joinList(content['independent_variables'], '\n'),
    );
    _dependent = TextEditingController(
      text: _joinList(content['dependent_variables'], '\n'),
    );
    _controls = TextEditingController(text: _joinList(content['controls'], '\n'));
    _datasetName = TextEditingController(text: moduleText(dataset['name']));
    _splitProtocol = TextEditingController(
      text: moduleText(dataset['split_protocol']),
    );
    _train = TextEditingController(
      text: moduleText(ratios['train'], '70'),
    );
    _validation = TextEditingController(
      text: moduleText(ratios['validation'], '15'),
    );
    _test = TextEditingController(text: moduleText(ratios['test'], '15'));
    _statisticalMethod = TextEditingController(
      text: moduleText(content['statistical_method']),
    );
    _seeds = TextEditingController(
      text: _joinList(content['seeds'], ', '),
    );
    _computeResources = TextEditingController(
      text: moduleText(content['compute_resources']),
    );
    _stopping = TextEditingController(
      text: _joinList(content['stopping_conditions'], '\n'),
    );
    _epochs = TextEditingController(
      text: moduleText(config['epochs'], '30'),
    );
    _batchSize = TextEditingController(
      text: moduleText(config['batch_size'], '32'),
    );
    _configSeed = TextEditingController(
      text: moduleText(config['seed'], '42'),
    );
    _hyperparameters = TextEditingController(
      text: moduleListOfMaps(config['hyperparameters'])
          .map(
            (item) => [
              moduleText(item['name']),
              moduleText(item['minimum']),
              moduleText(item['maximum']),
              if (item['step'] != null) moduleText(item['step']),
            ].join(' | '),
          )
          .join('\n'),
    );

    _splitMethod = moduleText(split['method'], 'random');
    _futureFree = moduleBool(split['future_free'], true);
    _optimizer = moduleText(config['optimizer'], 'adamw');
    _templateId = moduleText(
      content['evaluation_template_id'],
      options.isEmpty ? '' : options.first['id']!,
    );
    if (_templateId.isNotEmpty &&
        options.isNotEmpty &&
        !options.any((option) => option['id'] == _templateId)) {
      _templateId = options.first['id']!;
    }
    for (final item in moduleListOfMaps(content['metrics'])) {
      _metrics.add(
        _MetricRow(
          nameText: moduleText(item['name']),
          definitionText: moduleText(item['definition']),
          direction: moduleText(item['direction'], 'higher_is_better'),
        ),
      );
    }
    if (_metrics.isEmpty) _metrics.add(_MetricRow());
    for (final item in moduleListOfMaps(content['ablation_plan'])) {
      _ablations.add(
        _AblationRow(
          nameText: moduleText(item['name']),
          changeText: moduleText(item['change']),
          effectText: moduleText(item['expected_effect']),
        ),
      );
    }
    if (_ablations.isEmpty) _ablations.add(_AblationRow());
    for (final unknown in jsonList(content['unknowns'])) {
      _unknowns.add('$unknown');
    }
  }

  @override
  void dispose() {
    _name.dispose();
    _objective.dispose();
    _hypothesis.dispose();
    _independent.dispose();
    _dependent.dispose();
    _controls.dispose();
    _datasetName.dispose();
    _splitProtocol.dispose();
    _train.dispose();
    _validation.dispose();
    _test.dispose();
    _statisticalMethod.dispose();
    _seeds.dispose();
    _computeResources.dispose();
    _stopping.dispose();
    _epochs.dispose();
    _batchSize.dispose();
    _configSeed.dispose();
    _hyperparameters.dispose();
    for (final row in _metrics) {
      row.dispose();
    }
    for (final row in _ablations) {
      row.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    final name = _name.text.trim();
    if (name.isEmpty) {
      setState(() => _error = '请填写协议名称');
      return;
    }
    if (name.length > 200) {
      setState(() => _error = '协议名称不能超过 200 个字符');
      return;
    }
    if (_templateId.isEmpty) {
      setState(() => _error = '服务器没有返回评价模板，无法确定评价指标定义');
      return;
    }
    final train = double.tryParse(_train.text.trim()) ?? -1;
    final validation = double.tryParse(_validation.text.trim()) ?? -1;
    final test = double.tryParse(_test.text.trim()) ?? -1;
    if ([train, validation, test].any((value) => value < 0 || value > 100)) {
      setState(() => _error = '训练、验证、测试比例必须在 0–100 之间');
      return;
    }
    final seeds = <int>[];
    for (final part in _seeds.text
        .split(RegExp(r'[\s,]+'))
        .where((item) => item.trim().isNotEmpty)) {
      final seed = int.tryParse(part.trim());
      if (seed == null) {
        setState(() => _error = '随机种子必须是逗号分隔的整数');
        return;
      }
      seeds.add(seed);
    }
    if (seeds.length > 20) {
      setState(() => _error = '随机种子最多 20 个');
      return;
    }
    for (final entry in [
      ('自变量', _independent.text, 30),
      ('因变量', _dependent.text, 30),
      ('对照或基线', _controls.text, 30),
      ('停止条件', _stopping.text, 20),
    ]) {
      final values = _lines(entry.$2);
      if (values.length > entry.$3) {
        setState(() => _error = '${entry.$1}最多 ${entry.$3} 项');
        return;
      }
      if (values.any((value) => value.length > 500)) {
        setState(() => _error = '${entry.$1}的单项不能超过 500 个字符');
        return;
      }
    }
    if ((train + validation + test - 100).abs() > 1e-6) {
      setState(() => _error = '训练、验证、测试比例之和必须为 100%');
      return;
    }
    if (!_futureFree) {
      setState(() => _error = '数据划分必须保证不使用未来信息');
      return;
    }
    final epochs = int.tryParse(_epochs.text.trim());
    if (epochs == null || epochs < 1 || epochs > 100000) {
      setState(() => _error = '训练轮数必须在 1–100000 之间');
      return;
    }
    final batchSize = int.tryParse(_batchSize.text.trim());
    if (batchSize == null || batchSize < 1 || batchSize > 1000000) {
      setState(() => _error = '批大小必须在 1–1000000 之间');
      return;
    }
    final configSeed = int.tryParse(_configSeed.text.trim());
    if (configSeed == null || configSeed < 0 || configSeed > 2147483647) {
      setState(() => _error = '训练种子必须在 0–2147483647 之间');
      return;
    }
    final hyperparameters = <Map<String, dynamic>>[];
    final hyperparameterNames = <String>{};
    for (final line in _lines(_hyperparameters.text)) {
      final parts = line.split('|').map((item) => item.trim()).toList();
      if (parts.length < 3) {
        setState(() => _error = '超参数行需要：名称 | 最小值 | 最大值 [| 步长]');
        return;
      }
      if (parts[0].isEmpty) {
        setState(() => _error = '超参数名称不能为空');
        return;
      }
      final minimum = double.tryParse(parts[1]);
      final maximum = double.tryParse(parts[2]);
      if (minimum == null ||
          maximum == null ||
          !minimum.isFinite ||
          !maximum.isFinite) {
        setState(() => _error = '超参数的最小值和最大值必须是有限数字');
        return;
      }
      if (minimum > maximum) {
        setState(() => _error = '超参数 ${parts[0]} 的最小值不能大于最大值');
        return;
      }
      double? step;
      if (parts.length >= 4 && parts[3].isNotEmpty) {
        step = double.tryParse(parts[3]);
        if (step == null || !step.isFinite || step <= 0) {
          setState(() => _error = '超参步长必须是正数');
          return;
        }
      }
      if (parts[0].length > 80) {
        setState(() => _error = '超参数名称不能超过 80 个字符');
        return;
      }
      if (!hyperparameterNames.add(parts[0].toLowerCase())) {
        setState(() => _error = '超参数名称不能重复');
        return;
      }
      hyperparameters.add({
        'name': parts[0],
        'minimum': minimum,
        'maximum': maximum,
        'step': ?step,
      });
      if (hyperparameters.length > 50) {
        setState(() => _error = '超参数最多 50 个');
        return;
      }
    }
    final metrics = <Map<String, dynamic>>[];
    final metricNames = <String>{};
    for (final row in _metrics) {
      final metricName = row.name.text.trim();
      final definition = row.definition.text.trim();
      if (metricName.isEmpty && definition.isEmpty) continue;
      if (metricName.isEmpty || definition.isEmpty) {
        setState(() => _error = '评价指标的单项必须同时填写名称与定义');
        return;
      }
      if (metricName.length > 80 || definition.length > 1000) {
        setState(() => _error = '指标名称或定义超过长度上限');
        return;
      }
      if (!metricNames.add(metricName.toLowerCase())) {
        setState(() => _error = '评价指标名称不能重复');
        return;
      }
      metrics.add({
        'name': metricName,
        'definition': definition,
        'direction': row.direction,
      });
      if (metrics.length > 30) {
        setState(() => _error = '评价指标最多 30 个');
        return;
      }
    }
    final ablations = <Map<String, dynamic>>[];
    final ablationNames = <String>{};
    for (final row in _ablations) {
      final ablationName = row.name.text.trim();
      final change = row.change.text.trim();
      final effect = row.expectedEffect.text.trim();
      if (ablationName.isEmpty && change.isEmpty && effect.isEmpty) continue;
      if (ablationName.isEmpty || change.isEmpty || effect.isEmpty) {
        setState(() => _error = '消融计划的单项必须填写名称、变更与预期影响');
        return;
      }
      if (ablationName.length > 120 ||
          change.length > 1000 ||
          effect.length > 1000) {
        setState(() => _error = '消融名称、变更或预期影响超过长度上限');
        return;
      }
      if (!ablationNames.add(ablationName.toLowerCase())) {
        setState(() => _error = '消融名称不能重复');
        return;
      }
      ablations.add({
        'name': ablationName,
        'change': change,
        'expected_effect': effect,
      });
      if (ablations.length > 30) {
        setState(() => _error = '消融计划最多 30 项');
        return;
      }
    }

    final requiredTexts = <String, String>{
      'objective': _objective.text.trim(),
      'hypothesis': _hypothesis.text.trim(),
      'statistical_method': _statisticalMethod.text.trim(),
      'compute_resources': _computeResources.text.trim(),
    };
    for (final entry in requiredTexts.entries) {
      if (_unknowns.contains(entry.key)) {
        if (entry.value.isNotEmpty) {
          setState(() => _error = '已填写的小节不能标记为未知：${entry.key}');
          return;
        }
      } else if (entry.value.isEmpty) {
        setState(() => _error = '${entry.key} 不能为空；若尚未确定，请标记为显式未知');
        return;
      }
    }
    final datasetName = _datasetName.text.trim();
    final splitProtocol = _splitProtocol.text.trim();
    if (_unknowns.contains('dataset')) {
      if (datasetName.isNotEmpty || splitProtocol.isNotEmpty) {
        setState(() => _error = '数据集已标记为未知时不能填写数据集名称或划分说明');
        return;
      }
    } else if (datasetName.isEmpty || splitProtocol.isEmpty) {
      setState(() => _error = '数据集名称与划分说明必填；若尚未确定，请标记数据集为未知');
      return;
    }
    final listSections = <String, List<String>>{
      'independent_variables': _lines(_independent.text),
      'dependent_variables': _lines(_dependent.text),
      'controls': _lines(_controls.text),
      'stopping_conditions': _lines(_stopping.text),
    };
    for (final entry in listSections.entries) {
      if (_unknowns.contains(entry.key)) {
        if (entry.value.isNotEmpty) {
          setState(() => _error = '已填写的小节不能标记为未知：${entry.key}');
          return;
        }
      } else if (entry.value.isEmpty) {
        setState(() => _error = '${entry.key} 不能为空；若尚未确定，请标记为显式未知');
        return;
      }
    }
    if (_unknowns.contains('seeds')) {
      if (seeds.isNotEmpty) {
        setState(() => _error = '已填写的小节不能标记为未知：seeds');
        return;
      }
    } else if (seeds.isEmpty) {
      setState(() => _error = '随机种子不能为空；若尚未确定，请标记为显式未知');
      return;
    }
    if (_unknowns.contains('metrics')) {
      if (metrics.isNotEmpty) {
        setState(() => _error = '已填写的小节不能标记为未知：metrics');
        return;
      }
    } else if (metrics.isEmpty) {
      setState(() => _error = '评价指标不能为空；若尚未确定，请标记为显式未知');
      return;
    }
    if (_unknowns.contains('ablation_plan')) {
      if (ablations.isNotEmpty) {
        setState(() => _error = '已填写的小节不能标记为未知：ablation_plan');
        return;
      }
    } else if (ablations.isEmpty) {
      setState(() => _error = '消融计划不能为空；若尚未确定，请标记为显式未知');
      return;
    }

    final content = <String, dynamic>{
      'objective': _objective.text.trim(),
      'hypothesis': _hypothesis.text.trim(),
      'independent_variables': _lines(_independent.text),
      'dependent_variables': _lines(_dependent.text),
      'controls': _lines(_controls.text),
      'dataset': {
        'name': _datasetName.text.trim(),
        'split_protocol': _splitProtocol.text.trim(),
        'split': {
          'method': _splitMethod,
          'future_free': _futureFree,
          'ratios': {
            'train': train,
            'validation': validation,
            'test': test,
          },
        },
      },
      'metrics': metrics,
      'statistical_method': _statisticalMethod.text.trim(),
      'seeds': seeds,
      'compute_resources': _computeResources.text.trim(),
      'stopping_conditions': _lines(_stopping.text),
      'ablation_plan': ablations,
      'unknowns': _unknowns.toList(),
      'evaluation_template_id': _templateId,
      'config': {
        'optimizer': _optimizer,
        'epochs': epochs,
        'batch_size': batchSize,
        'seed': configSeed,
        'hyperparameters': hyperparameters,
      },
    };

    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      if (_editing) {
        await _session(
          context,
          () => api.post(
            '/projects/${widget.project.id}/experiment-protocols/'
            '${moduleText(widget.protocol!['id'])}/versions',
            body: {
              'expected_version': moduleInt(widget.protocol!['latest_version'], 1),
              'content': content,
            },
          ),
        );
      } else {
        await _session(
          context,
          () => api.post(
            '/projects/${widget.project.id}/experiment-protocols',
            body: {'name': name, 'content': content},
          ),
        );
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = moduleFailureText(error);
      });
    }
  }

  Widget _field(
    String label,
    TextEditingController controller, {
    int? maxLength,
    int lines = 1,
    bool enabled = true,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: TextField(
        controller: controller,
        enabled: enabled && !_saving,
        maxLength: maxLength,
        maxLines: lines,
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final options = _templateOptions(widget.templates);
    return Scaffold(
      appBar: AppBar(
        title: Text(_editing ? '保存协议新版本' : '新建实验协议'),
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          _field('协议名称', _name, maxLength: 200, enabled: !_editing),
          _field('研究目标', _objective, maxLength: 2000, lines: 3),
          _field('研究假设', _hypothesis, maxLength: 2000, lines: 3),
          _field('自变量（每行一个）', _independent, lines: 3),
          _field('因变量（每行一个）', _dependent, lines: 3),
          _field('对照或基线（每行一个）', _controls, lines: 3),
          Text(
            '数据集与划分',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 8),
          _field('数据集名称', _datasetName, maxLength: 300),
          _field('数据划分说明', _splitProtocol, maxLength: 2000, lines: 2),
          DropdownButtonFormField<String>(
            initialValue: _splitMethod,
            decoration: const InputDecoration(
              labelText: '划分方法',
              border: OutlineInputBorder(),
            ),
            items: const [
              DropdownMenuItem(value: 'random', child: Text('随机划分')),
              DropdownMenuItem(value: 'stratified', child: Text('分层划分')),
              DropdownMenuItem(value: 'temporal', child: Text('时间划分')),
            ],
            onChanged: _saving
                ? null
                : (value) {
                    if (value != null) setState(() => _splitMethod = value);
                  },
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(child: _field('训练比例', _train)),
              const SizedBox(width: 8),
              Expanded(child: _field('验证比例', _validation)),
              const SizedBox(width: 8),
              Expanded(child: _field('测试比例', _test)),
            ],
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            value: _futureFree,
            title: const Text('数据划分不使用未来信息'),
            onChanged: _saving
                ? null
                : (value) => setState(() => _futureFree = value),
          ),
          const SizedBox(height: 6),
          Text(
            '评价指标',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          for (var index = 0; index < _metrics.length; index++)
            Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  children: [
                    TextField(
                      controller: _metrics[index].name,
                      enabled: !_saving,
                      maxLength: 80,
                      decoration: InputDecoration(
                        labelText: '指标名称 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    TextField(
                      controller: _metrics[index].definition,
                      enabled: !_saving,
                      maxLength: 1000,
                      decoration: InputDecoration(
                        labelText: '指标定义 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    DropdownButtonFormField<String>(
                      initialValue: _metrics[index].direction,
                      decoration: const InputDecoration(
                        labelText: '指标方向',
                        border: OutlineInputBorder(),
                      ),
                      items: const [
                        DropdownMenuItem(
                          value: 'higher_is_better',
                          child: Text('越高越好'),
                        ),
                        DropdownMenuItem(
                          value: 'lower_is_better',
                          child: Text('越低越好'),
                        ),
                      ],
                      onChanged: _saving
                          ? null
                          : (value) {
                              if (value != null) {
                                setState(
                                  () => _metrics[index].direction = value,
                                );
                              }
                            },
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton.icon(
                        onPressed: _saving || _metrics.length == 1
                            ? null
                            : () {
                                final removed = _metrics.removeAt(index);
                                removed.dispose();
                                setState(() {});
                              },
                        icon: const Icon(Icons.delete_outline, size: 18),
                        label: Text('删除指标 ${index + 1}'),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          OutlinedButton.icon(
            onPressed: _saving
                ? null
                : () => setState(() => _metrics.add(_MetricRow())),
            icon: const Icon(Icons.add),
            label: const Text('添加指标'),
          ),
          const SizedBox(height: 12),
          _field('统计方法', _statisticalMethod, maxLength: 1000, lines: 2),
          _field('随机种子（逗号分隔的整数）', _seeds),
          _field('计算资源', _computeResources, maxLength: 1000, lines: 2),
          _field('停止条件（每行一个）', _stopping, lines: 3),
          Text(
            '消融计划',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          for (var index = 0; index < _ablations.length; index++)
            Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  children: [
                    TextField(
                      controller: _ablations[index].name,
                      enabled: !_saving,
                      maxLength: 120,
                      decoration: InputDecoration(
                        labelText: '消融名称 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    TextField(
                      controller: _ablations[index].change,
                      enabled: !_saving,
                      maxLength: 1000,
                      decoration: InputDecoration(
                        labelText: '消融变更 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    TextField(
                      controller: _ablations[index].expectedEffect,
                      enabled: !_saving,
                      maxLength: 1000,
                      decoration: InputDecoration(
                        labelText: '预期影响 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton.icon(
                        onPressed: _saving || _ablations.length == 1
                            ? null
                            : () {
                                final removed = _ablations.removeAt(index);
                                removed.dispose();
                                setState(() {});
                              },
                        icon: const Icon(Icons.delete_outline, size: 18),
                        label: Text('删除消融 ${index + 1}'),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          OutlinedButton.icon(
            onPressed: _saving
                ? null
                : () => setState(() => _ablations.add(_AblationRow())),
            icon: const Icon(Icons.add),
            label: const Text('添加消融'),
          ),
          const SizedBox(height: 12),
          Text(
            '显式未知',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          for (final option in _unknownOptions)
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              dense: true,
              value: _unknowns.contains(option['key']),
              title: Text('${option['label']}未知'),
              onChanged: _saving
                  ? null
                  : (value) {
                      setState(() {
                        if (value == true) {
                          _unknowns.add(option['key']!);
                        } else {
                          _unknowns.remove(option['key']);
                        }
                      });
                    },
            ),
          const SizedBox(height: 8),
          Text(
            '训练配置',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          DropdownButtonFormField<String>(
            initialValue: _optimizer,
            decoration: const InputDecoration(
              labelText: '优化器',
              border: OutlineInputBorder(),
            ),
            items: const [
              DropdownMenuItem(value: 'sgd', child: Text('SGD')),
              DropdownMenuItem(value: 'adam', child: Text('Adam')),
              DropdownMenuItem(value: 'adamw', child: Text('AdamW')),
              DropdownMenuItem(value: 'rmsprop', child: Text('RMSprop')),
            ],
            onChanged: _saving
                ? null
                : (value) {
                    if (value != null) setState(() => _optimizer = value);
                  },
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(child: _field('训练轮数', _epochs)),
              const SizedBox(width: 8),
              Expanded(child: _field('批大小', _batchSize)),
            ],
          ),
          _field('训练种子', _configSeed),
          _field(
            '超参数范围（每行：名称 | 最小值 | 最大值 | 步长可选）',
            _hyperparameters,
            lines: 3,
          ),
          if (options.isEmpty)
            const ModuleNotice(
              message: '服务器没有返回评价模板；新建协议无法选择评价指标定义。',
            )
          else
            DropdownButtonFormField<String>(
              initialValue: _templateId,
              decoration: const InputDecoration(
                labelText: '评价模板（固定定义）',
                border: OutlineInputBorder(),
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem(
                    value: option['id'],
                    child: Text(option['label']!),
                  ),
              ],
              onChanged: _saving
                  ? null
                  : (value) {
                      if (value != null) setState(() => _templateId = value);
                    },
            ),
          if (_error != null)
            Container(
              margin: const EdgeInsets.only(top: 12),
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
          const SizedBox(height: 20),
          FilledButton.icon(
            onPressed: _saving ? null : _submit,
            icon: _saving
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(
              _saving
                  ? '正在保存…'
                  : _editing
                  ? '保存为新版本'
                  : '保存为第一版',
            ),
          ),
          const SizedBox(height: 24),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// ExperimentRuns + ExperimentMetricCharts + MeetingExperimentControls

class _RunsTab extends StatefulWidget {
  const _RunsTab({
    required this.project,
    required this.writable,
    required this.runnable,
  });

  final Project project;
  final bool writable;
  final bool runnable;

  @override
  State<_RunsTab> createState() => _RunsTabState();
}

class _RunsTabState extends State<_RunsTab> {
  final List<Map<String, dynamic>> _runs = [];
  final List<Map<String, dynamic>> _datasets = [];
  final List<Map<String, dynamic>> _environments = [];
  bool _hasMore = false;
  int _offset = 0;
  bool _loading = true;
  Object? _error;

  String get _runsBase => '/projects/${widget.project.id}/experiment-runs';
  String get _inputsBase =>
      '/projects/${widget.project.id}/experiment-input-versions';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load({int? offset}) async {
    final nextOffset = offset ?? _offset;
    if (mounted) {
      setState(() {
        _loading = true;
        _offset = nextOffset;
      });
    }
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        _session(
          context,
          () => api.get('$_runsBase?offset=$nextOffset&limit=10'),
        ),
        _session(context, () => api.get('$_inputsBase?kind=dataset')),
        _session(context, () => api.get('$_inputsBase?kind=environment')),
      ]);
      if (!mounted) return;
      final page = moduleMap(results[0]);
      setState(() {
        _runs
          ..clear()
          ..addAll(moduleItems(page));
        _hasMore = moduleBool(page['has_more']);
        _datasets
          ..clear()
          ..addAll(moduleListOfMaps(results[1]));
        _environments
          ..clear()
          ..addAll(moduleListOfMaps(results[2]));
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _openCreate() async {
    final createdId = await Navigator.of(context).push<String>(
      MaterialPageRoute<String>(
        builder: (_) => _RunEditorPage(
          project: widget.project,
          datasets: _datasets,
          environments: _environments,
        ),
      ),
    );
    if (!mounted) return;
    await _load(offset: 0);
    if (createdId != null && createdId.isNotEmpty && mounted) {
      await _openDetail(createdId);
    }
  }

  Future<void> _openDetail(String runId) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => _RunDetailPage(
          project: widget.project,
          runId: runId,
          writable: widget.writable,
          runnable: widget.runnable,
        ),
      ),
    );
    if (mounted) await _load();
  }

  Future<void> _addInput(String kind) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) => _InputEditorDialog(
        projectId: widget.project.id,
        kind: kind,
      ),
    );
    if (saved == true && mounted) await _load();
  }

  Future<void> _removeInput(
    String kind,
    Map<String, dynamic> item,
  ) async {
    final label = kind == 'dataset' ? '数据集' : '环境';
    final confirmed = await confirmAction(
      context,
      title: '删除$label版本',
      message: '删除 ${moduleText(item['name'])} · ${moduleText(item['version'])}？'
          '已被实验引用的版本不能删除。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    try {
      final api = AppScope.read(context).api;
      await _session(
        context,
        () => api.delete('$_inputsBase/${moduleText(item['id'])}'),
      );
      if (!mounted) return;
      showSuccessSnack(context, '已删除$label版本');
      await _load();
    } catch (error) {
      if (mounted) await _reportError(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _runs.isEmpty) {
      return const LoadingView(label: '正在加载实验运行…');
    }
    if (_error != null && _runs.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final completed = [
      for (final run in _runs)
        if (moduleText(run['outcome']) == 'completed') run,
    ];
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '实验运行记录',
          subtitle: '仅登记外部已经运行的实验；平台不执行代码，也不验证结果是否可复现。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _loading ? null : () => _load(),
              icon: const Icon(Icons.refresh),
            ),
            if (widget.writable)
              FilledButton.icon(
                onPressed: _openCreate,
                icon: const Icon(Icons.add),
                label: const Text('登记外部实验'),
              ),
          ],
        ),
        if (!widget.writable)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '只读：你的角色或项目状态不允许登记实验。'),
          ),
        Panel(
          title: '数据集与环境版本目录',
          subtitle: '每个目录只显示最近 50 条；已被实验引用的版本不可删除。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _inputSection('dataset', '数据集', _datasets),
              const Divider(height: 24),
              _inputSection('environment', '环境', _environments),
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: ErrorView(error: _error!),
          ),
        if (_runs.isEmpty)
          const Panel(
            child: EmptyView(
              message: '还没有实验记录。',
              icon: Icons.science_outlined,
            ),
          )
        else
          Panel(
            title: '实验记录',
            subtitle: '当前显示 ${_runs.length} 条',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (var index = 0; index < _runs.length; index++) ...[
                  if (index > 0) const Divider(height: 1),
                  _runTile(_runs[index]),
                ],
              ],
            ),
          ),
        const SizedBox(height: 8),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            TextButton.icon(
              onPressed: _offset > 0 && !_loading
                  ? () => _load(offset: (_offset - 10).clamp(0, 1 << 31))
                  : null,
              icon: const Icon(Icons.chevron_left),
              label: const Text('上一页'),
            ),
            Text(
              '第 ${_offset + 1}–${_offset + _runs.length} 条',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            TextButton.icon(
              onPressed: _hasMore && !_loading
                  ? () => _load(offset: _offset + 10)
                  : null,
              icon: const Icon(Icons.chevron_right),
              label: const Text('下一页'),
            ),
          ],
        ),
        if (_runs.length >= 2) ...[
          const SizedBox(height: 12),
          _ComparePanel(
            projectId: widget.project.id,
            runs: _runs,
          ),
        ],
        if (completed.isNotEmpty) ...[
          const SizedBox(height: 12),
          _LossComparePanel(
            projectId: widget.project.id,
            completedRuns: completed,
          ),
        ],
        if (_loading)
          const Padding(
            padding: EdgeInsets.only(top: 12),
            child: LinearProgressIndicator(minHeight: 2),
          ),
      ],
    );
  }

  Widget _inputSection(
    String kind,
    String label,
    List<Map<String, dynamic>> items,
  ) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                '$label版本目录（最近 50 条）',
                style: theme.textTheme.bodyMedium?.copyWith(
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
            if (widget.writable)
              TextButton.icon(
                onPressed: () => _addInput(kind),
                icon: const Icon(Icons.add, size: 18),
                label: Text('登记$label'),
              ),
          ],
        ),
        if (items.isEmpty)
          EmptyView(
            message: '还没有已登记$label版本。',
            icon: Icons.storage_outlined,
          )
        else
          for (final item in items)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${moduleText(item['name'], '未命名')} · '
                '${moduleText(item['version'])}',
              ),
              subtitle: Text(
                [
                  if (moduleText(item['source']).isNotEmpty)
                    moduleText(item['source']),
                  if (moduleText(item['sha256']).isNotEmpty)
                    'SHA-256 ${moduleText(item['sha256'])}',
                ].join(' · '),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
              trailing: widget.writable
                  ? IconButton(
                      tooltip: '删除$label版本',
                      onPressed: () => _removeInput(kind, item),
                      icon: const Icon(Icons.delete_outline),
                    )
                  : null,
            ),
      ],
    );
  }

  Widget _runTile(Map<String, dynamic> run) {
    final outcome = moduleText(run['outcome'], 'pending');
    return ListTile(
      contentPadding: EdgeInsets.zero,
      title: Text(moduleText(run['title'], '未命名实验')),
      subtitle: Text(
        '外部登记：${_outcomeLabels[outcome] ?? outcome} · '
        '${formatTime(moduleDate(run['created_at']))} · '
        '记录 ${_shortId(run['id'])}',
      ),
      trailing: StatusBadge(
        label: _outcomeLabels[outcome] ?? outcome,
        tone: statusTone(outcome),
      ),
      onTap: () => _openDetail(moduleText(run['id'])),
    );
  }
}

class _InputEditorDialog extends StatefulWidget {
  const _InputEditorDialog({required this.projectId, required this.kind});

  final String projectId;
  final String kind;

  @override
  State<_InputEditorDialog> createState() => _InputEditorDialogState();
}

class _InputEditorDialogState extends State<_InputEditorDialog> {
  final TextEditingController _name = TextEditingController();
  final TextEditingController _version = TextEditingController();
  final TextEditingController _source = TextEditingController();
  final TextEditingController _sha256 = TextEditingController();
  bool _saving = false;
  String? _error;

  String get _label => widget.kind == 'dataset' ? '数据集' : '环境';

  @override
  void dispose() {
    _name.dispose();
    _version.dispose();
    _source.dispose();
    _sha256.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final name = _name.text.trim();
    final version = _version.text.trim();
    final source = _source.text.trim();
    final sha = _sha256.text.trim().toLowerCase();
    if (name.isEmpty || name.length > 200) {
      setState(() => _error = '名称必填，且不超过 200 个字符');
      return;
    }
    if (version.isEmpty || version.length > 100) {
      setState(() => _error = '版本标签必填，且不超过 100 个字符');
      return;
    }
    if (source.length > 2000) {
      setState(() => _error = '来源说明不能超过 2000 个字符');
      return;
    }
    if (sha.isNotEmpty && !RegExp(r'^[a-f0-9]{64}$').hasMatch(sha)) {
      setState(() => _error = 'SHA-256 必须是 64 位十六进制');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      await _session(
        context,
        () => api.post(
          '/projects/${widget.projectId}/experiment-input-versions',
          body: {
            'kind': widget.kind,
            'name': name,
            'version': version,
            'source': source,
            'sha256': sha.isEmpty ? null : sha,
          },
        ),
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = moduleFailureText(error);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text('登记$_label版本'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: _name,
              maxLength: 200,
              enabled: !_saving,
              decoration: InputDecoration(
                labelText: '$_label名称',
                border: const OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _version,
              maxLength: 100,
              enabled: !_saving,
              decoration: const InputDecoration(
                labelText: '版本标签',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _source,
              maxLength: 2000,
              maxLines: 2,
              enabled: !_saving,
              decoration: const InputDecoration(
                labelText: '来源说明（可选）',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _sha256,
              maxLength: 64,
              enabled: !_saving,
              decoration: const InputDecoration(
                labelText: 'SHA-256（可选）',
                border: OutlineInputBorder(),
              ),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text(
                  _error!,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: Text(_saving ? '保存中…' : '登记'),
        ),
      ],
    );
  }
}

class _RunMetricRow {
  _RunMetricRow({
    String nameText = '',
    String unitText = '',
    String valueText = '',
  }) : name = TextEditingController(text: nameText),
       unit = TextEditingController(text: unitText),
       value = TextEditingController(text: valueText);

  final TextEditingController name;
  final TextEditingController unit;
  final TextEditingController value;

  void dispose() {
    name.dispose();
    unit.dispose();
    value.dispose();
  }
}

class _RunEditorPage extends StatefulWidget {
  const _RunEditorPage({
    required this.project,
    required this.datasets,
    required this.environments,
  });

  final Project project;
  final List<Map<String, dynamic>> datasets;
  final List<Map<String, dynamic>> environments;

  @override
  State<_RunEditorPage> createState() => _RunEditorPageState();
}

class _RunEditorPageState extends State<_RunEditorPage> {
  final TextEditingController _title = TextEditingController();
  final TextEditingController _commit = TextEditingController();
  final TextEditingController _datasetVersion = TextEditingController();
  final TextEditingController _environment = TextEditingController();
  final TextEditingController _seed = TextEditingController();
  final TextEditingController _parameters = TextEditingController();
  final TextEditingController _result = TextEditingController();
  final List<_RunMetricRow> _metrics = [];
  String _outcome = 'completed';
  String? _datasetInputId;
  String? _environmentInputId;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _metrics.add(_RunMetricRow());
  }

  @override
  void dispose() {
    _title.dispose();
    _commit.dispose();
    _datasetVersion.dispose();
    _environment.dispose();
    _seed.dispose();
    _parameters.dispose();
    _result.dispose();
    for (final row in _metrics) {
      row.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    final commit = _commit.text.trim();
    final seed = int.tryParse(_seed.text.trim());
    final parameters = _parameters.text.trim();
    final result = _result.text.trim();
    if (title.isEmpty || title.length > 200) {
      setState(() => _error = '实验名称必填，且不超过 200 个字符');
      return;
    }
    if (!RegExp(r'^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$').hasMatch(commit)) {
      setState(() => _error = 'Git 提交必须是 40 或 64 位十六进制');
      return;
    }
    if (_datasetInputId == null &&
        (_datasetVersion.text.trim().isEmpty ||
            _datasetVersion.text.trim().length > 303)) {
      setState(() => _error = '请选择已登记数据版本，或填写不超过 303 字符的数据版本');
      return;
    }
    if (_environmentInputId == null &&
        (_environment.text.trim().isEmpty ||
            _environment.text.trim().length > 4000)) {
      setState(() => _error = '请选择已登记环境版本，或填写不超过 4000 字符的环境');
      return;
    }
    if (seed == null || seed < -2147483648 || seed > 2147483647) {
      setState(() => _error = '随机种子必须是 -2147483648 到 2147483647 之间的整数');
      return;
    }
    if (parameters.length > 4000) {
      setState(() => _error = '参数不能超过 4000 个字符');
      return;
    }
    if (result.isEmpty || result.length > 4000) {
      setState(() => _error = '结果或失败说明必填，且不超过 4000 个字符');
      return;
    }
    final metrics = <Map<String, dynamic>>[];
    final seen = <String>{};
    for (final row in _metrics) {
      final name = row.name.text.trim();
      final unit = row.unit.text.trim();
      final valueText = row.value.text.trim();
      if (name.isEmpty && unit.isEmpty && valueText.isEmpty) continue;
      if (name.isEmpty || name.length > 80) {
        setState(() => _error = '指标名称必填，且不超过 80 个字符');
        return;
      }
      if (unit.length > 40) {
        setState(() => _error = '指标单位不能超过 40 个字符');
        return;
      }
      final value = double.tryParse(valueText);
      if (value == null || !value.isFinite || value.abs() > 1e100) {
        setState(() => _error = '指标数值必须是 ±1e100 内的有限数字');
        return;
      }
      final key = '$name\u0000$unit';
      if (!seen.add(key)) {
        setState(() => _error = '指标名称与单位不能重复');
        return;
      }
      metrics.add({'name': name, 'unit': unit, 'value': value});
      if (metrics.length > 20) {
        setState(() => _error = '结构化指标最多 20 个');
        return;
      }
    }

    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.post(
          '/projects/${widget.project.id}/experiment-runs',
          body: {
            'title': title,
            'commit': commit,
            'dataset_version': _datasetInputId == null
                ? _datasetVersion.text.trim()
                : '',
            'environment': _environmentInputId == null
                ? _environment.text.trim()
                : '',
            'dataset_input_id': _datasetInputId,
            'environment_input_id': _environmentInputId,
            'seed': seed,
            'parameters': parameters,
            'result': result,
            'outcome': _outcome,
            'metrics': metrics,
          },
        ),
      );
      if (!mounted) return;
      Navigator.of(context).pop(moduleText(moduleMap(data)['id']));
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(null);
        return;
      }
      setState(() {
        _saving = false;
        _error = moduleFailureText(error);
      });
    }
  }

  Widget _field(String label, TextEditingController controller, {int? maxLength, int lines = 1}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: TextField(
        controller: controller,
        enabled: !_saving,
        maxLength: maxLength,
        maxLines: lines,
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('登记外部实验')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const ModuleNotice(
            message: '仅登记外部已经运行的实验；平台不执行代码，也不验证结果是否可复现。',
          ),
          const SizedBox(height: 12),
          _field('实验名称', _title, maxLength: 200),
          _field('Git 提交（40 或 64 位十六进制）', _commit, maxLength: 64),
          DropdownButtonFormField<String>(
            initialValue: _datasetInputId,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '已登记数据版本',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('手填数据版本')),
              for (final item in widget.datasets)
                DropdownMenuItem(
                  value: moduleText(item['id']),
                  child: Text(
                    '${moduleText(item['name'])} · ${moduleText(item['version'])}',
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: _saving
                ? null
                : (value) => setState(() => _datasetInputId = value),
          ),
          if (_datasetInputId == null)
            _field('数据版本', _datasetVersion, maxLength: 303),
          const SizedBox(height: 4),
          DropdownButtonFormField<String>(
            initialValue: _environmentInputId,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '已登记环境版本',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('手填环境')),
              for (final item in widget.environments)
                DropdownMenuItem(
                  value: moduleText(item['id']),
                  child: Text(
                    '${moduleText(item['name'])} · ${moduleText(item['version'])}',
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: _saving
                ? null
                : (value) => setState(() => _environmentInputId = value),
          ),
          if (_environmentInputId == null)
            _field('环境', _environment, maxLength: 4000, lines: 2),
          const SizedBox(height: 4),
          _field('随机种子', _seed),
          _field('参数', _parameters, maxLength: 4000, lines: 2),
          _field('结果或失败说明', _result, maxLength: 4000, lines: 3),
          DropdownButtonFormField<String>(
            initialValue: _outcome,
            decoration: const InputDecoration(
              labelText: '外部运行状态',
              border: OutlineInputBorder(),
            ),
            items: const [
              DropdownMenuItem(value: 'completed', child: Text('已完成')),
              DropdownMenuItem(value: 'failed', child: Text('失败')),
            ],
            onChanged: _saving
                ? null
                : (value) {
                    if (value != null) setState(() => _outcome = value);
                  },
          ),
          const SizedBox(height: 12),
          Text(
            '结构化指标（可选）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          for (var index = 0; index < _metrics.length; index++)
            Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  children: [
                    TextField(
                      controller: _metrics[index].name,
                      enabled: !_saving,
                      maxLength: 80,
                      decoration: InputDecoration(
                        labelText: '指标名称 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    TextField(
                      controller: _metrics[index].unit,
                      enabled: !_saving,
                      maxLength: 40,
                      decoration: InputDecoration(
                        labelText: '指标单位 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    TextField(
                      controller: _metrics[index].value,
                      enabled: !_saving,
                      keyboardType: const TextInputType.numberWithOptions(
                        decimal: true,
                        signed: true,
                      ),
                      decoration: InputDecoration(
                        labelText: '指标数值 ${index + 1}',
                        border: const OutlineInputBorder(),
                      ),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton.icon(
                        onPressed: _saving
                            ? null
                            : () {
                                final removed = _metrics.removeAt(index);
                                removed.dispose();
                                setState(() {});
                              },
                        icon: const Icon(Icons.delete_outline, size: 18),
                        label: Text('移除此指标 ${index + 1}'),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          OutlinedButton.icon(
            onPressed: _saving || _metrics.length >= 20
                ? null
                : () => setState(() => _metrics.add(_RunMetricRow())),
            icon: const Icon(Icons.add),
            label: const Text('添加指标'),
          ),
          if (_error != null)
            Container(
              margin: const EdgeInsets.only(top: 12),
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
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: _saving ? null : _submit,
            icon: _saving
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(_saving ? '保存中…' : '保存实验记录'),
          ),
          const SizedBox(height: 24),
        ],
      ),
    );
  }
}

class _RunDetailPage extends StatefulWidget {
  const _RunDetailPage({
    required this.project,
    required this.runId,
    required this.writable,
    required this.runnable,
  });

  final Project project;
  final String runId;
  final bool writable;
  final bool runnable;

  @override
  State<_RunDetailPage> createState() => _RunDetailPageState();
}

class _RunDetailPageState extends State<_RunDetailPage> {
  Map<String, dynamic>? _run;
  Map<String, dynamic>? _execution;
  Map<String, dynamic>? _reproduction;
  final List<Map<String, dynamic>> _artifacts = [];
  bool _loading = true;
  bool _checkedExecution = false;
  bool _busy = false;
  bool _rerunOnCheck = false;
  Object? _error;
  Object? _executionError;
  Object? _reproductionError;
  Object? _artifactError;
  Timer? _pollTimer;

  String get _base =>
      '/projects/${widget.project.id}/experiment-runs/${widget.runId}';
  String get _artifactBase => '$_base/artifacts';

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final data = await _session(context, () => api.get(_base));
      if (!mounted) return;
      setState(() {
        _run = moduleMap(data);
        _loading = false;
        _error = null;
      });
      await Future.wait([_loadArtifacts(), _loadExecution()]);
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

  Future<void> _loadArtifacts() async {
    try {
      final api = AppScope.read(context).api;
      final data = await _session(context, () => api.get(_artifactBase));
      if (!mounted) return;
      setState(() {
        _artifacts
          ..clear()
          ..addAll(moduleListOfMaps(data));
        _artifactError = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _artifactError = error);
    }
  }

  Future<void> _loadExecution() async {
    try {
      final api = AppScope.read(context).api;
      final data = await _session(context, () => api.get('$_base/execution'));
      if (!mounted) return;
      setState(() {
        _execution = moduleMap(data);
        _executionError = null;
        _checkedExecution = true;
      });
      _schedulePoll();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 404) {
        setState(() {
          _execution = null;
          _executionError = null;
          _checkedExecution = true;
        });
        return;
      }
      setState(() {
        _executionError = error;
        _checkedExecution = true;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _executionError = error;
        _checkedExecution = true;
      });
    }
  }

  void _schedulePoll() {
    _pollTimer?.cancel();
    final status = moduleText(_execution?['status']);
    if (status != 'submitted' && status != 'running') return;
    _pollTimer = Timer(const Duration(seconds: 2), () async {
      if (!mounted) return;
      await _loadExecution();
      if (mounted) _schedulePoll();
    });
  }

  Future<void> _execute() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _executionError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(context, () => api.post('$_base/execute'));
      if (!mounted) return;
      setState(() {
        _execution = moduleMap(data);
        _busy = false;
      });
      _schedulePoll();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _executionError = error;
      });
    }
  }

  Future<void> _checkReproduction() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _reproductionError = null;
      _reproduction = null;
    });
    try {
      final api = AppScope.read(context).api;
      final path = _rerunOnCheck
          ? '$_base/reproduce?rerun=true'
          : '$_base/reproduce';
      final data = await _session(context, () => api.post(path));
      if (!mounted) return;
      setState(() {
        _reproduction = moduleMap(data);
        _busy = false;
      });
      if (_rerunOnCheck) {
        await _load();
        await _loadArtifacts();
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _reproductionError = error;
      });
    }
  }

  Future<void> _downloadManifest() async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.fetchBytes('$_base/manifest'),
      );
      final text = utf8.decode(data.bytes, allowMalformed: true);
      dynamic decoded;
      try {
        decoded = jsonDecode(text);
      } catch (_) {
        decoded = text;
      }
      if (!mounted) return;
      setState(() => _busy = false);
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('实验记录清单'),
          content: SizedBox(
            width: double.maxFinite,
            height: 420,
            child: SingleChildScrollView(
              child: decoded is String
                  ? SelectableText(decoded)
                  : ModuleJsonView(data: decoded, maxHeight: 420),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      await _reportError(context, error);
    }
  }

  Future<void> _uploadArtifact() async {
    if (_busy) return;
    PlatformFile? picked;
    Uint8List bytes;
    try {
      picked = await FilePicker.pickFile();
      if (picked == null) return;
      bytes = await picked.readAsBytes();
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
      return;
    }
    if (!mounted) return;
    if (bytes.isEmpty || bytes.length > 1024 * 1024) {
      if (mounted) showErrorSnack(context, '附件必须在 1 字节到 1 MiB 之间');
      return;
    }
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      await _session(
        context,
        () => api.uploadPdf(_artifactBase, bytes, picked!.name),
      );
      if (!mounted) return;
      setState(() => _busy = false);
      showSuccessSnack(context, '已上传结果附件');
      await _loadArtifacts();
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      await _reportError(context, error);
    }
  }

  Future<void> _previewArtifact(Map<String, dynamic> artifact) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.fetchBytes(
          '$_artifactBase/${moduleText(artifact['id'])}/file',
        ),
      );
      if (!mounted) return;
      setState(() => _busy = false);
      var text = utf8.decode(data.bytes, allowMalformed: true);
      if (text.length > 20000) text = '${text.substring(0, 20000)}\n…';
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text(moduleText(artifact['filename'], '附件')),
          content: SizedBox(
            width: double.maxFinite,
            height: 360,
            child: SingleChildScrollView(
              child: SelectableText(
                '${data.bytes.length} 字节\n\n$text',
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(dialogContext).pop(),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      await _reportError(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(moduleText(_run?['title'], '实验记录')),
        actions: [
          IconButton(
            tooltip: '刷新',
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _loading && _run == null
          ? const LoadingView(label: '正在加载实验记录…')
          : _error != null && _run == null
          ? ListView(
              padding: const EdgeInsets.all(16),
              children: [ErrorView(error: _error!, onRetry: _load)],
            )
          : _buildBody(context),
    );
  }

  Widget _buildBody(BuildContext context) {
    final run = _run!;
    final theme = Theme.of(context);
    final metrics = moduleListOfMaps(run['metrics']);
    final datasetInput = run['dataset_input'] == null
        ? null
        : moduleMap(run['dataset_input']);
    final environmentInput = run['environment_input'] == null
        ? null
        : moduleMap(run['environment_input']);
    final outcome = moduleText(run['outcome'], 'pending');
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: ErrorView(error: _error!, onRetry: _load),
          ),
        Panel(
          title: moduleText(run['title'], '未命名实验'),
          subtitle:
              '外部登记：${_outcomeLabels[outcome] ?? outcome} · '
              '${formatTime(moduleDate(run['created_at']))}',
          trailing: StatusBadge(
            label: _outcomeLabels[outcome] ?? outcome,
            tone: statusTone(outcome),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InfoRow('Git 提交', moduleText(run['commit']), icon: Icons.commit),
              InfoRow('数据版本', moduleText(run['dataset_version']), icon: Icons.dataset_outlined),
              InfoRow('环境', moduleText(run['environment']), icon: Icons.terminal),
              InfoRow('随机种子', moduleText(run['seed'], '0'), icon: Icons.tag),
              if (moduleText(run['parameters']).isNotEmpty)
                InfoRow('参数', moduleText(run['parameters']), icon: Icons.tune),
              InfoRow('结果或失败说明', moduleText(run['result']), icon: Icons.notes),
              if (moduleText(run['rerun_of']).isNotEmpty)
                InfoRow('复跑自', moduleText(run['rerun_of']), icon: Icons.replay),
              if (datasetInput != null)
                InfoRow(
                  '数据集',
                  '${moduleText(datasetInput['name'])} · '
                  '${moduleText(datasetInput['version'])}',
                  icon: Icons.storage_outlined,
                ),
              if (environmentInput != null)
                InfoRow(
                  '环境版本',
                  '${moduleText(environmentInput['name'])} · '
                  '${moduleText(environmentInput['version'])}',
                  icon: Icons.memory,
                ),
            ],
          ),
        ),
        if (moduleText(run['parameters']).isNotEmpty) ...[
          const SizedBox(height: 12),
          Panel(
            title: '参数原文',
            child: Text(
              moduleText(run['parameters']),
              style: theme.textTheme.bodySmall?.copyWith(
                fontFamily: 'monospace',
              ),
            ),
          ),
        ],
        const SizedBox(height: 12),
        Panel(
          title: '已登记指标',
          child: metrics.isEmpty
              ? const EmptyView(message: '这条记录没有结构化指标。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final metric in metrics)
                      InfoRow(
                        moduleText(metric['name'], '指标'),
                        '${_numText(metric['value'])} '
                        '${moduleText(metric['unit'])}',
                      ),
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '记录操作',
          child: Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: _busy ? null : _downloadManifest,
                icon: const Icon(Icons.download_outlined, size: 18),
                label: const Text('下载清单'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : _checkReproduction,
                icon: const Icon(Icons.fact_check_outlined, size: 18),
                label: const Text('复现检查'),
              ),
              if (widget.writable)
                FilterChip(
                  label: const Text('检查通过时创建复跑记录'),
                  selected: _rerunOnCheck,
                  onSelected: _busy
                      ? null
                      : (value) => setState(() => _rerunOnCheck = value),
                ),
            ],
          ),
        ),
        if (_reproductionError != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: ErrorView(
              error: _reproductionError!,
              onRetry: _checkReproduction,
            ),
          ),
        if (_reproduction != null) ...[
          const SizedBox(height: 12),
          _reproductionPanel(_reproduction!),
        ],
        const SizedBox(height: 12),
        _executionPanel(context),
        const SizedBox(height: 12),
        _artifactsPanel(context),
        const SizedBox(height: 24),
      ],
    );
  }

  Widget _reproductionPanel(Map<String, dynamic> result) {
    final theme = Theme.of(context);
    final status = moduleText(result['status']);
    final statusLabel = switch (status) {
      'reproducible' => '可复现',
      'drift' => '有漂移',
      'incomplete' => '不完整',
      _ => status,
    };
    final items = moduleListOfMaps(result['items']);
    final rerun = result['rerun'] == null ? null : moduleMap(result['rerun']);
    return Panel(
      title: '复现检查',
      subtitle: '只核对所引用的数据集、环境与已存附件是否仍与记录一致；不会执行实验。',
      trailing: StatusBadge(
        label: statusLabel,
        tone: status == 'reproducible'
            ? BadgeTone.success
            : status == 'drift'
            ? BadgeTone.warning
            : BadgeTone.danger,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!moduleBool(result['execution_claimed']))
            Text(
              '未执行实验。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          if (items.isEmpty)
            const EmptyView(message: '没有可核对的条目。')
          else
            for (final item in items)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  '${_reproductionKind(moduleText(item['kind']))} · '
                  '${moduleText(item['label'], '未命名')}',
                ),
                subtitle: Text(
                  [
                    if (moduleText(item['id']).isNotEmpty)
                      moduleText(item['id']),
                    if (moduleText(item['detail']).isNotEmpty)
                      moduleText(item['detail']),
                  ].join('\n'),
                ),
                trailing: StatusBadge(
                  label: switch (moduleText(item['status'])) {
                    'present' => '存在',
                    'missing' => '缺失',
                    'changed' => '已变化',
                    _ => moduleText(item['status']),
                  },
                  tone: moduleText(item['status']) == 'present'
                      ? BadgeTone.success
                      : BadgeTone.warning,
                ),
              ),
          if (rerun != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                moduleBool(rerun['performed'])
                    ? '已创建复跑记录：${moduleText(rerun['run_id'])}'
                          '（原记录未修改）'
                    : '未创建复跑记录：${moduleText(rerun['reason'], '未说明')}',
                style: theme.textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );
  }

  Widget _executionPanel(BuildContext context) {
    final theme = Theme.of(context);
    final execution = _execution;
    final status = moduleText(execution?['status']);
    final active = status == 'submitted' || status == 'running';
    final unavailable =
        _executionError is ApiException &&
        ((_executionError as ApiException).code == 'runner_unavailable' ||
            (_executionError as ApiException).code == 'lab_runner_unavailable');
    return Panel(
      title: '执行与日志',
      subtitle: '平台不会执行任意 shell；只有部署配置了执行桥接时，'
          '才会提交这份编译后的任务并轮询真实状态。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (widget.runnable)
                FilledButton.icon(
                  onPressed: _busy || active ? null : _execute,
                  icon: const Icon(Icons.play_arrow_outlined, size: 18),
                  label: Text(
                    _busy
                        ? '提交中…'
                        : active
                        ? '运行中…'
                        : '运行',
                  ),
                ),
              OutlinedButton.icon(
                onPressed: _busy ? null : _loadExecution,
                icon: const Icon(Icons.refresh, size: 18),
                label: const Text('刷新执行状态'),
              ),
            ],
          ),
          if (unavailable)
            const Padding(
              padding: EdgeInsets.only(top: 10),
              child: ModuleNotice(
                message: '当前部署未配置实验执行桥接，无法提交任务；'
                    '实验记录与结果说明仍然保留。',
              ),
            ),
          if (_executionError != null && !unavailable)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: ErrorView(
                error: _executionError!,
                onRetry: _loadExecution,
              ),
            ),
          if (_checkedExecution && execution == null && _executionError == null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '尚未提交执行。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (execution != null) ...[
            const SizedBox(height: 10),
            InfoRow('状态', _executionStatus(status)),
            InfoRow('后端', moduleText(execution['backend'], '—')),
            if (moduleText(execution['job_id']).isNotEmpty)
              InfoRow('任务 ID', moduleText(execution['job_id'])),
            if (execution['duration_ms'] != null)
              InfoRow('耗时', '${moduleText(execution['duration_ms'])} ms'),
            if (moduleText(execution['error']).isNotEmpty)
              Container(
                margin: const EdgeInsets.only(top: 8),
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: theme.colorScheme.tertiaryContainer,
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Text(moduleText(execution['error'])),
              ),
            if (moduleText(execution['output']).isNotEmpty) ...[
              const SizedBox(height: 8),
              Text('输出', style: theme.textTheme.bodyMedium),
              _preBlock(moduleText(execution['output'])),
            ],
            const SizedBox(height: 8),
            Text('日志', style: theme.textTheme.bodyMedium),
            _preBlock(
              moduleText(execution['logs']).isEmpty
                  ? '（暂无日志）'
                  : moduleText(execution['logs']),
            ),
          ],
        ],
      ),
    );
  }

  Widget _preBlock(String text) {
    return Container(
      width: double.infinity,
      constraints: const BoxConstraints(maxHeight: 240),
      margin: const EdgeInsets.only(top: 4),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(8),
      ),
      child: SingleChildScrollView(
        child: SelectableText(
          text,
          style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
        ),
      ),
    );
  }

  Widget _artifactsPanel(BuildContext context) {
    final theme = Theme.of(context);
    return Panel(
      title: '实验结果附件',
      subtitle: '每份最多 1 MiB，每个实验最多 10 份；上传不会替换已有文件。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_artifactError != null)
            ErrorView(error: _artifactError!, onRetry: _loadArtifacts)
          else if (_artifacts.isEmpty)
            const EmptyView(message: '还没有结果附件。')
          else
            for (final artifact in _artifacts)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(moduleText(artifact['filename'], '附件')),
                subtitle: Text(
                  '${moduleInt(artifact['size_bytes'])} 字节 · '
                  'SHA-256 ${moduleText(artifact['sha256'])}',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
                trailing: const Icon(Icons.open_in_new),
                onTap: () => _previewArtifact(artifact),
              ),
          if (widget.writable && _artifacts.length < 10)
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton.icon(
                onPressed: _busy ? null : _uploadArtifact,
                icon: const Icon(Icons.upload_file_outlined, size: 18),
                label: const Text('上传结果附件'),
              ),
            ),
          if (!widget.writable)
            Text(
              '只读：不可上传结果附件。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      ),
    );
  }

  static String _reproductionKind(String kind) => switch (kind) {
    'dataset' => '数据集',
    'environment' => '环境',
    'artifact' => '附件',
    _ => kind,
  };

  static String _executionStatus(String status) => switch (status) {
    'submitted' => '已提交',
    'running' => '运行中',
    'succeeded' => '成功',
    'failed' => '失败',
    'unavailable' => '不可用',
    _ => status.isEmpty ? '—' : status,
  };
}

class _ComparePanel extends StatefulWidget {
  const _ComparePanel({required this.projectId, required this.runs});

  final String projectId;
  final List<Map<String, dynamic>> runs;

  @override
  State<_ComparePanel> createState() => _ComparePanelState();
}

class _ComparePanelState extends State<_ComparePanel> {
  String? _baseline;
  String? _candidate;
  String _method = 'welch';
  Map<String, dynamic>? _result;
  Map<String, dynamic>? _stats;
  bool _busy = false;
  Object? _error;
  Object? _statsError;

  String get _base => '/projects/${widget.projectId}/experiment-runs';

  Future<void> _compare() async {
    final baseline = _baseline;
    final candidate = _candidate;
    if (baseline == null ||
        candidate == null ||
        baseline == candidate ||
        _busy) {
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
      _stats = null;
      _statsError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.get(
          '$_base/compare?baseline_id=$baseline&candidate_id=$candidate',
        ),
      );
      if (!mounted) return;
      setState(() {
        _result = moduleMap(data);
        _busy = false;
      });
      await _loadStatistics();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  Future<void> _loadStatistics() async {
    final baseline = _baseline;
    final candidate = _candidate;
    if (baseline == null || candidate == null) return;
    if (mounted) {
      setState(() {
        _stats = null;
        _statsError = null;
      });
    }
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.get(
          '$_base/statistics?baseline_id=$baseline&candidate_id=$candidate'
          '&method=$_method',
        ),
      );
      if (!mounted) return;
      setState(() {
        _stats = moduleMap(data);
        _statsError = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _stats ??= null;
        _statsError = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final ids = [for (final run in widget.runs) moduleText(run['id'])];
    final baselineValue = ids.contains(_baseline) ? _baseline : null;
    final candidateValue = ids.contains(_candidate) ? _candidate : null;
    final options = widget.runs.map((run) {
      final id = moduleText(run['id']);
      return DropdownMenuItem(
        value: id,
        child: Text(
          '${moduleText(run['title'], '未命名')} · '
          '${formatTime(moduleDate(run['created_at']))} · ${_shortId(id)}',
          overflow: TextOverflow.ellipsis,
        ),
      );
    }).toList();
    final result = _result;
    final metrics = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['metrics']);
    return Panel(
      title: '实验对比',
      subtitle: '差值是对比减基线，仅比较同名同单位且两次均完成的记录，不代表复现成功。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DropdownButtonFormField<String>(
            initialValue: baselineValue,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '基线实验',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('选择基线')),
              ...options,
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _baseline = value;
                    _result = null;
                    _stats = null;
                  }),
          ),
          const SizedBox(height: 8),
          DropdownButtonFormField<String>(
            initialValue: candidateValue,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '对比实验',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('选择对比')),
              ...options,
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _candidate = value;
                    _result = null;
                    _stats = null;
                  }),
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              onPressed: _busy ||
                      baselineValue == null ||
                      candidateValue == null ||
                      baselineValue == candidateValue
                  ? null
                  : _compare,
              icon: const Icon(Icons.compare_arrows, size: 18),
              label: Text(_busy ? '比较中…' : '比较指标'),
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: ErrorView(error: _error!, onRetry: _compare),
            ),
          if (result != null) ...[
            const SizedBox(height: 10),
            Text(
              '${moduleText(moduleMap(result['baseline'])['title'])}'
              '（${_outcomeLabels[moduleText(moduleMap(result['baseline'])['outcome'])] ?? moduleText(moduleMap(result['baseline'])['outcome'])}）'
              ' → ${moduleText(moduleMap(result['candidate'])['title'])}'
              '（${_outcomeLabels[moduleText(moduleMap(result['candidate'])['outcome'])] ?? moduleText(moduleMap(result['candidate'])['outcome'])}）',
              style: theme.textTheme.bodyMedium,
            ),
            const SizedBox(height: 6),
            Text(
              '已登记输入差异：${_joinList(result['changed_inputs']).isEmpty ? '未发现' : _joinList(result['changed_inputs'])}。',
              style: theme.textTheme.bodySmall,
            ),
            if (jsonList(result['unverified_inputs']).isNotEmpty)
              Text(
                '未绑定固定版本，不能确认一致：${_joinList(result['unverified_inputs'])}。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.tertiary,
                ),
              ),
            const SizedBox(height: 8),
            if (metrics.isEmpty)
              const EmptyView(message: '两次运行均未登记指标。')
            else ...[
              for (final metric in metrics)
                InfoRow(
                  '${moduleText(metric['name'])}${moduleText(metric['unit']).isEmpty ? '' : '（${moduleText(metric['unit'])}）'}',
                  '基线 ${_numText(metric['baseline'])} · '
                  '对比 ${_numText(metric['candidate'])} · '
                  '差值 ${_numText(metric['delta'])}',
                ),
              const SizedBox(height: 8),
              _MetricCompareBars(metrics: metrics),
            ],
            const SizedBox(height: 10),
            _statisticsSection(),
          ],
        ],
      ),
    );
  }

  Widget _statisticsSection() {
    final theme = Theme.of(context);
    final stats = _stats;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '统计检验',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        const SizedBox(height: 6),
        DropdownButtonFormField<String>(
          initialValue: _method,
          decoration: const InputDecoration(
            labelText: '检验方法',
            border: OutlineInputBorder(),
          ),
          items: const [
            DropdownMenuItem(value: 'welch', child: Text('Welch t 检验')),
            DropdownMenuItem(
              value: 'mann_whitney',
              child: Text('Mann–Whitney U 检验（正态近似）'),
            ),
          ],
          onChanged: _busy
              ? null
              : (value) {
                  if (value == null) return;
                  setState(() => _method = value);
                  _loadStatistics();
                },
        ),
        const SizedBox(height: 6),
        Text(
          '按名称和单位分组；样本不足或方差为零时不计算 p 值。',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        if (_statsError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ErrorView(error: _statsError!, onRetry: _loadStatistics),
          ),
        if (stats != null) ...[
          const SizedBox(height: 8),
          Text(
            '方法：${moduleText(stats['method_label'], moduleText(stats['method']))} · '
            'bootstrap 种子 ${moduleInt(stats['seed'])}',
            style: theme.textTheme.bodySmall,
          ),
          for (final metric in moduleListOfMaps(stats['metrics']))
            Card(
              margin: const EdgeInsets.only(top: 8),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${moduleText(metric['name'])}'
                      '${moduleText(metric['unit']).isEmpty ? '' : '（${moduleText(metric['unit'])}）'}',
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      '基线 n=${moduleInt(moduleMap(metric['baseline'])['n'])} · '
                      '${_meanSd(moduleMap(metric['baseline']))}；'
                      '对比 n=${moduleInt(moduleMap(metric['candidate'])['n'])} · '
                      '${_meanSd(moduleMap(metric['candidate']))}',
                      style: theme.textTheme.bodySmall,
                    ),
                    Text(
                      '差值 ${_numText(metric['difference'])} · '
                      '95% CI ${_ciText(metric['ci_low'], metric['ci_high'])} · '
                      'p ${_pText(metric['p_value'])} · '
                      '校正后 p ${_pText(metric['adjusted_p_value'])} · '
                      "效应量 ${_numText(metric['effect_size'])}",
                      style: theme.textTheme.bodySmall,
                    ),
                    if (jsonList(metric['warnings']).isNotEmpty)
                      Text(
                        '警告：${_joinList(metric['warnings'], '；')}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.error,
                        ),
                      ),
                  ],
                ),
              ),
            ),
          if (jsonList(stats['warnings']).isNotEmpty)
            Text(
              '警告：${_joinList(stats['warnings'], '；')}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      ],
    );
  }
}

class _MetricCompareBars extends StatelessWidget {
  const _MetricCompareBars({required this.metrics});

  final List<Map<String, dynamic>> metrics;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final rows = [
      for (final metric in metrics)
        if (metric['baseline'] is num && metric['candidate'] is num) metric,
    ];
    if (rows.isEmpty) {
      return const EmptyView(message: '没有可绘制对比图的两侧数值。');
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '指标对比图（每项单独缩放，不同指标的条长不能互相比较）',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 6),
        for (final metric in rows)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  '${moduleText(metric['name'])}'
                  '${moduleText(metric['unit']).isEmpty ? '' : '（${moduleText(metric['unit'])}）'}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                Text(
                  '基线 ${_numText(metric['baseline'])} · '
                  '对比 ${_numText(metric['candidate'])}',
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 4),
                _doubleBar(
                  context,
                  moduleDouble(metric['baseline']),
                  moduleDouble(metric['candidate']),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _doubleBar(BuildContext context, double baseline, double candidate) {
    final theme = Theme.of(context);
    final maxAbs = [baseline.abs(), candidate.abs(), 1e-9]
        .reduce((a, b) => a > b ? a : b);
    Widget bar(double value, Color color) => Padding(
      padding: const EdgeInsets.only(bottom: 3),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(3),
        child: Container(
          height: 10,
          color: theme.colorScheme.surfaceContainerHighest,
          alignment: Alignment.centerLeft,
          child: FractionallySizedBox(
            alignment: Alignment.centerLeft,
            widthFactor: (value.abs() / maxAbs).clamp(0.0, 1.0),
            child: Container(color: color),
          ),
        ),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        bar(baseline, theme.colorScheme.primary),
        bar(candidate, theme.colorScheme.tertiary),
      ],
    );
  }
}

class _LossData {
  const _LossData({
    required this.unit,
    required this.stepUnit,
    required this.points,
  });

  final String unit;
  final String stepUnit;
  final List<Map<String, double>> points;
}

class _LossComparePanel extends StatefulWidget {
  const _LossComparePanel({
    required this.projectId,
    required this.completedRuns,
  });

  final String projectId;
  final List<Map<String, dynamic>> completedRuns;

  @override
  State<_LossComparePanel> createState() => _LossComparePanelState();
}

class _LossComparePanelState extends State<_LossComparePanel> {
  String? _candidate;
  String? _baseline;
  String? _lossId;
  List<Map<String, dynamic>> _artifacts = [];
  List<Map<String, dynamic>> _measurements = [];
  Map<String, dynamic>? _baselineRun;
  Map<String, dynamic>? _candidateRun;
  _LossData? _loss;
  String? _lossNotice;
  bool _busy = false;
  Object? _error;

  String get _runsBase => '/projects/${widget.projectId}/experiment-runs';

  Future<void> _loadArtifacts(String runId) async {
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.get('$_runsBase/$runId/artifacts'),
      );
      if (!mounted) return;
      setState(() {
        _artifacts = [
          for (final item in moduleListOfMaps(data))
            if (moduleText(item['filename']).toLowerCase().endsWith('.loss.json'))
              item,
        ];
        _lossId = null;
        _loss = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    }
  }

  _LossData? _parseLoss(Uint8List bytes) {
    try {
      final decoded = jsonDecode(utf8.decode(bytes));
      if (decoded is! Map) return null;
      final map = moduleMap(decoded);
      if (map['schema_version'] != 1 || map['metric'] != 'loss') return null;
      if (!map.containsKey('unit') ||
          map['unit'] is! String ||
          map['points'] is! List) {
        return null;
      }
      final unit = moduleText(map['unit']);
      if (unit != unit.trim() ||
          unit.runes.length > 40 ||
          RegExp(r'[\u0000-\u001f\ud800-\udfff￾￿]').hasMatch(unit)) {
        return null;
      }
      final stepUnit = moduleText(map['step_unit']);
      if (stepUnit != 'step' && stepUnit != 'epoch') return null;
      final rawPoints = jsonList(map['points']);
      if (rawPoints.length < 2 || rawPoints.length > 200) return null;
      final points = <Map<String, double>>[];
      var previous = double.negativeInfinity;
      for (final item in rawPoints) {
        final point = moduleMap(item);
        final step = moduleDouble(point['step'], double.nan);
        final value = moduleDouble(point['value'], double.nan);
        if (!step.isFinite ||
            step != step.roundToDouble() ||
            step.abs() > 9007199254740991 ||
            !value.isFinite ||
            value.abs() > 1e100 ||
            step <= previous) {
          return null;
        }
        previous = step;
        points.add({'step': step, 'value': value});
      }
      return _LossData(unit: unit, stepUnit: stepUnit, points: points);
    } catch (_) {
      return null;
    }
  }

  Future<void> _read() async {
    final candidateId = _candidate;
    if (candidateId == null) {
      setState(() => _error = '请选择已完成的对比实验。');
      return;
    }
    if (_baseline == null && _lossId == null) {
      setState(() => _error = '请选择基线实验或 Loss 附件。');
      return;
    }
    if (_baseline != null && _baseline == candidateId) {
      setState(() => _error = '请选择两次不同的实验运行。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _measurements = [];
      _loss = null;
      _lossNotice = null;
      _candidateRun = null;
      _baselineRun = null;
    });
    try {
      final api = AppScope.read(context).api;
      final candidateRun = moduleMap(
        await _session(context, () => api.get('$_runsBase/$candidateId')),
      );
      if (!mounted) return;
      Map<String, dynamic>? baselineRun;
      var measurements = <Map<String, dynamic>>[];
      if (_baseline != null) {
        final comparison = moduleMap(
          await _session(
            context,
            () => api.get(
              '$_runsBase/compare'
              '?baseline_id=$_baseline&candidate_id=$candidateId',
            ),
          ),
        );
        if (!mounted) return;
        baselineRun = moduleMap(comparison['baseline']);
        measurements = [
          for (final metric in moduleListOfMaps(comparison['metrics']))
            if (metric['baseline'] is num && metric['candidate'] is num)
              metric,
        ];
      }
      _LossData? loss;
      String? lossNotice;
      if (_lossId != null) {
        final artifact = _artifacts.where(
          (item) => moduleText(item['id']) == _lossId,
        );
        if (artifact.isEmpty) {
          throw const ApiException(
            404,
            'not_found',
            '选定的 Loss 附件已不可用，请重新选择。',
          );
        }
        final item = artifact.first;
        final data = await _session(
          context,
          () => api.fetchBytes(
            '$_runsBase/$candidateId/artifacts/$_lossId/file',
          ),
        );
        if (!mounted) return;
        if (data.bytes.length != moduleInt(item['size_bytes']) ||
            data.bytes.isEmpty ||
            data.bytes.length > 1024 * 1024) {
          throw const ApiException(
            422,
            'loss_size',
            'Loss 附件大小与已保存的记录不符。',
          );
        }
        loss = _parseLoss(data.bytes);
        if (loss == null) {
          throw const ApiException(
            422,
            'invalid_loss',
            'Loss 附件格式无效：请使用 UTF-8 JSON，并提供 2 至 200 个严格递增的数据点。',
          );
        }
        lossNotice = '已校验文件大小与格式；移动端未实现 SHA-256 复核。';
      }
      if (measurements.isEmpty && loss == null) {
        throw const ApiException(
          422,
          'no_series',
          '两次实验没有同名同单位的可比较指标，也没有可用的 Loss 数据。',
        );
      }
      if (!mounted) return;
      setState(() {
        _candidateRun = candidateRun;
        _baselineRun = baselineRun;
        _measurements = measurements;
        _loss = loss;
        _lossNotice = lossNotice;
        _busy = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final ids = [
      for (final run in widget.completedRuns) moduleText(run['id']),
    ];
    final candidateValue = ids.contains(_candidate) ? _candidate : null;
    final baselineValue = ids.contains(_baseline) && _baseline != candidateValue
        ? _baseline
        : null;
    final options = [
      for (final run in widget.completedRuns)
        DropdownMenuItem(
          value: moduleText(run['id']),
          child: Text(
            '${moduleText(run['title'], '未命名')} · '
            '${formatDateText(run['created_at'])} · ${_shortId(run['id'])}',
            overflow: TextOverflow.ellipsis,
          ),
        ),
    ];
    return Panel(
      title: '实验图表数据（Loss 对比）',
      subtitle: '只使用当前项目中已完成的实验运行；指标来自实验对比接口，'
          'Loss 曲线来自上传的 .loss.json 附件。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          DropdownButtonFormField<String>(
            initialValue: candidateValue,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '对比实验',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('选择已完成的运行')),
              ...options,
            ],
            onChanged: _busy
                ? null
                : (value) {
                    setState(() {
                      _candidate = value;
                      if (value != null && value == _baseline) _baseline = null;
                      _lossId = null;
                      _artifacts = [];
                      _measurements = [];
                      _loss = null;
                      _candidateRun = null;
                      _baselineRun = null;
                      _error = null;
                    });
                    if (value != null) _loadArtifacts(value);
                  },
          ),
          const SizedBox(height: 8),
          DropdownButtonFormField<String>(
            initialValue: baselineValue,
            isExpanded: true,
            decoration: const InputDecoration(
              labelText: '基线实验（可选）',
              border: OutlineInputBorder(),
            ),
            items: [
              const DropdownMenuItem(value: null, child: Text('省略性能对比')),
              for (final run in widget.completedRuns)
                if (moduleText(run['id']) != candidateValue)
                  DropdownMenuItem(
                    value: moduleText(run['id']),
                    child: Text(
                      '${moduleText(run['title'], '未命名')} · '
                      '${formatDateText(run['created_at'])} · '
                      '${_shortId(run['id'])}',
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _baseline = value;
                    _measurements = [];
                    _baselineRun = null;
                  }),
          ),
          if (candidateValue != null && _artifacts.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '该次运行还没有 .loss.json 附件。可在实验运行记录中上传。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (_artifacts.isNotEmpty)
            DropdownButtonFormField<String>(
              initialValue: _lossId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Loss 附件',
                border: OutlineInputBorder(),
              ),
              items: [
                const DropdownMenuItem(value: null, child: Text('省略 Loss 曲线')),
                for (final item in _artifacts)
                  DropdownMenuItem(
                    value: moduleText(item['id']),
                    child: Text(
                      '${moduleText(item['filename'])} · '
                      '${_shortId(item['sha256'], 10)}',
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() {
                      _lossId = value;
                      _loss = null;
                    }),
            ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              onPressed: _busy ? null : _read,
              icon: _busy
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.show_chart, size: 18),
              label: Text(_busy ? '读取中…' : '读取图表数据'),
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: ErrorView(error: _error!, onRetry: _read),
            ),
          if (_candidateRun != null) ...[
            const SizedBox(height: 10),
            Text(
              '对比：${moduleText(_candidateRun!['title'])}'
              '${_baselineRun == null ? '' : '；基线：${moduleText(_baselineRun!['title'])}'}',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
            if (_measurements.isNotEmpty) ...[
              const SizedBox(height: 6),
              _MetricCompareBars(metrics: _measurements),
            ],
            if (_loss != null) ...[
              const SizedBox(height: 6),
              Text(
                'Loss 曲线 · 单位 ${_loss!.unit.isEmpty ? '（无）' : _loss!.unit} · '
                '${_loss!.stepUnit == 'epoch' ? '按轮次' : '按步数'} · '
                '${_loss!.points.length} 个数据点',
                style: theme.textTheme.bodySmall?.copyWith(
                  fontWeight: FontWeight.w600,
                ),
              ),
              const SizedBox(height: 4),
              _LossChart(points: _loss!.points),
              const SizedBox(height: 4),
              Text(
                '步数 ${_numText(_loss!.points.first['step'])}–'
                '${_numText(_loss!.points.last['step'])} · '
                '值 ${_numText(_loss!.points.map((p) => p['value']!).reduce((a, b) => a < b ? a : b))}–'
                '${_numText(_loss!.points.map((p) => p['value']!).reduce((a, b) => a > b ? a : b))}',
                style: theme.textTheme.bodySmall,
              ),
              if (_lossNotice != null)
                Text(
                  _lossNotice!,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
            ],
          ],
        ],
      ),
    );
  }
}

class _LossChart extends StatelessWidget {
  const _LossChart({required this.points});

  final List<Map<String, double>> points;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 200,
      child: CustomPaint(
        size: Size.infinite,
        painter: _LossPainter(
          points: points,
          color: Theme.of(context).colorScheme.primary,
          gridColor: Theme.of(context).colorScheme.outlineVariant,
        ),
      ),
    );
  }
}

class _LossPainter extends CustomPainter {
  const _LossPainter({
    required this.points,
    required this.color,
    required this.gridColor,
  });

  final List<Map<String, double>> points;
  final Color color;
  final Color gridColor;

  @override
  void paint(Canvas canvas, Size size) {
    if (points.length < 2 || size.width <= 0 || size.height <= 0) return;
    final steps = [for (final point in points) point['step'] ?? 0];
    final values = [for (final point in points) point['value'] ?? 0];
    final minStep = steps.reduce((a, b) => a < b ? a : b);
    final maxStep = steps.reduce((a, b) => a > b ? a : b);
    final minValue = values.reduce((a, b) => a < b ? a : b);
    final maxValue = values.reduce((a, b) => a > b ? a : b);
    final spanStep = maxStep - minStep;
    final spanValue = maxValue - minValue;
    final safeStep = spanStep.abs() < 1e-12 ? 1.0 : spanStep;
    final safeValue = spanValue.abs() < 1e-12 ? 1.0 : spanValue;
    const padding = 10.0;
    final plotWidth = size.width - padding * 2;
    final plotHeight = size.height - padding * 2;
    Offset at(int index) => Offset(
      padding + (steps[index] - minStep) / safeStep * plotWidth,
      padding + (1 - (values[index] - minValue) / safeValue) * plotHeight,
    );
    final grid = Paint()
      ..color = gridColor
      ..strokeWidth = 1;
    canvas.drawLine(
      Offset(padding, size.height - padding),
      Offset(size.width - padding, size.height - padding),
      grid,
    );
    canvas.drawLine(
      Offset(padding, padding),
      Offset(padding, size.height - padding),
      grid,
    );
    final path = Path()..moveTo(at(0).dx, at(0).dy);
    for (var index = 1; index < points.length; index++) {
      final point = at(index);
      path.lineTo(point.dx, point.dy);
    }
    canvas.drawPath(
      path,
      Paint()
        ..color = color
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
    final dot = Paint()..color = color;
    for (var index = 0; index < points.length; index++) {
      canvas.drawCircle(at(index), 2.5, dot);
    }
  }

  @override
  bool shouldRepaint(covariant _LossPainter oldDelegate) =>
      oldDelegate.points != points || oldDelegate.color != color;
}

String formatDateText(dynamic value) {
  final date = moduleDate(value);
  return date == null ? '—' : formatDay(date);
}

// ---------------------------------------------------------------------------
// ExperimentMemory

class _MemoryTab extends StatefulWidget {
  const _MemoryTab({required this.project, required this.writable});

  final Project project;
  final bool writable;

  @override
  State<_MemoryTab> createState() => _MemoryTabState();
}

class _MemoryTabState extends State<_MemoryTab> {
  final List<Map<String, dynamic>> _items = [];
  final List<Map<String, dynamic>> _reminders = [];
  final List<Map<String, dynamic>> _runs = [];
  final List<Map<String, dynamic>> _datasets = [];
  final List<Map<String, dynamic>> _environments = [];
  bool _loading = true;
  int _staleDays = 180;
  int _total = 0;
  Object? _error;
  Object? _remindersError;

  String get _base =>
      '/projects/${widget.project.id}/experiment-memories';
  String get _inputsBase =>
      '/projects/${widget.project.id}/experiment-input-versions';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        _session(context, () => api.get('$_base?limit=100&offset=0')),
        _session(
          context,
          () => api.get(
            '$_base/reminders?stale_after_days=$_staleDays&limit=100',
          ),
        ),
        _session(
          context,
          () => api.get(
            '/projects/${widget.project.id}/experiment-runs?offset=0&limit=50',
          ),
        ),
        _session(context, () => api.get('$_inputsBase?kind=dataset')),
        _session(context, () => api.get('$_inputsBase?kind=environment')),
      ]);
      if (!mounted) return;
      final memoryPage = moduleMap(results[0]);
      final memoryItems = moduleItems(results[0]);
      setState(() {
        _items
          ..clear()
          ..addAll(memoryItems);
        _total = moduleInt(memoryPage['total'], memoryItems.length);
        _reminders
          ..clear()
          ..addAll(moduleItems(results[1]));
        _runs
          ..clear()
          ..addAll(moduleItems(results[2]));
        _datasets
          ..clear()
          ..addAll(moduleListOfMaps(results[3]));
        _environments
          ..clear()
          ..addAll(moduleListOfMaps(results[4]));
        _loading = false;
        _error = null;
        _remindersError = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _create() async {
    if (_runs.isEmpty) {
      showErrorSnack(context, '还没有实验运行，无法建立实验记忆');
      return;
    }
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) => _MemoryEditorDialog(
        projectId: widget.project.id,
        runs: _runs,
        datasets: _datasets,
        environments: _environments,
      ),
    );
    if (saved == true && mounted) await _load();
  }

  Future<void> _edit(Map<String, dynamic> memory) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) => _MemoryEditorDialog(
        projectId: widget.project.id,
        existing: memory,
      ),
    );
    if (saved == true && mounted) await _load();
  }

  Future<void> _review(Map<String, dynamic> memory) async {
    final confirmed = await confirmAction(
      context,
      title: '确认仍然适用',
      message: '确认“${moduleText(memory['title'])}”仍然适用？'
          '操作会刷新复核时间，不改变内容。',
      confirmLabel: '仍然适用',
    );
    if (!confirmed || !mounted) return;
    try {
      final api = AppScope.read(context).api;
      await _session(
        context,
        () => api.post('$_base/${moduleText(memory['id'])}/review'),
      );
      if (!mounted) return;
      showSuccessSnack(context, '已刷新复核时间');
      await _load();
    } catch (error) {
      if (mounted) await _reportError(context, error);
    }
  }

  Future<void> _delete(Map<String, dynamic> memory) async {
    final confirmed = await confirmAction(
      context,
      title: '删除实验记忆',
      message: '删除“${moduleText(memory['title'])}”？此操作不可撤销。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    try {
      final api = AppScope.read(context).api;
      await _session(
        context,
        () => api.delete('$_base/${moduleText(memory['id'])}'),
      );
      if (!mounted) return;
      showSuccessSnack(context, '已删除实验记忆');
      await _load();
    } catch (error) {
      if (mounted) await _reportError(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _items.isEmpty) {
      return const LoadingView(label: '正在加载实验记忆…');
    }
    if (_error != null && _items.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '实验记忆',
          subtitle: '记录尝试、结果、经验与决定；长期复核提醒按查询时计算。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _loading ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
            if (widget.writable)
              FilledButton.icon(
                onPressed: _runs.isEmpty ? null : _create,
                icon: const Icon(Icons.add),
                label: const Text('新建记忆'),
              ),
          ],
        ),
        if (!widget.writable)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '只读：你的角色或项目状态不允许修改实验记忆。'),
          ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: ErrorView(error: _error!, onRetry: _load),
          ),
        if (_runs.isEmpty)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(
              message: '实验记忆必须绑定一条实验运行；请先在“运行记录”登记实验。',
            ),
          ),
        Panel(
          title: '长期复核提醒',
          subtitle: '超过 $_staleDays 天未确认的记忆会出现在这里；'
              '这是查询时计算，不依赖后台任务。',
          trailing: DropdownButton<int>(
            value: _staleDays,
            underline: const SizedBox.shrink(),
            items: const [
              DropdownMenuItem(value: 90, child: Text('90 天')),
              DropdownMenuItem(value: 180, child: Text('180 天')),
              DropdownMenuItem(value: 365, child: Text('365 天')),
            ],
            onChanged: (value) {
              if (value == null) return;
              setState(() => _staleDays = value);
              _load();
            },
          ),
          child: _remindersError != null
              ? ErrorView(error: _remindersError!, onRetry: _load)
              : _reminders.isEmpty
              ? const EmptyView(
                  message: '当前没有需要复核的实验记忆。',
                  icon: Icons.alarm_off_outlined,
                )
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final reminder in _reminders)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(moduleText(reminder['title'], '未命名记忆')),
                        subtitle: Text(
                          '${_memoryCategoryLabels[moduleText(reminder['category'])] ?? moduleText(reminder['category'])} · '
                          '下次复核 ${formatDay(moduleDate(reminder['next_review_at']))}'
                          '${moduleBool(reminder['due']) ? ' · 已到期' : ''}',
                        ),
                        trailing: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            StatusBadge(
                              label: moduleBool(reminder['due']) ? '已到期' : '未到期',
                              tone: moduleBool(reminder['due'])
                                  ? BadgeTone.warning
                                  : BadgeTone.success,
                            ),
                            if (widget.writable && moduleBool(reminder['editable']))
                              IconButton(
                                tooltip: '确认仍然适用',
                                onPressed: () => _review(reminder),
                                icon: const Icon(Icons.check_circle_outline),
                              ),
                          ],
                        ),
                        onTap: widget.writable && moduleBool(reminder['editable'])
                            ? () => _edit(reminder)
                            : null,
                      ),
                  ],
                ),
        ),
        const SizedBox(height: 12),
        if (_items.isEmpty)
          const Panel(
            child: EmptyView(
              message: '还没有实验记忆。',
              icon: Icons.psychology_outlined,
            ),
          )
        else
          Panel(
            title: '全部实验记忆',
            subtitle: _total > _items.length
                ? '共 $_total 条，当前显示 ${_items.length} 条'
                : '共 ${_items.length} 条',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final memory in _items)
                  Card(
                    margin: const EdgeInsets.only(bottom: 8),
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              StatusBadge(
                                label: _memoryCategoryLabels[moduleText(memory['category'])] ??
                                    moduleText(memory['category']),
                                tone: BadgeTone.info,
                              ),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  moduleText(memory['title'], '未命名记忆'),
                                  style: theme.textTheme.titleSmall?.copyWith(
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 6),
                          Text(moduleText(memory['body'])),
                          const SizedBox(height: 6),
                          Wrap(
                            spacing: 12,
                            runSpacing: 4,
                            children: [
                              Text(
                                '实验：${moduleText(moduleMap(memory['run'])['title'], '运行不可用')}'
                                '${moduleBool(moduleMap(memory['run'])['available']) ? '' : '（不可用）'}',
                                style: theme.textTheme.bodySmall,
                              ),
                              if (memory['dataset_input'] != null)
                                Text(
                                  '数据集：${moduleText(moduleMap(memory['dataset_input'])['label'])}',
                                  style: theme.textTheme.bodySmall,
                                ),
                              if (memory['environment_input'] != null)
                                Text(
                                  '环境：${moduleText(moduleMap(memory['environment_input'])['label'])}',
                                  style: theme.textTheme.bodySmall,
                                ),
                            ],
                          ),
                          if (moduleListOfMaps(memory['links']).isNotEmpty)
                            Padding(
                              padding: const EdgeInsets.only(top: 4),
                              child: Text(
                                '关联：${moduleListOfMaps(memory['links']).map((link) => '${moduleText(link['object_type'])}:${moduleText(link['label'], moduleText(link['object_id']))}').join('、')}',
                                style: theme.textTheme.bodySmall,
                              ),
                            ),
                          const SizedBox(height: 4),
                          Text(
                            '更新 ${formatTime(moduleDate(memory['updated_at']))} · '
                            '最后确认 ${formatTime(moduleDate(memory['last_confirmed_at']))} · '
                            '版本 ${moduleInt(memory['version'])}',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                          if (widget.writable &&
                              (moduleBool(memory['editable']) ||
                                  moduleBool(memory['deletable'])))
                            Align(
                              alignment: Alignment.centerRight,
                              child: Wrap(
                                spacing: 4,
                                children: [
                                  if (moduleBool(memory['editable']))
                                    TextButton.icon(
                                      onPressed: () => _review(memory),
                                      icon: const Icon(Icons.check_circle_outline, size: 18),
                                      label: const Text('仍然适用'),
                                    ),
                                  if (moduleBool(memory['editable']))
                                    TextButton.icon(
                                      onPressed: () => _edit(memory),
                                      icon: const Icon(Icons.edit_outlined, size: 18),
                                      label: const Text('编辑'),
                                    ),
                                  if (moduleBool(memory['deletable']))
                                    TextButton.icon(
                                      onPressed: () => _delete(memory),
                                      icon: const Icon(Icons.delete_outline, size: 18),
                                      label: const Text('删除'),
                                    ),
                                ],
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
    );
  }
}

class _MemoryEditorDialog extends StatefulWidget {
  const _MemoryEditorDialog({
    required this.projectId,
    this.runs = const [],
    this.datasets = const [],
    this.environments = const [],
    this.existing,
  });

  final String projectId;
  final List<Map<String, dynamic>> runs;
  final List<Map<String, dynamic>> datasets;
  final List<Map<String, dynamic>> environments;
  final Map<String, dynamic>? existing;

  @override
  State<_MemoryEditorDialog> createState() => _MemoryEditorDialogState();
}

class _MemoryEditorDialogState extends State<_MemoryEditorDialog> {
  late final TextEditingController _title;
  late final TextEditingController _body;
  late String _category;
  String? _runId;
  String? _datasetId;
  String? _environmentId;
  bool _saving = false;
  String? _error;

  bool get _editing => widget.existing != null;

  @override
  void initState() {
    super.initState();
    final memory = widget.existing;
    _title = TextEditingController(text: moduleText(memory?['title']));
    _body = TextEditingController(text: moduleText(memory?['body']));
    _category = moduleText(memory?['category'], 'outcome');
    if (!_memoryCategoryLabels.containsKey(_category)) _category = 'outcome';
    _runId = memory == null ? null : moduleText(moduleMap(memory['run'])['id']);
    _datasetId = memory == null
        ? null
        : (memory['dataset_input'] == null
              ? null
              : moduleText(moduleMap(memory['dataset_input'])['id']));
    _environmentId = memory == null
        ? null
        : (memory['environment_input'] == null
              ? null
              : moduleText(moduleMap(memory['environment_input'])['id']));
  }

  @override
  void dispose() {
    _title.dispose();
    _body.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    final body = _body.text.trim();
    if (title.isEmpty || title.length > 200) {
      setState(() => _error = '标题必填，且不超过 200 个字符');
      return;
    }
    if (body.isEmpty || body.length > 5000) {
      setState(() => _error = '正文必填，且不超过 5000 个字符');
      return;
    }
    if (!_editing && _runId == null) {
      setState(() => _error = '请选择关联的实验运行');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      if (_editing) {
        await _session(
          context,
          () => api.patch(
            '/projects/${widget.projectId}/experiment-memories/${moduleText(widget.existing!['id'])}',
            {
              'expected_version': moduleInt(widget.existing!['version'], 1),
              'category': _category,
              'title': title,
              'body': body,
            },
          ),
        );
      } else {
        await _session(
          context,
          () => api.post(
            '/projects/${widget.projectId}/experiment-memories',
            body: {
              'category': _category,
              'title': title,
              'body': body,
              'run_id': _runId,
              'dataset_input_id': _datasetId,
              'environment_input_id': _environmentId,
              'links': const <Map<String, dynamic>>[],
            },
          ),
        );
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = moduleFailureText(error);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(_editing ? '编辑实验记忆' : '新建实验记忆'),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DropdownButtonFormField<String>(
                initialValue: _category,
                decoration: const InputDecoration(
                  labelText: '类别',
                  border: OutlineInputBorder(),
                ),
                items: [
                  for (final entry in _memoryCategoryLabels.entries)
                    DropdownMenuItem(value: entry.key, child: Text(entry.value)),
                ],
                onChanged: _saving
                    ? null
                    : (value) {
                        if (value != null) setState(() => _category = value);
                      },
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _title,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '标题',
                  border: OutlineInputBorder(),
                ),
              ),
              TextField(
                controller: _body,
                maxLength: 5000,
                maxLines: 6,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '正文',
                  border: OutlineInputBorder(),
                ),
              ),
              if (!_editing) ...[
                const SizedBox(height: 8),
                DropdownButtonFormField<String>(
                  initialValue: _runId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '关联实验运行（必填）',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    const DropdownMenuItem(value: null, child: Text('选择实验运行')),
                    for (final run in widget.runs)
                      DropdownMenuItem(
                        value: moduleText(run['id']),
                        child: Text(
                          '${moduleText(run['title'], '未命名')} · '
                          '${_outcomeLabels[moduleText(run['outcome'])] ?? moduleText(run['outcome'])}',
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) => setState(() => _runId = value),
                ),
                const SizedBox(height: 8),
                DropdownButtonFormField<String>(
                  initialValue: _datasetId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '关联数据集版本（可选）',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    const DropdownMenuItem(value: null, child: Text('不关联')),
                    for (final item in widget.datasets)
                      DropdownMenuItem(
                        value: moduleText(item['id']),
                        child: Text(
                          '${moduleText(item['name'])} · ${moduleText(item['version'])}',
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) => setState(() => _datasetId = value),
                ),
                const SizedBox(height: 8),
                DropdownButtonFormField<String>(
                  initialValue: _environmentId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '关联环境版本（可选）',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    const DropdownMenuItem(value: null, child: Text('不关联')),
                    for (final item in widget.environments)
                      DropdownMenuItem(
                        value: moduleText(item['id']),
                        child: Text(
                          '${moduleText(item['name'])} · ${moduleText(item['version'])}',
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) => setState(() => _environmentId = value),
                ),
              ],
              if (_editing)
                const Padding(
                  padding: EdgeInsets.only(top: 8),
                  child: ModuleNotice(
                    message: '此表单只修改类别、标题和正文；实验、数据集与环境的关联保持不变。',
                  ),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Text(
                    _error!,
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: Text(_saving ? '保存中…' : '保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// ExperimentDesignPanel + ExperimentDataPanel (paper-scoped)

class _PaperAnalysisTab extends StatefulWidget {
  const _PaperAnalysisTab({
    required this.project,
    required this.writable,
    required this.runnable,
  });

  final Project project;
  final bool writable;
  final bool runnable;

  @override
  State<_PaperAnalysisTab> createState() => _PaperAnalysisTabState();
}

class _PaperAnalysisTabState extends State<_PaperAnalysisTab> {
  final List<Paper> _papers = [];
  String? _paperId;
  String _language = 'zh';
  Map<String, dynamic>? _design;
  Map<String, dynamic>? _data;
  bool _loading = true;
  bool _designBusy = false;
  bool _dataBusy = false;
  Object? _error;
  Object? _designError;
  Object? _dataError;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.get('/projects/${widget.project.id}/papers?limit=200'),
      );
      if (!mounted) return;
      setState(() {
        _papers
          ..clear()
          ..addAll([
            for (final item in moduleItems(payload, key: 'papers'))
              Paper.fromJson(item, projectId: widget.project.id),
          ]);
        if (_paperId != null &&
            !_papers.any((paper) => paper.id == _paperId)) {
          _paperId = null;
        }
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Paper? get _selected {
    for (final paper in _papers) {
      if (paper.id == _paperId) return paper;
    }
    return null;
  }

  Future<void> _designAction() async {
    final paper = _selected;
    final version = paper?.currentVersion;
    if (paper == null || version == null || _designBusy) return;
    setState(() {
      _designBusy = true;
      _designError = null;
      _design = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _session(
        context,
        () => api.post(
          '/projects/${widget.project.id}/papers/${paper.id}'
          '/versions/${version.id}/experiment-design',
          body: {'language': _language},
        ),
      );
      final map = moduleMap(data);
      if (moduleText(map['version_id']) != version.id) {
        throw const ApiException(
          502,
          'version_mismatch',
          '设计分析返回的论文版本与请求不一致，已丢弃该结果。',
        );
      }
      if (!mounted) return;
      setState(() {
        _design = map;
        _designBusy = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _designBusy = false;
        _designError = error;
      });
    }
  }

  Future<void> _dataAction({bool refresh = false}) async {
    final paper = _selected;
    final version = paper?.currentVersion;
    if (paper == null || version == null || _dataBusy) return;
    setState(() {
      _dataBusy = true;
      _dataError = null;
      _data = null;
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.post(
          '/projects/${widget.project.id}/papers/${paper.id}'
          '/versions/${version.id}/experiment-data',
          body: {'language': _language, 'refresh': refresh},
        ),
      );
      final map = moduleMap(payload);
      if (moduleText(map['version_id']) != version.id) {
        throw const ApiException(
          502,
          'version_mismatch',
          '数据提取返回的论文版本与请求不一致，已丢弃该结果。',
        );
      }
      if (!mounted) return;
      setState(() {
        _data = map;
        _dataBusy = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _dataBusy = false;
        _dataError = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载项目文献…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    final selected = _selected;
    final version = selected?.currentVersion;
    final options = [
      for (final paper in _papers)
        if (paper.currentVersion != null)
          DropdownMenuItem(
            value: paper.id,
            child: Text(
              '${paper.title} · v${paper.currentVersion!.versionNo}',
              overflow: TextOverflow.ellipsis,
            ),
          ),
    ];
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '论文实验分析与数据',
          subtitle: '从已解析的论文版本提取实验设计与实验数据；所有条目都带原文证据。',
          actions: [
            IconButton(
              tooltip: '刷新文献',
              onPressed: _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        const ModuleNotice(
          message: '每个实验设计与数据请求都会消耗工作区的模型额度；'
              '服务端可能返回缓存结果。',
        ),
        const SizedBox(height: 12),
        Panel(
          title: '选择文献版本',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              DropdownButtonFormField<String>(
                initialValue: options.any((item) => item.value == _paperId)
                    ? _paperId
                    : null,
                isExpanded: true,
                decoration: const InputDecoration(
                  labelText: '文献（仅列出已上传版本的文献）',
                  border: OutlineInputBorder(),
                ),
                items: [
                  const DropdownMenuItem(value: null, child: Text('选择文献')),
                  ...options,
                ],
                onChanged: (value) => setState(() {
                  _paperId = value;
                  _design = null;
                  _data = null;
                  _designError = null;
                  _dataError = null;
                }),
              ),
              if (_papers.isNotEmpty && options.isEmpty)
                const Padding(
                  padding: EdgeInsets.only(top: 8),
                  child: ModuleNotice(message: '项目里的文献还没有可分析的解析版本。'),
                ),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                initialValue: _language,
                decoration: const InputDecoration(
                  labelText: '输出语言',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'zh', child: Text('中文')),
                  DropdownMenuItem(value: 'en', child: Text('English')),
                ],
                onChanged: (value) {
                  if (value == null) return;
                  setState(() {
                    _language = value;
                    _design = null;
                    _data = null;
                  });
                },
              ),
              if (selected != null && version != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    '当前版本 v${version.versionNo} · ${version.filename} · '
                    '${formatBytes(version.sizeBytes)}',
                    style: theme.textTheme.bodySmall,
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '实验设计分析',
          subtitle: '基线、数据集、指标、消融、条件与限制；'
              '“模型推断”不是作者原文。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!widget.runnable)
                const ModuleNotice(
                  message: '当前工作区没有运行能力或项目已归档，不能发起模型分析。',
                ),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: selected == null ||
                          version == null ||
                          !widget.runnable ||
                          _designBusy
                      ? null
                      : _designAction,
                  icon: _designBusy
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.science_outlined, size: 18),
                  label: Text(_designBusy ? '分析中…' : '提取实验设计'),
                ),
              ),
              if (_designError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(
                    error: _designError!,
                    onRetry: _designAction,
                  ),
                ),
              if (_design != null) ...[
                const SizedBox(height: 10),
                _AnalysisMeta(
                  model: moduleText(_design!['model']),
                  generatedAt: moduleDate(_design!['generated_at']),
                  usage: _design!['usage'],
                  droppedItems: moduleInt(_design!['dropped_items']),
                  droppedQuotes: moduleInt(_design!['dropped_quotes']),
                  droppedCitations: moduleInt(_design!['dropped_citations']),
                ),
                const SizedBox(height: 8),
                for (final entry in const [
                  ('baselines', '基线或对比方法'),
                  ('datasets', '数据集'),
                  ('metrics', '评价指标'),
                  ('ablations', '消融实验'),
                  ('conditions', '实验条件与设置'),
                  ('limitations', '实验设置的限制'),
                ])
                  _DesignSection(
                    title: entry.$2,
                    items: moduleListOfMaps(_design![entry.$1]),
                  ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '实验数据提取',
          subtitle: '数据集、指标、基线、结果表格与数值结果；'
              '图中估读值会单独标记。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!widget.writable)
                const ModuleNotice(
                  message: '当前角色或项目状态不允许消耗模型额度进行数据提取。',
                ),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed: selected == null ||
                            version == null ||
                            !widget.writable ||
                            _dataBusy
                        ? null
                        : () => _dataAction(),
                    icon: _dataBusy
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.table_chart_outlined, size: 18),
                    label: Text(_dataBusy ? '提取中…' : '提取实验数据'),
                  ),
                  OutlinedButton.icon(
                    onPressed: selected == null ||
                            version == null ||
                            !widget.writable ||
                            _dataBusy
                        ? null
                        : () => _dataAction(refresh: true),
                    icon: const Icon(Icons.refresh, size: 18),
                    label: const Text('忽略缓存并重新提取'),
                  ),
                ],
              ),
              if (_dataError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _dataError!, onRetry: _dataAction),
                ),
              if (_data != null) ...[
                const SizedBox(height: 10),
                _AnalysisMeta(
                  model: moduleText(_data!['model']),
                  generatedAt: moduleDate(_data!['generated_at']),
                  usage: _data!['usage'],
                  droppedItems: moduleInt(_data!['dropped_items']),
                  droppedQuotes: moduleInt(_data!['dropped_quotes']),
                  droppedCitations: moduleInt(_data!['dropped_citations']),
                  droppedValues: moduleInt(_data!['dropped_values']),
                  cached: moduleBool(_data!['cached']),
                ),
                const SizedBox(height: 8),
                if (moduleText(_data!['coverage']).isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Text(
                      '覆盖情况：${moduleText(_data!['coverage'])}',
                      style: theme.textTheme.bodySmall,
                    ),
                  ),
                if (jsonList(_data!['warnings']).isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: ModuleNotice(
                      icon: Icons.warning_amber_outlined,
                      message: jsonList(_data!['warnings'])
                          .map((item) => '$item')
                          .join('；'),
                    ),
                  ),
                for (final entry in const [
                  ('datasets', '数据集'),
                  ('metrics', '评价指标与单位'),
                  ('baselines', '基线或对比方法'),
                ])
                  _DataRefSection(
                    title: entry.$2,
                    items: moduleListOfMaps(_data![entry.$1]),
                    notFound: moduleBool(_data!['${entry.$1}_not_found']),
                  ),
                _DataTables(tables: moduleListOfMaps(_data!['tables'])),
                _DataResults(results: moduleListOfMaps(_data!['results'])),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

class _AnalysisMeta extends StatelessWidget {
  const _AnalysisMeta({
    required this.model,
    required this.generatedAt,
    required this.usage,
    required this.droppedItems,
    required this.droppedQuotes,
    required this.droppedCitations,
    this.droppedValues = 0,
    this.cached = false,
  });

  final String model;
  final DateTime? generatedAt;
  final dynamic usage;
  final int droppedItems;
  final int droppedQuotes;
  final int droppedCitations;
  final int droppedValues;
  final bool cached;

  @override
  Widget build(BuildContext context) {
    final usageMap = moduleMap(usage);
    return Wrap(
      spacing: 12,
      runSpacing: 4,
      children: [
        if (model.isNotEmpty) Text('模型：$model'),
        Text('生成时间：${formatTime(generatedAt)}'),
        Text(
          '丢弃条目 $droppedItems · 无法核对的引用 $droppedQuotes · '
          '越界引用 $droppedCitations'
          '${droppedValues > 0 ? ' · 丢弃数值 $droppedValues' : ''}',
        ),
        if (usageMap.isNotEmpty)
          Text(
            '用量：输入 ${moduleInt(usageMap['input_tokens'])} · '
            '输出 ${moduleInt(usageMap['output_tokens'])} tokens',
          ),
        if (cached) const StatusBadge(label: '服务端缓存', tone: BadgeTone.info),
      ],
    );
  }
}

class _DesignSection extends StatelessWidget {
  const _DesignSection({required this.title, required this.items});

  final String title;
  final List<Map<String, dynamic>> items;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '$title（${items.length}）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (items.isEmpty)
            Text(
              '未提取到该类别。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final item in items)
              Card(
                margin: const EdgeInsets.only(top: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(child: Text(moduleText(item['text']))),
                          const SizedBox(width: 6),
                          StatusBadge(
                            label: moduleBool(item['inferred']) ? '模型推断' : '原文证据',
                            tone: moduleBool(item['inferred'])
                                ? BadgeTone.warning
                                : BadgeTone.success,
                          ),
                        ],
                      ),
                      _EvidenceList(
                        evidence: moduleListOfMaps(item['evidence']),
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

class _DataRefSection extends StatelessWidget {
  const _DataRefSection({
    required this.title,
    required this.items,
    required this.notFound,
  });

  final String title;
  final List<Map<String, dynamic>> items;
  final bool notFound;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '$title（${items.length}）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (items.isEmpty)
            Text(
              notFound ? '论文没有报告该类别。' : '未提取到该类别。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final item in items)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${moduleText(item['name'])}'
                      '${moduleText(item['unit']).isEmpty ? '' : '（${moduleText(item['unit'])}）'}',
                    ),
                    _EvidenceList(
                      evidence: moduleListOfMaps(item['evidence']),
                    ),
                  ],
                ),
              ),
        ],
      ),
    );
  }
}

class _DataTables extends StatelessWidget {
  const _DataTables({required this.tables});

  final List<Map<String, dynamic>> tables;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '结果表格（${tables.length}）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (tables.isEmpty)
            Text(
              '未提取到结果表格。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final table in tables)
              Card(
                margin: const EdgeInsets.only(top: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${moduleText(table['table_no'], '表')} · '
                        '第 ${moduleInt(table['page_no'])} 页'
                        '${moduleText(table['caption']).isEmpty ? '' : ' · ${moduleText(table['caption'])}'}',
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 6),
                      SingleChildScrollView(
                        scrollDirection: Axis.horizontal,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            for (final row in moduleListOfMaps(table['rows']))
                              Padding(
                                padding: const EdgeInsets.symmetric(vertical: 3),
                                child: Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    for (final cell in row.values)
                                      Container(
                                        width: 120,
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 6,
                                        ),
                                        child: SelectableText(
                                          '$cell',
                                          style: theme.textTheme.bodySmall,
                                        ),
                                      ),
                                  ],
                                ),
                              ),
                          ],
                        ),
                      ),
                      _EvidenceList(
                        evidence: moduleListOfMaps(table['evidence']),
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

class _DataResults extends StatelessWidget {
  const _DataResults({required this.results});

  final List<Map<String, dynamic>> results;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '数值结果（${results.length}）',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (results.isEmpty)
            Text(
              '未提取到数值结果。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final result in results)
              Card(
                margin: const EdgeInsets.only(top: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Wrap(
                        spacing: 8,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          Text(
                            '${moduleText(result['value'])}'
                            '${moduleText(result['unit']).isEmpty ? '' : ' ${moduleText(result['unit'])}'}',
                            style: theme.textTheme.titleSmall?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          if (moduleBool(result['estimated']))
                            const StatusBadge(
                              label: '图中估读',
                              tone: BadgeTone.warning,
                            ),
                          if (moduleText(result['source']).isNotEmpty)
                            StatusBadge(
                              label: switch (moduleText(result['source'])) {
                                'table' => '表格',
                                'figure' => '图',
                                'text' => '正文',
                                _ => moduleText(result['source']),
                              },
                              tone: BadgeTone.neutral,
                            ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Text(
                        [
                          if (moduleText(result['dataset']).isNotEmpty)
                            '数据集 ${moduleText(result['dataset'])}',
                          if (moduleText(result['metric']).isNotEmpty)
                            '指标 ${moduleText(result['metric'])}',
                          if (moduleText(result['method']).isNotEmpty)
                            '方法 ${moduleText(result['method'])}',
                          if (moduleText(result['table_no']).isNotEmpty)
                            '表 ${moduleText(result['table_no'])}',
                        ].join(' · '),
                        style: theme.textTheme.bodySmall,
                      ),
                      if (moduleText(result['quote']).isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.only(top: 4),
                          child: Text(
                            '原文：${moduleText(result['quote'])}',
                            style: theme.textTheme.bodySmall?.copyWith(
                              fontStyle: FontStyle.italic,
                            ),
                          ),
                        ),
                      _EvidenceList(
                        evidence: moduleListOfMaps(result['evidence']),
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

class _EvidenceList extends StatelessWidget {
  const _EvidenceList({required this.evidence});

  final List<Map<String, dynamic>> evidence;

  @override
  Widget build(BuildContext context) {
    if (evidence.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final item in evidence)
            Container(
              margin: const EdgeInsets.only(bottom: 4),
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(8),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '${moduleText(item['paper_title'], '论文')} · '
                    '第 ${moduleInt(item['page_no'])} 页 · '
                    '片段 ${moduleInt(item['seq'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 2),
                  SelectableText(
                    moduleText(item['text']),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// ExperimentConsistencyPanel

class _ConsistencyTab extends StatefulWidget {
  const _ConsistencyTab({required this.project, required this.runnable});

  final Project project;
  final bool runnable;

  @override
  State<_ConsistencyTab> createState() => _ConsistencyTabState();
}

class _ConsistencyTabState extends State<_ConsistencyTab> {
  final List<Map<String, dynamic>> _questions = [];
  final List<Map<String, dynamic>> _versions = [];
  String? _questionId;
  int? _versionNo;
  Map<String, dynamic>? _manuscript;
  Map<String, dynamic>? _report;
  final Map<String, String> _triage = {};
  bool _loading = true;
  bool _manuscriptBusy = false;
  bool _reportBusy = false;
  bool _includeModel = false;
  Object? _error;
  Object? _manuscriptError;
  Object? _reportError;

  String get _questionsBase =>
      '/projects/${widget.project.id}/research-questions';

  @override
  void initState() {
    super.initState();
    _loadQuestions();
  }

  Future<void> _loadQuestions() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.get('$_questionsBase?limit=20&offset=0'),
      );
      if (!mounted) return;
      setState(() {
        _questions
          ..clear()
          ..addAll(moduleItems(payload));
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _loadManuscript(String questionId) async {
    setState(() {
      _manuscriptBusy = true;
      _manuscriptError = null;
      _report = null;
      _versions.clear();
      _versionNo = null;
      _triage.clear();
    });
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.get(
          '$_questionsBase/$questionId/manuscript?limit=30&offset=0',
        ),
      );
      if (!mounted) return;
      final map = moduleMap(payload);
      final latest = map['latest'] == null ? null : moduleMap(map['latest']);
      setState(() {
        _manuscript = map;
        _versions
          ..clear()
          ..addAll(moduleListOfMaps(map['versions']));
        _versionNo = latest == null ? null : moduleInt(latest['version_no']);
        _manuscriptBusy = false;
      });
      if (_versionNo != null) await _loadReport();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _manuscriptBusy = false;
        _manuscriptError = error;
      });
    }
  }

  String? get _manuscriptId {
    final latest = _manuscript?['latest'];
    if (latest == null) return null;
    final id = moduleText(moduleMap(latest)['manuscript_id']);
    return id.isEmpty ? null : id;
  }

  Future<void> _loadReport({bool includeModel = false}) async {
    final manuscriptId = _manuscriptId;
    final questionId = _questionId;
    final version = _versionNo;
    if (manuscriptId == null || questionId == null || version == null) return;
    setState(() {
      _reportBusy = true;
      _reportError = null;
    });
    try {
      final api = AppScope.read(context).api;
      if (includeModel) {
        final payload = await _session(
          context,
          () => api.post(
            '/projects/${widget.project.id}/manuscripts/$manuscriptId'
            '/experiment-consistency',
            body: {'version': version, 'include_model': true},
          ),
        );
        if (!mounted) return;
        setState(() {
          _report = moduleMap(payload);
          _reportBusy = false;
        });
      } else {
        final payload = await _session(
          context,
          () => api.get(
            '/projects/${widget.project.id}/manuscripts/$manuscriptId'
            '/experiment-consistency?version=$version',
          ),
        );
        if (!mounted) return;
        setState(() {
          _report = moduleMap(payload);
          _reportBusy = false;
        });
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _reportBusy = false;
        _reportError = error;
      });
    }
  }

  String _triageOf(String id) => _triage[id] ?? 'pending';

  void _cycleTriage(String id) {
    final current = _triageOf(id);
    final next = switch (current) {
      'pending' => 'confirmed',
      'confirmed' => 'ignored',
      _ => 'pending',
    };
    setState(() => _triage[id] = next);
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载研究问题…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _loadQuestions)],
      );
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '实验与稿件一致性',
          subtitle: '确定性检查对照稿件中的数值声明与已登记实验记录；'
              '可选一次带原文锚点的模型复核。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _loadQuestions,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (_questions.isEmpty)
          const Panel(
            child: EmptyView(
              message: '项目里还没有研究问题，无法选择稿件。',
              icon: Icons.help_outline,
            ),
          )
        else
          Panel(
            title: '选择研究问题与稿件版本',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                DropdownButtonFormField<String>(
                  initialValue: _questions.any(
                    (item) => moduleText(item['id']) == _questionId,
                  )
                      ? _questionId
                      : null,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: '研究问题',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    const DropdownMenuItem(value: null, child: Text('选择研究问题')),
                    for (final question in _questions)
                      DropdownMenuItem(
                        value: moduleText(question['id']),
                        child: Text(
                          moduleText(question['question'], '未命名问题'),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: _manuscriptBusy
                      ? null
                      : (value) {
                          setState(() {
                            _questionId = value;
                            _manuscript = null;
                            _report = null;
                            _versions.clear();
                            _versionNo = null;
                            _triage.clear();
                          });
                          if (value != null) _loadManuscript(value);
                        },
                ),
                if (_manuscriptBusy)
                  const Padding(
                    padding: EdgeInsets.only(top: 10),
                    child: LinearProgressIndicator(minHeight: 2),
                  ),
                if (_manuscriptError != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 10),
                    child: ErrorView(
                      error: _manuscriptError!,
                      onRetry: _questionId == null
                          ? null
                          : () => _loadManuscript(_questionId!),
                    ),
                  ),
                if (_manuscript != null && _manuscriptId == null)
                  const Padding(
                    padding: EdgeInsets.only(top: 10),
                    child: ModuleNotice(
                      message: '该研究问题还没有可检查的稿件版本。',
                    ),
                  ),
                if (_versions.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: DropdownButtonFormField<int>(
                      initialValue: _versions.any(
                        (item) => moduleInt(item['version_no']) == _versionNo,
                      )
                          ? _versionNo
                          : null,
                      isExpanded: true,
                      decoration: const InputDecoration(
                        labelText: '稿件版本',
                        border: OutlineInputBorder(),
                      ),
                      items: [
                        for (final version in _versions)
                          DropdownMenuItem(
                            value: moduleInt(version['version_no']),
                            child: Text(
                              'v${moduleInt(version['version_no'])} · '
                              '${formatTime(moduleDate(version['created_at']))}',
                            ),
                          ),
                      ],
                      onChanged: _reportBusy
                          ? null
                          : (value) {
                              setState(() {
                                _versionNo = value;
                                _report = null;
                                _triage.clear();
                              });
                              if (value != null) _loadReport();
                            },
                    ),
                  ),
                if (_manuscriptId != null) ...[
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      FilledButton.icon(
                        onPressed: _reportBusy ||
                                (_includeModel && !widget.runnable)
                            ? null
                            : () => _loadReport(includeModel: _includeModel),
                        icon: _reportBusy
                            ? const SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(Icons.fact_check_outlined, size: 18),
                        label: Text(
                          _reportBusy
                              ? '检查中…'
                              : _includeModel
                              ? '生成含模型复核的报告'
                              : '生成确定性报告',
                        ),
                      ),
                      FilterChip(
                        label: const Text('加入模型复核'),
                        selected: _includeModel,
                        onSelected: widget.runnable && !_reportBusy
                            ? (value) => setState(() => _includeModel = value)
                            : null,
                      ),
                    ],
                  ),
                  if (!widget.runnable)
                    const Padding(
                      padding: EdgeInsets.only(top: 6),
                      child: Text(
                        '当前工作区没有运行能力或项目已归档：只能查看确定性报告。',
                      ),
                    ),
                ],
              ],
            ),
          ),
        if (_reportError != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: ErrorView(
              error: _reportError!,
              onRetry: () => _loadReport(),
            ),
          ),
        if (_report != null) ...[
          const SizedBox(height: 12),
          _consistencyReport(context, _report!),
        ],
      ],
    );
  }

  Widget _consistencyReport(BuildContext context, Map<String, dynamic> report) {
    final theme = Theme.of(context);
    final available = moduleBool(report['available']);
    final findings = moduleListOfMaps(report['findings']);
    final counts = moduleMap(report['counts']);
    final coverage = moduleListOfMaps(report['coverage']);
    final tables = moduleListOfMaps(report['tables']);
    final confirmed = _triage.values.where((value) => value == 'confirmed').length;
    final ignored = _triage.values.where((value) => value == 'ignored').length;
    return Panel(
      title: '一致性报告',
      subtitle:
          'v${report['version_no'] == null ? '—' : moduleText(report['version_no'])} · '
          '${formatTime(moduleDate(report['generated_at']))}',
      trailing: StatusBadge(
        label: moduleBool(report['ai_assisted']) ? '含模型复核' : '确定性检查',
        tone: moduleBool(report['ai_assisted'])
            ? BadgeTone.info
            : BadgeTone.neutral,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!available)
            ModuleNotice(
              message:
                  '当前版本不可检查：${moduleText(report['reason'], '没有可用的稿件文本')}',
            )
          else ...[
            Text(
              '共 ${moduleInt(report['total_findings'])} 条发现'
              '（数值 ${moduleInt(counts['numeric'])} · '
              '表格 ${moduleInt(counts['table'])} · '
              '跨节 ${moduleInt(counts['cross_section'])} · '
              '编号 ${moduleInt(counts['numbering'])} · '
              '模型 ${moduleInt(counts['model'])}）',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              '提取声明 ${moduleInt(report['claims_extracted'])} 条 · '
              '考虑实验运行 ${moduleInt(report['runs_considered'])} 条 · '
              '丢弃模型发现 ${moduleInt(report['dropped_model_findings'])} 条'
              '${moduleBool(report['truncated']) ? ' · 结果已截断' : ''}',
              style: theme.textTheme.bodySmall,
            ),
            if (moduleText(report['model']).isNotEmpty)
              Text(
                '模型：${moduleText(report['model'])}',
                style: theme.textTheme.bodySmall,
              ),
            if (jsonList(report['empty_reasons']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '空结果原因：${jsonList(report['empty_reasons']).map((item) => '$item').join('、')}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            const SizedBox(height: 8),
            if (findings.isEmpty)
              const EmptyView(
                message: '没有发现不一致。',
                icon: Icons.check_circle_outline,
              )
            else
              for (final finding in findings)
                _FindingCard(
                  finding: finding,
                  triage: _triageOf(moduleText(finding['id'])),
                  onCycle: () => _cycleTriage(moduleText(finding['id'])),
                ),
            const SizedBox(height: 6),
            Text(
              '本机处理：已确认 $confirmed · 已忽略 $ignored · '
              '待处理 ${findings.length - confirmed - ignored}。'
              '处理状态只保存在本页内存，不会写回服务器。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (coverage.isNotEmpty) ...[
              const SizedBox(height: 10),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: const Text('覆盖情况'),
                children: [
                  for (final item in coverage)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text(moduleText(item['label'], moduleText(item['rule']))),
                      subtitle: Text(moduleText(item['note'], '')),
                      trailing: Text(
                        '${moduleText(item['status'])} · ${moduleInt(item['findings'])} 条',
                      ),
                    ),
                ],
              ),
            ],
            if (tables.isNotEmpty) ...[
              const SizedBox(height: 4),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: Text('已检查表格（${tables.length}）'),
                children: [
                  for (final table in tables)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text(
                        '${moduleText(table['number'], '表')} · '
                        '${moduleText(table['caption'], '无标题')}',
                      ),
                      subtitle: Text(
                        '${moduleText(table['section'])} · '
                        '第 ${moduleInt(table['paragraph'])} 段 · '
                        '${moduleInt(table['rows'])} 行 × ${moduleInt(table['columns'])} 列',
                      ),
                      trailing: Text(
                        '检查 ${moduleInt(table['cells_checked'])} 格 · '
                        '不一致 ${moduleInt(table['mismatches'])}',
                      ),
                    ),
                ],
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _FindingCard extends StatelessWidget {
  const _FindingCard({
    required this.finding,
    required this.triage,
    required this.onCycle,
  });

  final Map<String, dynamic> finding;
  final String triage;
  final VoidCallback onCycle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final severity = moduleText(finding['severity']);
    final location = finding['location'] == null
        ? null
        : moduleMap(finding['location']);
    final claim = finding['claim'] == null ? null : moduleMap(finding['claim']);
    final recorded = moduleListOfMaps(finding['recorded']);
    final evidence = moduleListOfMaps(finding['evidence']);
    final triageLabel = switch (triage) {
      'confirmed' => '已确认',
      'ignored' => '已忽略',
      _ => '待处理',
    };
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Text(
                    moduleText(finding['message'], '未命名发现'),
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                StatusBadge(
                  label: switch (severity) {
                    'high' => '高',
                    'medium' => '中',
                    'low' => '低',
                    _ => severity,
                  },
                  tone: severity == 'high'
                      ? BadgeTone.danger
                      : severity == 'medium'
                      ? BadgeTone.warning
                      : BadgeTone.neutral,
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              '类型：${moduleText(finding['type'])} · '
              '来源：${moduleText(finding['source'])} · '
              '状态：${moduleText(finding['status'])}'
              '${moduleBool(finding['ai_assisted']) ? ' · 模型复核' : ''}',
              style: theme.textTheme.bodySmall,
            ),
            if (moduleText(finding['why_uncertain']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  moduleText(finding['why_uncertain']),
                  style: theme.textTheme.bodySmall,
                ),
              ),
            if (claim != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '稿件声明：${moduleText(claim['metric_name'])}'
                  '${moduleText(claim['metric_unit']).isEmpty ? '' : '（${moduleText(claim['metric_unit'])}）'} '
                  '${moduleText(claim['operator'])} ${_numText(claim['value'])}'
                  '${claim['value_end'] == null ? '' : '–${_numText(claim['value_end'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            for (final item in recorded)
              Text(
                '记录值：${moduleText(item['run_title'])} · '
                '${moduleText(item['metric_name'])} = ${_numText(item['value'])} '
                '${moduleText(item['metric_unit'])}'
                '${moduleText(item['outcome']).isEmpty ? '' : ' · ${moduleText(item['outcome'])}'}',
                style: theme.textTheme.bodySmall,
              ),
            if (location != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '位置：${moduleText(location['section_title'], moduleText(location['section']))}'
                  '${moduleText(location['sentence']).isEmpty ? '' : ' · ${moduleText(location['sentence'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            for (final item in evidence)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: SelectableText(
                  '“${moduleText(item['quote'])}”',
                  style: theme.textTheme.bodySmall?.copyWith(
                    fontStyle: FontStyle.italic,
                  ),
                ),
              ),
            if (moduleText(finding['suggested_fix']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '建议修改：${moduleText(finding['suggested_fix'])}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: onCycle,
                icon: Icon(
                  triage == 'pending'
                      ? Icons.pending_outlined
                      : triage == 'confirmed'
                      ? Icons.check_circle_outline
                      : Icons.visibility_off_outlined,
                  size: 18,
                ),
                label: Text('$triageLabel（点击切换）'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// ExperimentProgress

class _ProgressTab extends StatefulWidget {
  const _ProgressTab({required this.workspace});

  final Workspace workspace;

  @override
  State<_ProgressTab> createState() => _ProgressTabState();
}

class _ProgressTabState extends State<_ProgressTab> {
  Map<String, dynamic>? _data;
  bool _loading = true;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.get(
          '/workspaces/${widget.workspace.id}/experiment-progress',
        ),
      );
      if (!mounted) return;
      setState(() {
        _data = moduleMap(payload);
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在汇总工作区实验进度…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final data = _data!;
    final totals = moduleMap(data['totals']);
    final projects = moduleListOfMaps(data['projects']);
    final failures = moduleListOfMaps(data['failures']);
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '工作区实验进度',
          subtitle: '只统计活跃项目中已登记的实验运行；'
              '${moduleBool(data['running_supported']) ? '包含运行中状态' : '后端不记录“运行中”状态，因此不虚构该分类'}。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            MetricTile(
              label: '活跃项目',
              value: moduleInt(totals['active_projects']).toString(),
              icon: Icons.folder_outlined,
            ),
            MetricTile(
              label: '有实验的项目',
              value: moduleInt(totals['projects_with_runs']).toString(),
              icon: Icons.science_outlined,
            ),
            MetricTile(
              label: '运行总数',
              value: moduleInt(totals['runs']).toString(),
              icon: Icons.playlist_play,
            ),
            MetricTile(
              label: '已完成',
              value: moduleInt(totals['completed']).toString(),
              icon: Icons.check_circle_outline,
            ),
            MetricTile(
              label: '失败',
              value: moduleInt(totals['failed']).toString(),
              icon: Icons.error_outline,
            ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          '统计时间 ${formatTime(moduleDate(data['generated_at']))} · '
          '近期失败窗口 ${moduleInt(data['recent_failure_days'])} 天'
          '（自 ${formatTime(moduleDate(data['recent_failure_since']))} 起）',
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 12),
        if (projects.isEmpty)
          const Panel(
            child: EmptyView(
              message: '活跃项目还没有实验运行。',
              icon: Icons.science_outlined,
            ),
          )
        else
          Panel(
            title: '按项目统计',
            subtitle: moduleBool(data['projects_truncated'])
                ? '仅显示前 ${projects.length} 个项目；总计仍覆盖全部活跃项目。'
                : '共 ${projects.length} 个项目',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final project in projects)
                  Card(
                    margin: const EdgeInsets.only(bottom: 8),
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            moduleText(project['name'], '未命名项目'),
                            style: theme.textTheme.titleSmall?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            '运行 ${moduleInt(project['runs'])} · '
                            '完成 ${moduleInt(project['completed'])} · '
                            '失败 ${moduleInt(project['failed'])} · '
                            '近 ${moduleInt(data['recent_failure_days'])} 天失败 ${moduleInt(project['recent_failures'])}',
                            style: theme.textTheme.bodySmall,
                          ),
                          if (project['latest_run'] != null) ...[
                            const SizedBox(height: 4),
                            Text(
                              '最近运行：${moduleText(moduleMap(project['latest_run'])['title'], '未命名')} · '
                              '${_outcomeLabels[moduleText(moduleMap(project['latest_run'])['outcome'])] ?? moduleText(moduleMap(project['latest_run'])['outcome'])} · '
                              '${formatTime(moduleDate(moduleMap(project['latest_run'])['created_at']))}',
                              style: theme.textTheme.bodySmall,
                            ),
                          ],
                          if (project['latest_metrics'] != null)
                            _ProgressMetrics(
                              metrics: moduleListOfMaps(
                                moduleMap(project['latest_metrics'])['metrics'],
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
              ],
            ),
          ),
        const SizedBox(height: 12),
        Panel(
          title: '近期失败',
          subtitle: moduleBool(data['failures_truncated'])
              ? '仅显示前 ${failures.length} 条'
              : '共 ${failures.length} 条',
          child: failures.isEmpty
              ? const EmptyView(
                  message: '近期没有失败的实验运行。',
                  icon: Icons.check_circle_outline,
                )
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final failure in failures)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(
                          '${moduleText(failure['project_name'], '项目')} · '
                          '${moduleText(failure['title'], '未命名实验')}',
                        ),
                        subtitle: Text(
                          '${moduleText(failure['result'], '无失败说明')} · '
                          '${formatTime(moduleDate(failure['created_at']))}',
                        ),
                        leading: const Icon(Icons.error_outline),
                      ),
                  ],
                ),
        ),
      ],
    );
  }
}

class _ProgressMetrics extends StatelessWidget {
  const _ProgressMetrics({required this.metrics});

  final List<Map<String, dynamic>> metrics;

  @override
  Widget build(BuildContext context) {
    if (metrics.isEmpty) return const SizedBox.shrink();
    final values = <String, double>{};
    for (final metric in metrics) {
      final unit = moduleText(metric['unit']);
      final name = '${moduleText(metric['name'])}'
          '${unit.isEmpty ? '' : ' ($unit)'}';
      values[name] = moduleDouble(metric['value']);
    }
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: ModuleBarChart(values: values, height: 140),
    );
  }
}

// ---------------------------------------------------------------------------
// ExperimentTwin (lab flow run graph)

class _TwinTab extends StatefulWidget {
  const _TwinTab({required this.project, required this.writable});

  final Project project;
  final bool writable;

  @override
  State<_TwinTab> createState() => _TwinTabState();
}

class _TwinTabState extends State<_TwinTab> {
  final List<Map<String, dynamic>> _runs = [];
  bool _loading = true;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.get('/projects/${widget.project.id}/lab/runs?limit=20&offset=0'),
      );
      if (!mounted) return;
      setState(() {
        _runs
          ..clear()
          ..addAll(moduleItems(payload));
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _open(String runId) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => _TwinRunPage(
          project: widget.project,
          runId: runId,
          writable: widget.writable,
        ),
      ),
    );
    if (mounted) await _load();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载实验流运行…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '实验数字孪生',
          subtitle: '只读展示已保存的实验流运行图；节点位置与状态来自后端。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (!widget.writable)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '只读：项目已归档或角色不允许重试节点。'),
          ),
        if (_runs.isEmpty)
          const Panel(
            child: EmptyView(
              message: '还没有实验流运行。',
              icon: Icons.hub_outlined,
            ),
          )
        else
          Panel(
            title: '最近运行',
            subtitle: '当前显示 ${_runs.length} 条（最多 20 条）',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final run in _runs)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(
                      '${moduleText(moduleMap(run['flow_version'])['title'], '实验流')} · '
                      'v${moduleInt(moduleMap(run['flow_version'])['version'])}',
                    ),
                    subtitle: Text(
                      '${moduleText(run['mode'])} · '
                      '尝试 ${moduleInt(run['attempt'])}/${moduleInt(run['max_attempts'])} · '
                      '${formatTime(moduleDate(run['created_at']))} · '
                      '${_shortId(run['id'])}',
                    ),
                    leading: StatusBadge(
                      label: _runStatusLabel(moduleText(run['status'])),
                      tone: statusTone(moduleText(run['status'])),
                    ),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () => _open(moduleText(run['id'])),
                  ),
              ],
            ),
          ),
      ],
    );
  }
}

String _runStatusLabel(String status) => switch (status) {
  'pending' => '待运行',
  'running' => '运行中',
  'succeeded' => '成功',
  'failed' => '失败',
  'blocked' => '阻塞',
  'skipped' => '跳过',
  'cancelled' => '取消',
  'unavailable' => '不可用',
  _ => status.isEmpty ? '—' : status,
};

class _TwinRunPage extends StatefulWidget {
  const _TwinRunPage({
    required this.project,
    required this.runId,
    required this.writable,
  });

  final Project project;
  final String runId;
  final bool writable;

  @override
  State<_TwinRunPage> createState() => _TwinRunPageState();
}

class _TwinRunPageState extends State<_TwinRunPage> {
  Map<String, dynamic>? _run;
  bool _loading = true;
  bool _busy = false;
  Object? _error;

  String get _base =>
      '/projects/${widget.project.id}/lab/runs/${widget.runId}';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    if (mounted) setState(() => _loading = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(context, () => api.get(_base));
      if (!mounted) return;
      setState(() {
        _run = moduleMap(payload);
        _loading = false;
        _error = null;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _retry(Map<String, dynamic> node) async {
    final confirmed = await confirmAction(
      context,
      title: '重试失败节点',
      message: '重试节点“${moduleText(node['label'], moduleText(node['node_key']))}”？'
          '下游节点会被标记为阻塞，直到新的运行事件到达。',
      confirmLabel: '重试',
    );
    if (!confirmed || !mounted) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final payload = await _session(
        context,
        () => api.post(
          '$_base/retry',
          body: {'node_key': moduleText(node['node_key'])},
        ),
      );
      if (!mounted) return;
      setState(() {
        _run = moduleMap(payload);
        _busy = false;
      });
      showSuccessSnack(context, '已提交节点重试');
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      await _load();
      if (mounted) await _reportError(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(
          '${moduleText(moduleMap(_run?['flow_version'])['title'], '实验流运行')}'
          ' · v${moduleInt(moduleMap(_run?['flow_version'])['version'])}',
        ),
        actions: [
          IconButton(
            tooltip: '刷新',
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _loading && _run == null
          ? const LoadingView(label: '正在加载运行详情…')
          : _error != null && _run == null
          ? ListView(
              padding: const EdgeInsets.all(16),
              children: [ErrorView(error: _error!, onRetry: _load)],
            )
          : _buildBody(context),
    );
  }

  Widget _buildBody(BuildContext context) {
    final run = _run!;
    final theme = Theme.of(context);
    final nodes = moduleListOfMaps(run['nodes']);
    final edges = moduleListOfMaps(run['edges']);
    final runner = moduleMap(run['runner']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: ErrorView(error: _error!, onRetry: _load),
          ),
        Panel(
          title: '运行状态',
          trailing: StatusBadge(
            label: _runStatusLabel(moduleText(run['status'])),
            tone: statusTone(moduleText(run['status'])),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InfoRow('模式', moduleText(run['mode'])),
              InfoRow(
                '尝试',
                '${moduleInt(run['attempt'])} / ${moduleInt(run['max_attempts'])}',
              ),
              InfoRow('预算', '${moduleInt(run['budget_seconds'])} 秒'),
              InfoRow(
                '执行桥接',
                '${moduleText(runner['status'], 'unknown')}'
                '${moduleText(runner['code']).isEmpty ? '' : ' · ${moduleText(runner['code'])}'}',
              ),
              if (moduleText(runner['message']).isNotEmpty)
                InfoRow('桥接说明', moduleText(runner['message'])),
              InfoRow('创建', formatTime(moduleDate(run['created_at']))),
              if (run['started_at'] != null)
                InfoRow('开始', formatTime(moduleDate(run['started_at']))),
              if (run['finished_at'] != null)
                InfoRow('结束', formatTime(moduleDate(run['finished_at']))),
              if (moduleText(run['failure_reason']).isNotEmpty)
                InfoRow('失败原因', moduleText(run['failure_reason'])),
              if (moduleText(moduleMap(run['flow_version'])['checksum']).isNotEmpty)
                InfoRow(
                  '流校验和',
                  moduleText(moduleMap(run['flow_version'])['checksum']),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '运行图',
          subtitle: '节点位置来自保存的实验流版本；'
              '后端位置无效时按顺序横向排列。',
          child: nodes.isEmpty
              ? const EmptyView(message: '这次运行没有节点。')
              : _FlowGraph(nodes: nodes, edges: edges),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '节点详情',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final node in nodes)
                _NodeTile(
                  node: node,
                  writable: widget.writable,
                  busy: _busy,
                  onRetry: () => _retry(node),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '编译任务',
          child: ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const Text('查看 compiled_job'),
            children: [
              ModuleJsonView(data: run['compiled_job'], maxHeight: 360),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Text(
          '运行时状态来自后端事件；使用刷新按钮获取最新状态，移动端不会执行节点代码。'
          '${moduleText(runner['status']) == 'unavailable' ? '当前部署未配置实验运行器。' : ''}',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }
}

class _NodeTile extends StatelessWidget {
  const _NodeTile({
    required this.node,
    required this.writable,
    required this.busy,
    required this.onRetry,
  });

  final Map<String, dynamic> node;
  final bool writable;
  final bool busy;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = moduleText(node['status']);
    final failed = status == 'failed';
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ExpansionTile(
        title: Row(
          children: [
            Expanded(
              child: Text(
                moduleText(node['label'], moduleText(node['node_key'])),
              ),
            ),
            StatusBadge(
              label: _runStatusLabel(status),
              tone: statusTone(status),
            ),
          ],
        ),
        subtitle: Text(
          '${moduleText(node['node_type'])} · '
          '尝试 ${moduleInt(node['attempt'])} · '
          '${node['duration_ms'] == null ? '耗时未知' : '${moduleInt(node['duration_ms'])} ms'}',
        ),
        childrenPadding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
        children: [
          Align(
            alignment: Alignment.centerLeft,
            child: Text(
              '输入端口：${moduleListOfMaps(node['input_ports']).map((port) => '${moduleText(port['name'])}:${moduleText(port['data_type'])}').join(', ').isEmpty ? '无' : moduleListOfMaps(node['input_ports']).map((port) => '${moduleText(port['name'])}:${moduleText(port['data_type'])}').join(', ')}',
              style: theme.textTheme.bodySmall,
            ),
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: Text(
              '输出端口：${moduleListOfMaps(node['output_ports']).map((port) => '${moduleText(port['name'])}:${moduleText(port['data_type'])}').join(', ').isEmpty ? '无' : moduleListOfMaps(node['output_ports']).map((port) => '${moduleText(port['name'])}:${moduleText(port['data_type'])}').join(', ')}',
              style: theme.textTheme.bodySmall,
            ),
          ),
          if (moduleText(node['failure_reason']).isNotEmpty)
            Align(
              alignment: Alignment.centerLeft,
              child: Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '失败原因：${moduleText(node['failure_reason'])}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            ),
          if (failed && writable)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: busy ? null : onRetry,
                icon: const Icon(Icons.replay, size: 18),
                label: const Text('重试此节点'),
              ),
            ),
          const SizedBox(height: 6),
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const Text('输入 / 输出'),
            children: [
              Align(
                alignment: Alignment.centerLeft,
                child: Text('输入', style: theme.textTheme.bodySmall),
              ),
              ModuleJsonView(data: node['inputs'], maxHeight: 200),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: Text('输出', style: theme.textTheme.bodySmall),
              ),
              ModuleJsonView(data: node['outputs'], maxHeight: 200),
            ],
          ),
        ],
      ),
    );
  }
}

class _FlowGraph extends StatelessWidget {
  const _FlowGraph({required this.nodes, required this.edges});

  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;

  static const double _nodeWidth = 150;
  static const double _nodeHeight = 74;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final positions = <String, Offset>{};
    final validPositions = _hasDistinctPositions(nodes);
    for (var index = 0; index < nodes.length; index++) {
      final node = nodes[index];
      final key = moduleText(node['node_key']);
      if (validPositions) {
        final position = moduleMap(node['position']);
        positions[key] = Offset(
          moduleDouble(position['x']),
          moduleDouble(position['y']),
        );
      } else {
        positions[key] = Offset(index * 190.0, 0);
      }
    }
    var minX = 0.0, minY = 0.0, maxX = 0.0, maxY = 0.0;
    for (final offset in positions.values) {
      if (offset.dx < minX) minX = offset.dx;
      if (offset.dy < minY) minY = offset.dy;
      if (offset.dx > maxX) maxX = offset.dx;
      if (offset.dy > maxY) maxY = offset.dy;
    }
    final width = (maxX - minX) + _nodeWidth + 80;
    final height = (maxY - minY) + _nodeHeight + 80;
    Offset topLeft(String key) {
      final offset = positions[key] ?? Offset.zero;
      return Offset(offset.dx - minX + 40, offset.dy - minY + 40);
    }
    Offset center(String key) {
      final top = topLeft(key);
      return top + const Offset(_nodeWidth / 2, _nodeHeight / 2);
    }
    final edgePairs = <(Offset, Offset)>[];
    for (final edge in edges) {
      final source = moduleText(edge['source_node_key']);
      final target = moduleText(edge['target_node_key']);
      if (!positions.containsKey(source) || !positions.containsKey(target)) {
        continue;
      }
      edgePairs.add((center(source), center(target)));
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!validPositions)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              '后端没有提供不同的节点坐标，已按运行顺序排列。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        SizedBox(
          height: height.clamp(220.0, 640.0),
          child: InteractiveViewer(
            constrained: false,
            minScale: 0.4,
            maxScale: 3,
            boundaryMargin: const EdgeInsets.all(80),
            child: SizedBox(
              width: width,
              height: height,
              child: Stack(
                children: [
                  Positioned.fill(
                    child: CustomPaint(
                      painter: _EdgePainter(
                        edges: edgePairs,
                        color: theme.colorScheme.outline,
                      ),
                    ),
                  ),
                  for (final node in nodes)
                    Positioned(
                      left: topLeft(moduleText(node['node_key'])).dx,
                      top: topLeft(moduleText(node['node_key'])).dy,
                      width: _nodeWidth,
                      height: _nodeHeight,
                      child: _FlowNodeBox(node: node),
                    ),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }

  static bool _hasDistinctPositions(List<Map<String, dynamic>> nodes) {
    if (nodes.length < 2) return false;
    final seen = <String>{};
    for (final node in nodes) {
      final position = moduleMap(node['position']);
      seen.add('${_numKey(position['x'])},${_numKey(position['y'])}');
    }
    return seen.length > 1;
  }

  static String _numKey(dynamic value) {
    final number = moduleDouble(value);
    return number.toStringAsFixed(3);
  }
}

class _FlowNodeBox extends StatelessWidget {
  const _FlowNodeBox({required this.node});

  final Map<String, dynamic> node;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = moduleText(node['status']);
    final color = switch (statusTone(status)) {
      BadgeTone.success => theme.colorScheme.primaryContainer,
      BadgeTone.info => theme.colorScheme.secondaryContainer,
      BadgeTone.warning => theme.colorScheme.tertiaryContainer,
      BadgeTone.danger => theme.colorScheme.errorContainer,
      BadgeTone.neutral => theme.colorScheme.surfaceContainerHighest,
    };
    return Container(
      padding: const EdgeInsets.all(6),
      decoration: BoxDecoration(
        color: color,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: theme.colorScheme.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            moduleText(node['label'], moduleText(node['node_key'])),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: theme.textTheme.bodySmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            '${moduleText(node['node_type'])} · ${_runStatusLabel(status)}',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: theme.textTheme.bodySmall,
          ),
          Text(
            '尝试 ${moduleInt(node['attempt'])}',
            style: theme.textTheme.bodySmall,
          ),
        ],
      ),
    );
  }
}

class _EdgePainter extends CustomPainter {
  const _EdgePainter({required this.edges, required this.color});

  final List<(Offset, Offset)> edges;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..strokeWidth = 1.4
      ..style = PaintingStyle.stroke;
    for (final (source, target) in edges) {
      final delta = target - source;
      final length = delta.distance;
      if (length <= 0) continue;
      final unit = delta / length;
      final start = source + unit * 40;
      final end = target - unit * 45;
      canvas.drawLine(start, end, paint);
      final left = end - unit * 8 + Offset(-unit.dy, unit.dx) * 4;
      final right = end - unit * 8 + Offset(unit.dy, -unit.dx) * 4;
      final path = Path()
        ..moveTo(end.dx, end.dy)
        ..lineTo(left.dx, left.dy)
        ..lineTo(right.dx, right.dy)
        ..close();
      canvas.drawPath(path, Paint()..color = color);
    }
  }

  @override
  bool shouldRepaint(covariant _EdgePainter oldDelegate) =>
      oldDelegate.edges != edges || oldDelegate.color != color;
}


