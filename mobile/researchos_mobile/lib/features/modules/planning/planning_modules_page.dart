import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Planning group: project materials, memory, outcomes, submissions,
/// milestones, decisions, glossary, planning proposals and update settings.
///
/// Every value comes from the project APIs; the page never invents rows.
class PlanningModulesPage extends StatelessWidget {
  const PlanningModulesPage({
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
    return ModuleGroupScaffold(
      title: '规划与协作',
      subtitle: project.name,
      tabs: [
        ModuleTab(label: '资料', child: _MaterialsTab(project: project)),
        ModuleTab(label: '记忆', child: _MemoryTab(project: project, canWrite: canWrite)),
        ModuleTab(label: '成果', child: _OutcomesTab(project: project, canWrite: canWrite)),
        ModuleTab(label: '投稿', child: _SubmissionsTab(project: project, canWrite: canWrite)),
        ModuleTab(
          label: '计划',
          child: _PlanningTab(
            project: project,
            canWrite: canWrite,
            canRun: workspace.canRun,
          ),
        ),
        ModuleTab(label: '里程碑', child: _MilestonesTab(project: project, canWrite: canWrite)),
        ModuleTab(label: '决策', child: _DecisionsTab(project: project, canWrite: canWrite)),
        ModuleTab(label: '术语', child: _GlossaryTab(project: project, canWrite: canWrite)),
        ModuleTab(label: '更新', child: _UpdateTab(project: project, canWrite: canWrite)),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

Future<dynamic> _read(BuildContext context, String path) async {
  try {
    return await AppScope.read(context).api.get(path);
  } on ApiException catch (error) {
    if (error.status == 401 && context.mounted) {
      await AppScope.read(context).expireSession();
    }
    rethrow;
  }
}

Future<void> _reportFailure(BuildContext context, Object error) async {
  if (!context.mounted) return;
  if (error is ApiException && error.status == 401) {
    await AppScope.read(context).expireSession();
    return;
  }
  showErrorSnack(context, error);
}

String _day(DateTime? value) =>
    value == null ? '' : DateFormat('yyyy-MM-dd').format(value);

String _dateTime(DateTime? value) =>
    value == null ? '' : DateFormat('yyyy-MM-dd HH:mm').format(value);

DateTime? _parseDay(dynamic value) {
  final text = textOf(value);
  if (text.isEmpty) return null;
  return DateTime.tryParse(text);
}

bool _canModify(Project project, bool canWrite) => project.active && canWrite;

Widget _readOnlyNotice(Project project, bool canWrite) {
  if (project.active && canWrite) return const SizedBox.shrink();
  final message = !project.active ? '项目已归档，当前分组只读。' : '你的角色无权修改这一分组。';
  return Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: ModuleNotice(message: message),
  );
}

Widget _dropdownField<T>({
  required String label,
  required T value,
  required List<DropdownMenuItem<T>> items,
  required ValueChanged<T?>? onChanged,
}) {
  return InputDecorator(
    decoration: InputDecoration(labelText: label, border: const OutlineInputBorder()),
    child: DropdownButtonHideUnderline(
      child: DropdownButton<T>(
        isExpanded: true,
        value: value,
        items: items,
        onChanged: onChanged,
      ),
    ),
  );
}

Widget _pickerField({
  required String label,
  required String value,
  required VoidCallback? onTap,
  required IconData icon,
  VoidCallback? onClear,
}) {
  return Padding(
    padding: const EdgeInsets.only(bottom: 10),
    child: Row(
      children: [
        Expanded(
          child: InkWell(
            onTap: onTap,
            borderRadius: BorderRadius.circular(4),
            child: InputDecorator(
              decoration: InputDecoration(
                labelText: label,
                border: const OutlineInputBorder(),
                suffixIcon: Icon(icon),
              ),
              child: Text(value.isEmpty ? '选择' : value),
            ),
          ),
        ),
        if (onClear != null)
          IconButton(
            tooltip: '清除',
            onPressed: onClear,
            icon: const Icon(Icons.clear, size: 18),
          ),
      ],
    ),
  );
}

Future<DateTime?> _pickDate(BuildContext context, DateTime? initial) {
  final base = initial ?? DateTime.now();
  return showDatePicker(
    context: context,
    initialDate: base,
    firstDate: DateTime(2000),
    lastDate: DateTime(2100),
  );
}

Future<DateTime?> _pickDateTime(BuildContext context, DateTime? initial) async {
  final base = initial ?? DateTime.now();
  final date = await showDatePicker(
    context: context,
    initialDate: base,
    firstDate: DateTime(2000),
    lastDate: DateTime(2100),
  );
  if (date == null || !context.mounted) return null;
  final time = await showTimePicker(
    context: context,
    initialTime: TimeOfDay.fromDateTime(base),
  );
  if (time == null) return null;
  return DateTime(date.year, date.month, date.day, time.hour, time.minute);
}

const _timezoneHints = <String>[
  'Asia/Shanghai',
  'Asia/Tokyo',
  'Europe/London',
  'Europe/Berlin',
  'America/New_York',
  'America/Los_Angeles',
  'Australia/Sydney',
  'UTC',
];

// ---------------------------------------------------------------------------
// Materials
// ---------------------------------------------------------------------------

class _MaterialsTab extends StatefulWidget {
  const _MaterialsTab({required this.project});

  final Project project;

  @override
  State<_MaterialsTab> createState() => _MaterialsTabState();
}

class _MaterialsTabState extends State<_MaterialsTab> {
  int _manuscriptOffset = 0;
  int _deliveryOffset = 0;
  late Future<Map<String, dynamic>> _future;
  Map<String, dynamic>? _manifest;
  bool _manifestBusy = false;

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<Map<String, dynamic>> _load() async {
    final path =
        '/projects/${widget.project.id}/materials'
        '?manuscript_offset=$_manuscriptOffset&delivery_offset=$_deliveryOffset';
    return moduleMap(await _read(context, path));
  }

  Future<void> _reload() async {
    final future = _load();
    if (!mounted) return;
    setState(() => _future = future);
    await future;
  }

  void _go({int? manuscript, int? delivery}) {
    setState(() {
      if (manuscript != null) _manuscriptOffset = manuscript;
      if (delivery != null) _deliveryOffset = delivery;
    });
    _reload();
  }

  Future<void> _loadManifest() async {
    if (_manifestBusy) return;
    setState(() => _manifestBusy = true);
    try {
      final payload = await _read(
        context,
        '/projects/${widget.project.id}/delivery-pack?manifest_only=true',
      );
      if (!mounted) return;
      setState(() => _manifest = moduleMap(payload));
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    } finally {
      if (mounted) setState(() => _manifestBusy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<Map<String, dynamic>>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '正在加载项目资料…');
        }
        if (snapshot.hasError) {
          return ListView(
            padding: const EdgeInsets.all(16),
            children: [ErrorView(error: snapshot.error!, onRetry: _reload)],
          );
        }
        final data = snapshot.data!;
        final manuscripts = moduleItems(data, key: 'manuscripts');
        final deliveries = moduleItems(data, key: 'deliveries');
        final manuscriptCount = moduleInt(data['manuscript_count']);
        final deliveryCount = moduleInt(data['delivery_count']);
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '项目资料',
              subtitle: '稿件与归档成果索引，以及项目交付包清单。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: _reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            ModuleFacts(
              values: {
                '文献': moduleInt(data['papers']),
                '假设': moduleInt(data['hypotheses']),
                '实验': moduleInt(data['experiments']),
                '组会': moduleInt(data['meetings']),
                '稿件': manuscriptCount,
                '归档成果': deliveryCount,
              },
            ),
            const SizedBox(height: 12),
            Panel(
              title: '稿件 · $manuscriptCount',
              trailing: _IndexControls(
                offset: _manuscriptOffset,
                total: manuscriptCount,
                pageSize: 10,
                onChange: (value) => _go(manuscript: value),
              ),
              child: manuscripts.isEmpty
                  ? const EmptyView(message: '本页暂无稿件。', icon: Icons.description_outlined)
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (var index = 0; index < manuscripts.length; index++) ...[
                          if (index > 0) const Divider(height: 1),
                          ListTile(
                            contentPadding: EdgeInsets.zero,
                            title: Text(moduleTitle(manuscripts[index])),
                            subtitle: Text(
                              [
                                moduleText(manuscripts[index]['question']),
                                '第 ${moduleInt(manuscripts[index]['version'])} 版',
                              ].where((value) => value.isNotEmpty).join(' · '),
                            ),
                          ),
                        ],
                      ],
                    ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '归档成果 · $deliveryCount',
              trailing: _IndexControls(
                offset: _deliveryOffset,
                total: deliveryCount,
                pageSize: 10,
                onChange: (value) => _go(delivery: value),
              ),
              child: deliveries.isEmpty
                  ? const EmptyView(message: '本页暂无归档成果。', icon: Icons.inventory_2_outlined)
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (var index = 0; index < deliveries.length; index++) ...[
                          if (index > 0) const Divider(height: 1),
                          ListTile(
                            contentPadding: EdgeInsets.zero,
                            leading: const Icon(Icons.inventory_2_outlined),
                            title: Text(
                              '${moduleText(deliveries[index]['start_date'])} ～ '
                              '${moduleText(deliveries[index]['end_date'])}',
                            ),
                            subtitle: Text(
                              '第 ${moduleInt(deliveries[index]['version'])} 版 · '
                              '${moduleText(deliveries[index]['timezone'])}',
                            ),
                          ),
                        ],
                      ],
                    ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '项目交付包',
              subtitle: 'ZIP 由服务端即时组装，包含最新稿件、周报成果、实验记录与文献矩阵。',
              trailing: FilledButton.icon(
                onPressed: _manifestBusy ? null : _loadManifest,
                icon: const Icon(Icons.inventory_outlined, size: 18),
                label: Text(_manifestBusy ? '读取中…' : '读取清单'),
              ),
              child: _manifest == null
                  ? const Text('点击「读取清单」查看交付包内容与缺失项。')
                  : _ManifestView(manifest: _manifest!),
            ),
          ],
        );
      },
    );
  }
}

class _IndexControls extends StatelessWidget {
  const _IndexControls({
    required this.offset,
    required this.total,
    required this.pageSize,
    required this.onChange,
  });

  final int offset;
  final int total;
  final int pageSize;
  final ValueChanged<int> onChange;

  @override
  Widget build(BuildContext context) {
    if (offset == 0 && total <= pageSize) return const SizedBox.shrink();
    final page = (offset ~/ pageSize) + 1;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        IconButton(
          tooltip: '上一页',
          onPressed: offset > 0 ? () => onChange(offset - pageSize) : null,
          icon: const Icon(Icons.chevron_left),
        ),
        Text('第 $page 页'),
        IconButton(
          tooltip: '下一页',
          onPressed: offset + pageSize < total ? () => onChange(offset + pageSize) : null,
          icon: const Icon(Icons.chevron_right),
        ),
      ],
    );
  }
}

class _ManifestView extends StatelessWidget {
  const _ManifestView({required this.manifest});

  final Map<String, dynamic> manifest;

  @override
  Widget build(BuildContext context) {
    final members = moduleItems(manifest, key: 'members');
    final missing = moduleItems(manifest, key: 'missing');
    final complete = moduleBool(manifest['complete']);
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          '包含 ${members.length} 个文件${complete ? '，资料齐全。' : '，部分资料缺失。'}'
          ' · 生成于 ${formatTime(moduleDate(manifest['generated_at']))}',
          style: theme.textTheme.bodySmall,
        ),
        if (members.isNotEmpty) ...[
          const SizedBox(height: 8),
          for (final member in members)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: const Icon(Icons.insert_drive_file_outlined, size: 18),
              title: Text(moduleText(member['path'])),
              subtitle: Text(
                '${moduleText(member['kind'])} · '
                '${formatBytes(moduleInt(member['size_bytes']))}',
              ),
            ),
        ],
        if (missing.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text('缺失项', style: theme.textTheme.titleSmall),
          for (final item in missing)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              leading: Icon(Icons.warning_amber_outlined, color: theme.colorScheme.error),
              title: Text(moduleText(item['item'])),
              subtitle: Text(moduleText(item['reason'])),
            ),
        ],
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Project memory
// ---------------------------------------------------------------------------

const _memoryKinds = <String>['fact', 'context', 'preference', 'constraint'];
const _memoryKindLabels = <String, String>{
  'fact': '事实',
  'context': '背景',
  'preference': '偏好',
  'constraint': '约束',
};

class _MemoryTab extends StatefulWidget {
  const _MemoryTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_MemoryTab> createState() => _MemoryTabState();
}

class _MemoryTabState extends State<_MemoryTab> {
  bool get _writable => _canModify(widget.project, widget.canWrite);

  Future<void> _openEditor(
    BuildContext context,
    Future<void> Function() reload,
    Map<String, dynamic>? memory,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _MemoryEditorDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        memory: memory,
      ),
    );
    if (saved == true && context.mounted) {
      await reload();
      if (context.mounted) {
        showSuccessSnack(context, memory == null ? '已添加项目记忆' : '项目记忆已更新');
      }
    }
  }

  Future<void> _delete(
    BuildContext context,
    Map<String, dynamic> memory,
    Future<void> Function() reload,
  ) async {
    final confirmed = await confirmAction(
      context,
      title: '删除项目记忆',
      message: '删除「${moduleTitle(memory)}」？此操作不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.project.id}/memories/${moduleText(memory['id'])}',
      );
      await reload();
      if (context.mounted) showSuccessSnack(context, '已删除项目记忆');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在加载项目记忆…',
      load: () async => moduleMap(
        await _read(context, '/projects/${widget.project.id}/memories?offset=0&limit=500'),
      ),
      builder: (context, data, reload) {
        final items = moduleItems(data);
        final total = moduleInt(data['total'], items.length);
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '项目记忆',
              subtitle: '只记录成员显式写下的内容，不会从对话或模型输出自动保存。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (_writable)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, reload, null),
                    icon: const Icon(Icons.add),
                    label: const Text('添加记忆'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            if (items.isEmpty)
              const Panel(
                child: EmptyView(message: '还没有项目记忆。', icon: Icons.psychology_outlined),
              )
            else
              Panel(
                title: '已记录 $total 条',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _MemoryTile(
                        memory: items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, reload, items[index]),
                        onDelete: () => _delete(context, items[index], reload),
                      ),
                    ],
                  ],
                ),
              ),
            if (items.length < total)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text(
                  '已显示 ${items.length} / $total 条；单次最多加载 500 条。',
                  textAlign: TextAlign.center,
                ),
              ),
          ],
        );
      },
    );
  }
}

class _MemoryTile extends StatelessWidget {
  const _MemoryTile({
    required this.memory,
    required this.writable,
    required this.onEdit,
    required this.onDelete,
  });

  final Map<String, dynamic> memory;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final kind = moduleText(memory['kind']);
    final editable = moduleBool(memory['editable'], true);
    final deletable = moduleBool(memory['deletable'], true);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              StatusBadge(label: _memoryKindLabels[kind] ?? kind, tone: BadgeTone.info),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  moduleTitle(memory),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          SelectableText(moduleText(memory['body'])),
          const SizedBox(height: 4),
          Text(
            '更新于 ${formatTime(moduleDate(memory['updated_at']))} · v${moduleInt(memory['version'], 1)}',
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
          if (writable && editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                TextButton.icon(
                  onPressed: onEdit,
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('编辑'),
                ),
                if (deletable)
                  TextButton.icon(
                    onPressed: onDelete,
                    icon: const Icon(Icons.delete_outline, size: 18),
                    label: const Text('删除'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _MemoryEditorDialog extends StatefulWidget {
  const _MemoryEditorDialog({
    required this.api,
    required this.projectId,
    required this.memory,
  });

  final ApiClient api;
  final String projectId;
  final Map<String, dynamic>? memory;

  @override
  State<_MemoryEditorDialog> createState() => _MemoryEditorDialogState();
}

class _MemoryEditorDialogState extends State<_MemoryEditorDialog> {
  late String _kind;
  late final TextEditingController _title;
  late final TextEditingController _body;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final memory = widget.memory;
    _kind = memory == null ? 'fact' : moduleText(memory['kind'], 'fact');
    _title = TextEditingController(text: memory == null ? '' : moduleTitle(memory));
    _body = TextEditingController(text: memory == null ? '' : moduleText(memory['body']));
  }

  @override
  void dispose() {
    _title.dispose();
    _body.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    final body = _body.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写标题');
      return;
    }
    if (body.isEmpty) {
      setState(() => _error = '请填写正文');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (widget.memory == null) {
        await widget.api.post('/projects/${widget.projectId}/memories', body: {
          'kind': _kind,
          'title': title,
          'body': body,
        });
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/memories/${moduleText(widget.memory!['id'])}',
          {
            'expected_version': moduleInt(widget.memory!['version'], 1),
            'kind': _kind,
            'title': title,
            'body': body,
          },
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
      title: Text(widget.memory == null ? '添加项目记忆' : '编辑项目记忆'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _dropdownField<String>(
                label: '类别',
                value: _kind,
                items: [
                  for (final kind in _memoryKinds)
                    DropdownMenuItem(value: kind, child: Text(_memoryKindLabels[kind]!)),
                ],
                onChanged: _saving ? null : (value) => setState(() => _kind = value ?? 'fact'),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _title,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _body,
                maxLength: 5000,
                maxLines: 4,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '正文',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Outcomes
// ---------------------------------------------------------------------------

const _outcomeStages = <String>[
  'draft',
  'submitted',
  'under_review',
  'revision',
  'accepted',
  'published',
  'withdrawn',
];
const _outcomeStageLabels = <String, String>{
  'draft': '草稿',
  'submitted': '已投稿',
  'under_review': '审稿中',
  'revision': '修回',
  'accepted': '已录用',
  'published': '已发表',
  'withdrawn': '已撤回',
};
const _outcomeTransitions = <String, List<String>>{
  'draft': ['submitted', 'withdrawn'],
  'submitted': ['under_review', 'revision', 'accepted', 'withdrawn'],
  'under_review': ['revision', 'accepted', 'withdrawn'],
  'revision': ['submitted', 'accepted', 'withdrawn'],
  'accepted': ['published', 'withdrawn'],
  'published': [],
  'withdrawn': [],
};

BadgeTone _outcomeTone(String stage) => switch (stage) {
  'accepted' || 'published' => BadgeTone.success,
  'submitted' || 'under_review' => BadgeTone.info,
  'revision' => BadgeTone.warning,
  'withdrawn' => BadgeTone.danger,
  _ => BadgeTone.neutral,
};

class _OutcomesData {
  const _OutcomesData({
    required this.items,
    required this.total,
    required this.truncated,
    required this.options,
  });

  final List<Map<String, dynamic>> items;
  final int total;
  final bool truncated;
  final List<Map<String, dynamic>> options;
}

class _OutcomesTab extends StatefulWidget {
  const _OutcomesTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_OutcomesTab> createState() => _OutcomesTabState();
}

class _OutcomesTabState extends State<_OutcomesTab> {
  String? _stage;
  bool get _writable => _canModify(widget.project, widget.canWrite);

  Future<_OutcomesData> _load() async {
    final query = _stage == null ? '' : '?stage=$_stage';
    final outcomes = moduleMap(
      await _read(context, '/projects/${widget.project.id}/outcomes$query'),
    );
    if (!mounted) {
      return const _OutcomesData(items: [], total: 0, truncated: false, options: []);
    }
    final options = moduleMap(
      await _read(context, '/projects/${widget.project.id}/outcomes/manuscript-options'),
    );
    return _OutcomesData(
      items: moduleItems(outcomes),
      total: moduleInt(outcomes['total'], moduleItems(outcomes).length),
      truncated: moduleBool(outcomes['truncated']),
      options: moduleItems(options),
    );
  }

  Future<void> _openEditor(
    BuildContext context,
    Future<void> Function() reload,
    _OutcomesData data, {
    Map<String, dynamic>? outcome,
    bool transition = false,
  }) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _OutcomeDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        options: data.options,
        outcome: outcome,
        transition: transition,
      ),
    );
    if (saved == true && context.mounted) {
      await reload();
      if (context.mounted) {
        showSuccessSnack(context, outcome == null ? '已登记论文成果' : '论文成果已更新');
      }
    }
  }

  Future<void> _verifyDoi(BuildContext context, Map<String, dynamic> outcome) async {
    try {
      final payload = moduleMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/outcomes/${moduleText(outcome['id'])}/doi-verification',
        ),
      );
      if (!context.mounted) return;
      final metadata = moduleMap(payload['metadata']);
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('DOI 核验结果'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                InfoRow('状态', moduleText(payload['status'])),
                InfoRow('来源', moduleText(payload['source'], '无')),
                InfoRow('DOI', moduleText(payload['doi'], '未登记')),
                for (final entry in metadata.entries)
                  InfoRow(entry.key, '${entry.value}'),
                const SizedBox(height: 8),
                Text(moduleText(payload['message'])),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<_OutcomesData>(
      key: ValueKey(_stage ?? 'all'),
      loadingLabel: '正在加载论文成果…',
      load: _load,
      builder: (context, data, reload) {
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '论文成果',
              subtitle: '登记投稿、修回、录用与发表状态；状态变更会追加不可改写的历史。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (_writable)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, reload, data),
                    icon: const Icon(Icons.add),
                    label: const Text('登记成果'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: _dropdownField<String>(
                label: '按阶段筛选',
                value: _stage ?? '',
                items: [
                  const DropdownMenuItem(value: '', child: Text('全部')),
                  for (final stage in _outcomeStages)
                    DropdownMenuItem(
                      value: stage,
                      child: Text(_outcomeStageLabels[stage]!),
                    ),
                ],
                onChanged: (value) => setState(() => _stage = (value == null || value.isEmpty) ? null : value),
              ),
            ),
            if (data.items.isEmpty)
              const Panel(
                child: EmptyView(message: '还没有论文成果。', icon: Icons.workspace_premium_outlined),
              )
            else
              Panel(
                title: '共 ${data.total} 条',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < data.items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _OutcomeTile(
                        outcome: data.items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, reload, data, outcome: data.items[index]),
                        onTransition: () => _openEditor(
                          context,
                          reload,
                          data,
                          outcome: data.items[index],
                          transition: true,
                        ),
                        onVerifyDoi: () => _verifyDoi(context, data.items[index]),
                      ),
                    ],
                  ],
                ),
              ),
            if (data.truncated)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text(
                  '仅显示最近 ${data.items.length} 条，共 ${data.total} 条。',
                  textAlign: TextAlign.center,
                ),
              ),
          ],
        );
      },
    );
  }
}

class _OutcomeTile extends StatelessWidget {
  const _OutcomeTile({
    required this.outcome,
    required this.writable,
    required this.onEdit,
    required this.onTransition,
    required this.onVerifyDoi,
  });

  final Map<String, dynamic> outcome;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onTransition;
  final VoidCallback onVerifyDoi;

  @override
  Widget build(BuildContext context) {
    final stage = moduleText(outcome['stage'], 'draft');
    final allowed = _outcomeTransitions[stage] ?? const <String>[];
    final editable = moduleBool(outcome['editable'], true);
    final manuscript = moduleMap(outcome['manuscript']);
    final dates = <String>[
      if (moduleText(outcome['submitted_on']).isNotEmpty)
        '投稿 ${moduleText(outcome['submitted_on'])}',
      if (moduleText(outcome['revised_on']).isNotEmpty)
        '修回 ${moduleText(outcome['revised_on'])}',
      if (moduleText(outcome['accepted_on']).isNotEmpty)
        '录用 ${moduleText(outcome['accepted_on'])}',
      if (moduleText(outcome['published_on']).isNotEmpty)
        '发表 ${moduleText(outcome['published_on'])}',
    ];
    final history = moduleItems(outcome, key: 'history');
    final doi = moduleText(outcome['doi']);
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleTitle(outcome),
                  style: theme.textTheme.titleSmall,
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: _outcomeStageLabels[stage] ?? stage,
                tone: _outcomeTone(stage),
              ),
            ],
          ),
          const SizedBox(height: 4),
          InfoRow('目标', moduleText(outcome['venue']), icon: Icons.flag_outlined),
          if (dates.isNotEmpty) InfoRow('日期', dates.join(' · '), icon: Icons.event_outlined),
          InfoRow(
            '最终稿',
            manuscript.isEmpty
                ? '未绑定'
                : '${moduleTitle(manuscript)} · 第 ${moduleInt(manuscript['version_no'])} 版',
            icon: Icons.description_outlined,
          ),
          InfoRow(
            'DOI',
            doi.isEmpty
                ? '未登记'
                : '$doi（${moduleText(outcome['doi_status']) == 'unverified' ? '未核验' : '未登记'}）',
            icon: Icons.tag,
          ),
          if (moduleText(outcome['code_url']).isNotEmpty)
            InfoRow('代码', moduleText(outcome['code_url']), icon: Icons.code),
          if (moduleText(outcome['data_url']).isNotEmpty)
            InfoRow('数据', moduleText(outcome['data_url']), icon: Icons.storage_outlined),
          if (moduleText(outcome['notes']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: SelectableText(moduleText(outcome['notes'])),
            ),
          if (history.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text('状态历史', style: theme.textTheme.labelMedium),
            for (final row in history)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '${formatTime(moduleDate(row['created_at']))} · '
                  '${moduleText(row['actor_name'], moduleText(row['actor_id']))} · '
                  '${moduleText(row['from_stage']).isEmpty ? '创建' : _outcomeStageLabels[moduleText(row['from_stage'])] ?? moduleText(row['from_stage'])}'
                  ' → ${_outcomeStageLabels[moduleText(row['to_stage'])] ?? moduleText(row['to_stage'])}'
                  '${moduleText(row['reason']).isEmpty ? '' : ' · 原因：${moduleText(row['reason'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
          ],
          if (writable && editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton.icon(
                  onPressed: onEdit,
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('编辑信息'),
                ),
                if (allowed.isNotEmpty)
                  TextButton.icon(
                    onPressed: onTransition,
                    icon: const Icon(Icons.swap_horiz, size: 18),
                    label: const Text('变更状态'),
                  ),
              ],
            ),
          ],
          if (doi.isNotEmpty)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: onVerifyDoi,
                icon: const Icon(Icons.fact_check_outlined, size: 18),
                label: const Text('核验 DOI'),
              ),
            ),
        ],
      ),
    );
  }
}

class _OutcomeDialog extends StatefulWidget {
  const _OutcomeDialog({
    required this.api,
    required this.projectId,
    required this.options,
    this.outcome,
    this.transition = false,
  });

  final ApiClient api;
  final String projectId;
  final List<Map<String, dynamic>> options;
  final Map<String, dynamic>? outcome;
  final bool transition;

  @override
  State<_OutcomeDialog> createState() => _OutcomeDialogState();
}

class _OutcomeDialogState extends State<_OutcomeDialog> {
  late final TextEditingController _title;
  late final TextEditingController _venue;
  late final TextEditingController _doi;
  late final TextEditingController _code;
  late final TextEditingController _data;
  late final TextEditingController _notes;
  late final TextEditingController _reason;
  DateTime? _submitted;
  DateTime? _revised;
  DateTime? _accepted;
  DateTime? _published;
  String _manuscriptVersionId = '';
  String _createStage = 'draft';
  String _targetStage = '';
  bool _saving = false;
  String? _error;

  bool get _isCreate => widget.outcome == null;
  bool get _isTransition => widget.transition;

  @override
  void initState() {
    super.initState();
    final item = widget.outcome;
    _title = TextEditingController(text: item == null ? '' : moduleTitle(item));
    _venue = TextEditingController(text: item == null ? '' : moduleText(item['venue']));
    _doi = TextEditingController(text: item == null ? '' : moduleText(item['doi']));
    _code = TextEditingController(text: item == null ? '' : moduleText(item['code_url']));
    _data = TextEditingController(text: item == null ? '' : moduleText(item['data_url']));
    _notes = TextEditingController(text: item == null ? '' : moduleText(item['notes']));
    _reason = TextEditingController();
    _submitted = item == null ? null : _parseDay(item['submitted_on']);
    _revised = item == null ? null : _parseDay(item['revised_on']);
    _accepted = item == null ? null : _parseDay(item['accepted_on']);
    _published = item == null ? null : _parseDay(item['published_on']);
    _manuscriptVersionId = item == null
        ? ''
        : moduleText(item['manuscript_version_id']);
    if (item != null && widget.transition) {
      final allowed = _outcomeTransitions[moduleText(item['stage'])] ?? const <String>[];
      _targetStage = allowed.isEmpty ? '' : allowed.first;
    }
  }

  @override
  void dispose() {
    _title.dispose();
    _venue.dispose();
    _doi.dispose();
    _code.dispose();
    _data.dispose();
    _notes.dispose();
    _reason.dispose();
    super.dispose();
  }

  Map<String, dynamic> _detailBody() {
    return {
      'submitted_on': _submitted == null ? null : _day(_submitted),
      'revised_on': _revised == null ? null : _day(_revised),
      'accepted_on': _accepted == null ? null : _day(_accepted),
      'published_on': _published == null ? null : _day(_published),
      'doi': _doi.text.trim().isEmpty ? null : _doi.text.trim(),
      'code_url': _code.text.trim().isEmpty ? null : _code.text.trim(),
      'data_url': _data.text.trim().isEmpty ? null : _data.text.trim(),
      'notes': _notes.text.trim(),
      'manuscript_version_id': _manuscriptVersionId.isEmpty ? null : _manuscriptVersionId,
    };
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    final venue = _venue.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写成果标题');
      return;
    }
    if (venue.isEmpty) {
      setState(() => _error = '请填写目标会议或期刊');
      return;
    }
    if (_isCreate && _createStage == 'submitted' && _submitted == null) {
      setState(() => _error = '初始阶段为已投稿时必须填写投稿日期');
      return;
    }
    if (_isTransition && _targetStage.isEmpty) {
      setState(() => _error = '请选择目标阶段');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (_isCreate) {
        await widget.api.post('/projects/${widget.projectId}/outcomes', body: {
          'title': title,
          'venue': venue,
          'stage': _createStage,
          ..._detailBody(),
        });
      } else if (_isTransition) {
        await widget.api.post(
          '/projects/${widget.projectId}/outcomes/${moduleText(widget.outcome!['id'])}/transitions',
          body: {
            'expected_version': moduleInt(widget.outcome!['version'], 1),
            'stage': _targetStage,
            if (_reason.text.trim().isNotEmpty) 'reason': _reason.text.trim(),
            ..._detailBody(),
          },
        );
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/outcomes/${moduleText(widget.outcome!['id'])}',
          {
            'expected_version': moduleInt(widget.outcome!['version'], 1),
            'title': title,
            'venue': venue,
            ..._detailBody(),
          },
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
        return;
      }
      setState(() {
        _saving = false;
        _error = moduleFailureText(error);
      });
    }
  }

  Widget _dateField(String label, DateTime? value, ValueChanged<DateTime?> onChanged) {
    return _pickerField(
      label: label,
      value: _day(value),
      icon: Icons.event_outlined,
      onTap: _saving
          ? null
          : () async {
              final picked = await _pickDate(context, value);
              if (picked != null) onChanged(picked);
            },
      onClear: value == null
          ? null
          : () {
              if (!_saving) onChanged(null);
            },
    );
  }

  @override
  Widget build(BuildContext context) {
    final allowed = widget.outcome == null
        ? const <String>[]
        : _outcomeTransitions[moduleText(widget.outcome!['stage'])] ?? const <String>[];
    return AlertDialog(
      title: Text(
        _isCreate ? '登记论文成果' : (_isTransition ? '变更成果状态' : '编辑论文成果'),
      ),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 520),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_isTransition) ...[
                _dropdownField<String>(
                  label: '变更为',
                  value: _targetStage,
                  items: [
                    for (final stage in allowed)
                      DropdownMenuItem(
                        value: stage,
                        child: Text(_outcomeStageLabels[stage]!),
                      ),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) => setState(() => _targetStage = value ?? ''),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _reason,
                  maxLength: 1000,
                  enabled: !_saving,
                  decoration: const InputDecoration(
                    labelText: '变更原因（可选）',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 8),
              ],
              if (_isCreate) ...[
                _dropdownField<String>(
                  label: '初始阶段',
                  value: _createStage,
                  items: const [
                    DropdownMenuItem(value: 'draft', child: Text('草稿')),
                    DropdownMenuItem(value: 'submitted', child: Text('已投稿')),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) => setState(() => _createStage = value ?? 'draft'),
                ),
                const SizedBox(height: 12),
              ],
              TextField(
                controller: _title,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _venue,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '目标会议或期刊',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              _dropdownField<String>(
                label: '最终稿版本',
                value: _manuscriptVersionId,
                items: [
                  const DropdownMenuItem(value: '', child: Text('未绑定')),
                  if (_manuscriptVersionId.isNotEmpty &&
                      !widget.options.any(
                        (option) => moduleText(option['id']) == _manuscriptVersionId,
                      ))
                    DropdownMenuItem(
                      value: _manuscriptVersionId,
                      child: const Text('当前绑定的版本'),
                    ),
                  for (final option in widget.options)
                    DropdownMenuItem(
                      value: moduleText(option['id']),
                      child: Text(
                        '第 ${moduleInt(option['version_no'])} 版 · '
                        '${moduleTitle(option)} · ${moduleText(option['question'])}',
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                ],
                onChanged: _saving
                    ? null
                    : (value) => setState(() => _manuscriptVersionId = value ?? ''),
              ),
              const SizedBox(height: 12),
              _dateField('投稿日期', _submitted, (value) => setState(() => _submitted = value)),
              _dateField('修回日期', _revised, (value) => setState(() => _revised = value)),
              _dateField('录用日期', _accepted, (value) => setState(() => _accepted = value)),
              _dateField('发表日期', _published, (value) => setState(() => _published = value)),
              TextField(
                controller: _doi,
                maxLength: 255,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: 'DOI（可选）',
                  hintText: '10.1234/example',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _code,
                maxLength: 500,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '代码链接（可选，https）',
                  hintText: 'https://',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _data,
                maxLength: 500,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '数据链接（可选，https）',
                  hintText: 'https://',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _notes,
                maxLength: 2000,
                maxLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '备注',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Submissions (deadlines + per-manuscript workflow)
// ---------------------------------------------------------------------------

class _SubmissionsTab extends StatelessWidget {
  const _SubmissionsTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '投稿',
          subtitle: '投稿计划、投稿目标、投稿检查、审稿意见与回复信。',
        ),
        _readOnlyNotice(project, canWrite),
        _DeadlinesSection(project: project, canWrite: canWrite),
        const SizedBox(height: 12),
        _WorkflowSection(project: project, canWrite: canWrite),
      ],
    );
  }
}

class _DeadlinesData {
  const _DeadlinesData({required this.items, required this.total});

  final List<Map<String, dynamic>> items;
  final int total;
}

class _DeadlinesSection extends StatefulWidget {
  const _DeadlinesSection({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_DeadlinesSection> createState() => _DeadlinesSectionState();
}

class _DeadlinesSectionState extends State<_DeadlinesSection> {
  late Future<_DeadlinesData> _future;
  bool get _writable => _canModify(widget.project, widget.canWrite);

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_DeadlinesData> _load() async {
    final payload = moduleMap(
      await _read(context, '/projects/${widget.project.id}/submissions?limit=200&offset=0'),
    );
    return _DeadlinesData(
      items: moduleItems(payload),
      total: moduleInt(payload['total'], moduleItems(payload).length),
    );
  }

  Future<void> _reload() async {
    final future = _load();
    if (!mounted) return;
    setState(() => _future = future);
    await future;
  }

  Future<void> _openEditor(
    BuildContext context,
    Map<String, dynamic>? deadline,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _DeadlineDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        deadline: deadline,
      ),
    );
    if (saved == true && context.mounted) {
      await _reload();
      if (context.mounted) {
        showSuccessSnack(context, deadline == null ? '已登记投稿计划' : '投稿计划已更新');
      }
    }
  }

  Future<void> _delete(BuildContext context, Map<String, dynamic> item) async {
    final confirmed = await confirmAction(
      context,
      title: '删除投稿计划',
      message: '删除「${moduleTitle(item, key: 'venue')}」？此操作不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.project.id}/submissions/${moduleText(item['id'])}',
      );
      await _reload();
      if (context.mounted) showSuccessSnack(context, '已删除投稿计划');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<_DeadlinesData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const Panel(child: LoadingView(label: '正在加载投稿计划…'));
        }
        if (snapshot.hasError) {
          return Panel(child: ErrorView(error: snapshot.error!, onRetry: _reload));
        }
        final data = snapshot.data!;
        return Panel(
          title: '投稿计划 · ${data.total}',
          subtitle: '日期来源需要人工核实并登记，系统不会抓取会议网站。',
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              IconButton(
                tooltip: '刷新',
                onPressed: _reload,
                icon: const Icon(Icons.refresh),
              ),
              if (_writable)
                FilledButton.icon(
                  onPressed: () => _openEditor(context, null),
                  icon: const Icon(Icons.add),
                  label: const Text('登记投稿'),
                ),
            ],
          ),
          child: data.items.isEmpty
              ? const EmptyView(message: '还没有投稿计划。', icon: Icons.event_note_outlined)
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < data.items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _DeadlineTile(
                        item: data.items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, data.items[index]),
                        onDelete: () => _delete(context, data.items[index]),
                      ),
                    ],
                    if (data.items.length < data.total)
                      Padding(
                        padding: const EdgeInsets.only(top: 8),
                        child: Text(
                          '已显示 ${data.items.length} / ${data.total} 条；单次最多加载 200 条。',
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ),
                  ],
                ),
        );
      },
    );
  }
}

class _DeadlineTile extends StatelessWidget {
  const _DeadlineTile({
    required this.item,
    required this.writable,
    required this.onEdit,
    required this.onDelete,
  });

  final Map<String, dynamic> item;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final past = moduleBool(item['past']);
    final editable = moduleBool(item['editable'], true);
    final deletable = moduleBool(item['deletable'], true);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  moduleText(item['venue'], '未命名投稿'),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              if (past) const StatusBadge(label: '已截止', tone: BadgeTone.warning),
            ],
          ),
          const SizedBox(height: 4),
          InfoRow('截止', formatTime(moduleDate(item['deadline_at'])), icon: Icons.schedule),
          InfoRow('时区', moduleText(item['timezone']), icon: Icons.public),
          InfoRow('来源', moduleText(item['date_source']), icon: Icons.link),
          if (moduleText(item['verified_at']).isNotEmpty)
            InfoRow(
              '核实',
              formatTime(moduleDate(item['verified_at'])),
              icon: Icons.verified_outlined,
            ),
          if (writable && editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                TextButton.icon(
                  onPressed: onEdit,
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('编辑'),
                ),
                if (deletable)
                  TextButton.icon(
                    onPressed: onDelete,
                    icon: const Icon(Icons.delete_outline, size: 18),
                    label: const Text('删除'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _DeadlineDialog extends StatefulWidget {
  const _DeadlineDialog({
    required this.api,
    required this.projectId,
    required this.deadline,
  });

  final ApiClient api;
  final String projectId;
  final Map<String, dynamic>? deadline;

  @override
  State<_DeadlineDialog> createState() => _DeadlineDialogState();
}

class _DeadlineDialogState extends State<_DeadlineDialog> {
  late final TextEditingController _venue;
  late final TextEditingController _timezone;
  late final TextEditingController _source;
  DateTime? _deadlineAt;
  DateTime? _verifiedAt;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final item = widget.deadline;
    _venue = TextEditingController(text: item == null ? '' : moduleText(item['venue']));
    _timezone = TextEditingController(
      text: item == null ? 'Asia/Shanghai' : moduleText(item['timezone'], 'Asia/Shanghai'),
    );
    _source = TextEditingController(text: item == null ? '' : moduleText(item['date_source']));
    _deadlineAt = item == null ? null : moduleDate(item['deadline_at']);
    _verifiedAt = item == null ? null : moduleDate(item['verified_at']);
  }

  @override
  void dispose() {
    _venue.dispose();
    _timezone.dispose();
    _source.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final venue = _venue.text.trim();
    final timezone = _timezone.text.trim();
    final source = _source.text.trim();
    if (venue.isEmpty) {
      setState(() => _error = '请填写会议或期刊名称');
      return;
    }
    if (_deadlineAt == null) {
      setState(() => _error = '请选择截止时间');
      return;
    }
    if (source.isEmpty) {
      setState(() => _error = '请填写日期来源');
      return;
    }
    final body = <String, dynamic>{
      'venue': venue,
      'deadline_at': _deadlineAt!.toUtc().toIso8601String(),
      'timezone': timezone.isEmpty ? 'Asia/Shanghai' : timezone,
      'date_source': source,
      'verified_at': _verifiedAt?.toUtc().toIso8601String(),
    };
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (widget.deadline == null) {
        await widget.api.post('/projects/${widget.projectId}/submissions', body: body);
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/submissions/${moduleText(widget.deadline!['id'])}',
          {'expected_version': moduleInt(widget.deadline!['version'], 1), ...body},
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
      title: Text(widget.deadline == null ? '登记投稿计划' : '编辑投稿计划'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 500),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _venue,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '会议或期刊名称',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              _pickerField(
                label: '截止时间（投稿时区）',
                value: _dateTime(_deadlineAt),
                icon: Icons.schedule,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDateTime(context, _deadlineAt);
                        if (picked != null) setState(() => _deadlineAt = picked);
                      },
              ),
              TextField(
                controller: _timezone,
                maxLength: 128,
                enabled: !_saving,
                decoration: InputDecoration(
                  labelText: '投稿时区（IANA）',
                  hintText: 'Asia/Shanghai',
                  helperText: '例如 ${_timezoneHints.take(3).join('、')}',
                  border: const OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              _pickerField(
                label: '核实时间（可选）',
                value: _dateTime(_verifiedAt),
                icon: Icons.verified_outlined,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDateTime(context, _verifiedAt);
                        if (picked != null) setState(() => _verifiedAt = picked);
                      },
                onClear: _verifiedAt == null ? null : () => setState(() => _verifiedAt = null),
              ),
              TextField(
                controller: _source,
                maxLength: 2000,
                maxLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '日期来源（官方链接或说明）',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

class _WorkflowSection extends StatefulWidget {
  const _WorkflowSection({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_WorkflowSection> createState() => _WorkflowSectionState();
}

class _WorkflowSectionState extends State<_WorkflowSection> {
  List<Map<String, dynamic>> _options = const [];
  String? _manuscriptId;
  List<Map<String, dynamic>> _targets = const [];
  String? _targetId;
  List<Map<String, dynamic>> _attempts = const [];
  List<Map<String, dynamic>> _comments = const [];
  Map<String, dynamic>? _letter;
  bool _loading = true;
  bool _busy = false;
  String? _error;

  bool get _writable => _canModify(widget.project, widget.canWrite);

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  List<Map<String, dynamic>> get _manuscripts {
    final seen = <String>{};
    final result = <Map<String, dynamic>>[];
    for (final option in _options) {
      final id = moduleText(option['manuscript_id']);
      if (id.isEmpty || !seen.add(id)) continue;
      result.add(option);
    }
    return result;
  }

  List<int> get _versions {
    final versions = <int>{
      for (final option in _options)
        if (moduleText(option['manuscript_id']) == _manuscriptId)
          moduleInt(option['version_no']),
    }.toList()
      ..sort((a, b) => b.compareTo(a));
    return versions;
  }

  Map<String, dynamic>? get _selectedTarget {
    for (final target in _targets) {
      if (moduleText(target['id']) == _targetId) return target;
    }
    return _targets.isEmpty ? null : _targets.first;
  }

  Future<void> _bootstrap() async {
    try {
      final options = moduleItems(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/outcomes/manuscript-options',
        ),
      );
      if (!mounted) return;
      setState(() {
        _options = options;
        _manuscriptId = _manuscripts.isEmpty ? null : moduleText(_manuscripts.first['manuscript_id']);
        _loading = false;
      });
      if (_manuscriptId != null) await _loadTargets();
    } catch (error) {
      if (!mounted) return;
      setState(() => _loading = false);
      await _reportFailure(context, error);
    }
  }

  Future<void> _loadTargets() async {
    final manuscriptId = _manuscriptId;
    if (manuscriptId == null) return;
    try {
      final payload = moduleMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/manuscripts/$manuscriptId/submission-targets'
          '?limit=100&offset=0',
        ),
      );
      if (!mounted) return;
      final items = moduleItems(payload);
      setState(() {
        _targets = items;
        _targetId = items.isEmpty ? null : moduleText(items.first['id']);
        _attempts = const [];
        _comments = const [];
        _letter = null;
      });
      if (_targetId != null) await _loadTargetDetail();
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    }
  }

  Future<void> _loadTargetDetail() async {
    final targetId = _targetId;
    final manuscriptId = _manuscriptId;
    if (targetId == null || manuscriptId == null) return;
    final base =
        '/projects/${widget.project.id}/manuscripts/$manuscriptId/submission-targets/$targetId';
    try {
      final attempts = moduleMap(
        await AppScope.read(context).api.get('$base/attempts'),
      );
      if (!mounted) return;
      final comments = moduleMap(
        await AppScope.read(context).api.get('$base/review-comments'),
      );
      if (!mounted) return;
      setState(() {
        _attempts = moduleItems(attempts);
        _comments = moduleItems(comments);
        _letter = null;
      });
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } catch (error) {
      if (mounted) {
        setState(() => _error = moduleFailureText(error));
        await _reportFailure(context, error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _selectTarget(String id) async {
    setState(() => _targetId = id);
    await _loadTargetDetail();
  }

  Future<void> _createTarget() async {
    final manuscriptId = _manuscriptId;
    if (manuscriptId == null) return;
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _TargetDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        manuscriptId: manuscriptId,
      ),
    );
    if (saved == true && mounted) await _loadTargets();
  }

  Future<void> _editRequirements(Map<String, dynamic> target) async {
    final requirements = await showDialog<List<Map<String, dynamic>>>(
      context: context,
      builder: (dialogContext) => _RequirementsDialog(
        initial: [
          for (final item in moduleItems(target, key: 'requirements'))
            Map<String, dynamic>.from(item),
        ],
      ),
    );
    if (requirements == null || !mounted) return;
    await _run(() async {
      await AppScope.read(context).api.patch(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}',
        {
          'expected_version': moduleInt(target['version'], 1),
          'requirements': requirements,
        },
      );
      if (!mounted) return;
      showSuccessSnack(context, '投稿要求已保存');
      await _loadTargets();
    });
  }

  Future<void> _changeTargetStatus(Map<String, dynamic> target, String status) async {
    await _run(() async {
      await AppScope.read(context).api.patch(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}',
        {'expected_version': moduleInt(target['version'], 1), 'status': status},
      );
      if (!mounted) return;
      showSuccessSnack(context, '投稿目标状态已更新');
      await _loadTargets();
    });
  }

  Future<void> _createAttempt(int versionNo) async {
    final target = _selectedTarget;
    if (target == null) return;
    await _run(() async {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}/attempts',
        body: {'manuscript_version_no': versionNo},
      );
      if (!mounted) return;
      showSuccessSnack(context, '已生成投稿检查');
      await _loadTargetDetail();
    });
  }

  Future<void> _moveAttempt(Map<String, dynamic> attempt, String status) async {
    final target = _selectedTarget;
    if (target == null) return;
    await _run(() async {
      await AppScope.read(context).api.patch(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}/attempts/${moduleText(attempt['id'])}',
        {'status': status},
      );
      if (!mounted) return;
      showSuccessSnack(context, status == 'submitted' ? '已标记为已提交' : '投稿检查已撤回');
      await _loadTargetDetail();
    });
  }

  Future<void> _createComment() async {
    final target = _selectedTarget;
    if (target == null) return;
    final result = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (dialogContext) => _CommentDialog(),
    );
    if (result == null) return;
    await _run(() async {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}/review-comments',
        body: result,
      );
      if (!mounted) return;
      showSuccessSnack(context, '已登记审稿意见');
      await _loadTargetDetail();
    });
  }

  Future<void> _commentAction(Map<String, dynamic> comment, String status, {String? reason}) async {
    final target = _selectedTarget;
    if (target == null) return;
    await _run(() async {
      await AppScope.read(context).api.patch(
        '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
        '${moduleText(target['id'])}/review-comments/${moduleText(comment['id'])}',
        {
          'expected_version': moduleInt(comment['version'], 1),
          'status': status,
          'reject_reason': ?reason,
        },
      );
      if (!mounted) return;
      showSuccessSnack(context, '审稿意见状态已更新');
      await _loadTargetDetail();
    });
  }

  Future<void> _rejectComment(Map<String, dynamic> comment) async {
    final controller = TextEditingController();
    final reason = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('驳回审稿意见'),
        content: TextField(
          controller: controller,
          maxLength: 500,
          decoration: const InputDecoration(
            labelText: '驳回原因',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text.trim()),
            child: const Text('驳回'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (reason == null || reason.isEmpty) return;
    await _commentAction(comment, 'rejected', reason: reason);
  }

  Future<void> _loadLetter() async {
    final target = _selectedTarget;
    if (target == null) return;
    await _run(() async {
      final payload = moduleMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/manuscripts/$_manuscriptId/submission-targets/'
          '${moduleText(target['id'])}/response-letter',
        ),
      );
      if (!mounted) return;
      setState(() => _letter = payload);
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_loading) {
      return const Panel(child: LoadingView(label: '正在加载投稿流程…'));
    }
    final manuscripts = _manuscripts;
    final target = _selectedTarget;
    return Panel(
      title: '投稿与审稿回复',
      subtitle: '按稿件版本管理投稿目标、投稿检查与审稿意见。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (manuscripts.isEmpty)
            const EmptyView(
              message: '还没有可用的稿件版本，先在写作模块保存稿件。',
              icon: Icons.description_outlined,
            )
          else ...[
            _dropdownField<String>(
              label: '选择稿件',
              value: _manuscriptId ?? moduleText(manuscripts.first['manuscript_id']),
              items: [
                for (final option in manuscripts)
                  DropdownMenuItem(
                    value: moduleText(option['manuscript_id']),
                    child: Text(
                      '${moduleTitle(option)} · 第 ${moduleInt(option['version_no'])} 版',
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) async {
                      if (value == null) return;
                      setState(() {
                        _manuscriptId = value;
                        _targets = const [];
                        _targetId = null;
                        _attempts = const [];
                        _comments = const [];
                        _letter = null;
                      });
                      await _loadTargets();
                    },
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Text('投稿目标 · ${_targets.length}', style: theme.textTheme.titleSmall),
                const Spacer(),
                if (_writable)
                  OutlinedButton.icon(
                    onPressed: _busy ? null : _createTarget,
                    icon: const Icon(Icons.add, size: 18),
                    label: const Text('新建目标'),
                  ),
              ],
            ),
            if (_targets.isEmpty) ...[
              const SizedBox(height: 6),
              Text(
                '还没有投稿目标。要求由人工录入，系统不会抓取会议网站或猜测未知要求。',
                style: theme.textTheme.bodySmall,
              ),
            ],
            if (_targets.isNotEmpty) ...[
              const SizedBox(height: 8),
              _dropdownField<String>(
                label: '打开投稿目标',
                value: _targetId ?? moduleText(_targets.first['id']),
                items: [
                  for (final item in _targets)
                    DropdownMenuItem(
                      value: moduleText(item['id']),
                      child: Text(moduleText(item['venue'], '未命名目标')),
                    ),
                ],
                onChanged: _busy
                    ? null
                    : (value) async {
                        if (value != null) await _selectTarget(value);
                      },
              ),
              if (target != null) ...[
                const SizedBox(height: 12),
                _TargetPanel(
                  target: target,
                  writable: _writable,
                  busy: _busy,
                  onEditRequirements: () => _editRequirements(target),
                  onStatus: (status) => _changeTargetStatus(target, status),
                ),
                const SizedBox(height: 12),
                _AttemptsPanel(
                  attempts: _attempts,
                  versions: _versions,
                  busy: _busy,
                  writable: _writable,
                  onCreate: _createAttempt,
                  onMove: _moveAttempt,
                ),
                const SizedBox(height: 12),
                _CommentsPanel(
                  comments: _comments,
                  busy: _busy,
                  writable: _writable,
                  onCreate: _createComment,
                  onAddressed: (comment) => _commentAction(comment, 'addressed'),
                  onReopen: (comment) => _commentAction(comment, 'open'),
                  onReject: _rejectComment,
                ),
                const SizedBox(height: 12),
                _LetterPanel(
                  letter: _letter,
                  busy: _busy,
                  onLoad: _loadLetter,
                ),
              ],
            ],
          ],
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
          ],
        ],
      ),
    );
  }
}

class _TargetPanel extends StatelessWidget {
  const _TargetPanel({
    required this.target,
    required this.writable,
    required this.busy,
    required this.onEditRequirements,
    required this.onStatus,
  });

  final Map<String, dynamic> target;
  final bool writable;
  final bool busy;
  final VoidCallback onEditRequirements;
  final ValueChanged<String> onStatus;

  @override
  Widget build(BuildContext context) {
    final requirements = moduleItems(target, key: 'requirements');
    final status = moduleText(target['status'], 'preparing');
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  moduleText(target['venue'], '未命名目标'),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              StatusBadge(label: _targetStatusLabel(status), tone: BadgeTone.info),
            ],
          ),
          const SizedBox(height: 4),
          InfoRow(
            '截止',
            '${formatTime(moduleDate(target['deadline_at']))} · ${moduleText(target['timezone'])}',
            icon: Icons.schedule,
          ),
          if (moduleText(target['task_title']).isNotEmpty)
            InfoRow('任务', moduleText(target['task_title']), icon: Icons.task_alt),
          if (writable)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Wrap(
                spacing: 8,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  SizedBox(
                    width: 160,
                    child: _dropdownField<String>(
                      label: '目标状态',
                      value: status,
                      items: const [
                        DropdownMenuItem(value: 'preparing', child: Text('准备中')),
                        DropdownMenuItem(value: 'submitted', child: Text('已提交')),
                        DropdownMenuItem(value: 'closed', child: Text('已关闭')),
                      ],
                      onChanged: busy ? null : (value) => value == null ? null : onStatus(value),
                    ),
                  ),
                  OutlinedButton.icon(
                    onPressed: busy ? null : onEditRequirements,
                    icon: const Icon(Icons.tune, size: 18),
                    label: const Text('编辑要求'),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 4),
          Text('要求清单', style: Theme.of(context).textTheme.labelMedium),
          if (requirements.isEmpty)
            Text(
              '没有录入要求；检查结果会是 0 项。',
              style: Theme.of(context).textTheme.bodySmall,
            )
          else
            for (final item in requirements)
              Padding(
                padding: const EdgeInsets.only(top: 3),
                child: Text(
                  '${_requirementKindLabel(moduleText(item['kind']))} · '
                  '${moduleText(item['label'])} · ${_requirementText(item)}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ),
        ],
      ),
    );
  }
}

class _AttemptsPanel extends StatefulWidget {
  const _AttemptsPanel({
    required this.attempts,
    required this.versions,
    required this.busy,
    required this.writable,
    required this.onCreate,
    required this.onMove,
  });

  final List<Map<String, dynamic>> attempts;
  final List<int> versions;
  final bool busy;
  final bool writable;
  final Future<void> Function(int versionNo) onCreate;
  final Future<void> Function(Map<String, dynamic> attempt, String status) onMove;

  @override
  State<_AttemptsPanel> createState() => _AttemptsPanelState();
}

class _AttemptsPanelState extends State<_AttemptsPanel> {
  late int _versionNo;

  @override
  void initState() {
    super.initState();
    _versionNo = widget.versions.isEmpty ? 1 : widget.versions.first;
  }

  @override
  void didUpdateWidget(covariant _AttemptsPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.versions.contains(_versionNo)) {
      _versionNo = widget.versions.isEmpty ? 1 : widget.versions.first;
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('投稿检查', style: Theme.of(context).textTheme.titleSmall),
        const SizedBox(height: 6),
        if (widget.versions.isEmpty)
          Text(
            '没有可检查的稿件版本。',
            style: Theme.of(context).textTheme.bodySmall,
          )
        else
          Row(
            children: [
              Expanded(
                child: _dropdownField<int>(
                  label: '检查稿件版本',
                  value: _versionNo,
                  items: [
                    for (final version in widget.versions)
                      DropdownMenuItem(value: version, child: Text('第 $version 版')),
                  ],
                  onChanged: widget.busy
                      ? null
                      : (value) => setState(() => _versionNo = value ?? _versionNo),
                ),
              ),
              const SizedBox(width: 8),
              if (widget.writable)
                FilledButton(
                  onPressed: widget.busy ? null : () => widget.onCreate(_versionNo),
                  child: Text(widget.busy ? '处理中…' : '生成检查'),
                ),
            ],
          ),
        const SizedBox(height: 6),
        if (widget.attempts.isEmpty)
          Text(
            '还没有投稿检查。检查绑定一个已保存稿件版本，要求未录入时结果为 0 项。',
            style: Theme.of(context).textTheme.bodySmall,
          )
        else
          for (final attempt in widget.attempts)
            Container(
              margin: const EdgeInsets.only(top: 6),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Text(
                        '第 ${moduleInt(attempt['manuscript_version_no'])} 版',
                        style: Theme.of(context).textTheme.titleSmall,
                      ),
                      const SizedBox(width: 8),
                      StatusBadge(
                        label: moduleBool(attempt['ready'])
                            ? '无缺失项'
                            : '${moduleInt(attempt['missing'])} 项缺失',
                        tone: moduleBool(attempt['ready']) ? BadgeTone.success : BadgeTone.warning,
                      ),
                      const Spacer(),
                      Text(
                        _attemptStatusLabel(moduleText(attempt['status'])),
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '${moduleInt(attempt['satisfied'])} 满足 · '
                    '${moduleInt(attempt['missing'])} 缺失 · '
                    '${moduleInt(attempt['not_checkable'])} 无法检查',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                  for (final item in moduleItems(attempt, key: 'checklist'))
                    Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Text(
                        '${_checkLabel(moduleText(item['status']))} · '
                        '${moduleText(item['label'])}：观测 ${_observedText(item)}'
                        '${moduleText(item['note']).isEmpty ? '' : '（${moduleText(item['note'])}）'}',
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ),
                  if (widget.writable && moduleText(attempt['status']) == 'prepared')
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Wrap(
                        spacing: 8,
                        children: [
                          TextButton(
                            onPressed: widget.busy
                                ? null
                                : () => widget.onMove(attempt, 'submitted'),
                            child: const Text('标记已提交'),
                          ),
                          TextButton(
                            onPressed: widget.busy
                                ? null
                                : () => widget.onMove(attempt, 'withdrawn'),
                            child: const Text('撤回'),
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

class _CommentsPanel extends StatelessWidget {
  const _CommentsPanel({
    required this.comments,
    required this.busy,
    required this.writable,
    required this.onCreate,
    required this.onAddressed,
    required this.onReopen,
    required this.onReject,
  });

  final List<Map<String, dynamic>> comments;
  final bool busy;
  final bool writable;
  final Future<void> Function() onCreate;
  final void Function(Map<String, dynamic> comment) onAddressed;
  final void Function(Map<String, dynamic> comment) onReopen;
  final void Function(Map<String, dynamic> comment) onReject;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Text('审稿意见', style: Theme.of(context).textTheme.titleSmall),
            const Spacer(),
            if (writable)
              OutlinedButton.icon(
                onPressed: busy ? null : onCreate,
                icon: const Icon(Icons.add_comment_outlined, size: 18),
                label: const Text('登记意见'),
              ),
          ],
        ),
        if (comments.isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text('还没有审稿意见。', style: Theme.of(context).textTheme.bodySmall),
          )
        else
          for (final comment in comments)
            Container(
              margin: const EdgeInsets.only(top: 6),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      StatusBadge(
                        label: _severityLabel(moduleText(comment['severity'])),
                        tone: moduleText(comment['severity']) == 'critical'
                            ? BadgeTone.danger
                            : BadgeTone.warning,
                      ),
                      const SizedBox(width: 8),
                      Text(
                        _reviewStatusLabel(moduleText(comment['status'])),
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  SelectableText(moduleText(comment['body'])),
                  if (moduleText(comment['reject_reason']).isNotEmpty)
                    Text(
                      '驳回原因：${moduleText(comment['reject_reason'])}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  if (writable)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Wrap(
                        spacing: 8,
                        children: [
                          if (moduleText(comment['status']) != 'addressed')
                            TextButton(
                              onPressed: busy ? null : () => onAddressed(comment),
                              child: const Text('标记已处理'),
                            ),
                          if (moduleText(comment['status']) != 'rejected')
                            TextButton(
                              onPressed: busy ? null : () => onReject(comment),
                              child: const Text('驳回'),
                            ),
                          if (moduleText(comment['status']) != 'open')
                            TextButton(
                              onPressed: busy ? null : () => onReopen(comment),
                              child: const Text('重新打开'),
                            ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
        Padding(
          padding: const EdgeInsets.only(top: 6),
          child: Text(
            '审稿意见到原文段落的映射与 AI 建议在 Web 端完成，移动端暂只支持登记与状态变更。',
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
        ),
      ],
    );
  }
}

class _LetterPanel extends StatelessWidget {
  const _LetterPanel({
    required this.letter,
    required this.busy,
    required this.onLoad,
  });

  final Map<String, dynamic>? letter;
  final bool busy;
  final VoidCallback onLoad;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Text('回复信预览', style: Theme.of(context).textTheme.titleSmall),
            const Spacer(),
            OutlinedButton.icon(
              onPressed: busy ? null : onLoad,
              icon: const Icon(Icons.article_outlined, size: 18),
              label: Text(busy ? '组装中…' : '生成预览'),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (letter == null)
          Text(
            '回复信只组装已处理和有原因的驳回意见，不包含录用状态。',
            style: Theme.of(context).textTheme.bodySmall,
          )
        else ...[
          Text(
            '已处理 ${moduleInt(letter!['addressed'])} · '
            '已驳回 ${moduleInt(letter!['rejected'])} · '
            '待处理 ${moduleInt(letter!['pending'])}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 6),
          ModuleMarkdown(data: moduleText(letter!['markdown'])),
        ],
      ],
    );
  }
}

class _TargetDialog extends StatefulWidget {
  const _TargetDialog({
    required this.api,
    required this.projectId,
    required this.manuscriptId,
  });

  final ApiClient api;
  final String projectId;
  final String manuscriptId;

  @override
  State<_TargetDialog> createState() => _TargetDialogState();
}

class _TargetDialogState extends State<_TargetDialog> {
  late final TextEditingController _venue;
  late final TextEditingController _timezone;
  DateTime? _deadlineAt;
  List<Map<String, dynamic>> _requirements = const [];
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _venue = TextEditingController();
    _timezone = TextEditingController(text: 'Asia/Shanghai');
  }

  @override
  void dispose() {
    _venue.dispose();
    _timezone.dispose();
    super.dispose();
  }

  Future<void> _editRequirements() async {
    final result = await showDialog<List<Map<String, dynamic>>>(
      context: context,
      builder: (dialogContext) => _RequirementsDialog(
        initial: [for (final item in _requirements) Map<String, dynamic>.from(item)],
      ),
    );
    if (result != null) setState(() => _requirements = result);
  }

  Future<void> _save() async {
    final venue = _venue.text.trim();
    if (venue.isEmpty) {
      setState(() => _error = '请填写会议或期刊名称');
      return;
    }
    if (_deadlineAt == null) {
      setState(() => _error = '请选择截止时间');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.api.post(
        '/projects/${widget.projectId}/manuscripts/${widget.manuscriptId}/submission-targets',
        body: {
          'venue': venue,
          'deadline_at': _deadlineAt!.toUtc().toIso8601String(),
          'timezone': _timezone.text.trim().isEmpty ? 'Asia/Shanghai' : _timezone.text.trim(),
          'requirements': _requirements,
        },
      );
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
      title: const Text('新建投稿目标'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 500),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _venue,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '会议或期刊名称',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              _pickerField(
                label: '截止时间',
                value: _dateTime(_deadlineAt),
                icon: Icons.schedule,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDateTime(context, _deadlineAt);
                        if (picked != null) setState(() => _deadlineAt = picked);
                      },
              ),
              TextField(
                controller: _timezone,
                maxLength: 128,
                enabled: !_saving,
                decoration: InputDecoration(
                  labelText: '投稿时区（IANA）',
                  helperText: '例如 ${_timezoneHints.take(3).join('、')}',
                  border: const OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: Text(
                      '投稿要求：${_requirements.length} 项',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ),
                  TextButton.icon(
                    onPressed: _saving ? null : _editRequirements,
                    icon: const Icon(Icons.tune, size: 18),
                    label: const Text('编辑要求'),
                  ),
                ],
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('创建'),
        ),
      ],
    );
  }
}

class _RequirementsDialog extends StatefulWidget {
  const _RequirementsDialog({required this.initial});

  final List<Map<String, dynamic>> initial;

  @override
  State<_RequirementsDialog> createState() => _RequirementsDialogState();
}

class _RequirementsDialogState extends State<_RequirementsDialog> {
  late List<Map<String, dynamic>> _items;
  String _kind = 'word_limit';
  final _label = TextEditingController();
  final _amount = TextEditingController();
  final _heading = TextEditingController();
  final _terms = TextEditingController();
  String? _error;

  @override
  void initState() {
    super.initState();
    _items = [for (final item in widget.initial) Map<String, dynamic>.from(item)];
  }

  @override
  void dispose() {
    _label.dispose();
    _amount.dispose();
    _heading.dispose();
    _terms.dispose();
    super.dispose();
  }

  void _add() {
    final label = _label.text.trim();
    if (label.isEmpty) {
      setState(() => _error = '请填写要求说明');
      return;
    }
    final key = 'r${DateTime.now().microsecondsSinceEpoch}';
    final item = <String, dynamic>{'key': key, 'kind': _kind, 'label': label};
    if (_kind == 'word_limit' || _kind == 'page_limit') {
      final limit = int.tryParse(_amount.text.trim());
      if (limit == null || limit < 1) {
        setState(() => _error = '请填写大于 0 的整数上限');
        return;
      }
      item['limit'] = limit;
    } else if (_kind == 'required_section') {
      if (_heading.text.trim().isEmpty) {
        setState(() => _error = '请填写必需章节标题');
        return;
      }
      item['heading'] = _heading.text.trim();
    } else if (_kind == 'min_references' || _kind == 'min_figures') {
      final minimum = int.tryParse(_amount.text.trim());
      if (minimum == null || minimum < 0) {
        setState(() => _error = '请填写不小于 0 的整数');
        return;
      }
      item['minimum'] = minimum;
    } else {
      final terms = _terms.text
          .split(RegExp(r'[,，\n]'))
          .map((term) => term.trim())
          .where((term) => term.isNotEmpty)
          .toSet()
          .take(20)
          .toList();
      if (terms.isEmpty) {
        setState(() => _error = '请至少填写一个匿名化敏感词');
        return;
      }
      item['terms'] = terms;
    }
    setState(() {
      _items = [..._items, item];
      _label.clear();
      _amount.clear();
      _heading.clear();
      _terms.clear();
      _error = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('投稿要求'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 540),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_items.isEmpty)
                Text('还没有要求。未录入的要求不会被猜测。',
                    style: Theme.of(context).textTheme.bodySmall),
              for (final item in _items)
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(
                    '${_requirementKindLabel(moduleText(item['kind']))} · '
                    '${moduleText(item['label'])} · ${_requirementText(item)}',
                  ),
                  trailing: TextButton(
                    onPressed: () => setState(
                      () => _items = _items
                          .where((entry) => moduleText(entry['key']) != moduleText(item['key']))
                          .toList(),
                    ),
                    child: const Text('删除'),
                  ),
                ),
              const SizedBox(height: 8),
              _dropdownField<String>(
                label: '要求类型',
                value: _kind,
                items: const [
                  DropdownMenuItem(value: 'word_limit', child: Text('字数上限')),
                  DropdownMenuItem(value: 'page_limit', child: Text('页数上限')),
                  DropdownMenuItem(value: 'required_section', child: Text('必需章节')),
                  DropdownMenuItem(value: 'min_references', child: Text('最少参考文献')),
                  DropdownMenuItem(value: 'min_figures', child: Text('最少图表')),
                  DropdownMenuItem(value: 'anonymization', child: Text('匿名化敏感词')),
                ],
                onChanged: (value) => setState(() {
                  _kind = value ?? 'word_limit';
                  _amount.clear();
                }),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _label,
                maxLength: 120,
                decoration: const InputDecoration(
                  labelText: '说明',
                  hintText: '例如：正文不超过 6000 词',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_kind == 'required_section')
                TextField(
                  controller: _heading,
                  maxLength: 200,
                  decoration: const InputDecoration(
                    labelText: '章节标题',
                    border: OutlineInputBorder(),
                  ),
                )
              else if (_kind == 'anonymization')
                TextField(
                  controller: _terms,
                  maxLength: 1000,
                  decoration: const InputDecoration(
                    labelText: '敏感词（逗号分隔）',
                    border: OutlineInputBorder(),
                  ),
                )
              else
                TextField(
                  controller: _amount,
                  keyboardType: TextInputType.number,
                  decoration: InputDecoration(
                    labelText: _kind == 'word_limit' || _kind == 'page_limit'
                        ? '上限'
                        : '最少数量',
                    border: const OutlineInputBorder(),
                  ),
                ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: _add,
                  icon: const Icon(Icons.add, size: 18),
                  label: const Text('添加要求'),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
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
          onPressed: () => Navigator.pop(context, _items),
          child: const Text('确定'),
        ),
      ],
    );
  }
}

class _CommentDialog extends StatefulWidget {
  @override
  State<_CommentDialog> createState() => _CommentDialogState();
}

class _CommentDialogState extends State<_CommentDialog> {
  final _body = TextEditingController();
  String _severity = 'major';
  String? _error;

  @override
  void dispose() {
    _body.dispose();
    super.dispose();
  }

  void _submit() {
    final body = _body.text.trim();
    if (body.isEmpty) {
      setState(() => _error = '请填写审稿意见');
      return;
    }
    Navigator.pop(context, {'body': body, 'severity': _severity});
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('登记审稿意见'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _body,
                maxLength: 4000,
                maxLines: 4,
                decoration: const InputDecoration(
                  labelText: '逐字意见',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              const SizedBox(height: 8),
              _dropdownField<String>(
                label: '严重程度',
                value: _severity,
                items: const [
                  DropdownMenuItem(value: 'minor', child: Text('次要')),
                  DropdownMenuItem(value: 'major', child: Text('重要')),
                  DropdownMenuItem(value: 'critical', child: Text('关键')),
                ],
                onChanged: (value) => setState(() => _severity = value ?? 'major'),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _submit, child: const Text('保存')),
      ],
    );
  }
}

String _requirementKindLabel(String kind) => switch (kind) {
  'word_limit' => '字数上限',
  'page_limit' => '页数上限',
  'required_section' => '必需章节',
  'min_references' => '最少参考文献',
  'min_figures' => '最少图表',
  'anonymization' => '匿名化敏感词',
  _ => kind,
};

String _requirementText(Map<String, dynamic> item) {
  final kind = moduleText(item['kind']);
  return switch (kind) {
    'word_limit' => '不超过 ${moduleInt(item['limit'])} 词',
    'page_limit' => '不超过 ${moduleInt(item['limit'])} 页',
    'required_section' => '标题「${moduleText(item['heading'])}」',
    'min_references' => '至少 ${moduleInt(item['minimum'])} 条',
    'min_figures' => '至少 ${moduleInt(item['minimum'])} 个',
    'anonymization' =>
      '不得出现：${jsonList(item['terms']).map((term) => term.toString()).join('、')}',
    _ => '',
  };
}

String _targetStatusLabel(String status) => switch (status) {
  'preparing' => '准备中',
  'submitted' => '已提交',
  'closed' => '已关闭',
  _ => status,
};

String _attemptStatusLabel(String status) => switch (status) {
  'prepared' => '待提交',
  'submitted' => '已提交',
  'withdrawn' => '已撤回',
  _ => status,
};

String _checkLabel(String status) => switch (status) {
  'satisfied' => '满足',
  'missing' => '缺失',
  'not_checkable' => '无法检查',
  _ => status,
};

String _observedText(Map<String, dynamic> item) {
  final observed = item['observed'];
  if (observed == null) return '未知';
  if (moduleText(item['kind']) == 'required_section') {
    return moduleBool(observed) ? '已找到' : '未找到';
  }
  if (moduleText(item['kind']) == 'anonymization') {
    return '命中 $observed 个';
  }
  return '$observed';
}

String _severityLabel(String severity) => switch (severity) {
  'minor' => '次要',
  'major' => '重要',
  'critical' => '关键',
  _ => severity,
};

String _reviewStatusLabel(String status) => switch (status) {
  'open' => '待处理',
  'addressed' => '已处理',
  'rejected' => '已驳回',
  _ => status,
};

// ---------------------------------------------------------------------------
// Goal planning + adjustments
// ---------------------------------------------------------------------------

const _goalTypes = <String>['paper_submission', 'thesis_chapter', 'experiment_campaign'];
const _goalTypeLabels = <String, String>{
  'paper_submission': '论文投稿',
  'thesis_chapter': '学位论文章节',
  'experiment_campaign': '实验冲刺',
};

class _PlanningTab extends StatefulWidget {
  const _PlanningTab({
    required this.project,
    required this.canWrite,
    required this.canRun,
  });

  final Project project;
  final bool canWrite;
  final bool canRun;

  @override
  State<_PlanningTab> createState() => _PlanningTabState();
}

class _PlanningTabState extends State<_PlanningTab> {
  String _goalType = 'paper_submission';
  DateTime? _targetDate;
  final _constraints = TextEditingController();
  Map<String, dynamic>? _plan;
  bool _generating = false;
  bool _applying = false;
  bool _confirmed = false;
  String? _error;
  String? _applied;

  bool get _writable => _canModify(widget.project, widget.canWrite);
  bool get _canGenerate => widget.canRun && widget.project.active;

  @override
  void initState() {
    super.initState();
    _targetDate = DateTime.now().toUtc().add(const Duration(days: 90));
  }

  @override
  void dispose() {
    _constraints.dispose();
    super.dispose();
  }

  Future<void> _generate() async {
    final target = _targetDate;
    if (target == null) {
      setState(() => _error = '请选择目标日期');
      return;
    }
    final today = DateTime.now().toUtc();
    final start = DateTime.utc(today.year, today.month, today.day);
    final end = start.add(const Duration(days: 365));
    final picked = DateTime.utc(target.year, target.month, target.day);
    if (!picked.isAfter(start) || picked.isAfter(end)) {
      setState(() => _error = '目标日期必须在未来 365 天内');
      return;
    }
    final constraints = _constraints.text
        .split('\n')
        .map((line) => line.trim())
        .where((line) => line.isNotEmpty)
        .toList();
    if (constraints.length > 10) {
      setState(() => _error = '约束最多 10 条');
      return;
    }
    if (constraints.any((line) => line.length > 200)) {
      setState(() => _error = '每条约束最多 200 字');
      return;
    }
    setState(() {
      _generating = true;
      _error = null;
      _plan = null;
      _confirmed = false;
      _applied = null;
    });
    try {
      final payload = await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/plan-proposals',
        body: {
          'goal_type': _goalType,
          'target_date': _day(picked),
          'constraints': constraints,
        },
      );
      if (!mounted) return;
      setState(() => _plan = moduleMap(payload));
    } catch (error) {
      if (mounted) {
        setState(() => _error = moduleFailureText(error));
        await _reportFailure(context, error);
      }
    } finally {
      if (mounted) setState(() => _generating = false);
    }
  }

  List<Map<String, dynamic>> _orderTasks(List<Map<String, dynamic>> tasks) {
    final created = <String>{};
    final ordered = <Map<String, dynamic>>[];
    while (ordered.length < tasks.length) {
      var moved = false;
      for (final task in tasks) {
        final id = moduleText(task['client_id']);
        if (created.contains(id)) continue;
        final deps = jsonList(task['dependency_client_ids'])
            .map((item) => item.toString())
            .toList();
        if (deps.every(created.contains)) {
          created.add(id);
          ordered.add(task);
          moved = true;
        }
      }
      if (!moved) {
        throw StateError('计划中的任务依赖存在环路，无法创建。');
      }
    }
    return ordered;
  }

  Future<void> _apply() async {
    final plan = _plan;
    if (plan == null || !_confirmed || !_writable) return;
    setState(() {
      _applying = true;
      _error = null;
      _applied = null;
    });
    var milestones = 0;
    var tasks = 0;
    final realIds = <String, String>{};
    try {
      final api = AppScope.read(context).api;
      for (final item in moduleItems(plan, key: 'milestones')) {
        await api.post('/projects/${widget.project.id}/milestones', body: {
          'title': moduleText(item['title']),
          'criteria': moduleText(item['criteria']),
          'due_date': moduleText(item['due_date']),
        });
        milestones += 1;
      }
      final ordered = _orderTasks(moduleItems(plan, key: 'tasks'));
      for (final item in ordered) {
        final deps = jsonList(item['dependency_client_ids'])
            .map((id) => realIds[id.toString()])
            .whereType<String>()
            .toList();
        final created = moduleMap(
          await api.post('/projects/${widget.project.id}/tasks', body: {
            'title': moduleText(item['title']),
            'description': moduleText(item['rationale_zh']),
            'priority': moduleText(item['priority'], 'normal'),
            'due_date': moduleText(item['due_date']),
            'dependency_ids': deps,
          }),
        );
        realIds[moduleText(item['client_id'])] = moduleText(created['id']);
        tasks += 1;
      }
      if (!mounted) return;
      setState(() {
        _confirmed = false;
        _applied = '已创建 $milestones 个里程碑、$tasks 个任务。';
      });
      showSuccessSnack(context, '已创建 $milestones 个里程碑、$tasks 个任务');
    } catch (error) {
      if (!mounted) return;
      setState(
        () => _applied = '已创建 $milestones 个里程碑、$tasks 个任务后停止，请检查后重试。',
      );
      await _reportFailure(context, error);
    } finally {
      if (mounted) setState(() => _applying = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '目标拆解',
          subtitle: '按固定规则把目标拆成分期计划，不调用模型，也不会自动创建任何内容。',
        ),
        _readOnlyNotice(widget.project, widget.canWrite),
        Panel(
          title: '生成计划草案',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _dropdownField<String>(
                label: '目标类型',
                value: _goalType,
                items: [
                  for (final type in _goalTypes)
                    DropdownMenuItem(value: type, child: Text(_goalTypeLabels[type]!)),
                ],
                onChanged: _generating
                    ? null
                    : (value) => setState(() => _goalType = value ?? 'paper_submission'),
              ),
              const SizedBox(height: 10),
              _pickerField(
                label: '目标日期（UTC）',
                value: _day(_targetDate),
                icon: Icons.flag_outlined,
                onTap: _generating
                    ? null
                    : () async {
                        final picked = await _pickDate(context, _targetDate);
                        if (picked != null) setState(() => _targetDate = picked);
                      },
              ),
              TextField(
                controller: _constraints,
                maxLength: 2200,
                maxLines: 3,
                enabled: !_generating,
                decoration: const InputDecoration(
                  labelText: '约束（可选，每行一条，最多 10 条）',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _generating || !_canGenerate ? null : _generate,
                  icon: const Icon(Icons.auto_awesome_outlined),
                  label: Text(_generating ? '正在生成…' : '生成计划草案'),
                ),
              ),
              if (!_canGenerate)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '当前角色或项目状态不允许生成计划草案。',
                    style: Theme.of(context).textTheme.bodySmall,
                  ),
                ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        if (_generating) const Panel(child: LoadingView(label: '正在生成草案…')),
        if (_plan != null) _planView(context, _plan!),
        const SizedBox(height: 12),
        _AdjustmentsSection(project: widget.project, canWrite: widget.canWrite),
      ],
    );
  }

  Widget _planView(BuildContext context, Map<String, dynamic> plan) {
    final theme = Theme.of(context);
    final milestones = moduleItems(plan, key: 'milestones');
    final tasks = moduleItems(plan, key: 'tasks');
    final phases = moduleItems(plan, key: 'phases');
    final constraints = jsonList(plan['constraints']).map((item) => item.toString()).toList();
    return Panel(
      title: '计划草案',
      subtitle: moduleText(plan['basis_zh']),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '目标日期 ${moduleText(plan['target_date'])}，距 UTC 今天 '
            '${moduleInt(plan['total_days'])} 天（上限 ${moduleInt(plan['horizon_days'])} 天）。',
            style: theme.textTheme.bodySmall,
          ),
          if (moduleBool(plan['saturated']))
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: ModuleNotice(
                message: moduleText(plan['saturation_reason_zh']),
                icon: Icons.warning_amber_outlined,
              ),
            ),
          if (moduleText(plan['disclaimer_zh']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(moduleText(plan['disclaimer_zh']), style: theme.textTheme.bodySmall),
            ),
          if (constraints.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('约束：${constraints.join('；')}', style: theme.textTheme.bodySmall),
            ),
          const SizedBox(height: 10),
          Text('阶段', style: theme.textTheme.titleSmall),
          for (final phase in phases)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text(moduleText(phase['title'])),
              subtitle: Text(
                '${moduleText(phase['start_date'])} → ${moduleText(phase['due_date'])}\n'
                '${moduleText(phase['rationale_zh'])}',
              ),
              isThreeLine: true,
            ),
          const SizedBox(height: 6),
          Text('将创建的里程碑（${milestones.length}）', style: theme.textTheme.titleSmall),
          for (final item in milestones)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text(moduleText(item['title'])),
              subtitle: Text(
                '目标 ${moduleText(item['due_date'])} · 验收：${moduleText(item['criteria'])}',
              ),
            ),
          const SizedBox(height: 6),
          Text('将创建的任务（${tasks.length}）', style: theme.textTheme.titleSmall),
          for (final item in tasks)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text(moduleText(item['title'])),
              subtitle: Text(
                '${priorityLabel(moduleText(item['priority'], 'normal'))} · '
                '期限 ${moduleText(item['due_date'])}',
              ),
            ),
          const SizedBox(height: 8),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _confirmed,
            onChanged: _applying || !_writable
                ? null
                : (value) => setState(() => _confirmed = value ?? false),
            title: Text(
              '我确认按上述内容创建 ${milestones.length} 个里程碑和 ${tasks.length} 个任务',
            ),
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              onPressed: (!_confirmed || _applying || !_writable) ? null : _apply,
              icon: const Icon(Icons.playlist_add_check),
              label: Text(_applying ? '正在创建…' : '创建里程碑和任务'),
            ),
          ),
          if (_applied != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(_applied!, style: theme.textTheme.bodySmall),
            ),
        ],
      ),
    );
  }
}

class _AdjustmentsSection extends StatelessWidget {
  const _AdjustmentsSection({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在加载进度调整建议…',
      load: () async => moduleMap(
        await _read(context, '/projects/${project.id}/adjustment-suggestions'),
      ),
      builder: (context, data, reload) {
        final writable = _canModify(project, canWrite) && !moduleBool(data['read_only']);
        final progress = moduleMap(data['progress']);
        final milestones = moduleMap(progress['milestones']);
        final suggestions = moduleItems(data, key: 'suggestions');
        return Panel(
          title: '进度调整建议',
          subtitle: '${moduleText(data['basis_zh'])} 统计于 '
              '${formatTime(moduleDate(data['generated_at']))}（UTC 日期 ${moduleText(data['today'])}）。',
          trailing: IconButton(
            tooltip: '刷新',
            onPressed: reload,
            icon: const Icon(Icons.refresh),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  _metric(
                    context,
                    '任务进度',
                    progress['percent'] == null ? '—' : '${moduleInt(progress['percent'])}%',
                  ),
                  _metric(context, '逾期任务', '${moduleInt(progress['overdue_tasks'])}'),
                  _metric(context, '等待前置', '${moduleInt(progress['waiting_tasks'])}'),
                  _metric(context, '逾期里程碑', '${moduleInt(milestones['overdue'])}'),
                ],
              ),
              const SizedBox(height: 10),
              if (suggestions.isEmpty)
                const EmptyView(message: '当前没有需要调整的事项。', icon: Icons.check_circle_outline)
              else
                for (final item in suggestions)
                  _AdjustmentTile(
                    item: item,
                    projectId: project.id,
                    writable: writable,
                    reload: reload,
                  ),
            ],
          ),
        );
      },
    );
  }

  Widget _metric(BuildContext context, String label, String value) {
    return SizedBox(
      width: 140,
      child: MetricTile(label: label, value: value),
    );
  }
}

class _AdjustmentTile extends StatefulWidget {
  const _AdjustmentTile({
    required this.item,
    required this.projectId,
    required this.writable,
    required this.reload,
  });

  final Map<String, dynamic> item;
  final String projectId;
  final bool writable;
  final Future<void> Function() reload;

  @override
  State<_AdjustmentTile> createState() => _AdjustmentTileState();
}

class _AdjustmentTileState extends State<_AdjustmentTile> {
  bool _busy = false;

  Future<void> _apply() async {
    if (_busy) return;
    final change = moduleMap(widget.item['change']);
    final objectType = moduleText(change['object_type']);
    final path = objectType == 'milestone'
        ? '/projects/${widget.projectId}/milestones/${moduleText(change['object_id'])}'
        : '/projects/${widget.projectId}/tasks/${moduleText(change['object_id'])}';
    final body = <String, dynamic>{
      'expected_version': moduleInt(change['expected_version'], 1),
    };
    if (moduleText(change['due_date']).isNotEmpty) {
      body['due_date'] = moduleText(change['due_date']);
    }
    if (moduleText(change['status']).isNotEmpty) body['status'] = moduleText(change['status']);
    if (moduleText(change['assignee_id']).isNotEmpty) {
      body['assignee_id'] = moduleText(change['assignee_id']);
    }
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.patch(path, body);
      await widget.reload();
      if (mounted) showSuccessSnack(context, '已应用建议');
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _changeLabel(Map<String, dynamic> change) {
    if (moduleText(change['due_date']).isNotEmpty) {
      final noun = moduleText(change['object_type']) == 'milestone' ? '里程碑' : '任务';
      return '将$noun期限改为 ${moduleText(change['due_date'])}';
    }
    if (moduleText(change['status']).isNotEmpty) {
      return '将任务状态改为进行中，并清除受阻原因';
    }
    if (moduleText(change['assignee_id']).isNotEmpty) {
      return '将任务改派给负载较低的成员';
    }
    return '应用到现有记录';
  }

  @override
  Widget build(BuildContext context) {
    final item = widget.item;
    final evidence = moduleItems(item, key: 'evidence');
    final severity = moduleText(item['severity']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  moduleText(item['title_zh']),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              StatusBadge(
                label: severity == 'critical' ? '严重' : (severity == 'warning' ? '警告' : '提示'),
                tone: severity == 'critical' ? BadgeTone.danger : BadgeTone.warning,
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(moduleText(item['rationale_zh'])),
          for (final row in evidence)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '${moduleText(row['object_type'])}「${moduleText(row['name'])}」'
                '${moduleText(row['due_date']).isEmpty ? '' : ' · ${moduleText(row['due_date'])}'}'
                '${moduleText(row['status']).isEmpty ? '' : ' · ${moduleText(row['status'])}'}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          const SizedBox(height: 6),
          Row(
            children: [
              Expanded(
                child: Text(
                  '建议：${_changeLabel(moduleMap(item['change']))}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ),
              if (widget.writable)
                FilledButton(
                  onPressed: _busy ? null : _apply,
                  child: Text(_busy ? '应用中…' : '应用建议'),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Milestones
// ---------------------------------------------------------------------------

class _MilestonesData {
  const _MilestonesData({required this.items, required this.total});

  final List<Map<String, dynamic>> items;
  final int total;
}

class _MilestonesTab extends StatefulWidget {
  const _MilestonesTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_MilestonesTab> createState() => _MilestonesTabState();
}

class _MilestonesTabState extends State<_MilestonesTab> {
  bool _archived = false;
  int _offset = 0;
  late Future<_MilestonesData> _future;

  bool get _writable => _canModify(widget.project, widget.canWrite);

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_MilestonesData> _load() async {
    final payload = moduleMap(
      await _read(
        context,
        '/projects/${widget.project.id}/milestones?included=${_archived ? 'all' : 'active'}'
        '&limit=40&offset=$_offset',
      ),
    );
    return _MilestonesData(
      items: moduleItems(payload),
      total: moduleInt(payload['total'], moduleItems(payload).length),
    );
  }

  Future<void> _reload() async {
    final future = _load();
    if (!mounted) return;
    setState(() => _future = future);
    await future;
  }

  Future<void> _openEditor(BuildContext context, Map<String, dynamic>? item) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _MilestoneDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        milestone: item,
      ),
    );
    if (saved == true && context.mounted) {
      await _reload();
      if (context.mounted) {
        showSuccessSnack(context, item == null ? '已创建里程碑' : '里程碑已更新');
      }
    }
  }

  Future<void> _accept(BuildContext context, Map<String, dynamic> item) async {
    final controller = TextEditingController();
    final verification = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('验收里程碑'),
        content: TextField(
          controller: controller,
          maxLength: 2000,
          maxLines: 3,
          decoration: const InputDecoration(
            labelText: '核验记录',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text.trim()),
            child: const Text('确认验收'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (verification == null || verification.isEmpty) return;
    if (!context.mounted) return;
    await _transition(context, item, 'accept', verification);
  }

  Future<void> _transition(
    BuildContext context,
    Map<String, dynamic> item,
    String action, [
    String? verification,
  ]) async {
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/milestones/${moduleText(item['id'])}/transition',
        body: {
          'expected_version': moduleInt(item['version'], 1),
          'action': action,
          'verification': ?verification,
        },
      );
      await _reload();
      if (context.mounted) showSuccessSnack(context, '里程碑状态已更新');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<_MilestonesData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '正在加载里程碑…');
        }
        if (snapshot.hasError) {
          return ListView(
            padding: const EdgeInsets.all(16),
            children: [ErrorView(error: snapshot.error!, onRetry: _reload)],
          );
        }
        final data = snapshot.data!;
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '里程碑',
              subtitle: '共 ${data.total} 个里程碑。验收需要填写核验记录。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: _reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (_writable)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, null),
                    icon: const Icon(Icons.add),
                    label: const Text('新建里程碑'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('显示归档'),
                value: _archived,
                onChanged: (value) {
                  setState(() {
                    _archived = value;
                    _offset = 0;
                  });
                  _reload();
                },
              ),
            ),
            if (data.items.isEmpty)
              const Panel(
                child: EmptyView(message: '这页没有里程碑。', icon: Icons.flag_outlined),
              )
            else
              Panel(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < data.items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _MilestoneTile(
                        item: data.items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, data.items[index]),
                        onAccept: () => _accept(context, data.items[index]),
                        onTransition: (action) =>
                            _transition(context, data.items[index], action),
                      ),
                    ],
                  ],
                ),
              ),
            if (_offset > 0 || data.total > 40)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    TextButton(
                      onPressed: _offset == 0
                          ? null
                          : () {
                              setState(() => _offset = (_offset - 40).clamp(0, _offset).toInt());
                              _reload();
                            },
                      child: const Text('上一页'),
                    ),
                    Text('第 ${(_offset ~/ 40) + 1} 页，共 ${data.total} 项'),
                    TextButton(
                      onPressed: _offset + 40 >= data.total
                          ? null
                          : () {
                              setState(() => _offset = _offset + 40);
                              _reload();
                            },
                      child: const Text('下一页'),
                    ),
                  ],
                ),
              ),
          ],
        );
      },
    );
  }
}

class _MilestoneTile extends StatelessWidget {
  const _MilestoneTile({
    required this.item,
    required this.writable,
    required this.onEdit,
    required this.onAccept,
    required this.onTransition,
  });

  final Map<String, dynamic> item;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onAccept;
  final ValueChanged<String> onTransition;

  @override
  Widget build(BuildContext context) {
    final state = moduleText(item['state'], 'planned');
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  moduleTitle(item),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              StatusBadge(
                label: switch (state) {
                  'accepted' => '已验收',
                  'archived' => '已归档',
                  _ => '待验收',
                },
                tone: state == 'accepted'
                    ? BadgeTone.success
                    : (state == 'archived' ? BadgeTone.neutral : BadgeTone.info),
              ),
            ],
          ),
          const SizedBox(height: 2),
          Text(
            'v${moduleInt(item['version'], 1)}'
            '${moduleText(item['due_date']).isEmpty ? '' : ' · 目标 ${moduleText(item['due_date'])}'}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 4),
          Text('验收条件', style: Theme.of(context).textTheme.labelMedium),
          SelectableText(moduleText(item['criteria'])),
          if (moduleText(item['verification']).isNotEmpty) ...[
            const SizedBox(height: 4),
            Text('核验记录', style: Theme.of(context).textTheme.labelMedium),
            SelectableText(moduleText(item['verification'])),
          ],
          if (writable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                if (state == 'planned') ...[
                  OutlinedButton(
                    onPressed: onEdit,
                    child: const Text('编辑'),
                  ),
                  TextButton(onPressed: onAccept, child: const Text('验收里程碑')),
                ],
                if (state == 'accepted')
                  TextButton(onPressed: () => onTransition('reopen'), child: const Text('重新打开')),
                TextButton(
                  onPressed: () => onTransition(state == 'archived' ? 'restore' : 'archive'),
                  child: Text(state == 'archived' ? '恢复' : '归档'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _MilestoneDialog extends StatefulWidget {
  const _MilestoneDialog({
    required this.api,
    required this.projectId,
    required this.milestone,
  });

  final ApiClient api;
  final String projectId;
  final Map<String, dynamic>? milestone;

  @override
  State<_MilestoneDialog> createState() => _MilestoneDialogState();
}

class _MilestoneDialogState extends State<_MilestoneDialog> {
  late final TextEditingController _title;
  late final TextEditingController _criteria;
  DateTime? _dueDate;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final item = widget.milestone;
    _title = TextEditingController(text: item == null ? '' : moduleTitle(item));
    _criteria = TextEditingController(text: item == null ? '' : moduleText(item['criteria']));
    _dueDate = item == null ? null : _parseDay(item['due_date']);
  }

  @override
  void dispose() {
    _title.dispose();
    _criteria.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    final criteria = _criteria.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写里程碑标题');
      return;
    }
    if (criteria.isEmpty) {
      setState(() => _error = '请填写验收条件');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final body = {
        'title': title,
        'criteria': criteria,
        'due_date': _dueDate == null ? null : _day(_dueDate),
      };
      if (widget.milestone == null) {
        await widget.api.post('/projects/${widget.projectId}/milestones', body: body);
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/milestones/${moduleText(widget.milestone!['id'])}',
          {'expected_version': moduleInt(widget.milestone!['version'], 1), ...body},
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
      title: Text(widget.milestone == null ? '新建里程碑' : '编辑里程碑'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 480),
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
                  labelText: '里程碑标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              _pickerField(
                label: '目标日期（可选）',
                value: _day(_dueDate),
                icon: Icons.event_outlined,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDate(context, _dueDate);
                        if (picked != null) setState(() => _dueDate = picked);
                      },
                onClear: _dueDate == null ? null : () => setState(() => _dueDate = null),
              ),
              TextField(
                controller: _criteria,
                maxLength: 2000,
                maxLines: 4,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '验收条件',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Decisions
// ---------------------------------------------------------------------------

const _decisionStatuses = <String>['open', 'superseded', 'revisit'];
const _decisionStatusLabels = <String, String>{
  'open': '现行',
  'superseded': '已被取代',
  'revisit': '需复查',
};

class _DecisionsData {
  const _DecisionsData({
    required this.items,
    required this.total,
    required this.reminders,
  });

  final List<Map<String, dynamic>> items;
  final int total;
  final List<Map<String, dynamic>> reminders;
}

class _DecisionsTab extends StatefulWidget {
  const _DecisionsTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_DecisionsTab> createState() => _DecisionsTabState();
}

class _DecisionsTabState extends State<_DecisionsTab> {
  bool get _writable => _canModify(widget.project, widget.canWrite);

  Future<_DecisionsData> _load() async {
    final decisions = moduleMap(
      await _read(context, '/projects/${widget.project.id}/decisions?offset=0&limit=500'),
    );
    if (!mounted) {
      return const _DecisionsData(items: [], total: 0, reminders: []);
    }
    final reminders = moduleMap(
      await _read(
        context,
        '/projects/${widget.project.id}/decisions/reminders?horizon_days=30',
      ),
    );
    return _DecisionsData(
      items: moduleItems(decisions),
      total: moduleInt(decisions['total'], moduleItems(decisions).length),
      reminders: moduleItems(reminders),
    );
  }

  Future<void> _openEditor(
    BuildContext context,
    Future<void> Function() reload,
    Map<String, dynamic>? decision,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _DecisionDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        decision: decision,
      ),
    );
    if (saved == true && context.mounted) {
      await reload();
      if (context.mounted) {
        showSuccessSnack(context, decision == null ? '已记录决策' : '决策已更新');
      }
    }
  }

  Future<void> _delete(
    BuildContext context,
    Map<String, dynamic> decision,
    Future<void> Function() reload,
  ) async {
    final confirmed = await confirmAction(
      context,
      title: '删除决策',
      message: '删除「${moduleTitle(decision)}」？此操作不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.project.id}/decisions/${moduleText(decision['id'])}',
      );
      await reload();
      if (context.mounted) showSuccessSnack(context, '已删除决策');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  Future<void> _markReviewed(
    BuildContext context,
    Map<String, dynamic> decision,
    Future<void> Function() reload,
  ) async {
    try {
      await AppScope.read(context).api.patch(
        '/projects/${widget.project.id}/decisions/${moduleText(decision['id'])}',
        {
          'expected_version': moduleInt(decision['version'], 1),
          'review_at': null,
          'status': 'open',
        },
      );
      await reload();
      if (context.mounted) showSuccessSnack(context, '已标记为已复习');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<_DecisionsData>(
      loadingLabel: '正在加载决策记录…',
      load: _load,
      builder: (context, data, reload) {
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '决策与长期提醒',
              subtitle: '记录决定、理由和替代方案；复查时间只生成页面提醒。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (_writable)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, reload, null),
                    icon: const Icon(Icons.add),
                    label: const Text('记录决策'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            Panel(
              title: '长期提醒',
              subtitle: '只列出复查时间已到或 30 天内到期的现行/需复查决策。',
              child: data.reminders.isEmpty
                  ? const EmptyView(message: '没有到期的复查提醒。', icon: Icons.notifications_none)
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (final item in data.reminders)
                          ListTile(
                            contentPadding: EdgeInsets.zero,
                            leading: StatusBadge(
                              label: moduleBool(item['due']) ? '已到期' : '即将到期',
                              tone: moduleBool(item['due']) ? BadgeTone.danger : BadgeTone.warning,
                            ),
                            title: Text(moduleTitle(item)),
                            subtitle: Text(
                              '复查时间 ${formatTime(moduleDate(item['review_at']))}',
                            ),
                          ),
                      ],
                    ),
            ),
            const SizedBox(height: 12),
            if (data.items.isEmpty)
              const Panel(
                child: EmptyView(message: '还没有决策记录。', icon: Icons.gavel_outlined),
              )
            else
              Panel(
                title: '已记录 ${data.total} 条',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < data.items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _DecisionTile(
                        decision: data.items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, reload, data.items[index]),
                        onDelete: () => _delete(context, data.items[index], reload),
                        onReviewed: () => _markReviewed(context, data.items[index], reload),
                      ),
                    ],
                  ],
                ),
              ),
            if (data.items.length < data.total)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Text(
                  '已显示 ${data.items.length} / ${data.total} 条；单次最多加载 500 条。',
                  textAlign: TextAlign.center,
                ),
              ),
          ],
        );
      },
    );
  }
}

class _DecisionTile extends StatelessWidget {
  const _DecisionTile({
    required this.decision,
    required this.writable,
    required this.onEdit,
    required this.onDelete,
    required this.onReviewed,
  });

  final Map<String, dynamic> decision;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onDelete;
  final VoidCallback onReviewed;

  @override
  Widget build(BuildContext context) {
    final status = moduleText(decision['status'], 'open');
    final editable = moduleBool(decision['editable'], true);
    final deletable = moduleBool(decision['deletable'], true);
    final reviewAt = moduleDate(decision['review_at']);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              StatusBadge(
                label: _decisionStatusLabels[status] ?? status,
                tone: status == 'open' ? BadgeTone.success : BadgeTone.neutral,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  moduleTitle(decision),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              if (moduleBool(decision['due']))
                const StatusBadge(label: '已到期', tone: BadgeTone.danger),
            ],
          ),
          const SizedBox(height: 4),
          SelectableText(moduleText(decision['decision'])),
          if (moduleText(decision['rationale']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '理由：${moduleText(decision['rationale'])}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          if (moduleText(decision['alternatives']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '替代方案：${moduleText(decision['alternatives'])}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ),
          const SizedBox(height: 4),
          Text(
            '决定于 ${formatTime(moduleDate(decision['decided_at']))} · '
            '复查 ${reviewAt == null ? '未设置' : formatTime(reviewAt)}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (writable && editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                if (reviewAt != null && status != 'superseded')
                  TextButton(
                    onPressed: onReviewed,
                    child: const Text('标记已复习'),
                  ),
                OutlinedButton(
                  onPressed: onEdit,
                  child: const Text('编辑'),
                ),
                if (deletable)
                  TextButton(
                    onPressed: onDelete,
                    child: const Text('删除'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _DecisionDialog extends StatefulWidget {
  const _DecisionDialog({
    required this.api,
    required this.projectId,
    required this.decision,
  });

  final ApiClient api;
  final String projectId;
  final Map<String, dynamic>? decision;

  @override
  State<_DecisionDialog> createState() => _DecisionDialogState();
}

class _DecisionDialogState extends State<_DecisionDialog> {
  late final TextEditingController _title;
  late final TextEditingController _decisionText;
  late final TextEditingController _rationale;
  late final TextEditingController _alternatives;
  String _status = 'open';
  DateTime? _decidedAt;
  DateTime? _reviewAt;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final item = widget.decision;
    _title = TextEditingController(text: item == null ? '' : moduleTitle(item));
    _decisionText = TextEditingController(text: item == null ? '' : moduleText(item['decision']));
    _rationale = TextEditingController(text: item == null ? '' : moduleText(item['rationale']));
    _alternatives =
        TextEditingController(text: item == null ? '' : moduleText(item['alternatives']));
    _status = item == null ? 'open' : moduleText(item['status'], 'open');
    _decidedAt = item == null ? null : moduleDate(item['decided_at']);
    _reviewAt = item == null ? null : moduleDate(item['review_at']);
  }

  @override
  void dispose() {
    _title.dispose();
    _decisionText.dispose();
    _rationale.dispose();
    _alternatives.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final title = _title.text.trim();
    final decision = _decisionText.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写决策标题');
      return;
    }
    if (decision.isEmpty) {
      setState(() => _error = '请填写决定');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (widget.decision == null) {
        await widget.api.post('/projects/${widget.projectId}/decisions', body: {
          'title': title,
          'decision': decision,
          'rationale': _rationale.text.trim(),
          'alternatives': _alternatives.text.trim(),
          'status': _status,
          if (_decidedAt != null) 'decided_at': _decidedAt!.toUtc().toIso8601String(),
          'review_at': _reviewAt?.toUtc().toIso8601String(),
        });
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/decisions/${moduleText(widget.decision!['id'])}',
          {
            'expected_version': moduleInt(widget.decision!['version'], 1),
            'title': title,
            'decision': decision,
            'rationale': _rationale.text.trim(),
            'alternatives': _alternatives.text.trim(),
            'status': _status,
            if (_decidedAt != null) 'decided_at': _decidedAt!.toUtc().toIso8601String(),
            'review_at': _reviewAt?.toUtc().toIso8601String(),
          },
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
      title: Text(widget.decision == null ? '记录决策' : '编辑决策'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 520),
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
                  labelText: '决策标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _decisionText,
                maxLength: 5000,
                maxLines: 3,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '决定',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _rationale,
                maxLength: 5000,
                maxLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '理由（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _alternatives,
                maxLength: 5000,
                maxLines: 2,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '考虑过的替代方案（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 10),
              _dropdownField<String>(
                label: '状态',
                value: _status,
                items: [
                  for (final status in _decisionStatuses)
                    DropdownMenuItem(
                      value: status,
                      child: Text(_decisionStatusLabels[status]!),
                    ),
                ],
                onChanged: _saving
                    ? null
                    : (value) => setState(() => _status = value ?? 'open'),
              ),
              const SizedBox(height: 8),
              _pickerField(
                label: '决定时间（可选，默认现在）',
                value: _dateTime(_decidedAt),
                icon: Icons.schedule,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDateTime(context, _decidedAt);
                        if (picked != null) setState(() => _decidedAt = picked);
                      },
                onClear: _decidedAt == null ? null : () => setState(() => _decidedAt = null),
              ),
              _pickerField(
                label: '复查时间（可选）',
                value: _dateTime(_reviewAt),
                icon: Icons.alarm,
                onTap: _saving
                    ? null
                    : () async {
                        final picked = await _pickDateTime(context, _reviewAt);
                        if (picked != null) setState(() => _reviewAt = picked);
                      },
                onClear: _reviewAt == null ? null : () => setState(() => _reviewAt = null),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Glossary
// ---------------------------------------------------------------------------

class _GlossaryTab extends StatefulWidget {
  const _GlossaryTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_GlossaryTab> createState() => _GlossaryTabState();
}

class _GlossaryTabState extends State<_GlossaryTab> {
  String _language = 'zh';

  bool get _writable => _canModify(widget.project, widget.canWrite);

  Future<void> _openEditor(
    BuildContext context,
    Future<void> Function() reload,
    Map<String, dynamic>? term,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => _GlossaryDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        language: _language,
        term: term,
      ),
    );
    if (saved == true && context.mounted) {
      await reload();
      if (context.mounted) {
        showSuccessSnack(context, term == null ? '已添加术语' : '术语译法已更新');
      }
    }
  }

  Future<void> _delete(
    BuildContext context,
    Map<String, dynamic> term,
    Future<void> Function() reload,
  ) async {
    final confirmed = await confirmAction(
      context,
      title: '删除术语',
      message: '删除术语「${moduleText(term['source'])}」？用到它的译文会标为过时。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.project.id}/glossary/${moduleText(term['id'])}',
      );
      await reload();
      if (context.mounted) showSuccessSnack(context, '已删除术语');
    } catch (error) {
      if (context.mounted) await _reportFailure(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      key: ValueKey(_language),
      loadingLabel: '正在加载术语表…',
      load: () async => moduleMap(
        await _read(context, '/projects/${widget.project.id}/glossary?language=$_language'),
      ),
      builder: (context, data, reload) {
        final items = moduleItems(data);
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '翻译术语表',
              subtitle: '翻译时原文出现的术语按这里的译法翻译（不区分大小写）。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (_writable)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, reload, null),
                    icon: const Icon(Icons.add),
                    label: const Text('添加术语'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: _dropdownField<String>(
                label: '术语表语言',
                value: _language,
                items: const [
                  DropdownMenuItem(value: 'zh', child: Text('译成中文')),
                  DropdownMenuItem(value: 'en', child: Text('译成英文')),
                ],
                onChanged: (value) {
                  if (value == null) return;
                  setState(() => _language = value);
                },
              ),
            ),
            if (items.isEmpty)
              const Panel(
                child: EmptyView(message: '还没有术语。', icon: Icons.translate_outlined),
              )
            else
              Panel(
                title: '共 ${items.length} 条',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (var index = 0; index < items.length; index++) ...[
                      if (index > 0) const Divider(height: 1),
                      _GlossaryTile(
                        term: items[index],
                        writable: _writable,
                        onEdit: () => _openEditor(context, reload, items[index]),
                        onDelete: () => _delete(context, items[index], reload),
                      ),
                    ],
                  ],
                ),
              ),
          ],
        );
      },
    );
  }
}

class _GlossaryTile extends StatelessWidget {
  const _GlossaryTile({
    required this.term,
    required this.writable,
    required this.onEdit,
    required this.onDelete,
  });

  final Map<String, dynamic> term;
  final bool writable;
  final VoidCallback onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '${moduleText(term['source'])} → ${moduleText(term['target'])}',
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              if (writable) ...[
                TextButton(onPressed: onEdit, child: const Text('改译法')),
                TextButton(onPressed: onDelete, child: const Text('删除')),
              ],
            ],
          ),
        ],
      ),
    );
  }
}

class _GlossaryDialog extends StatefulWidget {
  const _GlossaryDialog({
    required this.api,
    required this.projectId,
    required this.language,
    required this.term,
  });

  final ApiClient api;
  final String projectId;
  final String language;
  final Map<String, dynamic>? term;

  @override
  State<_GlossaryDialog> createState() => _GlossaryDialogState();
}

class _GlossaryDialogState extends State<_GlossaryDialog> {
  late final TextEditingController _source;
  late final TextEditingController _target;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final term = widget.term;
    _source = TextEditingController(text: term == null ? '' : moduleText(term['source']));
    _target = TextEditingController(text: term == null ? '' : moduleText(term['target']));
  }

  @override
  void dispose() {
    _source.dispose();
    _target.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final source = _source.text.trim();
    final target = _target.text.trim();
    if (target.isEmpty) {
      setState(() => _error = '请填写译法');
      return;
    }
    if (widget.term == null && source.isEmpty) {
      setState(() => _error = '请填写原文');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (widget.term == null) {
        await widget.api.post('/projects/${widget.projectId}/glossary', body: {
          'language': widget.language,
          'source': source,
          'target': target,
        });
      } else {
        await widget.api.patch(
          '/projects/${widget.projectId}/glossary/${moduleText(widget.term!['id'])}',
          {'target': target},
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context, false);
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
    final editing = widget.term != null;
    return AlertDialog(
      title: Text(editing ? '修改译法' : '添加术语'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!editing)
                TextField(
                  controller: _source,
                  maxLength: 200,
                  enabled: !_saving,
                  decoration: const InputDecoration(
                    labelText: '原文',
                    hintText: '如 leaf blight',
                    border: OutlineInputBorder(),
                  ),
                )
              else
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Text('原文：${moduleText(widget.term!['source'])}'),
                ),
              const SizedBox(height: 8),
              TextField(
                controller: _target,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '译法',
                  hintText: '如 叶枯病',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _save,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Project update settings
// ---------------------------------------------------------------------------

class _UpdateData {
  const _UpdateData({
    required this.settings,
    required this.proposals,
    required this.proposalTotal,
  });

  final Map<String, dynamic> settings;
  final List<Map<String, dynamic>> proposals;
  final int proposalTotal;
}

const _restrictedActions = <String>[
  'goal',
  'sharing',
  'paid_experiment',
  'archive',
  'delete',
];

class _UpdateTab extends StatefulWidget {
  const _UpdateTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_UpdateTab> createState() => _UpdateTabState();
}

class _UpdateTabState extends State<_UpdateTab> {
  late Future<_UpdateData> _future;
  bool _busy = false;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_UpdateData> _load() async {
    final settings = moduleMap(
      await _read(context, '/projects/${widget.project.id}/update-settings'),
    );
    if (!mounted) {
      return const _UpdateData(settings: {}, proposals: [], proposalTotal: 0);
    }
    final proposals = moduleMap(
      await _read(
        context,
        '/projects/${widget.project.id}/update-proposals'
        '?status=pending_confirmation&limit=100&offset=0',
      ),
    );
    return _UpdateData(
      settings: settings,
      proposals: moduleItems(proposals),
      proposalTotal: moduleInt(proposals['total'], moduleItems(proposals).length),
    );
  }

  Future<void> _reload() async {
    final future = _load();
    if (!mounted) return;
    setState(() => _future = future);
    await future;
  }

  Future<void> _run(Future<String> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _notice = null;
    });
    try {
      final message = await action();
      await _reload();
      if (!mounted) return;
      setState(() => _notice = message);
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<String> _saveSummary(int projectVersion, String summary, String description) async {
    final payload = moduleMap(
      await AppScope.read(context).api.post('/projects/${widget.project.id}/updates', body: {
        'action': 'update_summary',
        'expected_version': projectVersion,
        'summary': summary,
        'description': description,
      }),
    );
    return moduleText(payload['message_zh'], '摘要已保存。');
  }

  Future<String> _savePolicy(
    int projectVersion,
    bool autoSummary,
    bool autoTasks,
  ) async {
    await AppScope.read(context).api.put(
      '/projects/${widget.project.id}/update-policy',
      {
        'expected_version': projectVersion,
        'auto_summary': autoSummary,
        'auto_tasks': autoTasks,
        'require_confirmation': _restrictedActions,
      },
    );
    return '授权策略已保存。';
  }

  Future<String> _refreshStatistics(int projectVersion) async {
    final payload = moduleMap(
      await AppScope.read(context).api.post('/projects/${widget.project.id}/updates', body: {
        'action': 'refresh_statistics',
        'expected_version': projectVersion,
      }),
    );
    return moduleText(payload['message_zh'], '统计已刷新。');
  }

  Future<void> _decide(
    Map<String, dynamic> proposal,
    int projectVersion,
    bool confirm,
  ) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _notice = null;
    });
    try {
      if (confirm) {
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/update-proposals/${moduleText(proposal['id'])}/confirm',
          body: {'expected_version': projectVersion},
        );
      } else {
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/update-proposals/${moduleText(proposal['id'])}/reject',
          body: {'reason': '在移动端项目更新面板中拒绝'},
        );
      }
      await _reload();
      if (mounted) {
        setState(() => _notice = confirm ? '提议已确认。' : '提议已拒绝。');
      }
    } catch (error) {
      if (mounted) await _reportFailure(context, error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<_UpdateData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '正在加载项目更新设置…');
        }
        if (snapshot.hasError) {
          return ListView(
            padding: const EdgeInsets.all(16),
            children: [ErrorView(error: snapshot.error!, onRetry: _reload)],
          );
        }
        final data = snapshot.data!;
        final settings = data.settings;
        final readOnly = moduleBool(settings['read_only']);
        final canEdit = _canModify(widget.project, widget.canWrite) && !readOnly;
        final projectVersion = moduleInt(settings['project_version'], 1);
        final policy = moduleMap(settings['update_policy']);
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '项目更新与授权',
              subtitle: '摘要和统计可直接更新；修改目标、付费实验、归档或删除只会生成待确认提议。',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: _busy ? null : _reload,
                  icon: const Icon(Icons.refresh),
                ),
                if (canEdit)
                  TextButton.icon(
                    onPressed: () => _run(() => _refreshStatistics(projectVersion)),
                    icon: const Icon(Icons.query_stats, size: 18),
                    label: const Text('刷新统计'),
                  ),
              ],
            ),
            _readOnlyNotice(widget.project, widget.canWrite),
            if (moduleBool(settings['policy_default']))
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: ModuleNotice(message: '尚无项目级策略，当前使用保守默认值。'),
              ),
            _SummaryForm(
              key: ValueKey('summary:${moduleText(settings['updated_at'])}'),
              initialSummary: moduleText(settings['summary']),
              initialDescription: moduleText(settings['description']),
              enabled: canEdit && !_busy,
              onSave: (summary, description) =>
                  _run(() => _saveSummary(projectVersion, summary, description)),
            ),
            const SizedBox(height: 12),
            _PolicyForm(
              key: ValueKey(
                'policy:$projectVersion:${moduleBool(policy['auto_summary'])}:'
                '${moduleBool(policy['auto_tasks'])}',
              ),
              initialAutoSummary: moduleBool(policy['auto_summary']),
              initialAutoTasks: moduleBool(policy['auto_tasks']),
              enabled: canEdit && !_busy,
              onSave: (autoSummary, autoTasks) =>
                  _run(() => _savePolicy(projectVersion, autoSummary, autoTasks)),
            ),
            if (_notice != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_notice!, style: Theme.of(context).textTheme.bodySmall),
              ),
            const SizedBox(height: 12),
            Panel(
              title: '待确认提议 · ${data.proposalTotal}',
              child: data.proposals.isEmpty
                  ? const EmptyView(message: '没有待确认的提议。')
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (final proposal in data.proposals)
                          _ProposalTile(
                            proposal: proposal,
                            enabled: canEdit && !_busy,
                            onConfirm: () => _decide(proposal, projectVersion, true),
                            onReject: () => _decide(proposal, projectVersion, false),
                          ),
                        if (data.proposals.length < data.proposalTotal)
                          Padding(
                            padding: const EdgeInsets.only(top: 8),
                            child: Text(
                              '已显示 ${data.proposals.length} / ${data.proposalTotal} 条待确认提议。',
                              style: Theme.of(context).textTheme.bodySmall,
                            ),
                          ),
                      ],
                    ),
            ),
          ],
        );
      },
    );
  }
}

class _SummaryForm extends StatefulWidget {
  const _SummaryForm({
    super.key,
    required this.initialSummary,
    required this.initialDescription,
    required this.enabled,
    required this.onSave,
  });

  final String initialSummary;
  final String initialDescription;
  final bool enabled;
  final Future<void> Function(String summary, String description) onSave;

  @override
  State<_SummaryForm> createState() => _SummaryFormState();
}

class _SummaryFormState extends State<_SummaryForm> {
  late final TextEditingController _summary;
  late final TextEditingController _description;

  @override
  void initState() {
    super.initState();
    _summary = TextEditingController(text: widget.initialSummary);
    _description = TextEditingController(text: widget.initialDescription);
  }

  @override
  void dispose() {
    _summary.dispose();
    _description.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Panel(
      title: '项目摘要',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _summary,
            maxLength: 2000,
            maxLines: 3,
            enabled: widget.enabled,
            decoration: const InputDecoration(
              labelText: '摘要',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _description,
            maxLength: 20000,
            maxLines: 4,
            enabled: widget.enabled,
            decoration: const InputDecoration(
              labelText: '补充说明',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              onPressed: widget.enabled
                  ? () => widget.onSave(_summary.text.trim(), _description.text.trim())
                  : null,
              child: const Text('保存摘要'),
            ),
          ),
        ],
      ),
    );
  }
}

class _PolicyForm extends StatefulWidget {
  const _PolicyForm({
    super.key,
    required this.initialAutoSummary,
    required this.initialAutoTasks,
    required this.enabled,
    required this.onSave,
  });

  final bool initialAutoSummary;
  final bool initialAutoTasks;
  final bool enabled;
  final Future<void> Function(bool autoSummary, bool autoTasks) onSave;

  @override
  State<_PolicyForm> createState() => _PolicyFormState();
}

class _PolicyFormState extends State<_PolicyForm> {
  late bool _autoSummary;
  late bool _autoTasks;

  @override
  void initState() {
    super.initState();
    _autoSummary = widget.initialAutoSummary;
    _autoTasks = widget.initialAutoTasks;
  }

  @override
  Widget build(BuildContext context) {
    return Panel(
      title: '授权策略',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('摘要更新可直接执行'),
            value: _autoSummary,
            onChanged: widget.enabled ? (value) => setState(() => _autoSummary = value) : null,
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('信息完整时可直接创建任务'),
            value: _autoTasks,
            onChanged: widget.enabled ? (value) => setState(() => _autoTasks = value) : null,
          ),
          Text(
            '以下动作始终需要人工确认：改研究目标、付费实验、扩大共享范围、归档、删除。',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton(
              onPressed: widget.enabled
                  ? () => widget.onSave(_autoSummary, _autoTasks)
                  : null,
              child: const Text('保存策略'),
            ),
          ),
        ],
      ),
    );
  }
}

class _ProposalTile extends StatelessWidget {
  const _ProposalTile({
    required this.proposal,
    required this.enabled,
    required this.onConfirm,
    required this.onReject,
  });

  final Map<String, dynamic> proposal;
  final bool enabled;
  final VoidCallback onConfirm;
  final VoidCallback onReject;

  String _actionLabel(String action) => switch (action) {
    'update_summary' => '更新摘要',
    'refresh_statistics' => '刷新统计',
    'create_tasks' => '创建任务',
    'update_goal' => '修改研究目标',
    'start_paid_experiment' => '启动付费实验',
    'widen_sharing' => '扩大共享范围',
    'archive_project' => '归档项目',
    'delete_project' => '删除项目',
    _ => action,
  };

  String _summary(Map<String, dynamic> fields) {
    for (final key in ['goal', 'sharing_scope', 'experiment', 'tasks', 'summary', 'description']) {
      final value = fields[key];
      if (value != null && '$value'.trim().isNotEmpty) return '$value';
    }
    return '该动作不会自动执行，详见服务端说明。';
  }

  @override
  Widget build(BuildContext context) {
    final pending = moduleText(proposal['status']) == 'pending_confirmation';
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: Theme.of(context).colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  _actionLabel(moduleText(proposal['action'])),
                  style: Theme.of(context).textTheme.titleSmall,
                ),
              ),
              StatusBadge(
                label: pending ? '待确认' : moduleText(proposal['status']),
                tone: pending ? BadgeTone.warning : BadgeTone.neutral,
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(_summary(moduleMap(proposal['proposed_fields']))),
          Text(
            '由 ${moduleText(proposal['requested_by_name'], '未知成员')} 于 '
            '${formatTime(moduleDate(proposal['created_at']))} 提出'
            '${pending ? '，${formatTime(moduleDate(proposal['expires_at']))} 前有效' : ''}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (moduleText(proposal['decision_reason']).isNotEmpty)
            Text(
              '原因：${moduleText(proposal['decision_reason'])}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          if (moduleText(proposal['effect_zh']).isNotEmpty)
            Text(
              moduleText(proposal['effect_zh']),
              style: Theme.of(context).textTheme.bodySmall,
            ),
          if (enabled && pending)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Wrap(
                spacing: 8,
                children: [
                  FilledButton(onPressed: onConfirm, child: const Text('确认')),
                  OutlinedButton(onPressed: onReject, child: const Text('拒绝')),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
