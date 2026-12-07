import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart' show DateFormat;

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Web lab group: LabView, LabNotebook (+GPU), LabAutoml, LabFlowPanel /
/// FlowGraphNode, CodeWorkspace, EvaluationPanel, ReproducibilityPanel and
/// TeamHub. Everything is read from the live /api/v1 endpoints; there are no
/// demo rows and every write is gated by [canWrite] plus the run capability.
class LabModulesPage extends StatelessWidget {
  const LabModulesPage({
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
    final runnable = writable && workspace.canRun && project.active;
    return ModuleGroupScaffold(
      title: '实验室工具',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: '实验室概览',
          child: _LabOverviewTab(
            workspaceId: workspace.id,
            canWrite: writable,
          ),
        ),
        ModuleTab(
          label: '团队协作',
          child: _TeamHubTab(workspaceId: workspace.id),
        ),
        ModuleTab(
          label: 'Notebook',
          child: _NotebookTab(
            projectId: project.id,
            canWrite: writable,
            canRun: runnable,
          ),
        ),
        ModuleTab(
          label: '超参搜索',
          child: _AutomlTab(projectId: project.id, canWrite: runnable),
        ),
        ModuleTab(
          label: '实验流程',
          child: _FlowTab(
            projectId: project.id,
            canWrite: writable,
            canRun: runnable,
          ),
        ),
        ModuleTab(
          label: '代码工作区',
          child: _CodeTab(
            projectId: project.id,
            canWrite: writable,
            canRun: runnable,
          ),
        ),
        ModuleTab(
          label: 'Agent 评测',
          child: _EvaluationTab(
            projectId: project.id,
            canWrite: writable,
            canRun: runnable,
          ),
        ),
        ModuleTab(
          label: '复现指南',
          child: _ReproTab(projectId: project.id, canAsk: runnable),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared helpers

Map<String, dynamic> _map(dynamic value) => jsonMap(value);

List<Map<String, dynamic>> _maps(dynamic value) => [
  for (final item in jsonList(value)) jsonMap(item),
];

String _text(dynamic value, [String fallback = '']) => textOf(value, fallback);

int _int(dynamic value, [int fallback = 0]) => optionalInt(value) ?? fallback;

double _double(dynamic value, [double fallback = 0]) {
  if (value is num) return value.toDouble();
  return double.tryParse('${value ?? ''}') ?? fallback;
}

bool _bool(dynamic value, [bool fallback = false]) => boolOf(value, fallback);

String _pairs(Map<String, dynamic> values) =>
    values.entries.map((entry) => '${entry.key}=${entry.value}').join('，');

String _dayKey(DateTime value) => DateFormat('yyyy-MM-dd').format(value);

String _percent(dynamic value) {
  final number = value == null ? null : _double(value, double.nan);
  if (number == null || number.isNaN) return '—';
  return '${(number * 100).toStringAsFixed(0)}%';
}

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

Widget _sectionTitle(BuildContext context, String text, {String? hint}) {
  final theme = Theme.of(context);
  return Padding(
    padding: const EdgeInsets.only(top: 8, bottom: 8),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          text,
          style: theme.textTheme.titleMedium?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        if (hint != null)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(
              hint,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
      ],
    ),
  );
}

Widget _errorBox(BuildContext context, Object error) => ErrorView(error: error);

Widget _busyLine(BuildContext context) => const Padding(
  padding: EdgeInsets.symmetric(vertical: 8),
  child: LinearProgressIndicator(minHeight: 3),
);

String _statusLabel(String status) => switch (status) {
  'ready' => '待登记',
  'completed' => '已完成',
  'running' => '运行中',
  'failed' => '失败',
  'unavailable' => '不可用',
  _ => status,
};

BadgeTone _evalTone(String status) => switch (status) {
  'completed' || 'succeeded' => BadgeTone.success,
  'running' => BadgeTone.info,
  'failed' => BadgeTone.danger,
  'unavailable' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

// ---------------------------------------------------------------------------
// LabView + account admin

class _LabData {
  _LabData(this.lab, this.adminEnabled, this.adminError);

  final Map<String, dynamic> lab;
  final bool adminEnabled;
  final Object? adminError;
}

class _LabOverviewTab extends StatefulWidget {
  const _LabOverviewTab({required this.workspaceId, required this.canWrite});

  final String workspaceId;
  final bool canWrite;

  @override
  State<_LabOverviewTab> createState() => _LabOverviewTabState();
}

class _LabOverviewTabState extends State<_LabOverviewTab> {
  String? _busyUser;

  Future<_LabData> _load() {
    return _withSession(context, () async {
      final api = AppScope.read(context).api;
      final lab = _map(
        await api.get(
          '/workspaces/${widget.workspaceId}/lab-view?recent_limit=20',
        ),
      );
      var adminEnabled = false;
      Object? adminError;
      try {
        final admin = _map(await api.get('/auth/admin/config'));
        adminEnabled = _bool(admin['enabled']);
      } on ApiException catch (error) {
        if (error.status == 401) rethrow;
        adminError = error;
      }
      return _LabData(lab, adminEnabled, adminError);
    });
  }

  Future<void> _toggleAccount(
    Map<String, dynamic> member,
    Future<void> Function() reload,
  ) async {
    if (_busyUser != null) return;
    final id = _text(member['user_id']);
    if (id.isEmpty) return;
    final active = _bool(member['is_active'], true);
    setState(() => _busyUser = id);
    try {
      await AppScope.read(context).api.post(
        '/auth/admin/users/$id/${active ? 'disable' : 'enable'}',
        body: const <String, dynamic>{},
      );
      if (!mounted) return;
      await reload();
      if (mounted) showSuccessSnack(context, active ? '已停用账号' : '已启用账号');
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
      if (mounted) setState(() => _busyUser = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ResourceView<_LabData>(
      loadingLabel: '正在加载实验室视图…',
      load: _load,
      builder: (context, data, reload) {
        final lab = data.lab;
        final summary = _map(lab['summary']);
        final members = _maps(lab['members']);
        final projects = _map(lab['projects']);
        final projectItems = _maps(projects['items']);
        final resources = _map(lab['shared_resources']);
        final activity = _maps(lab['recent_activity']);
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(
              _text(lab['workspace'] is Map ? _map(lab['workspace'])['name'] : '',
                  '实验室'),
              style: theme.textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              '生成于 ${formatTime(dateOf(lab['generated_at']))}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (_text(lab['privacy_note']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: ModuleNotice(message: _text(lab['privacy_note'])),
              ),
            const SizedBox(height: 12),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                _metric('成员', _int(summary['members'])),
                _metric('有效成员', _int(summary['active_members'])),
                _metric('外部成员', _int(summary['external_members'])),
                _metric('过期成员', _int(summary['expired_members'])),
                _metric('项目', _int(summary['projects'])),
                _metric('进行中项目', _int(summary['active_projects'])),
                _metric('已归档项目', _int(summary['archived_projects'])),
                _metric('未完成任务', _int(summary['open_tasks'])),
                _metric('运行中实验', _int(summary['open_experiments'])),
              ],
            ),
            if (data.adminError != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: ModuleNotice(
                  icon: Icons.lock_outline,
                  message: '账号管理不可用：${moduleFailureText(data.adminError!)}',
                ),
              ),
            _sectionTitle(context, '成员与负载'),
            if (members.isEmpty)
              const EmptyView(
                message: '这个工作区还没有成员。',
                icon: Icons.group_outlined,
              )
            else
              for (final member in members)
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
                                _text(member['display_name'], '未命名成员'),
                                style: theme.textTheme.titleSmall?.copyWith(
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ),
                            Text(
                              _text(member['email']),
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: theme.colorScheme.onSurfaceVariant,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 6),
                        Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: [
                            StatusBadge(
                              label: _text(member['research_role'], '成员'),
                            ),
                            for (final cap
                                in jsonList(member['capabilities']))
                              StatusBadge(
                                label: _text(cap),
                                tone: BadgeTone.info,
                              ),
                            if (_bool(member['expired']))
                              const StatusBadge(
                                label: '已过期',
                                tone: BadgeTone.warning,
                              ),
                            if (!_bool(member['is_active'], true))
                              const StatusBadge(
                                label: '账号已停用',
                                tone: BadgeTone.danger,
                              ),
                          ],
                        ),
                        const SizedBox(height: 6),
                        Text(
                          '未完成任务 ${_int(member['open_tasks'])} · 运行中实验 ${_int(member['open_experiments'])}'
                          '${_text(member['expires_at']).isEmpty ? '' : ' · 有效期至 ${formatTime(dateOf(member['expires_at']))}'}',
                          style: theme.textTheme.bodySmall,
                        ),
                        if (widget.canWrite && data.adminEnabled)
                          Align(
                            alignment: Alignment.centerRight,
                            child: TextButton.icon(
                              onPressed: _busyUser == _text(member['user_id'])
                                  ? null
                                  : () => _toggleAccount(member, reload),
                              icon: const Icon(Icons.manage_accounts, size: 18),
                              label: Text(
                                _bool(member['is_active'], true)
                                    ? '停用账号'
                                    : '启用账号',
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
            if (_bool(lab['members_truncated']))
              const Text('成员较多，只显示前 500 位。'),
            _sectionTitle(context, '项目状态'),
            if (projectItems.isEmpty)
              const EmptyView(
                message: '这个工作区还没有项目。',
                icon: Icons.folder_outlined,
              )
            else
              for (final project in projectItems)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(_text(project['name'], '未命名项目')),
                  subtitle: Text(
                    '更新于 ${formatTime(dateOf(project['updated_at']))}'
                    '${_bool(project['read_only']) ? ' · 只读' : ''}',
                  ),
                  trailing: StatusBadge(
                    label: _text(project['status']) == 'archived'
                        ? '已归档'
                        : '进行中',
                    tone: _text(project['status']) == 'archived'
                        ? BadgeTone.warning
                        : BadgeTone.info,
                  ),
                ),
            if (_bool(projects['truncated']))
              const Text('项目较多，列表只显示最近 50 个。'),
            _sectionTitle(context, '共享资源'),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                _metric('文献', _int(resources['papers'])),
                _metric('数据集', _int(resources['datasets'])),
                _metric('环境', _int(resources['environments'])),
                _metric('结果附件', _int(resources['artifacts'])),
                _metric('稿件', _int(resources['manuscripts'])),
                _metric('组会', _int(resources['meetings'])),
              ],
            ),
            _sectionTitle(context, '最近活动'),
            if (activity.isEmpty)
              const EmptyView(
                message: '还没有共享的项目活动。',
                icon: Icons.history_toggle_off,
              )
            else
              for (final item in activity)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: Text(
                    '${_text(item['label'])}'
                    '${_text(item['title']).isEmpty ? '' : ' · ${_text(item['title'])}'}',
                  ),
                  subtitle: Text(
                    '${_text(item['project_name'])} · ${_text(item['actor_name'])} · '
                    '${formatTime(dateOf(item['created_at']))}',
                  ),
                  trailing: StatusBadge(
                    label: _text(item['project_status']) == 'archived'
                        ? '已归档'
                        : '进行中',
                    tone: _text(item['project_status']) == 'archived'
                        ? BadgeTone.warning
                        : BadgeTone.info,
                  ),
                ),
            if (_bool(lab['recent_activity_truncated']))
              Text(
                '活动较多，只显示最近 ${_int(lab['recent_activity_limit'])} 条。',
              ),
          ],
        );
      },
    );
  }

  Widget _metric(String label, int value) => MetricTile(
    label: label,
    value: '$value',
    icon: Icons.analytics_outlined,
  );
}

// ---------------------------------------------------------------------------
// TeamHub: hub, daily report, collaboration recommendations

class _TeamHubTab extends StatefulWidget {
  const _TeamHubTab({required this.workspaceId});

  final String workspaceId;

  @override
  State<_TeamHubTab> createState() => _TeamHubTabState();
}

class _TeamHubTabState extends State<_TeamHubTab> {
  String _status = 'all';
  int _recentDays = 14;
  String _zone = 'Asia/Shanghai';
  DateTime _start = DateTime.now().subtract(const Duration(days: 6));
  DateTime _end = DateTime.now();

  bool _hubLoading = true;
  bool _reportLoading = true;
  bool _recLoading = true;
  Object? _hubError;
  Object? _reportError;
  Object? _recError;
  Map<String, dynamic>? _hub;
  Map<String, dynamic>? _report;
  Map<String, dynamic>? _recs;

  @override
  void initState() {
    super.initState();
    _loadHub();
    _loadReport();
    _loadRecs();
  }

  ApiClient get _api => AppScope.read(context).api;

  Future<void> _loadHub() async {
    setState(() {
      _hubLoading = true;
      _hubError = null;
    });
    try {
      final data = await _withSession(
        context,
        () => _api.get(
          '/workspaces/${widget.workspaceId}/team-hub?project_status=$_status&recent_days=$_recentDays',
        ),
      );
      if (!mounted) return;
      setState(() => _hub = _map(data));
    } catch (error) {
      if (!mounted) return;
      setState(() => _hubError = error);
    } finally {
      if (mounted) setState(() => _hubLoading = false);
    }
  }

  Future<void> _loadReport() async {
    setState(() {
      _reportLoading = true;
      _reportError = null;
    });
    if (_start.isAfter(_end)) {
      final swap = _start;
      _start = _end;
      _end = swap;
    }
    try {
      final data = await _withSession(
        context,
        () => _api.get(
          '/workspaces/${widget.workspaceId}/team-daily-report?start=${_dayKey(_start)}&end=${_dayKey(_end)}&timezone=$_zone',
        ),
      );
      if (!mounted) return;
      setState(() => _report = _map(data));
    } catch (error) {
      if (!mounted) return;
      setState(() => _reportError = error);
    } finally {
      if (mounted) setState(() => _reportLoading = false);
    }
  }

  Future<void> _loadRecs() async {
    setState(() {
      _recLoading = true;
      _recError = null;
    });
    try {
      final data = await _withSession(
        context,
        () => _api.get(
          '/workspaces/${widget.workspaceId}/collaboration-recommendations?limit=10',
        ),
      );
      if (!mounted) return;
      setState(() => _recs = _map(data));
    } catch (error) {
      if (!mounted) return;
      setState(() => _recError = error);
    } finally {
      if (mounted) setState(() => _recLoading = false);
    }
  }

  Future<void> _pickDate({required bool start}) async {
    final base = start ? _start : _end;
    final picked = await showDatePicker(
      context: context,
      initialDate: base,
      firstDate: DateTime(1970),
      lastDate: DateTime(2099),
    );
    if (picked == null || !mounted) return;
    setState(() {
      if (start) {
        _start = picked;
      } else {
        _end = picked;
      }
    });
    await _loadReport();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(context, '团队协作中心'),
        Text(
          _text(
            _hub?['privacy_note'],
            '只聚合本工作区内共享的团队对象，不读取笔记正文、用户私人记忆或其他工作区。',
          ),
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: DropdownButtonFormField<String>(
                initialValue: _status,
                decoration: const InputDecoration(
                  labelText: '项目范围',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'all', child: Text('全部')),
                  DropdownMenuItem(value: 'active', child: Text('进行中')),
                  DropdownMenuItem(value: 'archived', child: Text('已归档')),
                ],
                onChanged: (value) {
                  if (value == null) return;
                  setState(() => _status = value);
                  _loadHub();
                },
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: DropdownButtonFormField<int>(
                initialValue: _recentDays,
                decoration: const InputDecoration(
                  labelText: '最近组会回看',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 7, child: Text('7 天')),
                  DropdownMenuItem(value: 14, child: Text('14 天')),
                  DropdownMenuItem(value: 30, child: Text('30 天')),
                  DropdownMenuItem(value: 0, child: Text('不显示')),
                ],
                onChanged: (value) {
                  if (value == null) return;
                  setState(() => _recentDays = value);
                  _loadHub();
                },
              ),
            ),
          ],
        ),
        if (_hubLoading) _busyLine(context),
        if (_hubError != null) _errorBox(context, _hubError!),
        if (_hub != null) ..._hubSections(context),
        _sectionTitle(context, '团队日报'),
        Text(
          _text(
            _report?['privacy_note'],
            '只统计本工作区内共享的项目活动；个人阅读标记、私人记忆和其他工作区不会出现。',
          ),
          style: theme.textTheme.bodySmall,
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: OutlinedButton.icon(
                onPressed: () => _pickDate(start: true),
                icon: const Icon(Icons.date_range_outlined),
                label: Text('起始 ${_dayKey(_start)}'),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: OutlinedButton.icon(
                onPressed: () => _pickDate(start: false),
                icon: const Icon(Icons.event_outlined),
                label: Text('结束 ${_dayKey(_end)}'),
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        DropdownButtonFormField<String>(
          initialValue: _zone,
          decoration: const InputDecoration(
            labelText: '显示时区',
            border: OutlineInputBorder(),
          ),
          items: const [
            DropdownMenuItem(value: 'Asia/Shanghai', child: Text('Asia/Shanghai')),
            DropdownMenuItem(value: 'UTC', child: Text('UTC')),
          ],
          onChanged: (value) {
            if (value == null) return;
            setState(() => _zone = value);
            _loadReport();
          },
        ),
        if (_reportLoading) _busyLine(context),
        if (_reportError != null) _errorBox(context, _reportError!),
        if (_report != null) ..._reportSections(context),
        _sectionTitle(context, '合作推荐'),
        Text(
          _text(
            _map(_recs?['privacy'])['note'],
            '只使用工作区内共享字段的确定性关键词交集，不调用模型，也不授予访问权限。',
          ),
          style: theme.textTheme.bodySmall,
        ),
        if (_recLoading) _busyLine(context),
        if (_recError != null) _errorBox(context, _recError!),
        if (_recs != null) ..._recommendationSections(context),
      ],
    );
  }

  List<Widget> _hubSections(BuildContext context) {
    final hub = _hub!;
    final projects = _map(hub['projects']);
    final items = _maps(projects['items']);
    final meetings = _map(hub['meetings']);
    final outcomes = _map(hub['outcomes']);
    final resources = _map(hub['resources']);
    final feedback = _map(hub['feedback']);
    return [
      const SizedBox(height: 8),
      Text(
        '项目 ${_int(projects['total'])} 个（进行中 ${_int(projects['active'])}，'
        '已归档 ${_int(projects['archived'])}）',
        style: Theme.of(context).textTheme.bodyMedium,
      ),
      if (items.isEmpty)
        const EmptyView(
          message: '这个工作区还没有项目。',
          icon: Icons.folder_outlined,
        )
      else
        for (final project in items)
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(_text(project['name'], '未命名项目')),
            subtitle: Text(
              '更新于 ${formatTime(dateOf(project['updated_at']))}'
              '${_bool(project['read_only']) ? ' · 只读' : ''}',
            ),
            trailing: _statusBadge(_text(project['status'])),
          ),
      if (_bool(projects['truncated']))
        const Text('项目列表只显示最近的若干项。'),
      _sectionTitle(context, '组会'),
      _meetingList(context, '即将开始', _maps(meetings['upcoming']), '没有即将开始的组会。'),
      const SizedBox(height: 8),
      _meetingList(context, '最近组会', _maps(meetings['recent']), '所选时间内没有已开始的组会。'),
      _sectionTitle(context, '成果'),
      _outcomeList(context, '稿件', _maps(outcomes['manuscripts']), '还没有已保存的稿件版本。'),
      _outcomeList(context, '组会成果包', _maps(outcomes['deliveries']), '还没有归档的组会成果包。'),
      _outcomeList(context, '投稿目标', _maps(outcomes['submissions']), '还没有登记投稿目标。'),
      _sectionTitle(context, '资源'),
      Text(
        '数据集 ${_int(resources['datasets'])} · 环境 ${_int(resources['environments'])} · '
        '结果附件 ${_int(resources['artifacts'])}',
      ),
      for (final item in _maps(resources['items']))
        ListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(_text(item['project_name'], '未命名项目')),
          subtitle: Text(
            '数据集 ${_int(item['datasets'])} · 环境 ${_int(item['environments'])} · '
            '结果附件 ${_int(item['artifacts'])}',
          ),
          trailing: _statusBadge(_text(item['project_status'])),
        ),
      _sectionTitle(context, '反馈'),
      Text(_text(feedback['note']), style: Theme.of(context).textTheme.bodySmall),
      if (_maps(feedback['items']).isEmpty)
        const Text('还没有已保存的组会问题或待讨论事项。')
      else
        for (final item in _maps(feedback['items']))
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(_text(item['label'], '反馈')),
            subtitle: Text(
              '${_text(item['project_name'])} · 第 ${_int(item['version'])} 版 · '
              '${_text(item['period_start'])} 至 ${_text(item['period_end'])}\n'
              '${_text(item['text'])}${_bool(item['text_truncated']) ? '（已截断）' : ''}',
            ),
            isThreeLine: true,
            trailing: _statusBadge(_text(item['project_status'])),
          ),
      if (_bool(feedback['truncated'])) const Text('反馈只显示最新的若干条。'),
    ];
  }

  Widget _meetingList(
    BuildContext context,
    String title,
    List<Map<String, dynamic>> items,
    String empty,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: Theme.of(context).textTheme.titleSmall),
        if (items.isEmpty)
          Text(empty, style: Theme.of(context).textTheme.bodySmall)
        else
          for (final item in items)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_text(item['title'], '未命名组会')),
              subtitle: Text(
                '${_text(item['project_name'])} · '
                '${formatTime(dateOf(item['starts_at']))}',
              ),
              trailing: _statusBadge(_text(item['project_status'])),
            ),
      ],
    );
  }

  Widget _outcomeList(
    BuildContext context,
    String title,
    List<Map<String, dynamic>> items,
    String empty,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: Theme.of(context).textTheme.titleSmall),
        if (items.isEmpty)
          Text(empty, style: Theme.of(context).textTheme.bodySmall)
        else
          for (final item in items)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_text(item['title'], '未命名成果')),
              subtitle: Text(
                '${_text(item['project_name'])}'
                '${_text(item['detail']).isEmpty ? '' : ' · ${_text(item['detail'])}'}'
                '${item['version'] == null ? '' : ' · 第 ${_int(item['version'])} 版'}'
                ' · ${formatTime(dateOf(item['at']))}',
              ),
              trailing: _statusBadge(_text(item['project_status'])),
            ),
      ],
    );
  }

  List<Widget> _reportSections(BuildContext context) {
    final report = _report!;
    final totals = _map(report['totals']);
    final items = _maps(report['items']);
    final byId = <String, Map<String, dynamic>>{
      for (final item in items) _text(item['event_id']): item,
    };
    final status = _text(report['status'], 'empty');
    return [
      const SizedBox(height: 8),
      Text(
        '${_int(totals['events'])} 条活动 · ${_int(totals['members'])} 位成员 · '
        '${_int(totals['projects'])} 个项目 · ${_int(totals['days'])} 天'
        '${_bool(totals['truncated']) ? '（已截断）' : ''}',
      ),
      Text(_text(totals['note']), style: Theme.of(context).textTheme.bodySmall),
      if (status == 'empty')
        const EmptyView(message: '该窗口没有团队活动。', icon: Icons.event_note_outlined)
      else ...[
        _sectionTitle(context, '按成员'),
        for (final group in _maps(report['by_member']))
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: Text(_text(group['actor_name'], '未知成员')),
            subtitle: Text('${_int(group['event_count'])} 条'),
            children: [
              for (final id in jsonList(group['event_ids']))
                if (byId[_text(id)] != null)
                  _reportItem(context, byId[_text(id)]!),
            ],
          ),
        _sectionTitle(context, '按项目'),
        for (final group in _maps(report['by_project']))
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(_text(group['project_name'], '未命名项目')),
            subtitle: Text('${_int(group['event_count'])} 条活动'),
            trailing: _statusBadge(_text(group['project_status'])),
          ),
      ],
    ];
  }

  Widget _reportItem(BuildContext context, Map<String, dynamic> item) {
    return ListTile(
      contentPadding: const EdgeInsets.only(left: 16),
      title: Text(
        '${_text(item['label'])}'
        '${_text(item['title']).isEmpty ? '' : ' · ${_text(item['title'])}'}',
      ),
      subtitle: Text(
        '${_text(item['project_name'])} · ${_text(item['actor_name'])} · '
        '${formatTime(dateOf(item['created_at']))}',
      ),
      trailing: _statusBadge(_text(item['project_status'])),
    );
  }

  List<Widget> _recommendationSections(BuildContext context) {
    final recs = _recs!;
    final items = _maps(recs['items']);
    return [
      const SizedBox(height: 8),
      if (items.isEmpty)
        EmptyView(
          message: _text(recs['reason']) == 'no_members'
              ? '这个工作区还没有其他成员。'
              : '暂时没有找到有真实研究交集的成员。',
          icon: Icons.people_outline,
        )
      else
        for (final candidate in items)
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
                          _text(
                            _map(candidate['member'])['display_name'],
                            '成员',
                          ),
                          style: Theme.of(context).textTheme.titleSmall?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      Text('交集分数 ${_int(candidate['score'])}'),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(_text(candidate['reason'])),
                  const SizedBox(height: 4),
                  if (_maps(_map(candidate['overlap'])['projects']).isNotEmpty)
                    Text(
                      '共同项目：${_maps(_map(candidate['overlap'])['projects']).map((p) => _text(p['name'])).join('、')}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  if (_maps(_map(candidate['overlap'])['topics']).isNotEmpty)
                    Text(
                      '共同主题：${_maps(_map(candidate['overlap'])['topics']).map((t) => _text(t['label'])).join('、')}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  if (_maps(_map(candidate['overlap'])['papers']).isNotEmpty)
                    Text(
                      '共同文献：${_maps(_map(candidate['overlap'])['papers']).map((p) => _text(p['title'])).join('、')}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  if (_maps(_map(candidate['overlap'])['methods']).isNotEmpty)
                    Text(
                      '相近方法：${_maps(_map(candidate['overlap'])['methods']).map((m) => '${_text(m['dimension'])} · ${_text(m['term'])}').join('、')}',
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  const SizedBox(height: 4),
                  Text(
                    _text(candidate['privacy_note']),
                    style: Theme.of(context).textTheme.bodySmall?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
          ),
      if (_bool(recs['truncated'])) const Text('候选较多，只显示分数最高的若干位。'),
      if (_bool(recs['signals_truncated'])) const Text('共享资料很多，推荐只基于有界的一部分对象。'),
    ];
  }

  Widget _statusBadge(String status) => StatusBadge(
    label: status == 'archived' ? '已归档' : '进行中',
    tone: status == 'archived' ? BadgeTone.warning : BadgeTone.info,
  );
}

// ---------------------------------------------------------------------------
// Notebook + GPU

class _CellDraft {
  _CellDraft({required this.key, required this.type, required this.content});

  final String key;
  String type;
  String content;
}

class _NotebookTab extends StatefulWidget {
  const _NotebookTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_NotebookTab> createState() => _NotebookTabState();
}

class _NotebookTabState extends State<_NotebookTab> {
  bool _loading = true;
  bool _detailLoading = false;
  bool _busy = false;
  Object? _loadError;
  Object? _detailError;
  Object? _actionError;
  List<Map<String, dynamic>> _notebooks = [];
  String? _selectedId;
  Map<String, dynamic>? _notebook;
  List<Map<String, dynamic>> _versions = [];
  List<Map<String, dynamic>> _executions = [];
  List<_CellDraft> _cells = [];
  String _name = '';
  String _description = '';
  Map<String, dynamic>? _versionSnapshot;
  Map<String, dynamic>? _latestExecution;
  int _draftCounter = 0;

  final _createName = TextEditingController();
  final _createCode = TextEditingController();

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _loadNotebooks();
  }

  @override
  void dispose() {
    _createName.dispose();
    _createCode.dispose();
    super.dispose();
  }

  Future<void> _loadNotebooks() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final payload = await _withSession(
        context,
        () => _api.get('/projects/${widget.projectId}/notebooks'),
      );
      if (!mounted) return;
      final items = _maps(payload);
      setState(() {
        _notebooks = items;
        _loading = false;
      });
      if (items.isNotEmpty && _selectedId == null) {
        await _select(_text(items.first['id']));
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loadError = error;
        _loading = false;
      });
    }
  }

  Future<void> _select(String id) async {
    if (id.isEmpty) return;
    setState(() {
      _selectedId = id;
      _detailLoading = true;
      _detailError = null;
      _actionError = null;
      _versionSnapshot = null;
      _latestExecution = null;
    });
    try {
      final detail = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/notebooks/$id'),
        ),
      );
      if (!mounted) return;
      final versions = _maps(
        await _withSession(
          context,
          () => _api.get(
            '/projects/${widget.projectId}/notebooks/$id/versions?limit=20',
          ),
        ),
      );
      if (!mounted) return;
      final executions = _maps(
        await _withSession(
          context,
          () => _api.get(
            '/projects/${widget.projectId}/notebooks/$id/executions?limit=20',
          ),
        ),
      );
      if (!mounted) return;
      setState(() {
        _notebook = detail;
        _name = _text(detail['name']);
        _description = _text(detail['description']);
        _cells = [
          for (final cell in _maps(detail['cells']))
            _CellDraft(
              key: _text(cell['id'], 'draft-${_draftCounter++}'),
              type: _text(cell['type'], 'code'),
              content: _text(cell['content']),
            ),
        ];
        _versions = versions;
        _executions = executions;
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

  bool get _dirty {
    final notebook = _notebook;
    if (notebook == null) return false;
    if (_name.trim() != _text(notebook['name']) ||
        _description != _text(notebook['description'])) {
      return true;
    }
    final saved = _maps(notebook['cells']);
    if (saved.length != _cells.length) return true;
    for (var index = 0; index < saved.length; index++) {
      if (_text(saved[index]['type']) != _cells[index].type ||
          _text(saved[index]['content']) != _cells[index].content) {
        return true;
      }
    }
    return false;
  }

  Future<void> _createNotebook() async {
    final name = _createName.text.trim();
    if (name.isEmpty) {
      setState(() => _actionError = '请填写 Notebook 名称');
      return;
    }
    if (name.length > 200) {
      setState(() => _actionError = 'Notebook 名称不能超过 200 个字符');
      return;
    }
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final detail = _map(
        await _api.post(
          '/projects/${widget.projectId}/notebooks',
          body: {
            'name': name,
            'description': '',
            'cells': [
              {'type': 'code', 'content': _createCode.text},
            ],
          },
        ),
      );
      if (!mounted) return;
      _createName.clear();
      _createCode.clear();
      setState(() => _notebooks = [..._notebooks, detail]);
      await _select(_text(detail['id']));
      if (mounted) showSuccessSnack(context, '已创建 Notebook');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveNotebook() async {
    final notebook = _notebook;
    if (notebook == null) return;
    final name = _name.trim();
    if (name.isEmpty) {
      setState(() => _actionError = '请填写 Notebook 名称');
      return;
    }
    if (name.length > 200) {
      setState(() => _actionError = 'Notebook 名称不能超过 200 个字符');
      return;
    }
    if (_description.length > 2000) {
      setState(() => _actionError = '描述不能超过 2000 个字符');
      return;
    }
    if (_cells.length > 100) {
      setState(() => _actionError = '最多 100 个单元格');
      return;
    }
    var total = 0;
    for (final cell in _cells) {
      if (cell.content.length > 20000) {
        setState(() => _actionError = '单个单元格不能超过 20000 个字符');
        return;
      }
      total += cell.content.length;
    }
    if (total > 200000) {
      setState(() => _actionError = '单元格内容总计不能超过 200000 个字符');
      return;
    }
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final updated = _map(
        await _api.put(
          '/projects/${widget.projectId}/notebooks/${_text(notebook['id'])}',
          {
            'expected_version': _int(notebook['current_version'], 1),
            'name': name,
            'description': _description,
            'cells': [
              for (final cell in _cells)
                {'type': cell.type, 'content': cell.content},
            ],
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _notebook = updated;
        _name = _text(updated['name']);
        _description = _text(updated['description']);
        _cells = [
          for (final cell in _maps(updated['cells']))
            _CellDraft(
              key: _text(cell['id'], 'draft-${_draftCounter++}'),
              type: _text(cell['type'], 'code'),
              content: _text(cell['content']),
            ),
        ];
        _versionSnapshot = null;
      });
      await _loadNotebooks();
      if (mounted) {
        await _select(_text(updated['id']));
        if (mounted) showSuccessSnack(context, '已保存新版本');
      }
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _runCell(_CellDraft draft) async {
    final notebook = _notebook;
    if (notebook == null || draft.type != 'code' || _dirty) return;
    Map<String, dynamic>? saved;
    for (final cell in _maps(notebook['cells'])) {
      if (_text(cell['id']) == draft.key) {
        saved = cell;
        break;
      }
    }
    if (saved == null) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final execution = _map(
        await _api.post(
          '/projects/${widget.projectId}/notebooks/${_text(notebook['id'])}/executions',
          body: {
            'version_id': _text(notebook['version_id']),
            'cell_id': _text(saved['id']),
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _latestExecution = execution;
        _executions = [execution, ..._executions];
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _refreshExecution() async {
    final notebook = _notebook;
    final execution = _latestExecution;
    if (notebook == null || execution == null) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final updated = _map(
        await _api.get(
          '/projects/${widget.projectId}/notebooks/${_text(notebook['id'])}/executions/${_text(execution['id'])}',
        ),
      );
      if (!mounted) return;
      setState(() {
        _latestExecution = updated;
        _executions = [
          for (final row in _executions)
            _text(row['id']) == _text(updated['id']) ? updated : row,
        ];
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _viewVersion(int versionNo) async {
    final notebook = _notebook;
    if (notebook == null) return;
    setState(() => _actionError = null);
    try {
      final detail = _map(
        await _api.get(
          '/projects/${widget.projectId}/notebooks/${_text(notebook['id'])}/versions/$versionNo',
        ),
      );
      if (mounted) setState(() => _versionSnapshot = detail);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final notebook = _notebook;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          'Notebook 与运行环境',
          hint: 'JupyterHub / 容器 Runner 由外部提供；未配置时不执行代码。',
        ),
        if (_loading) _busyLine(context),
        if (_loadError != null) _errorBox(context, _loadError!),
        if (_notebooks.isEmpty && !_loading && _loadError == null)
          const EmptyView(
            message: '还没有 Notebook，创建第一个。',
            icon: Icons.note_add_outlined,
          ),
        if (_notebooks.isNotEmpty)
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final item in _notebooks)
                ChoiceChip(
                  label: Text(
                    '${_text(item['name'], 'Notebook')} · v${_int(item['current_version'])}',
                  ),
                  selected: _selectedId == _text(item['id']),
                  onSelected: (_) => _select(_text(item['id'])),
                ),
            ],
          ),
        if (widget.canWrite) ...[
          const SizedBox(height: 12),
          TextField(
            controller: _createName,
            maxLength: 200,
            enabled: !_busy,
            decoration: const InputDecoration(
              labelText: 'Notebook 名称',
              border: OutlineInputBorder(),
            ),
          ),
          TextField(
            controller: _createCode,
            maxLines: 3,
            enabled: !_busy,
            style: const TextStyle(fontFamily: 'monospace'),
            decoration: const InputDecoration(
              labelText: '初始代码（可选）',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.icon(
              onPressed: _busy ? null : _createNotebook,
              icon: const Icon(Icons.add),
              label: const Text('创建 Notebook'),
            ),
          ),
        ],
        if (_actionError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _errorBox(context, _actionError!),
          ),
        if (_detailLoading) _busyLine(context),
        if (_detailError != null) _errorBox(context, _detailError!),
        if (notebook != null && !_detailLoading) ...[
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: Text(
                  _text(notebook['name'], 'Notebook'),
                  style: theme.textTheme.titleLarge?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              StatusBadge(label: 'v${_int(notebook['current_version'])}'),
            ],
          ),
          const SizedBox(height: 8),
          TextField(
            controller: TextEditingController(text: _name),
            onChanged: (value) => _name = value,
            enabled: widget.canWrite && !_busy,
            maxLength: 200,
            decoration: const InputDecoration(
              labelText: 'Notebook 名称',
              border: OutlineInputBorder(),
            ),
          ),
          TextField(
            controller: TextEditingController(text: _description),
            onChanged: (value) => _description = value,
            enabled: widget.canWrite && !_busy,
            maxLines: 2,
            maxLength: 2000,
            decoration: const InputDecoration(
              labelText: '描述',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          for (var index = 0; index < _cells.length; index++)
            _cellCard(context, index),
          if (widget.canWrite)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton.icon(
                  onPressed: _busy
                      ? null
                      : () => setState(
                          () => _cells.add(
                            _CellDraft(
                              key: 'draft-${_draftCounter++}',
                              type: 'code',
                              content: '',
                            ),
                          ),
                        ),
                  icon: const Icon(Icons.add),
                  label: const Text('添加代码单元格'),
                ),
                OutlinedButton.icon(
                  onPressed: _busy
                      ? null
                      : () => setState(
                          () => _cells.add(
                            _CellDraft(
                              key: 'draft-${_draftCounter++}',
                              type: 'markdown',
                              content: '',
                            ),
                          ),
                        ),
                  icon: const Icon(Icons.text_fields),
                  label: const Text('添加 Markdown 单元格'),
                ),
                FilledButton.icon(
                  onPressed: !_dirty || _busy ? null : _saveNotebook,
                  icon: const Icon(Icons.save_outlined),
                  label: const Text('保存新版本'),
                ),
                if (_dirty)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 12),
                    child: Text('有未保存的修改；保存后才能运行。'),
                  ),
              ],
            ),
          if (_latestExecution != null) _executionNotice(context, _latestExecution!),
          _sectionTitle(context, '版本历史'),
          if (_versions.isEmpty)
            const Text('还没有历史版本。')
          else
            for (final version in _versions)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  'v${_int(version['version_no'])} · ${_int(version['cell_count'])} 个单元格',
                ),
                subtitle: Text(formatTime(dateOf(version['created_at']))),
                trailing: TextButton(
                  onPressed: () => _viewVersion(_int(version['version_no'])),
                  child: Text('查看 v${_int(version['version_no'])}'),
                ),
              ),
          if (_versionSnapshot != null) ...[
            _sectionTitle(
              context,
              '版本 v${_int(_versionSnapshot!['version_no'])}（只读）',
            ),
            for (final cell in _maps(_versionSnapshot!['cells']))
              Card(
                margin: const EdgeInsets.only(bottom: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${_text(cell['type']) == 'code' ? '代码' : 'Markdown'} '
                        '${_int(cell['index']) + 1}',
                        style: theme.textTheme.bodySmall,
                      ),
                      const SizedBox(height: 4),
                      SelectableText(
                        _text(cell['content']),
                        style: const TextStyle(
                          fontFamily: 'monospace',
                          fontSize: 12,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => setState(() => _versionSnapshot = null),
                child: const Text('返回当前版本'),
              ),
            ),
          ],
        ],
        const Divider(height: 32),
        _GpuPanel(
          projectId: widget.projectId,
          canWrite: widget.canWrite,
        ),
      ],
    );
  }

  Widget _cellCard(BuildContext context, int index) {
    final cell = _cells[index];
    final savedId = cell.key.startsWith('draft-') ? null : cell.key;
    Map<String, dynamic>? execution;
    for (final row in _executions) {
      if (_text(row['cell_id']) == savedId) {
        execution = row;
        break;
      }
    }
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.all(10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    cell.type == 'code' ? '代码 ${index + 1}' : 'Markdown ${index + 1}',
                    style: Theme.of(context).textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (widget.canRun && cell.type == 'code')
                  TextButton(
                    onPressed: _busy || _dirty ? null : () => _runCell(cell),
                    child: Text('运行单元格 ${index + 1}'),
                  ),
              ],
            ),
            TextField(
              key: ValueKey('${cell.key}-$index'),
              controller: TextEditingController(text: cell.content),
              onChanged: (value) => cell.content = value,
              enabled: widget.canWrite && !_busy,
              maxLines: cell.type == 'code' ? 6 : 4,
              style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
              decoration: InputDecoration(
                border: const OutlineInputBorder(),
                hintText: cell.type == 'code' ? 'Python 代码' : 'Markdown 文本',
              ),
            ),
            if (execution != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: StatusBadge(
                  label: switch (_text(execution['status'])) {
                    'unavailable' => '未执行',
                    'running' => '运行中',
                    'succeeded' => '运行成功',
                    'failed' => '运行失败',
                    _ => _text(execution['status']),
                  },
                  tone: _evalTone(_text(execution['status'])),
                ),
              ),
            if (widget.canWrite)
              Wrap(
                spacing: 4,
                children: [
                  TextButton(
                    onPressed: index == 0 || _busy
                        ? null
                        : () => setState(() {
                            final moved = _cells.removeAt(index);
                            _cells.insert(index - 1, moved);
                          }),
                    child: const Text('上移'),
                  ),
                  TextButton(
                    onPressed: index == _cells.length - 1 || _busy
                        ? null
                        : () => setState(() {
                            final moved = _cells.removeAt(index);
                            _cells.insert(index + 1, moved);
                          }),
                    child: const Text('下移'),
                  ),
                  TextButton(
                    onPressed: _busy
                        ? null
                        : () => setState(() => _cells.removeAt(index)),
                    child: const Text('删除'),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }

  Widget _executionNotice(BuildContext context, Map<String, dynamic> execution) {
    final status = _text(execution['status']);
    final unavailable = status == 'unavailable' || status == 'failed';
    final message = unavailable
        ? (_text(execution['error_message']).isNotEmpty
              ? _text(execution['error_message'])
              : _text(execution['error_code'], '执行器未返回原因'))
        : _text(execution['output'], 'Runner 未返回文本输出');
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: status == 'failed'
            ? Theme.of(context).colorScheme.errorContainer
            : Theme.of(context).colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label: switch (status) {
                  'unavailable' => '未执行',
                  'running' => '运行中',
                  'succeeded' => '运行成功',
                  'failed' => '运行失败',
                  _ => status,
                },
                tone: _evalTone(status),
              ),
              const Spacer(),
              if (status == 'running')
                TextButton(
                  onPressed: _busy ? null : _refreshExecution,
                  child: const Text('刷新执行状态'),
                ),
            ],
          ),
          const SizedBox(height: 6),
          SelectableText(
            message,
            style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
          ),
          if (_text(execution['runner_job_id']).isNotEmpty)
            Text(
              'job: ${_text(execution['runner_job_id'])}',
              style: const TextStyle(fontFamily: 'monospace', fontSize: 11),
            ),
        ],
      ),
    );
  }
}

class _GpuPanel extends StatefulWidget {
  const _GpuPanel({required this.projectId, required this.canWrite});

  final String projectId;
  final bool canWrite;

  @override
  State<_GpuPanel> createState() => _GpuPanelState();
}

class _GpuPanelState extends State<_GpuPanel> {
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  Object? _actionError;
  List<Map<String, dynamic>> _resources = [];
  List<Map<String, dynamic>> _allocations = [];
  String? _resourceId;

  final _name = TextEditingController();
  final _model = TextEditingController();
  final _memory = TextEditingController(text: '80');
  final _total = TextEditingController(text: '1');
  final _count = TextEditingController(text: '1');
  final _minutes = TextEditingController(text: '60');
  final _purpose = TextEditingController();

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _name.dispose();
    _model.dispose();
    _memory.dispose();
    _total.dispose();
    _count.dispose();
    _minutes.dispose();
    _purpose.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final resources = _maps(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/gpu-resources'),
        ),
      );
      if (!mounted) return;
      final allocations = _maps(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/gpu-allocations?limit=20'),
        ),
      );
      if (!mounted) return;
      setState(() {
        _resources = resources;
        _allocations = allocations;
        if (_resourceId == null && resources.isNotEmpty) {
          _resourceId = _text(resources.first['id']);
        }
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _act(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      await action();
      if (!mounted) return;
      await _load();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createResource() async {
    final name = _name.text.trim();
    final model = _model.text.trim();
    final memory = int.tryParse(_memory.text.trim());
    final total = int.tryParse(_total.text.trim());
    if (name.isEmpty || name.length > 100) {
      setState(() => _actionError = '资源名称需要 1–100 个字符');
      return;
    }
    if (model.isEmpty || model.length > 100) {
      setState(() => _actionError = 'GPU 型号需要 1–100 个字符');
      return;
    }
    if (memory == null || memory < 1 || memory > 1024) {
      setState(() => _actionError = '显存必须在 1–1024 GiB 之间');
      return;
    }
    if (total == null || total < 1 || total > 64) {
      setState(() => _actionError = '总卡数必须在 1–64 之间');
      return;
    }
    await _act(() async {
      await _api.post(
        '/projects/${widget.projectId}/gpu-resources',
        body: {
          'name': name,
          'gpu_model': model,
          'memory_gb': memory,
          'total_count': total,
        },
      );
      if (!mounted) return;
      _name.clear();
      _model.clear();
      showSuccessSnack(context, '已登记 GPU 资源');
    });
  }

  Future<void> _requestAllocation() async {
    final id = _resourceId;
    final count = int.tryParse(_count.text.trim());
    final minutes = int.tryParse(_minutes.text.trim());
    if (id == null || id.isEmpty) {
      setState(() => _actionError = '请选择 GPU 资源');
      return;
    }
    if (count == null || count < 1 || count > 64) {
      setState(() => _actionError = '申请卡数必须在 1–64 之间');
      return;
    }
    if (minutes == null || minutes < 1 || minutes > 1440) {
      setState(() => _actionError = '时长必须在 1–1440 分钟之间');
      return;
    }
    await _act(() async {
      await _api.post(
        '/projects/${widget.projectId}/gpu-allocations',
        body: {
          'resource_id': id,
          'gpu_count': count,
          'duration_minutes': minutes,
          'purpose': _purpose.text.trim(),
        },
      );
      if (!mounted) return;
      _purpose.clear();
      showSuccessSnack(context, '已提交 GPU 分配请求');
    });
  }

  Future<void> _cancel(Map<String, dynamic> row) async {
    final confirmed = await confirmAction(
      context,
      title: '取消 GPU 分配',
      message: '取消这条 GPU 分配请求？',
      confirmLabel: '取消分配',
      destructive: true,
    );
    if (!confirmed) return;
    await _act(() async {
      await _api.post(
        '/projects/${widget.projectId}/gpu-allocations/${_text(row['id'])}/cancel',
      );
      if (mounted) showSuccessSnack(context, '已取消分配');
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _sectionTitle(context, 'GPU 资源', hint: '容量、排队与拒绝规则按项目记录'),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        if (_resources.isEmpty && !_loading && _error == null)
          const Text('还没有登记 GPU 资源。')
        else
          for (final resource in _resources)
            Card(
              margin: const EdgeInsets.only(bottom: 8),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            _text(resource['name'], 'GPU 资源'),
                            style: theme.textTheme.titleSmall?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        StatusBadge(
                          label: _text(resource['status']) == 'active'
                              ? '可用'
                              : '已禁用',
                          tone: _text(resource['status']) == 'active'
                              ? BadgeTone.success
                              : BadgeTone.warning,
                        ),
                      ],
                    ),
                    Text(
                      '${_text(resource['gpu_model'])} · ${_int(resource['memory_gb'])} GiB · '
                      '共 ${_int(resource['total_count'])} 张',
                      style: theme.textTheme.bodySmall,
                    ),
                    Text(
                      '可用 ${_int(resource['available'])} 张 · '
                      '已分配 ${_int(resource['active_grants'])} 张 · '
                      '排队 ${_int(resource['queued_requests'])} 个',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
            ),
        if (widget.canWrite) ...[
          const SizedBox(height: 8),
          TextField(
            controller: _name,
            maxLength: 100,
            enabled: !_busy,
            decoration: const InputDecoration(
              labelText: '资源名称',
              border: OutlineInputBorder(),
            ),
          ),
          TextField(
            controller: _model,
            maxLength: 100,
            enabled: !_busy,
            decoration: const InputDecoration(
              labelText: 'GPU 型号',
              border: OutlineInputBorder(),
            ),
          ),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _memory,
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '显存（GiB）',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: TextField(
                  controller: _total,
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '总卡数',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              onPressed: _busy ? null : _createResource,
              child: const Text('登记 GPU 资源'),
            ),
          ),
          const SizedBox(height: 12),
          DropdownButtonFormField<String>(
            initialValue: _resourceId,
            decoration: const InputDecoration(
              labelText: '选择资源',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final resource in _resources)
                DropdownMenuItem(
                  value: _text(resource['id']),
                  child: Text(
                    '${_text(resource['name'])}（可用 ${_int(resource['available'])} 张）',
                  ),
                ),
            ],
            onChanged: _busy ? null : (value) => setState(() => _resourceId = value),
          ),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _count,
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '申请卡数',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: TextField(
                  controller: _minutes,
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '时长（分钟）',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
            ],
          ),
          TextField(
            controller: _purpose,
            maxLength: 200,
            enabled: !_busy,
            decoration: const InputDecoration(
              labelText: '用途（可选）',
              border: OutlineInputBorder(),
            ),
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              onPressed: _busy || _resourceId == null ? null : _requestAllocation,
              child: const Text('申请 GPU'),
            ),
          ),
        ],
        if (_actionError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _errorBox(context, _actionError!),
          ),
        const SizedBox(height: 8),
        Text('分配记录', style: theme.textTheme.titleSmall),
        if (_allocations.isEmpty)
          const Text('还没有 GPU 分配请求。')
        else
          for (final row in _allocations)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${_text(row['resource_name'])} · ${_int(row['gpu_count'])} 张 · '
                '${_int(row['duration_minutes'])} 分钟',
              ),
              subtitle: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (_text(row['purpose']).isNotEmpty) Text(_text(row['purpose'])),
                  if (_text(row['reason']).isNotEmpty)
                    Text('原因：${_text(row['reason'])}'),
                  if (_text(row['expires_at']).isNotEmpty)
                    Text('到期 ${formatTime(dateOf(row['expires_at']))}'),
                ],
              ),
              isThreeLine: true,
              trailing: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  StatusBadge(
                    label: switch (_text(row['status'])) {
                      'queued' => '排队中',
                      'granted' => '已分配',
                      'denied' => '已拒绝',
                      'cancelled' => '已取消',
                      'expired' => '已过期',
                      _ => _text(row['status']),
                    },
                    tone: switch (_text(row['status'])) {
                      'granted' => BadgeTone.success,
                      'denied' => BadgeTone.danger,
                      'queued' => BadgeTone.info,
                      _ => BadgeTone.warning,
                    },
                  ),
                  if (widget.canWrite &&
                      (_text(row['status']) == 'queued' ||
                          _text(row['status']) == 'granted'))
                    TextButton(
                      onPressed: _busy ? null : () => _cancel(row),
                      child: const Text('取消'),
                    ),
                ],
              ),
            ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// AutoML / hyper-parameter search

class _SpaceRowCtl {
  _SpaceRowCtl({
    String name = '',
    String low = '',
    String high = '',
    String step = '',
    String values = '',
  }) : nameCtl = TextEditingController(text: name),
       lowCtl = TextEditingController(text: low),
       highCtl = TextEditingController(text: high),
       stepCtl = TextEditingController(text: step),
       valuesCtl = TextEditingController(text: values);

  String kind = 'numeric';
  final TextEditingController nameCtl;
  final TextEditingController lowCtl;
  final TextEditingController highCtl;
  final TextEditingController stepCtl;
  final TextEditingController valuesCtl;

  void dispose() {
    nameCtl.dispose();
    lowCtl.dispose();
    highCtl.dispose();
    stepCtl.dispose();
    valuesCtl.dispose();
  }
}

class _ObjRowCtl {
  _ObjRowCtl({
    String name = '',
    String metric = '',
    String unit = '',
  }) : nameCtl = TextEditingController(text: name),
       metricCtl = TextEditingController(text: metric),
       unitCtl = TextEditingController(text: unit);

  final TextEditingController nameCtl;
  final TextEditingController metricCtl;
  final TextEditingController unitCtl;
  String direction = 'maximize';

  void dispose() {
    nameCtl.dispose();
    metricCtl.dispose();
    unitCtl.dispose();
  }
}

class _ParetoPoint {
  const _ParetoPoint(this.x, this.y, {required this.front});

  final double x;
  final double y;
  final bool front;
}

class _ParetoChart extends StatelessWidget {
  const _ParetoChart({
    required this.objectives,
    required this.trials,
    required this.frontNumbers,
    required this.bestNumber,
  });

  final List<Map<String, dynamic>> objectives;
  final List<Map<String, dynamic>> trials;
  final List<int> frontNumbers;
  final int? bestNumber;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (objectives.length < 2) {
      return const Text('单目标研究不绘制 Pareto 图；按目标方向取最优已测试验。');
    }
    final first = _text(objectives[0]['name']);
    final second = _text(objectives[1]['name']);
    final front = frontNumbers.toSet();
    final points = <_ParetoPoint>[];
    for (final trial in trials) {
      if (_text(trial['status']) != 'completed') continue;
      final readings = _map(trial['readings']);
      final x = double.tryParse('${readings[first] ?? ''}');
      final y = double.tryParse('${readings[second] ?? ''}');
      if (x == null || y == null) continue;
      points.add(
        _ParetoPoint(
          x,
          y,
          front: front.contains(_int(trial['number'])),
        ),
      );
    }
    if (points.isEmpty) {
      return const Text('还没有带完整目标读数的已完成试验。');
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          height: 260,
          width: double.infinity,
          child: CustomPaint(
            painter: _ParetoPainter(
              points: points,
              xLabel: first,
              yLabel: second,
              gridColor: theme.colorScheme.outlineVariant,
              frontColor: theme.colorScheme.primary,
              otherColor: theme.colorScheme.outline,
              textColor: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ),
        const SizedBox(height: 6),
        Text(
          '前沿试验：${frontNumbers.isEmpty ? '无' : frontNumbers.join('、')}；'
          '最优试验：${bestNumber ?? '无'}',
          style: theme.textTheme.bodySmall,
        ),
      ],
    );
  }
}

class _ParetoPainter extends CustomPainter {
  _ParetoPainter({
    required this.points,
    required this.xLabel,
    required this.yLabel,
    required this.gridColor,
    required this.frontColor,
    required this.otherColor,
    required this.textColor,
  });

  final List<_ParetoPoint> points;
  final String xLabel;
  final String yLabel;
  final Color gridColor;
  final Color frontColor;
  final Color otherColor;
  final Color textColor;

  @override
  void paint(Canvas canvas, Size size) {
    if (points.isEmpty) return;
    const pad = 34.0;
    var minX = points.first.x;
    var maxX = points.first.x;
    var minY = points.first.y;
    var maxY = points.first.y;
    for (final point in points) {
      minX = math.min(minX, point.x);
      maxX = math.max(maxX, point.x);
      minY = math.min(minY, point.y);
      maxY = math.max(maxY, point.y);
    }
    final spanX = maxX - minX;
    final spanY = maxY - minY;
    minX -= spanX == 0 ? 1 : spanX * 0.08;
    maxX += spanX == 0 ? 1 : spanX * 0.08;
    minY -= spanY == 0 ? 1 : spanY * 0.08;
    maxY += spanY == 0 ? 1 : spanY * 0.08;
    final width = size.width - pad - 8;
    final height = size.height - pad - 18;
    final grid = Paint()
      ..color = gridColor
      ..strokeWidth = 1;
    for (var index = 0; index <= 4; index++) {
      final y = pad + height * index / 4;
      canvas.drawLine(Offset(pad, y), Offset(pad + width, y), grid);
    }
    final axis = Paint()
      ..color = textColor
      ..strokeWidth = 1;
    canvas.drawLine(
      const Offset(pad, 0).translate(0, pad),
      Offset(pad, pad + height),
      axis,
    );
    canvas.drawLine(
      Offset(pad, pad + height),
      Offset(pad + width, pad + height),
      axis,
    );
    Offset mapPoint(_ParetoPoint point) {
      final fx = (point.x - minX) / (maxX - minX);
      final fy = (point.y - minY) / (maxY - minY);
      return Offset(pad + width * fx, pad + height * (1 - fy));
    }

    final line = Paint()
      ..color = textColor.withValues(alpha: 0.35)
      ..strokeWidth = 1;
    final frontPoints = [
      for (final point in points)
        if (point.front) mapPoint(point),
    ]..sort((a, b) => a.dx.compareTo(b.dx));
    for (var index = 1; index < frontPoints.length; index++) {
      canvas.drawLine(frontPoints[index - 1], frontPoints[index], line);
    }
    for (final point in points) {
      final center = mapPoint(point);
      canvas.drawCircle(
        center,
        point.front ? 6 : 4,
        Paint()..color = point.front ? frontColor : otherColor,
      );
    }
    void label(String text, Offset at, {bool center = false}) {
      final painter = TextPainter(
        text: TextSpan(
          text: text,
          style: TextStyle(color: textColor, fontSize: 10),
        ),
        textDirection: TextDirection.ltr,
      )..layout(maxWidth: 180);
      painter.paint(
        canvas,
        center
            ? Offset(at.dx - painter.width / 2, at.dy)
            : at,
      );
    }

    label(xLabel, Offset(pad + width / 2, pad + height + 4), center: true);
    label(yLabel, const Offset(0, 2));
    label(minX.toStringAsFixed(2), Offset(pad, pad + height + 2));
    label(maxX.toStringAsFixed(2), Offset(pad + width - 28, pad + height + 2));
    label(maxY.toStringAsFixed(2), Offset(0, 10));
    label(minY.toStringAsFixed(2), Offset(0, pad + height - 10));
  }

  @override
  bool shouldRepaint(covariant _ParetoPainter oldDelegate) =>
      oldDelegate.points != points ||
      oldDelegate.xLabel != xLabel ||
      oldDelegate.yLabel != yLabel;
}

class _AutomlTab extends StatefulWidget {
  const _AutomlTab({required this.projectId, required this.canWrite});

  final String projectId;
  final bool canWrite;

  @override
  State<_AutomlTab> createState() => _AutomlTabState();
}

class _AutomlTabState extends State<_AutomlTab> {
  bool _loading = true;
  bool _studyLoading = false;
  bool _busy = false;
  Object? _error;
  Object? _studyError;
  Object? _actionError;
  List<Map<String, dynamic>> _studies = [];
  String? _selectedId;
  Map<String, dynamic>? _study;
  Map<String, dynamic>? _analysis;
  Map<String, dynamic>? _automlResult;
  Map<String, dynamic>? _activeResult;

  final _studyName = TextEditingController();
  final _seed = TextEditingController();
  final _maxTrials = TextEditingController();
  final _maxSeconds = TextEditingController();
  final _maxTokens = TextEditingController();
  final _maxGpu = TextEditingController();
  final _activeItems = TextEditingController();
  final _activeLimit = TextEditingController();
  String _engine = 'auto';
  final List<_SpaceRowCtl> _spaceRows = [_SpaceRowCtl()];
  final List<_ObjRowCtl> _objectiveRows = [_ObjRowCtl()];
  Map<String, String> _trialParams = {};
  Map<String, String> _trialReadings = {};
  String _trialStatus = 'completed';
  String _activeStrategy = 'uncertainty';

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _loadStudies();
  }

  @override
  void dispose() {
    _studyName.dispose();
    _seed.dispose();
    _maxTrials.dispose();
    _maxSeconds.dispose();
    _maxTokens.dispose();
    _maxGpu.dispose();
    _activeItems.dispose();
    _activeLimit.dispose();
    for (final row in _spaceRows) {
      row.dispose();
    }
    for (final row in _objectiveRows) {
      row.dispose();
    }
    super.dispose();
  }

  Future<void> _loadStudies() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final payload = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/lab/search-studies'),
        ),
      );
      if (!mounted) return;
      final items = _maps(payload['items']);
      setState(() {
        _studies = items;
        _loading = false;
      });
      if (items.isNotEmpty && _selectedId == null) {
        await _selectStudy(_text(items.first['id']));
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _selectStudy(String id) async {
    if (id.isEmpty) return;
    setState(() {
      _selectedId = id;
      _studyLoading = true;
      _studyError = null;
      _actionError = null;
      _analysis = null;
      _automlResult = null;
      _activeResult = null;
    });
    try {
      final study = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/lab/search-studies/$id'),
        ),
      );
      if (!mounted) return;
      setState(() {
        _study = study;
        _trialParams = {
          for (final spec in _maps(study['space']))
            _text(spec['name']): _text(spec['kind']) == 'numeric'
                ? '${_double(spec['low'])}'
                : (_maps(spec['values']).isEmpty &&
                          jsonList(spec['values']).isEmpty
                      ? ''
                      : '${jsonList(spec['values']).first}'),
        };
        _trialReadings = {
          for (final objective in _maps(study['objectives']))
            _text(objective['name']): '',
        };
        _trialStatus = 'completed';
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _studyError = error);
    } finally {
      if (mounted) setState(() => _studyLoading = false);
    }
  }

  Future<void> _act(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createStudy() async {
    final name = _studyName.text.trim();
    if (name.isEmpty || name.length > 200) {
      setState(() => _actionError = '研究名称需要 1–200 个字符');
      return;
    }
    final seed = _seed.text.trim().isEmpty ? 0 : int.tryParse(_seed.text.trim());
    if (seed == null || seed < 0 || seed > 2147483647) {
      setState(() => _actionError = '随机种子必须是 0–2147483647 的整数');
      return;
    }
    final space = <Map<String, dynamic>>[];
    final names = <String>{};
    for (final row in _spaceRows) {
      final paramName = row.nameCtl.text.trim();
      if (paramName.isEmpty || paramName.length > 80) {
        setState(() => _actionError = '参数名称需要 1–80 个字符');
        return;
      }
      if (!names.add(paramName)) {
        setState(() => _actionError = '参数名称不能重复');
        return;
      }
      if (row.kind == 'numeric') {
        final low = double.tryParse(row.lowCtl.text.trim());
        final high = double.tryParse(row.highCtl.text.trim());
        if (low == null || high == null || low >= high) {
          setState(() => _actionError = '参数 $paramName 的下界必须小于上界');
          return;
        }
        final stepText = row.stepCtl.text.trim();
        double? step;
        if (stepText.isNotEmpty) {
          step = double.tryParse(stepText);
          if (step == null || step <= 0) {
            setState(() => _actionError = '参数 $paramName 的步长必须为正数');
            return;
          }
        }
        space.add({
          'kind': 'numeric',
          'name': paramName,
          'low': low,
          'high': high,
          'step': step,
        });
      } else {
        final values = row.valuesCtl.text
            .split(RegExp(r'[,，]'))
            .map((value) => value.trim())
            .where((value) => value.isNotEmpty)
            .toList();
        if (values.length < 2) {
          setState(() => _actionError = '参数 $paramName 至少需要 2 个候选值');
          return;
        }
        if (values.any((value) => value.length > 80)) {
          setState(() => _actionError = '候选值不能超过 80 个字符');
          return;
        }
        if (values.toSet().length != values.length) {
          setState(() => _actionError = '参数 $paramName 的候选值不能重复');
          return;
        }
        space.add({
          'kind': row.kind,
          'name': paramName,
          'values': values,
        });
      }
    }
    if (space.isEmpty || space.length > 20) {
      setState(() => _actionError = '搜索空间需要 1–20 个参数');
      return;
    }
    final objectives = <Map<String, dynamic>>[];
    final objectiveNames = <String>{};
    for (final row in _objectiveRows) {
      final objName = row.nameCtl.text.trim();
      final metric = row.metricCtl.text.trim();
      final unit = row.unitCtl.text.trim();
      if (objName.isEmpty ||
          objName.length > 80 ||
          metric.isEmpty ||
          metric.length > 80 ||
          unit.length > 40) {
        setState(() => _actionError = '目标名称/指标需要 1–80 个字符，单位最多 40 个字符');
        return;
      }
      if (!objectiveNames.add(objName)) {
        setState(() => _actionError = '目标名称不能重复');
        return;
      }
      objectives.add({
        'name': objName,
        'metric_name': metric,
        'unit': unit,
        'direction': row.direction,
      });
    }
    if (objectives.isEmpty || objectives.length > 4) {
      setState(() => _actionError = '目标需要 1–4 个');
      return;
    }
    final maxTrials = int.tryParse(_maxTrials.text.trim());
    if (maxTrials == null || maxTrials < 1 || maxTrials > 1000) {
      setState(() => _actionError = '最大试验次数必须在 1–1000 之间');
      return;
    }
    final secondsText = _maxSeconds.text.trim();
    final tokensText = _maxTokens.text.trim();
    final gpuText = _maxGpu.text.trim();
    final maxSeconds =
        secondsText.isEmpty ? null : double.tryParse(secondsText);
    final maxTokens = tokensText.isEmpty ? null : int.tryParse(tokensText);
    final maxGpu = gpuText.isEmpty ? null : double.tryParse(gpuText);
    if (secondsText.isNotEmpty &&
        (maxSeconds == null || maxSeconds <= 0 || maxSeconds > 31536000)) {
      setState(() => _actionError = '最大运行时长必须为正数且不超过 31536000 秒');
      return;
    }
    if (tokensText.isNotEmpty &&
        (maxTokens == null || maxTokens <= 0 || maxTokens > 1000000000000)) {
      setState(() => _actionError = '最大 Token 必须为正整数');
      return;
    }
    if (gpuText.isNotEmpty &&
        (maxGpu == null || maxGpu <= 0 || maxGpu > 1000000000)) {
      setState(() => _actionError = '最大 GPU 秒必须为正数');
      return;
    }
    await _act(() async {
      final created = _map(
        await _api.post(
          '/projects/${widget.projectId}/lab/search-studies',
          body: {
            'name': name,
            'seed': seed,
            'engine': _engine,
            'space': space,
            'objectives': objectives,
            'budget': {
              'max_trials': maxTrials,
              'max_seconds': maxSeconds,
              'max_tokens': maxTokens,
              'max_gpu_seconds': maxGpu,
            },
          },
        ),
      );
      if (!mounted) return;
      _studyName.clear();
      setState(() => _study = created);
      await _loadStudies();
      if (!mounted) return;
      await _selectStudy(_text(created['id']));
      if (mounted) showSuccessSnack(context, '已创建搜索研究');
    });
  }

  Future<void> _recordTrial() async {
    final study = _study;
    if (study == null) return;
    final params = <String, dynamic>{};
    for (final spec in _maps(study['space'])) {
      final name = _text(spec['name']);
      final raw = _trialParams[name] ?? '';
      if (_text(spec['kind']) == 'numeric') {
        final value = double.tryParse(raw.trim());
        if (value == null) {
          setState(() => _actionError = '参数 $name 需要数字');
          return;
        }
        params[name] = value;
      } else {
        if (raw.trim().isEmpty) {
          setState(() => _actionError = '参数 $name 需要选择一个值');
          return;
        }
        params[name] = raw.trim();
      }
    }
    final readings = <String, dynamic>{};
    if (_trialStatus == 'completed') {
      for (final objective in _maps(study['objectives'])) {
        final name = _text(objective['name']);
        final value = double.tryParse((_trialReadings[name] ?? '').trim());
        if (value == null) {
          setState(() => _actionError = '目标 $name 需要数字读数');
          return;
        }
        readings[name] = value;
      }
    }
    final seconds = double.tryParse(
      (_trialParams['__seconds'] ?? '').trim(),
    );
    final tokens = int.tryParse((_trialParams['__tokens'] ?? '').trim());
    final gpu = double.tryParse((_trialParams['__gpu'] ?? '').trim());
    if (seconds == null || seconds < 0) {
      setState(() => _actionError = '运行时长必须是非负数');
      return;
    }
    if (tokens == null || tokens < 0) {
      setState(() => _actionError = 'Token 必须是非负整数');
      return;
    }
    if (gpu == null || gpu < 0) {
      setState(() => _actionError = 'GPU 秒必须是非负数');
      return;
    }
    await _act(() async {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/lab/search-studies/${_text(study['id'])}/trials',
          body: {
            'evaluations': [
              {
                'params': params,
                'readings': readings,
                'status': _trialStatus,
                'failure_reason':
                    _trialStatus == 'failed'
                        ? (_trialParams['__failure'] ?? '')
                        : '',
                'duration_seconds': seconds,
                'tokens': tokens,
                'gpu_seconds': gpu,
              },
            ],
          },
        ),
      );
      if (!mounted) return;
      setState(() => _analysis = _map(result['analysis']));
      await _selectStudy(_text(study['id']));
      if (!mounted) return;
      setState(() => _analysis = _map(result['analysis']));
      showSuccessSnack(context, '已登记试验');
    });
  }

  Future<void> _generateCandidates() async {
    final study = _study;
    if (study == null) return;
    await _act(() async {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/lab/search-studies/${_text(study['id'])}/automl/candidates',
          body: const {'max_candidates': 5},
        ),
      );
      if (mounted) setState(() => _automlResult = result);
    });
  }

  Future<void> _generateQueue() async {
    final study = _study;
    if (study == null) return;
    final items = <Map<String, dynamic>>[];
    for (final line in _activeItems.text.split('\n')) {
      final trimmed = line.trim();
      if (trimmed.isEmpty) continue;
      final parts = trimmed.split(',');
      if (parts.length < 2) {
        setState(() => _actionError = '每行格式：key,不确定性(0–1),标签1|标签2');
        return;
      }
      final key = parts[0].trim();
      final uncertainty = double.tryParse(parts[1].trim());
      if (key.isEmpty || key.length > 120) {
        setState(() => _actionError = '条目 key 需要 1–120 个字符');
        return;
      }
      if (uncertainty == null || uncertainty < 0 || uncertainty > 1) {
        setState(() => _actionError = '不确定性必须在 0–1 之间');
        return;
      }
      final tags = parts
          .sublist(2)
          .join(',')
          .split('|')
          .map((tag) => tag.trim())
          .where((tag) => tag.isNotEmpty)
          .toList();
      if (tags.any((tag) => tag.length > 40) || tags.length > 10) {
        setState(() => _actionError = '标签最多 10 个且每个不超过 40 个字符');
        return;
      }
      items.add({'key': key, 'uncertainty': uncertainty, 'tags': tags});
    }
    if (items.isEmpty || items.length > 200) {
      setState(() => _actionError = '需要 1–200 个未标注条目');
      return;
    }
    final limit = int.tryParse(_activeLimit.text.trim());
    if (limit == null || limit < 1 || limit > 50) {
      setState(() => _actionError = '选择数量必须在 1–50 之间');
      return;
    }
    await _act(() async {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/lab/search-studies/${_text(study['id'])}/active-learning/queue',
          body: {
            'strategy': _activeStrategy,
            'items': items,
            'limit': limit,
          },
        ),
      );
      if (mounted) setState(() => _activeResult = result);
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final study = _study;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          'AutoML 与超参搜索',
          hint: 'LAB-14 / 15 / 16 / 17：只登记真实试验读数，服务端不训练模型。',
        ),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        if (_studies.isEmpty && !_loading && _error == null)
          const EmptyView(
            message: '还没有搜索研究。',
            icon: Icons.tune_outlined,
          )
        else
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (final item in _studies)
                ChoiceChip(
                  label: Text('${_text(item['name'], '研究')} · ${_int(item['trial_count'])} 条试验'),
                  selected: _selectedId == _text(item['id']),
                  onSelected: (_) => _selectStudy(_text(item['id'])),
                ),
            ],
          ),
        if (widget.canWrite) ...[
          const SizedBox(height: 8),
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const Text('新建搜索研究'),
            childrenPadding: const EdgeInsets.only(bottom: 8),
            children: [
              TextField(
                controller: _studyName,
                maxLength: 200,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '研究名称（必填）',
                  border: OutlineInputBorder(),
                ),
              ),
              TextField(
                controller: _seed,
                keyboardType: TextInputType.number,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '随机种子（0–2147483647）',
                  border: OutlineInputBorder(),
                ),
              ),
              DropdownButtonFormField<String>(
                initialValue: _engine,
                decoration: const InputDecoration(
                  labelText: '搜索引擎',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'auto', child: Text('自动（有 Optuna 时使用）')),
                  DropdownMenuItem(value: 'fallback', child: Text('确定性回退')),
                ],
                onChanged: _busy ? null : (value) => setState(() => _engine = value ?? 'auto'),
              ),
              _sectionTitle(context, '搜索空间（最多 20 个参数）'),
              for (var index = 0; index < _spaceRows.length; index++)
                _spaceRowEditor(context, index),
              TextButton.icon(
                onPressed: _spaceRows.length >= 20 || _busy
                    ? null
                    : () => setState(() => _spaceRows.add(_SpaceRowCtl())),
                icon: const Icon(Icons.add),
                label: const Text('添加参数'),
              ),
              _sectionTitle(context, '目标（最多 4 个）'),
              for (var index = 0; index < _objectiveRows.length; index++)
                _objectiveRowEditor(context, index),
              TextButton.icon(
                onPressed: _objectiveRows.length >= 4 || _busy
                    ? null
                    : () => setState(() => _objectiveRows.add(_ObjRowCtl())),
                icon: const Icon(Icons.add),
                label: const Text('添加目标'),
              ),
              _sectionTitle(context, '预算上限'),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _maxTrials,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '最大试验次数',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: TextField(
                      controller: _maxSeconds,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '最大运行时长（秒）',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              ),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _maxTokens,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '最大 Token',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: TextField(
                      controller: _maxGpu,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '最大 GPU 秒',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton(
                  onPressed: _busy ? null : _createStudy,
                  child: const Text('创建搜索研究'),
                ),
              ),
            ],
          ),
        ],
        if (_actionError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _errorBox(context, _actionError!),
          ),
        if (_studyLoading) _busyLine(context),
        if (_studyError != null) _errorBox(context, _studyError!),
        if (study != null && !_studyLoading) ...[
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: Text(
                  _text(study['name'], '搜索研究'),
                  style: theme.textTheme.titleLarge?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              StatusBadge(
                label: _text(study['engine']) == 'optuna'
                    ? 'Optuna（TPE / NSGA-II）'
                    : '确定性回退（网格）',
                tone: BadgeTone.info,
              ),
            ],
          ),
          Text(
            '状态 ${_statusLabel(_text(study['status']))} · 种子 ${_int(study['seed'])} · '
            '创建于 ${formatTime(dateOf(study['created_at']))}',
            style: theme.textTheme.bodySmall,
          ),
          _sectionTitle(context, '搜索空间'),
          for (final spec in _maps(study['space']))
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_text(spec['name'])),
              subtitle: Text(
                _text(spec['kind']) == 'numeric'
                    ? '数值：[${_text(spec['low'])}, ${_text(spec['high'])}]'
                          '${spec['step'] == null ? '' : '，步长 ${_text(spec['step'])}'}'
                    : '${_text(spec['kind'])}：${jsonList(spec['values']).join('、')}',
              ),
              trailing: StatusBadge(
                label: switch (_text(spec['kind'])) {
                  'numeric' => '数值',
                  'enum' => '枚举',
                  _ => '分类',
                },
              ),
            ),
          _sectionTitle(context, '目标'),
          for (final objective in _maps(study['objectives']))
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_text(objective['name'])),
              subtitle: Text(
                '${_text(objective['direction']) == 'minimize' ? '最小化' : '最大化'} · '
                '读取指标 ${_text(objective['metric_name'])}'
                '${_text(objective['unit']).isEmpty ? '' : '（${_text(objective['unit'])}）'}',
              ),
            ),
          _sectionTitle(context, '预算与预警'),
          _budgetTable(context, study),
          _sectionTitle(context, 'Pareto 前沿'),
          _ParetoChart(
            objectives: _maps(study['objectives']),
            trials: _maps(study['trials']),
            frontNumbers: [
              for (final value in jsonList(study['pareto_trial_numbers']))
                _int(value),
            ],
            bestNumber: study['best_trial_number'] == null
                ? null
                : _int(study['best_trial_number']),
          ),
          if (_analysis != null)
            Container(
              margin: const EdgeInsets.only(top: 8),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(8),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '本轮分析：${_text(_analysis!['engine']) == 'optuna' ? 'Optuna' : '确定性回退'}',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  Text('采样器：${_text(_analysis!['sampler'])}；已评估 ${_int(_analysis!['evaluated_trials'])} 条。'),
                  Text(
                    '建议下一组参数：${_map(_analysis!['suggested_params']).isEmpty ? '无（网格已全部登记）' : _pairs(_map(_analysis!['suggested_params']))}',
                  ),
                  if (_text(_analysis!['fallback_reason']).isNotEmpty)
                    Text('回退原因：${_text(_analysis!['fallback_reason'])}'),
                ],
              ),
            ),
          _sectionTitle(context, '试验记录'),
          if (_maps(study['trials']).isEmpty)
            const EmptyView(message: '还没有登记已测试验。', icon: Icons.table_rows_outlined)
          else
            for (final trial in _maps(study['trials']))
              Card(
                margin: const EdgeInsets.only(bottom: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '试验 ${_int(trial['number'])}',
                              style: const TextStyle(fontWeight: FontWeight.w700),
                            ),
                          ),
                          StatusBadge(
                            label: _text(trial['status']) == 'completed' ? '完成' : '失败',
                            tone: _text(trial['status']) == 'completed'
                                ? BadgeTone.success
                                : BadgeTone.danger,
                          ),
                        ],
                      ),
                      Text('参数：${_pairs(_map(trial['params']))}'),
                      Text(
                        '读数：${_map(trial['readings']).isEmpty ? '—' : _pairs(_map(trial['readings']))}',
                      ),
                      Text(
                        '来源 ${_text(trial['source']) == 'experiment_run' ? '实验运行' : '请求读数'}'
                        '${_text(trial['run_id']).isEmpty ? '' : '（${_text(trial['run_id']).substring(0, math.min(8, _text(trial['run_id']).length))}）'} · '
                        '时长 ${_double(trial['duration_seconds'])} 秒 · Token ${_int(trial['tokens'])} · '
                        'GPU ${_double(trial['gpu_seconds'])} 秒 · '
                        '${formatTime(dateOf(trial['created_at']))}',
                        style: theme.textTheme.bodySmall,
                      ),
                      if (_text(trial['failure_reason']).isNotEmpty)
                        Text(
                          '失败原因：${_text(trial['failure_reason'])}',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.error,
                          ),
                        ),
                    ],
                  ),
                ),
              ),
          if (widget.canWrite) _trialForm(context, study),
          if (widget.canWrite) ...[
            _sectionTitle(context, 'AutoML 候选配置'),
            const Text('按固定优先级生成候选，只组装配置，不训练、不评测，也不生成指标。'),
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton(
                onPressed: _busy ? null : _generateCandidates,
                child: const Text('生成候选配置'),
              ),
            ),
            if (_automlResult != null) ...[
              Text(
                '选择规则：${_text(_automlResult!['selection_rule'])}。'
                '已训练：${_bool(_automlResult!['training_started']) ? '是' : '否'}。',
                style: theme.textTheme.bodySmall,
              ),
              for (final candidate in _maps(_automlResult!['candidates']))
                Card(
                  margin: const EdgeInsets.only(bottom: 6),
                  child: Padding(
                    padding: const EdgeInsets.all(10),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${_int(candidate['rank'])}. ${_text(candidate['display_name'])}（${_text(candidate['algorithm'])}）',
                          style: const TextStyle(fontWeight: FontWeight.w700),
                        ),
                        Text('参数：${_pairs(_map(candidate['params']))}'),
                        Text(
                          '流水线：${_maps(candidate['pipeline']).map((step) => '${_text(step['name'])}：${_bool(step['executed']) ? '已执行' : '未执行'}').join('；')}',
                          style: theme.textTheme.bodySmall,
                        ),
                      ],
                    ),
                  ),
                ),
              Text(
                _text(_automlResult!['note']),
                style: theme.textTheme.bodySmall,
              ),
            ],
            _sectionTitle(context, '主动学习队列'),
            const Text('每行一个未标注条目：key,不确定性(0–1),标签1|标签2。只按启发式排序和打标签，不训练模型。'),
            DropdownButtonFormField<String>(
              initialValue: _activeStrategy,
              decoration: const InputDecoration(
                labelText: '采样策略',
                border: OutlineInputBorder(),
              ),
              items: const [
                DropdownMenuItem(value: 'uncertainty', child: Text('不确定性')),
                DropdownMenuItem(value: 'coverage', child: Text('覆盖度')),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() => _activeStrategy = value ?? 'uncertainty'),
            ),
            TextField(
              controller: _activeLimit,
              keyboardType: TextInputType.number,
              enabled: !_busy,
              decoration: const InputDecoration(
                labelText: '选择数量（1–50）',
                border: OutlineInputBorder(),
              ),
            ),
            TextField(
              controller: _activeItems,
              maxLines: 4,
              enabled: !_busy,
              decoration: const InputDecoration(
                labelText: '未标注条目',
                border: OutlineInputBorder(),
              ),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton(
                onPressed: _busy ? null : _generateQueue,
                child: const Text('生成队列'),
              ),
            ),
            if (_activeResult != null) ...[
              Text(
                '规则：${_text(_activeResult!['rule'])}。'
                '模型训练：${_bool(_activeResult!['model_training']) ? '有' : '无'}。',
                style: theme.textTheme.bodySmall,
              ),
              if (_maps(_activeResult!['selected']).isEmpty)
                const Text('没有可选择的条目。')
              else
                for (final item in _maps(_activeResult!['selected']))
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text('${_int(item['rank'])}. ${_text(item['key'])}'),
                    subtitle: Text(
                      '不确定性 ${_double(item['uncertainty'])} · '
                      '标签 ${jsonList(item['tags']).isEmpty ? '—' : jsonList(item['tags']).join('、')}\n'
                      '启发式标签 ${_text(item['heuristic_label'])}（启发式，非真实类别）',
                    ),
                    isThreeLine: true,
                  ),
              Text(_text(_activeResult!['note']), style: theme.textTheme.bodySmall),
            ],
          ],
          Text(_text(study['note']), style: theme.textTheme.bodySmall),
        ],
      ],
    );
  }

  Widget _spaceRowEditor(BuildContext context, int index) {
    final row = _spaceRows[index];
    return Card(
      margin: const EdgeInsets.only(bottom: 6),
      child: Padding(
        padding: const EdgeInsets.all(8),
        child: Column(
          children: [
            Row(
              children: [
                Expanded(
                  child: DropdownButtonFormField<String>(
                    initialValue: row.kind,
                    decoration: const InputDecoration(
                      labelText: '类型',
                      border: OutlineInputBorder(),
                    ),
                    items: const [
                      DropdownMenuItem(value: 'numeric', child: Text('数值')),
                      DropdownMenuItem(value: 'enum', child: Text('枚举')),
                      DropdownMenuItem(value: 'categorical', child: Text('分类')),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => row.kind = value ?? 'numeric'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: TextField(
                    controller: row.nameCtl,
                    maxLength: 80,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '参数名称',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
              ],
            ),
            if (row.kind == 'numeric')
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: row.lowCtl,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '下界',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: TextField(
                      controller: row.highCtl,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '上界',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: TextField(
                      controller: row.stepCtl,
                      keyboardType: TextInputType.number,
                      enabled: !_busy,
                      decoration: const InputDecoration(
                        labelText: '步长',
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              )
            else
              TextField(
                controller: row.valuesCtl,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '候选值（逗号分隔）',
                  border: OutlineInputBorder(),
                ),
              ),
            if (_spaceRows.length > 1)
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(
                  onPressed: _busy
                      ? null
                      : () => setState(() {
                          _spaceRows.removeAt(index).dispose();
                        }),
                  child: const Text('删除'),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _objectiveRowEditor(BuildContext context, int index) {
    final row = _objectiveRows[index];
    return Card(
      margin: const EdgeInsets.only(bottom: 6),
      child: Padding(
        padding: const EdgeInsets.all(8),
        child: Column(
          children: [
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: row.nameCtl,
                    maxLength: 80,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '目标名称',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: TextField(
                    controller: row.metricCtl,
                    maxLength: 80,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '指标名称',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
              ],
            ),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: row.unitCtl,
                    maxLength: 40,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '单位',
                      border: OutlineInputBorder(),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: DropdownButtonFormField<String>(
                    initialValue: row.direction,
                    decoration: const InputDecoration(
                      labelText: '方向',
                      border: OutlineInputBorder(),
                    ),
                    items: const [
                      DropdownMenuItem(value: 'maximize', child: Text('最大化')),
                      DropdownMenuItem(value: 'minimize', child: Text('最小化')),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => row.direction = value ?? 'maximize'),
                  ),
                ),
              ],
            ),
            if (_objectiveRows.length > 1)
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(
                  onPressed: _busy
                      ? null
                      : () => setState(() {
                          _objectiveRows.removeAt(index).dispose();
                        }),
                  child: const Text('删除'),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _budgetTable(BuildContext context, Map<String, dynamic> study) {
    final budget = _map(study['budget']);
    final used = _map(budget['used']);
    final ratios = _map(budget['ratios']);
    const labels = {
      'trials': '试验次数',
      'seconds': '运行时长（秒）',
      'tokens': 'Token',
      'gpu_seconds': 'GPU 秒',
    };
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final entry in labels.entries)
          ListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: Text(entry.value),
            subtitle: Text(
              '已用 ${_double(used[entry.key])} / '
              '${budget[switch (entry.key) {
                'trials' => 'max_trials',
                'seconds' => 'max_seconds',
                'tokens' => 'max_tokens',
                _ => 'max_gpu_seconds',
              }] ?? '未设上限'} · '
              '使用率 ${_percent(ratios[entry.key])}',
            ),
          ),
        if (_maps(study['alerts']).isEmpty)
          const Text('尚未触发预警阈值。')
        else
          for (final alert in _maps(study['alerts']))
            ListTile(
              contentPadding: EdgeInsets.zero,
              leading: StatusBadge(
                label: _text(alert['severity']) == 'critical' ? '已达上限' : '预警',
                tone: _text(alert['severity']) == 'critical'
                    ? BadgeTone.danger
                    : BadgeTone.warning,
              ),
              title: Text(_text(alert['message'])),
              subtitle: Text(
                '${_text(alert['resource'])}：${_double(alert['measured'])} / '
                '${_double(alert['limit_value'])}（${_percent(alert['ratio'])}），'
                '阈值 ${_percent(alert['threshold'])}',
              ),
            ),
      ],
    );
  }

  Widget _trialForm(BuildContext context, Map<String, dynamic> study) {
    final theme = Theme.of(context);
    return Card(
      margin: const EdgeInsets.only(top: 8),
      child: Padding(
        padding: const EdgeInsets.all(10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '登记已测试验',
              style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
            ),
            for (final spec in _maps(study['space']))
              if (_text(spec['kind']) == 'numeric')
                TextFormField(
                  key: ValueKey('param-${_text(study['id'])}-${_text(spec['name'])}'),
                  initialValue: _trialParams[_text(spec['name'])],
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: InputDecoration(
                    labelText: '参数 ${_text(spec['name'])}',
                    border: const OutlineInputBorder(),
                  ),
                  onChanged: (value) => _trialParams[_text(spec['name'])] = value,
                )
              else
                DropdownButtonFormField<String>(
                  key: ValueKey('param-${_text(study['id'])}-${_text(spec['name'])}'),
                  initialValue: _trialParams[_text(spec['name'])],
                  decoration: InputDecoration(
                    labelText: '参数 ${_text(spec['name'])}',
                    border: const OutlineInputBorder(),
                  ),
                  items: [
                    for (final value in jsonList(spec['values']))
                      DropdownMenuItem(value: '$value', child: Text('$value')),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => _trialParams[_text(spec['name'])] = value ?? '',
                ),
            DropdownButtonFormField<String>(
              initialValue: _trialStatus,
              decoration: const InputDecoration(
                labelText: '试验状态',
                border: OutlineInputBorder(),
              ),
              items: const [
                DropdownMenuItem(value: 'completed', child: Text('完成')),
                DropdownMenuItem(value: 'failed', child: Text('失败')),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() => _trialStatus = value ?? 'completed'),
            ),
            if (_trialStatus == 'completed')
              for (final objective in _maps(study['objectives']))
                TextFormField(
                  key: ValueKey(
                    'read-${_text(study['id'])}-${_text(objective['name'])}',
                  ),
                  initialValue: _trialReadings[_text(objective['name'])],
                  keyboardType: TextInputType.number,
                  enabled: !_busy,
                  decoration: InputDecoration(
                    labelText:
                        '目标 ${_text(objective['name'])}${_text(objective['unit']).isEmpty ? '' : '（${_text(objective['unit'])}）'}',
                    border: const OutlineInputBorder(),
                  ),
                  onChanged: (value) =>
                      _trialReadings[_text(objective['name'])] = value,
                )
            else
              TextFormField(
                key: ValueKey('failure-${_text(study['id'])}'),
                initialValue: _trialParams['__failure'],
                maxLength: 500,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '失败原因',
                  border: OutlineInputBorder(),
                ),
                onChanged: (value) => _trialParams['__failure'] = value,
              ),
            Row(
              children: [
                Expanded(
                  child: TextFormField(
                    key: ValueKey('seconds-${_text(study['id'])}'),
                    initialValue: _trialParams['__seconds'] ?? '0',
                    keyboardType: TextInputType.number,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '运行时长（秒）',
                      border: OutlineInputBorder(),
                    ),
                    onChanged: (value) => _trialParams['__seconds'] = value,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: TextFormField(
                    key: ValueKey('tokens-${_text(study['id'])}'),
                    initialValue: _trialParams['__tokens'] ?? '0',
                    keyboardType: TextInputType.number,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: 'Token',
                      border: OutlineInputBorder(),
                    ),
                    onChanged: (value) => _trialParams['__tokens'] = value,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: TextFormField(
                    key: ValueKey('gpu-${_text(study['id'])}'),
                    initialValue: _trialParams['__gpu'] ?? '0',
                    keyboardType: TextInputType.number,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: 'GPU 秒',
                      border: OutlineInputBorder(),
                    ),
                    onChanged: (value) => _trialParams['__gpu'] = value,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton(
                onPressed: _busy ? null : _recordTrial,
                child: const Text('登记已测试验'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Experiment flow DAG (LabFlowPanel / FlowGraphNode)

class _FlowTemplate {
  const _FlowTemplate({
    required this.label,
    required this.inputs,
    required this.outputs,
    required this.fields,
  });

  final String label;
  final List<List<String>> inputs;
  final List<List<String>> outputs;
  /// [key, label, required ('1'/'0'), kind]
  final List<List<String>> fields;
}

const Map<String, _FlowTemplate> _flowTemplates = {
  'dataset': _FlowTemplate(
    label: '数据集',
    inputs: [],
    outputs: [
      ['dataset', 'dataset'],
    ],
    fields: [
      ['source', '数据源', '1', 'text'],
      ['split', '数据划分', '0', 'text'],
    ],
  ),
  'preprocess': _FlowTemplate(
    label: '预处理',
    inputs: [
      ['data', 'dataset'],
    ],
    outputs: [
      ['data', 'dataset'],
    ],
    fields: [
      ['method', '处理方法', '1', 'text'],
      ['seed', '随机种子', '0', 'number'],
    ],
  ),
  'train': _FlowTemplate(
    label: '训练',
    inputs: [
      ['data', 'dataset'],
    ],
    outputs: [
      ['model', 'model'],
    ],
    fields: [
      ['model', '模型', '1', 'text'],
      ['epochs', '训练轮数', '0', 'number'],
      ['learning_rate', '学习率', '0', 'number'],
    ],
  ),
  'evaluate': _FlowTemplate(
    label: '评价',
    inputs: [
      ['model', 'model'],
      ['data', 'dataset'],
    ],
    outputs: [
      ['metrics', 'metrics'],
    ],
    fields: [
      ['metric', '指标', '1', 'text'],
      ['split', '评价划分', '0', 'text'],
    ],
  ),
  'statistics': _FlowTemplate(
    label: '统计',
    inputs: [
      ['metrics', 'metrics'],
    ],
    outputs: [
      ['report', 'report'],
    ],
    fields: [
      ['test', '检验方法', '1', 'text'],
      ['alpha', '显著性水平', '0', 'number'],
    ],
  ),
  'chart': _FlowTemplate(
    label: '图表',
    inputs: [
      ['report', 'report'],
    ],
    outputs: [
      ['chart', 'chart'],
    ],
    fields: [
      ['chart_type', '图表类型', '1', 'text'],
      ['title', '图表标题', '0', 'text'],
    ],
  ),
};

const List<String> _flowTypeOrder = [
  'dataset',
  'preprocess',
  'train',
  'evaluate',
  'statistics',
  'chart',
];

const Map<String, String> _dataTypeLabels = {
  'dataset': '数据集',
  'model': '模型',
  'metrics': '指标',
  'report': '报告',
  'chart': '图表',
};

class _FlowGraphPainter extends CustomPainter {
  _FlowGraphPainter({
    required this.nodes,
    required this.edges,
    required this.offsetX,
    required this.offsetY,
    required this.boxColor,
    required this.borderColor,
    required this.textColor,
    required this.edgeColor,
  });

  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;
  final double offsetX;
  final double offsetY;
  final Color boxColor;
  final Color borderColor;
  final Color textColor;
  final Color edgeColor;

  static const double _width = 180;
  static const double _height = 64;

  Offset _position(Map<String, dynamic> node) {
    final position = _map(node['position']);
    return Offset(
      _double(position['x']) - offsetX,
      _double(position['y']) - offsetY,
    );
  }

  @override
  void paint(Canvas canvas, Size size) {
    final nodePaint = Paint()..color = boxColor;
    final borderPaint = Paint()
      ..color = borderColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2;
    final linePaint = Paint()
      ..color = edgeColor
      ..strokeWidth = 1.4;
    final byKey = <String, Map<String, dynamic>>{
      for (final node in nodes) _text(node['node_key']): node,
    };
    for (final edge in edges) {
      final source = byKey[_text(edge['source_node_key'])];
      final target = byKey[_text(edge['target_node_key'])];
      if (source == null || target == null) continue;
      final from = _position(source);
      final to = _position(target);
      final start = Offset(from.dx + _width, from.dy + _height / 2);
      final end = Offset(to.dx, to.dy + _height / 2);
      canvas.drawLine(start, end, linePaint);
      final angle = math.atan2(end.dy - start.dy, end.dx - start.dx);
      final left = Offset(
        end.dx - 8 * math.cos(angle - 0.45),
        end.dy - 8 * math.sin(angle - 0.45),
      );
      final right = Offset(
        end.dx - 8 * math.cos(angle + 0.45),
        end.dy - 8 * math.sin(angle + 0.45),
      );
      canvas.drawPath(
        Path()
          ..moveTo(end.dx, end.dy)
          ..lineTo(left.dx, left.dy)
          ..lineTo(right.dx, right.dy)
          ..close(),
        linePaint,
      );
    }
    for (final node in nodes) {
      final at = _position(node);
      final rect = Rect.fromLTWH(at.dx, at.dy, _width, _height);
      canvas.drawRRect(
        RRect.fromRectAndRadius(rect, const Radius.circular(10)),
        nodePaint,
      );
      canvas.drawRRect(
        RRect.fromRectAndRadius(rect, const Radius.circular(10)),
        borderPaint,
      );
      void drawText(String text, Offset offset, {double size = 11, bool bold = false}) {
        final painter = TextPainter(
          text: TextSpan(
            text: text,
            style: TextStyle(
              color: textColor,
              fontSize: size,
              fontWeight: bold ? FontWeight.w700 : FontWeight.w400,
            ),
          ),
          textDirection: TextDirection.ltr,
          maxLines: 1,
          ellipsis: '…',
        )..layout(maxWidth: _width - 16);
        painter.paint(canvas, Offset(at.dx + offset.dx, at.dy + offset.dy));
      }

      final template = _flowTemplates[_text(node['node_type'])];
      drawText(
        template?.label ?? _text(node['node_type']),
        const Offset(8, 7),
        size: 10,
      );
      drawText(
        _text(node['label'], _text(node['node_key'])),
        const Offset(8, 22),
        bold: true,
      );
      drawText(
        '${_text(node['node_key'])} · ${_maps(node['input_ports']).length} 入 / ${_maps(node['output_ports']).length} 出',
        const Offset(8, 44),
        size: 9,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _FlowGraphPainter oldDelegate) =>
      oldDelegate.nodes != nodes ||
      oldDelegate.edges != edges ||
      oldDelegate.offsetX != offsetX ||
      oldDelegate.offsetY != offsetY;
}

class _FlowTab extends StatefulWidget {
  const _FlowTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_FlowTab> createState() => _FlowTabState();
}

class _FlowTabState extends State<_FlowTab> {
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  Object? _actionError;
  List<Map<String, dynamic>> _versions = [];
  List<Map<String, dynamic>> _runs = [];
  String? _selectedVersionId;
  Map<String, dynamic>? _detail;
  List<Map<String, dynamic>> _nodes = [];
  List<Map<String, dynamic>> _edges = [];
  String _title = '';
  bool _dirty = false;
  String _newType = 'dataset';
  String? _selectedNodeKey;
  String _sourceKey = '';
  String _sourcePort = '';
  String _targetKey = '';
  String _targetPort = '';
  String? _feedback;
  Map<String, dynamic>? _lastRun;

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _loadVersions();
    _loadRuns();
  }

  Future<void> _loadVersions() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final payload = await _withSession(
        context,
        () => _api.get('/projects/${widget.projectId}/lab/flows?limit=50&offset=0'),
      );
      if (!mounted) return;
      final items = _maps(payload);
      setState(() {
        _versions = items;
        _loading = false;
      });
      if (items.isNotEmpty) {
        await _loadDetail(_text(items.first['id']));
      } else {
        setState(() {
          _title = '实验流程';
          _nodes = [];
          _edges = [];
          _dirty = false;
        });
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _loadRuns() async {
    try {
      final payload = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/lab/runs?limit=10'),
        ),
      );
      if (mounted) setState(() => _runs = _maps(payload['items']));
    } catch (_) {
      // The runs list is secondary; a failure is shown when the user asks to run.
    }
  }

  Future<void> _loadDetail(String id) async {
    if (id.isEmpty) return;
    setState(() {
      _selectedVersionId = id;
      _actionError = null;
      _feedback = null;
      _selectedNodeKey = null;
    });
    try {
      final detail = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/lab/flows/$id'),
        ),
      );
      if (!mounted) return;
      setState(() {
        _detail = detail;
        _title = _text(detail['title'], '实验流程');
        _nodes = _maps(detail['nodes']);
        _edges = _maps(detail['edges']);
        _dirty = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _actionError = error);
    }
  }

  void _addNode() {
    if (!widget.canWrite) return;
    final template = _flowTemplates[_newType];
    if (template == null) return;
    var index = 1;
    var key = '${_newType}_$index';
    final used = {for (final node in _nodes) _text(node['node_key'])};
    while (used.contains(key)) {
      index += 1;
      key = '${_newType}_$index';
    }
    final column = _nodes.length % 4;
    final row = _nodes.length ~/ 4;
    final node = <String, dynamic>{
      'node_key': key,
      'node_type': _newType,
      'label': template.label,
      'params': <String, dynamic>{
        for (final field in template.fields)
          if (field[2] == '1') field[0]: '',
      },
      'input_ports': [
        for (final port in template.inputs)
          {'name': port[0], 'data_type': port[1]},
      ],
      'output_ports': [
        for (final port in template.outputs)
          {'name': port[0], 'data_type': port[1]},
      ],
      'position': {'x': column * 250.0, 'y': row * 150.0},
    };
    setState(() {
      _nodes = [..._nodes, node];
      _selectedNodeKey = key;
      _dirty = true;
      _feedback = null;
    });
  }

  void _removeNode(String key) {
    setState(() {
      _nodes = [
        for (final node in _nodes)
          if (_text(node['node_key']) != key) node,
      ];
      _edges = [
        for (final edge in _edges)
          if (_text(edge['source_node_key']) != key &&
              _text(edge['target_node_key']) != key)
            edge,
      ];
      if (_selectedNodeKey == key) _selectedNodeKey = null;
      _dirty = true;
    });
  }

  String? _portType(
    Map<String, dynamic> node,
    String port,
    bool output,
  ) {
    final ports = _maps(node[output ? 'output_ports' : 'input_ports']);
    for (final item in ports) {
      if (_text(item['name']) == port) return _text(item['data_type']);
    }
    return null;
  }

  void _connect() {
    _feedback = null;
    if (_sourceKey.isEmpty ||
        _sourcePort.isEmpty ||
        _targetKey.isEmpty ||
        _targetPort.isEmpty) {
      setState(() => _feedback = '请选择源/目标节点与端口');
      return;
    }
    if (_sourceKey == _targetKey) {
      setState(() => _feedback = '节点不能连接到自己');
      return;
    }
    Map<String, dynamic>? source;
    Map<String, dynamic>? target;
    for (final node in _nodes) {
      if (_text(node['node_key']) == _sourceKey) source = node;
      if (_text(node['node_key']) == _targetKey) target = node;
    }
    if (source == null || target == null) {
      setState(() => _feedback = '连线两端的节点必须存在');
      return;
    }
    final fromType = _portType(source, _sourcePort, true);
    final toType = _portType(target, _targetPort, false);
    if (fromType == null) {
      setState(() => _feedback = '输出端口不存在');
      return;
    }
    if (toType == null) {
      setState(() => _feedback = '输入端口不存在');
      return;
    }
    if (fromType != toType) {
      setState(
        () => _feedback =
            '端口类型不匹配：${_dataTypeLabels[fromType] ?? fromType} 不能接入 ${_dataTypeLabels[toType] ?? toType}',
      );
      return;
    }
    for (final edge in _edges) {
      if (_text(edge['source_node_key']) == _sourceKey &&
          _text(edge['source_port']) == _sourcePort &&
          _text(edge['target_node_key']) == _targetKey &&
          _text(edge['target_port']) == _targetPort) {
        setState(() => _feedback = '这条连线已经存在');
        return;
      }
      if (_text(edge['target_node_key']) == _targetKey &&
          _text(edge['target_port']) == _targetPort) {
        setState(() => _feedback = '这个输入端口已经有连线，请先移除旧连线');
        return;
      }
    }
    setState(() {
      _edges = [
        ..._edges,
        {
          'source_node_key': _sourceKey,
          'source_port': _sourcePort,
          'target_node_key': _targetKey,
          'target_port': _targetPort,
        },
      ];
      _dirty = true;
    });
  }

  List<String> _issues() {
    final issues = <String>[];
    if (_title.trim().isEmpty) issues.add('版本名称不能为空');
    if (_nodes.isEmpty) issues.add('流程至少需要一个节点');
    if (_nodes.length > 30) issues.add('流程节点不能超过 30 个');
    if (_edges.length > 60) issues.add('流程连线不能超过 60 条');
    final byKey = <String, Map<String, dynamic>>{};
    for (final node in _nodes) {
      final key = _text(node['node_key']);
      if (byKey.containsKey(key)) issues.add('节点标识重复：$key');
      byKey[key] = node;
      final template = _flowTemplates[_text(node['node_type'])];
      if (template == null) {
        issues.add('节点 $key 类型不在允许范围内');
        continue;
      }
      for (final field in template.fields) {
        if (field[2] == '1' &&
            _text(_map(node['params'])[field[0]]).trim().isEmpty) {
          issues.add('节点 $key 缺少必填参数 ${field[0]}');
        }
      }
    }
    final targets = <String>{};
    for (final edge in _edges) {
      final source = _text(edge['source_node_key']);
      final target = _text(edge['target_node_key']);
      final from = byKey[source];
      final to = byKey[target];
      if (from == null || to == null) {
        issues.add('连线指向不存在的节点');
        continue;
      }
      if (source == target) issues.add('节点不能连接到自己');
      final fromType = _portType(from, _text(edge['source_port']), true);
      final toType = _portType(to, _text(edge['target_port']), false);
      if (fromType == null || toType == null) {
        issues.add('连线使用了不存在的端口');
      } else if (fromType != toType) {
        issues.add('端口数据类型不匹配');
      }
      final targetKey = '$target:${_text(edge['target_port'])}';
      if (!targets.add(targetKey)) issues.add('一个输入端口只能接一条连线');
    }
    // Cycle detection.
    final adjacency = <String, List<String>>{};
    for (final edge in _edges) {
      adjacency
          .putIfAbsent(_text(edge['source_node_key']), () => [])
          .add(_text(edge['target_node_key']));
    }
    final visiting = <String>{};
    final visited = <String>{};
    bool visit(String key) {
      if (visiting.contains(key)) return true;
      if (visited.contains(key)) return false;
      visiting.add(key);
      for (final next in adjacency[key] ?? const <String>[]) {
        if (visit(next)) return true;
      }
      visiting.remove(key);
      visited.add(key);
      return false;
    }

    for (final key in byKey.keys) {
      if (visit(key)) {
        issues.add('流程中存在环路，无法保存或运行');
        break;
      }
    }
    return issues;
  }

  Future<void> _act(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      final errors = error.details['errors'];
      if (errors is List && errors.isNotEmpty) {
        setState(() {
          _actionError = ApiException(
            error.status,
            error.code,
            errors
                .map((item) => _text(_map(item)['message']))
                .where((message) => message.isNotEmpty)
                .join('；'),
          );
        });
      } else {
        setState(() => _actionError = error);
      }
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _save() async {
    if (!widget.canWrite) return;
    final issues = _issues();
    if (issues.isNotEmpty) {
      setState(() => _actionError = issues.join('；'));
      return;
    }
    await _act(() async {
      final saved = _map(
        await _api.post(
          '/projects/${widget.projectId}/lab/flows',
          body: {
            'title': _title.trim(),
            'expected_version': _detail == null ? 0 : _int(_detail!['version']),
            'nodes': [
              for (final node in _nodes)
                {
                  'node_key': _text(node['node_key']),
                  'node_type': _text(node['node_type']),
                  'label': _text(node['label']),
                  'params': _map(node['params']),
                  'position': {
                    'x': _double(_map(node['position'])['x']),
                    'y': _double(_map(node['position'])['y']),
                  },
                },
            ],
            'edges': [
              for (final edge in _edges)
                {
                  'source_node_key': _text(edge['source_node_key']),
                  'source_port': _text(edge['source_port']),
                  'target_node_key': _text(edge['target_node_key']),
                  'target_port': _text(edge['target_port']),
                },
            ],
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _detail = saved;
        _title = _text(saved['title'], _title);
        _nodes = _maps(saved['nodes']);
        _edges = _maps(saved['edges']);
        _selectedVersionId = _text(saved['id']);
        _dirty = false;
      });
      await _loadVersions();
      if (!mounted) return;
      await _loadDetail(_text(saved['id']));
      if (mounted) showSuccessSnack(context, '已保存新流程版本');
    });
  }

  Future<void> _run(String mode) async {
    if (!widget.canRun || _detail == null || _dirty) return;
    final issues = _issues();
    if (issues.isNotEmpty) {
      setState(() => _actionError = issues.join('；'));
      return;
    }
    await _act(() async {
      final path = mode == 'manual'
          ? '/projects/${widget.projectId}/lab/flows/${_text(_detail!['id'])}/compile'
          : '/projects/${widget.projectId}/lab/flows/${_text(_detail!['id'])}/auto-loop';
      final result = _map(
        await _api.post(
          path,
          body: const {'max_attempts': 3, 'budget_seconds': 3600},
        ),
      );
      if (!mounted) return;
      setState(() => _lastRun = result);
      await _loadRuns();
      if (mounted) showSuccessSnack(context, '已提交流程运行');
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final issues = _issues();
    var minX = 0.0;
    var minY = 0.0;
    var maxX = 0.0;
    var maxY = 0.0;
    var first = true;
    for (final node in _nodes) {
      final position = _map(node['position']);
      final x = _double(position['x']);
      final y = _double(position['y']);
      if (first) {
        minX = x;
        minY = y;
        maxX = x;
        maxY = y;
        first = false;
      } else {
        minX = math.min(minX, x);
        minY = math.min(minY, y);
        maxX = math.max(maxX, x);
        maxY = math.max(maxY, y);
      }
    }
    final canvasWidth = _nodes.isEmpty ? 640.0 : (maxX - minX) + 240;
    Map<String, dynamic>? findNode(String key) {
      for (final node in _nodes) {
        if (_text(node['node_key']) == key) return node;
      }
      return null;
    }

    final selected =
        _selectedNodeKey == null ? null : findNode(_selectedNodeKey!);
    final selectedTemplate =
        selected == null ? null : _flowTemplates[_text(selected['node_type'])];
    final sourceNode = _sourceKey.isEmpty ? null : findNode(_sourceKey);
    final targetNode = _targetKey.isEmpty ? null : findNode(_targetKey);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          '实验流程 DAG',
          hint: '保存会生成不可变版本；运行只读取该版本编译出的真实记录，不执行任意命令。',
        ),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final version in _versions)
              ChoiceChip(
                label: Text(
                  'v${_int(version['version'])} · ${_text(version['title'])}'
                  '${_bool(version['valid']) ? '' : ' · 未通过'}',
                ),
                selected: _selectedVersionId == _text(version['id']),
                onSelected: (_) => _loadDetail(_text(version['id'])),
              ),
          ],
        ),
        if (_versions.isEmpty && !_loading)
          const Text('还没有保存的版本。'),
        const SizedBox(height: 8),
        SizedBox(
          height: 320,
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerLow,
              borderRadius: BorderRadius.circular(12),
            ),
            child: _nodes.isEmpty
                ? const Center(child: Text('还没有节点，先从下方添加一个节点。'))
                : SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: SizedBox(
                      width: canvasWidth,
                      height: 320,
                      child: CustomPaint(
                        painter: _FlowGraphPainter(
                          nodes: _nodes,
                          edges: _edges,
                          offsetX: minX - 24,
                          offsetY: minY - 24,
                          boxColor: theme.colorScheme.surface,
                          borderColor: theme.colorScheme.outlineVariant,
                          textColor: theme.colorScheme.onSurface,
                          edgeColor: theme.colorScheme.outline,
                        ),
                      ),
                    ),
                  ),
          ),
        ),
        const SizedBox(height: 8),
        Text(
          '${_nodes.length} 个节点 · ${_edges.length} 条连线',
          style: theme.textTheme.bodySmall,
        ),
        if (widget.canWrite) ...[
          Row(
            children: [
              Expanded(
                child: DropdownButtonFormField<String>(
                  initialValue: _newType,
                  decoration: const InputDecoration(
                    labelText: '新增节点类型',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final kind in _flowTypeOrder)
                      DropdownMenuItem(
                        value: kind,
                        child: Text(_flowTemplates[kind]!.label),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _newType = value ?? 'dataset'),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton.icon(
                onPressed: _busy ? null : _addNode,
                icon: const Icon(Icons.add),
                label: const Text('添加节点'),
              ),
            ],
          ),
          const SizedBox(height: 8),
          DropdownButtonFormField<String>(
            initialValue: _selectedNodeKey,
            decoration: const InputDecoration(
              labelText: '编辑节点',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final node in _nodes)
                DropdownMenuItem(
                  value: _text(node['node_key']),
                  child: Text(
                    '${_flowTemplates[_text(node['node_type'])]?.label ?? _text(node['node_type'])} · '
                    '${_text(node['label'], _text(node['node_key']))}',
                  ),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() => _selectedNodeKey = value),
          ),
          if (selected != null && selectedTemplate != null) ...[
            TextFormField(
              key: ValueKey('flow-label-${_text(selected['node_key'])}'),
              initialValue: _text(selected['label']),
              maxLength: 200,
              enabled: !_busy,
              decoration: const InputDecoration(
                labelText: '节点名称',
                border: OutlineInputBorder(),
              ),
              onChanged: (value) {
                selected['label'] = value;
                _dirty = true;
              },
            ),
            for (final field in selectedTemplate.fields)
              TextFormField(
                key: ValueKey(
                  'flow-param-${_text(selected['node_key'])}-${field[0]}',
                ),
                initialValue: '${_map(selected['params'])[field[0]] ?? ''}',
                maxLength: field[3] == 'number' ? null : 500,
                enabled: !_busy,
                keyboardType:
                    field[3] == 'number' ? TextInputType.number : TextInputType.text,
                decoration: InputDecoration(
                  labelText:
                      '${field[1]}${field[2] == '1' ? '（必填）' : '（可选）'}',
                  border: const OutlineInputBorder(),
                ),
                onChanged: (value) {
                  final params = _map(selected['params']);
                  params[field[0]] =
                      field[3] == 'number'
                          ? (value.trim().isEmpty ? '' : double.tryParse(value) ?? value)
                          : value;
                  selected['params'] = params;
                  _dirty = true;
                },
              ),
            Align(
              alignment: Alignment.centerRight,
              child: TextButton.icon(
                onPressed: _busy
                    ? null
                    : () => _removeNode(_text(selected['node_key'])),
                icon: const Icon(Icons.delete_outline),
                label: const Text('删除节点'),
              ),
            ),
          ],
          _sectionTitle(context, '连接端口'),
          DropdownButtonFormField<String>(
            initialValue: _sourceKey.isEmpty ? null : _sourceKey,
            decoration: const InputDecoration(
              labelText: '源节点',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final node in _nodes)
                DropdownMenuItem(
                  value: _text(node['node_key']),
                  child: Text(_text(node['label'], _text(node['node_key']))),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _sourceKey = value ?? '';
                    _sourcePort = '';
                  }),
          ),
          DropdownButtonFormField<String>(
            initialValue: _sourcePort.isEmpty ? null : _sourcePort,
            decoration: const InputDecoration(
              labelText: '源端口',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final port in _maps(sourceNode?['output_ports']))
                DropdownMenuItem(
                  value: _text(port['name']),
                  child: Text(
                    '${_text(port['name'])}（${_dataTypeLabels[_text(port['data_type'])] ?? _text(port['data_type'])}）',
                  ),
                ),
            ],
            onChanged: sourceNode == null || _busy
                ? null
                : (value) => setState(() => _sourcePort = value ?? ''),
          ),
          DropdownButtonFormField<String>(
            initialValue: _targetKey.isEmpty ? null : _targetKey,
            decoration: const InputDecoration(
              labelText: '目标节点',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final node in _nodes)
                DropdownMenuItem(
                  value: _text(node['node_key']),
                  child: Text(_text(node['label'], _text(node['node_key']))),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) => setState(() {
                    _targetKey = value ?? '';
                    _targetPort = '';
                  }),
          ),
          DropdownButtonFormField<String>(
            initialValue: _targetPort.isEmpty ? null : _targetPort,
            decoration: const InputDecoration(
              labelText: '目标端口',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final port in _maps(targetNode?['input_ports']))
                DropdownMenuItem(
                  value: _text(port['name']),
                  child: Text(
                    '${_text(port['name'])}（${_dataTypeLabels[_text(port['data_type'])] ?? _text(port['data_type'])}）',
                  ),
                ),
            ],
            onChanged: targetNode == null || _busy
                ? null
                : (value) => setState(() => _targetPort = value ?? ''),
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              onPressed: _busy ? null : _connect,
              child: const Text('连接端口'),
            ),
          ),
          if (_feedback != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                _feedback!,
                style: TextStyle(color: theme.colorScheme.error),
              ),
            ),
          if (_edges.isNotEmpty) ...[
            _sectionTitle(context, '已连接端口'),
            for (final edge in _edges)
              ListTile(
                contentPadding: EdgeInsets.zero,
                dense: true,
                title: Text(
                  '${_text(edge['source_node_key'])}.${_text(edge['source_port'])} → '
                  '${_text(edge['target_node_key'])}.${_text(edge['target_port'])}',
                ),
                trailing: TextButton(
                  onPressed: _busy
                      ? null
                      : () => setState(() {
                          _edges = [
                            for (final item in _edges)
                              if (!identical(item, edge)) item,
                          ];
                          _dirty = true;
                        }),
                  child: const Text('移除'),
                ),
              ),
          ],
        ],
        const SizedBox(height: 8),
        TextFormField(
          key: ValueKey('flow-title-${_selectedVersionId ?? 'new'}'),
          initialValue: _title,
          maxLength: 200,
          enabled: widget.canWrite && !_busy,
          decoration: const InputDecoration(
            labelText: '版本名称',
            border: OutlineInputBorder(),
          ),
          onChanged: (value) {
            _title = value;
            _dirty = true;
          },
        ),
        if (widget.canWrite)
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton(
                onPressed: _busy || _title.trim().isEmpty ? null : _save,
                child: const Text('保存为新版本'),
              ),
              OutlinedButton(
                onPressed:
                    !widget.canRun || _busy || _dirty || _detail == null
                        ? null
                        : () => _run('manual'),
                child: const Text('编译并运行'),
              ),
              OutlinedButton(
                onPressed:
                    !widget.canRun || _busy || _dirty || _detail == null
                        ? null
                        : () => _run('auto_loop'),
                child: const Text('有界自动循环'),
              ),
            ],
          ),
        if (widget.canWrite && _detail == null)
          const Text('先保存一个版本才能运行。')
        else if (widget.canWrite && _dirty)
          const Text('草稿有未保存修改，请先保存为新版本。'),
        if (_actionError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: _errorBox(context, _actionError!),
          ),
        if (issues.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ModuleNotice(
              icon: Icons.error_outline,
              message: '结构校验未通过：${issues.join('；')}',
            ),
          )
        else if (_nodes.isNotEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 8),
            child: ModuleNotice(
              icon: Icons.check_circle_outline,
              message: '结构校验通过：端口、数据类型、必填参数与环路检查均无问题。',
            ),
          ),
        if (_lastRun != null) ...[
          _sectionTitle(context, '最近运行'),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '运行 ${_text(_lastRun!['id'])}',
                          style: const TextStyle(fontFamily: 'monospace', fontSize: 11),
                        ),
                      ),
                      StatusBadge(
                        label: _text(_lastRun!['status']),
                        tone: _evalTone(_text(_lastRun!['status'])),
                      ),
                    ],
                  ),
                  Text(
                    '模式 ${_text(_lastRun!['mode'])} · Runner ${_text(_map(_lastRun!['runner'])['status'])}'
                    '${_text(_map(_lastRun!['runner'])['code']).isEmpty ? '' : '（${_text(_map(_lastRun!['runner'])['code'])}）'}',
                    style: theme.textTheme.bodySmall,
                  ),
                  if (_text(_lastRun!['failure_reason']).isNotEmpty)
                    Text(
                      '失败原因：${_text(_lastRun!['failure_reason'])}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                ],
              ),
            ),
          ),
        ],
        _sectionTitle(context, '运行历史'),
        if (_runs.isEmpty)
          const Text('还没有流程运行记录。')
        else
          for (final run in _runs)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${_text(run['mode'])} · ${_text(_map(run['flow_version'])['title'])} '
                'v${_int(_map(run['flow_version'])['version'])}',
              ),
              subtitle: Text(
                '${formatTime(dateOf(run['created_at']))} · '
                'Runner ${_text(_map(run['runner'])['status'])}',
              ),
              trailing: StatusBadge(
                label: _text(run['status']),
                tone: _evalTone(_text(run['status'])),
              ),
            ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Code workspace + tests + Git patch export

class _CodeTab extends StatefulWidget {
  const _CodeTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_CodeTab> createState() => _CodeTabState();
}

class _CodeTabState extends State<_CodeTab> {
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  Object? _actionError;
  List<Map<String, dynamic>> _files = [];
  Map<String, dynamic>? _git;
  List<Map<String, dynamic>> _commits = [];
  String? _selectedPath;
  Map<String, dynamic>? _file;
  String _draft = '';
  String _message = '';
  List<Map<String, dynamic>> _versions = [];
  Map<String, dynamic>? _preview;
  Map<String, dynamic>? _diff;
  int _fromVersion = 1;
  int _toVersion = 1;
  bool _showCreate = false;
  final _newPath = TextEditingController();

  String _assistAction = 'explain';
  final _assistInstruction = TextEditingController();
  Map<String, dynamic>? _assist;
  bool _assistBusy = false;
  Object? _assistError;

  List<Map<String, dynamic>> _testRuns = [];
  String _changeSetId = '';
  Map<String, dynamic>? _commands;
  bool _commandsLoading = false;
  Object? _commandsError;
  String _command = 'pytest';
  String _timeout = '120';
  Map<String, dynamic>? _latestTest;

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _loadWorkspace();
  }

  @override
  void dispose() {
    _newPath.dispose();
    _assistInstruction.dispose();
    super.dispose();
  }

  Future<void> _loadWorkspace() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final files = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/code/files'),
        ),
      );
      if (!mounted) return;
      final git = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/code/git/status'),
        ),
      );
      if (!mounted) return;
      final commits = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/code/git/commits?limit=20'),
        ),
      );
      if (!mounted) return;
      final runs = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/code/test/runs?limit=20'),
        ),
      );
      if (!mounted) return;
      setState(() {
        _files = _maps(files['items']);
        _git = git;
        _commits = _maps(commits['items']);
        _testRuns = _maps(runs['items']);
        _loading = false;
      });
      if (_changeSetId.isEmpty && _commits.isNotEmpty) {
        setState(() => _changeSetId = _text(_commits.first['change_set_id']));
        await _loadCommands();
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _loadVersions(String path) async {
    try {
      final page = _map(
        await _api.get(
          '/projects/${widget.projectId}/code/files/versions?path=${Uri.encodeQueryComponent(path)}',
        ),
      );
      if (mounted) setState(() => _versions = _maps(page['items']));
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    }
  }

  Future<void> _openFile(String path) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
      _preview = null;
      _diff = null;
      _assist = null;
      _assistError = null;
    });
    try {
      final content = _map(
        await _api.get(
          '/projects/${widget.projectId}/code/files/content?path=${Uri.encodeQueryComponent(path)}',
        ),
      );
      if (!mounted) return;
      setState(() {
        _selectedPath = path;
        _file = content;
        _draft = _text(content['content']);
        _message = '';
        _fromVersion = math.max(1, _int(content['version']) - 1);
        _toVersion = _int(content['version'], 1);
      });
      await _loadVersions(path);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createFile() async {
    final path = _newPath.text.trim();
    if (path.isEmpty || path.length > 300) {
      setState(() => _actionError = '新文件路径需要 1–300 个字符');
      return;
    }
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final created = _map(
        await _api.post(
          '/projects/${widget.projectId}/code/files',
          body: {'path': path, 'content': '', 'message': '创建文件'},
        ),
      );
      if (!mounted) return;
      _newPath.clear();
      setState(() => _showCreate = false);
      await _loadWorkspace();
      if (!mounted) return;
      await _openFile(_text(created['path']));
      if (mounted) showSuccessSnack(context, '已创建文件');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveFile() async {
    final file = _file;
    if (file == null) return;
    if (_draft.length > 200000) {
      setState(() => _actionError = '文件内容不能超过 200000 个字符');
      return;
    }
    if (_message.length > 200) {
      setState(() => _actionError = '版本说明不能超过 200 个字符');
      return;
    }
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final updated = _map(
        await _api.put(
          '/projects/${widget.projectId}/code/files',
          {
            'path': _text(file['path']),
            'content': _draft,
            'expected_version': _int(file['version'], 1),
            'message': _message,
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _file = updated;
        _draft = _text(updated['content']);
        _message = '';
        _preview = null;
        _fromVersion = math.max(1, _int(updated['version']) - 1);
        _toVersion = _int(updated['version'], 1);
      });
      await _loadWorkspace();
      await _loadVersions(_text(updated['path']));
      if (mounted) showSuccessSnack(context, '已保存新版本');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _restore(int version) async {
    final file = _file;
    if (file == null) return;
    final confirmed = await confirmAction(
      context,
      title: '恢复版本',
      message: '把 ${_text(file['path'])} 恢复到 v$version？这会追加一个新版本。',
      confirmLabel: '恢复此版本',
      destructive: true,
    );
    if (!confirmed) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final restored = _map(
        await _api.post(
          '/projects/${widget.projectId}/code/files/restore',
          body: {
            'path': _text(file['path']),
            'version': version,
            'expected_version': _int(file['version'], 1),
            'message': '恢复 ${_text(file['path'])} 到 v$version',
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _file = restored;
        _draft = _text(restored['content']);
        _preview = null;
        _fromVersion = math.max(1, _int(restored['version']) - 1);
        _toVersion = _int(restored['version'], 1);
      });
      await _loadWorkspace();
      await _loadVersions(_text(restored['path']));
      if (mounted) showSuccessSnack(context, '已恢复并生成新版本');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _showVersion(int version) async {
    final file = _file;
    if (file == null) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final preview = _map(
        await _api.get(
          '/projects/${widget.projectId}/code/files/content?path=${Uri.encodeQueryComponent(_text(file['path']))}&version=$version',
        ),
      );
      if (mounted) setState(() => _preview = preview);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _viewDiff() async {
    final file = _file;
    if (file == null) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final diff = _map(
        await _api.get(
          '/projects/${widget.projectId}/code/diff?path=${Uri.encodeQueryComponent(_text(file['path']))}&from_version=$_fromVersion&to_version=$_toVersion',
        ),
      );
      if (mounted) setState(() => _diff = diff);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _runAssist() async {
    final file = _file;
    if (file == null) return;
    final instruction = _assistInstruction.text.trim();
    if (instruction.isEmpty || instruction.length > 2000) {
      setState(() => _assistError = 'AI 任务说明需要 1–2000 个字符');
      return;
    }
    setState(() {
      _assistBusy = true;
      _assistError = null;
      _assist = null;
    });
    try {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/code/assist',
          body: {
            'path': _text(file['path']),
            'version': _int(file['version'], 1),
            'action': _assistAction,
            'instruction': instruction,
          },
        ),
      );
      if (mounted) setState(() => _assist = result);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _assistError = error);
    } catch (error) {
      if (mounted) setState(() => _assistError = error);
    } finally {
      if (mounted) setState(() => _assistBusy = false);
    }
  }

  Future<void> _loadCommands() async {
    if (_changeSetId.isEmpty) return;
    setState(() {
      _commandsLoading = true;
      _commandsError = null;
    });
    try {
      final commands = _map(
        await _api.get(
          '/projects/${widget.projectId}/code/test/commands?change_set_id=$_changeSetId',
        ),
      );
      if (!mounted) return;
      final items = _maps(commands['items']);
      var command = _command;
      final selected = items.where((item) => _text(item['label']) == command);
      if (selected.isEmpty || !_bool(selected.first['available'])) {
        final available = items.where((item) => _bool(item['available']));
        if (available.isNotEmpty) command = _text(available.first['label']);
      }
      setState(() {
        _commands = commands;
        _command = command;
        _timeout = '${_int(commands['default_timeout_seconds'], 120)}';
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _commandsError = error);
    } catch (error) {
      if (mounted) setState(() => _commandsError = error);
    } finally {
      if (mounted) setState(() => _commandsLoading = false);
    }
  }

  Future<void> _runTest() async {
    Map<String, dynamic>? selected;
    final commands = _commands;
    if (commands != null) {
      for (final item in _maps(commands['items'])) {
        if (_text(item['label']) == _command) {
          selected = item;
          break;
        }
      }
    }
    if (selected == null || !_bool(selected['available'])) {
      setState(() => _actionError = '请选择一个可用的测试命令');
      return;
    }
    final timeout = int.tryParse(_timeout.trim());
    final maximum = _int(_commands?['max_timeout_seconds'], 600);
    if (timeout == null || timeout < 1 || timeout > maximum) {
      setState(() => _actionError = '超时必须在 1–$maximum 秒之间');
      return;
    }
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final run = _map(
        await _api.post(
          '/projects/${widget.projectId}/code/test/runs',
          body: {
            'change_set_id': _changeSetId,
            'command': _command,
            'timeout_seconds': timeout,
          },
        ),
      );
      if (!mounted) return;
      setState(() => _latestTest = run);
      await _loadWorkspace();
      if (mounted) showSuccessSnack(context, '测试运行已记录');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _exportPatch(String changeSetId) async {
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      final data = await _api.fetchBytes(
        '/projects/${widget.projectId}/code/git/commits/$changeSetId/patch',
      );
      final text = utf8.decode(data.bytes, allowMalformed: true);
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: const Text('Git 补丁'),
          content: SizedBox(
            width: 560,
            child: SingleChildScrollView(
              child: SelectableText(
                text,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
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
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final file = _file;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          '代码工作区',
          hint: '项目内文件以不可变快照保存；保存、恢复都追加新版本。服务端不执行代码或 Git 命令。',
        ),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        if (_actionError != null) _errorBox(context, _actionError!),
        Row(
          children: [
            Expanded(
              child: Text('文件', style: theme.textTheme.titleSmall),
            ),
            if (widget.canWrite)
              TextButton.icon(
                onPressed: _busy ? null : () => setState(() => _showCreate = !_showCreate),
                icon: const Icon(Icons.create_new_folder_outlined),
                label: const Text('新建文件'),
              ),
          ],
        ),
        if (_showCreate && widget.canWrite)
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _newPath,
                  maxLength: 300,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '新文件路径',
                    hintText: 'src/train.py',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton(
                onPressed: _busy ? null : _createFile,
                child: const Text('创建'),
              ),
            ],
          ),
        if (_files.isEmpty && !_loading)
          const Text('还没有代码文件。')
        else
          for (final item in _files)
            ListTile(
              contentPadding: EdgeInsets.zero,
              selected: _selectedPath == _text(item['path']),
              title: Text(
                _text(item['path']),
                style: const TextStyle(fontFamily: 'monospace'),
              ),
              subtitle: Text(
                'v${_int(item['version'])} · ${_text(item['language'])} · '
                '${formatBytes(_int(item['size_bytes']))}',
              ),
              onTap: _busy ? null : () => _openFile(_text(item['path'])),
            ),
        if (file != null) ...[
          const Divider(height: 24),
          Text(
            _text(file['path']),
            style: theme.textTheme.titleMedium?.copyWith(
              fontFamily: 'monospace',
              fontWeight: FontWeight.w700,
            ),
          ),
          Text(
            'v${_int(file['version'])} · ${_text(file['language'])} · '
            'SHA-256 ${_text(file['sha256']).isEmpty ? '—' : _text(file['sha256']).substring(0, math.min(12, _text(file['sha256']).length))} · '
            '${_int(file['size_bytes'])} 字节',
            style: theme.textTheme.bodySmall,
          ),
          if (_text(file['source_url']).isNotEmpty)
            Text('来源：${_text(file['source_url'])}', style: theme.textTheme.bodySmall),
          const SizedBox(height: 8),
          TextFormField(
            key: ValueKey('code-editor-${_text(file['path'])}-${_int(file['version'])}'),
            initialValue: _draft,
            enabled: widget.canWrite && !_busy,
            maxLines: 18,
            style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
            decoration: const InputDecoration(
              labelText: '文件内容',
              border: OutlineInputBorder(),
              alignLabelWithHint: true,
            ),
            onChanged: (value) => _draft = value,
          ),
          if (widget.canWrite)
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: TextEditingController(text: _message),
                    maxLength: 200,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '版本说明',
                      border: OutlineInputBorder(),
                    ),
                    onChanged: (value) => _message = value,
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: _busy ? null : _saveFile,
                  child: const Text('保存新版本'),
                ),
              ],
            ),
          _sectionTitle(context, '版本历史（不可变快照）'),
          if (_versions.isEmpty)
            const Text('还没有历史版本。')
          else
            for (final version in _versions)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  'v${_int(version['version'])} · ${_text(version['message'])}',
                ),
                subtitle: Text(
                  'SHA-256 ${_text(version['sha256']).isEmpty ? '—' : _text(version['sha256']).substring(0, math.min(12, _text(version['sha256']).length))} · '
                  '${formatTime(dateOf(version['created_at']))}',
                ),
                trailing: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    TextButton(
                      onPressed: () => _showVersion(_int(version['version'])),
                      child: const Text('查看'),
                    ),
                    if (widget.canWrite)
                      TextButton(
                        onPressed: _busy
                            ? null
                            : () => _restore(_int(version['version'])),
                        child: const Text('恢复'),
                      ),
                  ],
                ),
              ),
          if (_preview != null) ...[
            _sectionTitle(context, '历史版本预览 v${_int(_preview!['version'])}'),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: SelectableText(
                  _text(_preview!['content']),
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                ),
              ),
            ),
          ],
          if (_versions.length > 1) ...[
            _sectionTitle(context, '版本差异'),
            Row(
              children: [
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _fromVersion,
                    decoration: const InputDecoration(
                      labelText: '起始版本',
                      border: OutlineInputBorder(),
                    ),
                    items: [
                      for (final version in _versions)
                        DropdownMenuItem(
                          value: _int(version['version']),
                          child: Text('v${_int(version['version'])}'),
                        ),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => _fromVersion = value ?? 1),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _toVersion,
                    decoration: const InputDecoration(
                      labelText: '目标版本',
                      border: OutlineInputBorder(),
                    ),
                    items: [
                      for (final version in _versions)
                        DropdownMenuItem(
                          value: _int(version['version']),
                          child: Text('v${_int(version['version'])}'),
                        ),
                    ],
                    onChanged: _busy
                        ? null
                        : (value) => setState(() => _toVersion = value ?? 1),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  onPressed: _busy ? null : _viewDiff,
                  child: const Text('查看差异'),
                ),
              ],
            ),
            if (_diff != null) ...[
              Text(
                'v${_int(_diff!['from_version'])} → v${_int(_diff!['to_version'])} · '
                '+${_int(_diff!['added_lines'])} / −${_int(_diff!['removed_lines'])}',
                style: theme.textTheme.bodySmall,
              ),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: SelectableText(
                    _text(_diff!['unified_diff'], '两个版本内容相同。'),
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  ),
                ),
              ),
            ],
          ],
          _sectionTitle(context, 'AI 代码助手（LAB-07）'),
          Text(
            '模型只读取当前选中的文件版本；所有引文由服务端逐字核对；不执行代码，不判断代码是否正确。',
            style: theme.textTheme.bodySmall,
          ),
          if (!widget.canRun)
            const ModuleNotice(message: '只读或没有运行能力：不能请求模型分析。')
          else ...[
            DropdownButtonFormField<String>(
              initialValue: _assistAction,
              decoration: const InputDecoration(
                labelText: '任务类型',
                border: OutlineInputBorder(),
              ),
              items: const [
                DropdownMenuItem(value: 'generate', child: Text('生成代码')),
                DropdownMenuItem(value: 'explain', child: Text('解释代码')),
                DropdownMenuItem(value: 'debug', child: Text('调试分析')),
                DropdownMenuItem(value: 'optimize', child: Text('优化建议')),
              ],
              onChanged: _assistBusy
                  ? null
                  : (value) => setState(() => _assistAction = value ?? 'explain'),
            ),
            TextField(
              controller: _assistInstruction,
              maxLines: 3,
              maxLength: 2000,
              enabled: !_assistBusy,
              decoration: const InputDecoration(
                labelText: 'AI 任务说明',
                border: OutlineInputBorder(),
              ),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton(
                onPressed: _assistBusy ? null : _runAssist,
                child: Text(_assistBusy ? '正在请求…' : '请求 AI 建议'),
              ),
            ),
          ],
          if (_assistError != null) _errorBox(context, _assistError!),
          if (_assist != null) ...[
            if (!_bool(_assist!['answerable']))
              ModuleNotice(
                icon: Icons.error_outline,
                message: '模型认为当前文件内容不足以完成这次请求：${_text(_assist!['summary'])}',
              )
            else
              Text(_text(_assist!['summary'])),
            for (final suggestion in _maps(_assist!['suggestions']))
              Card(
                margin: const EdgeInsets.only(top: 6),
                child: Padding(
                  padding: const EdgeInsets.all(10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _text(suggestion['title']),
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                      Text(_text(suggestion['explanation'])),
                      for (final evidence in _maps(suggestion['evidence']))
                        Text(
                          '第 ${_int(evidence['line'])} 行：${_text(evidence['quote'])}',
                          style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                        ),
                      if (_text(suggestion['proposed_code']).isNotEmpty)
                        SelectableText(
                          _text(suggestion['proposed_code']),
                          style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                        ),
                    ],
                  ),
                ),
              ),
            if (_text(_assist!['proposed_content']).isNotEmpty) ...[
              const Text('建议内容（未保存、未执行）'),
              SelectableText(
                _text(_assist!['proposed_content']),
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ],
            if (_int(_assist!['dropped_evidence']) > 0)
              Text('已丢弃 ${_int(_assist!['dropped_evidence'])} 条无法逐字核对的引文。'),
            for (final caveat in jsonList(_assist!['caveats']))
              Text('$caveat', style: theme.textTheme.bodySmall),
            Text(_text(_assist!['disclaimer']), style: theme.textTheme.bodySmall),
          ],
        ],
        const Divider(height: 28),
        _sectionTitle(context, '代码测试（AUDIT-06 / code.test）'),
        Text(
          '通过外部 Runner 执行项目已有的固定测试命令。测试通过只表示该命令在该提交上通过，不代表科研指标复现。',
          style: theme.textTheme.bodySmall,
        ),
        if (_commands != null)
          ModuleNotice(message: _text(_commands!['caveat'])),
        if (_commits.isEmpty)
          const Text('还没有保存的代码提交。先保存一个代码文件，再选择提交运行测试。')
        else ...[
          DropdownButtonFormField<String>(
            initialValue: _changeSetId.isEmpty ? null : _changeSetId,
            decoration: const InputDecoration(
              labelText: '代码提交（被测版本）',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final commit in _commits)
                DropdownMenuItem(
                  value: _text(commit['change_set_id']),
                  child: Text(
                    '${_text(commit['commit']).length > 12 ? _text(commit['commit']).substring(0, 12) : _text(commit['commit'])} · ${_text(commit['message'])}',
                  ),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) {
                    setState(() {
                      _changeSetId = value ?? '';
                      _latestTest = null;
                    });
                    _loadCommands();
                  },
          ),
          if (_commandsLoading) _busyLine(context),
          if (_commandsError != null) _errorBox(context, _commandsError!),
          if (_commands != null)
            DropdownButtonFormField<String>(
              initialValue: _command,
              decoration: const InputDecoration(
                labelText: '测试命令',
                border: OutlineInputBorder(),
              ),
              items: [
                for (final item in _maps(_commands!['items']))
                  DropdownMenuItem(
                    value: _text(item['label']),
                    child: Text(
                      '${_text(item['label'])}（${_text(item['command'])}）'
                      '${_bool(item['available']) ? '' : ' — 不可用'}',
                    ),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) => setState(() => _command = value ?? _command),
            ),
          TextField(
            controller: TextEditingController(text: _timeout),
            keyboardType: TextInputType.number,
            enabled: !_busy,
            decoration: InputDecoration(
              labelText: '超时（秒，最大 ${_int(_commands?['max_timeout_seconds'], 600)}）',
              border: const OutlineInputBorder(),
            ),
            onChanged: (value) => _timeout = value,
          ),
          if (!widget.canRun)
            const ModuleNotice(message: '只读或没有运行能力：不能启动测试。')
          else
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton(
                onPressed: _busy ? null : _runTest,
                child: Text(_busy ? '正在运行…' : '运行测试'),
              ),
            ),
        ],
        const SizedBox(height: 8),
        if (_latestTest != null) _testResult(context, _latestTest!),
        _sectionTitle(context, '运行历史'),
        if (_testRuns.isEmpty)
          const Text('还没有测试运行记录。')
        else
          for (final run in _testRuns)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${_text(run['command_text'])} · ${_testStatusLabel(_text(run['status']))}',
              ),
              subtitle: Text(
                '${formatTime(dateOf(run['created_at']))} · commit '
                '${_text(run['commit']).length > 12 ? _text(run['commit']).substring(0, 12) : _text(run['commit'])} · '
                '通过 ${run['passed'] ?? '未知'}/${run['failed'] ?? '未知'}/${run['skipped'] ?? '未知'} · '
                '${run['duration_ms'] == null ? '耗时未知' : '${_int(run['duration_ms'])} ms'}',
              ),
              trailing: StatusBadge(
                label: _testStatusLabel(_text(run['status'])),
                tone: _testTone(_text(run['status'])),
              ),
            ),
        _sectionTitle(context, 'Git 版本管理（LAB-10）'),
        if (_git != null)
          Text(
            '模式：${_text(_git!['mode'])}；外部 Git ${_bool(_git!['external_git_configured']) ? '已配置' : '未配置'}。'
            '${_text(_git!['note'])} 共 ${_int(_git!['file_count'])} 个文件、'
            '${_int(_git!['commit_count'])} 个变更集。'
            '${_text(_git!['latest_commit']).isEmpty ? '' : ' 最近提交 ${_text(_git!['latest_commit']).substring(0, math.min(12, _text(_git!['latest_commit']).length))}。'}',
            style: theme.textTheme.bodySmall,
          ),
        if (_git != null && jsonList(_git!['source_urls']).isNotEmpty)
          Text(
            '记录的来源地址：${jsonList(_git!['source_urls']).join('、')}',
            style: theme.textTheme.bodySmall,
          ),
        if (_commits.isEmpty)
          const Text('还没有保存的变更集。')
        else
          for (final commit in _commits)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(
                '${_text(commit['commit']).length > 12 ? _text(commit['commit']).substring(0, 12) : _text(commit['commit'])} · ${_text(commit['message'])}',
                style: const TextStyle(fontFamily: 'monospace'),
              ),
              subtitle: Text(
                '${_int(commit['file_count'])} 个文件 · ${formatTime(dateOf(commit['created_at']))}',
              ),
              trailing: TextButton(
                onPressed: _busy
                    ? null
                    : () => _exportPatch(_text(commit['change_set_id'])),
                child: const Text('导出补丁'),
              ),
            ),
      ],
    );
  }

  String _testStatusLabel(String status) => switch (status) {
    'unavailable' => 'Runner 未配置，未执行',
    'running' => '运行中',
    'succeeded' => '测试通过',
    'failed' => '测试失败',
    'timeout' => '超时终止',
    'error' => 'Runner 错误',
    _ => status,
  };

  BadgeTone _testTone(String status) => switch (status) {
    'succeeded' => BadgeTone.success,
    'running' => BadgeTone.info,
    'failed' || 'timeout' || 'error' => BadgeTone.danger,
    'unavailable' => BadgeTone.warning,
    _ => BadgeTone.neutral,
  };

  Widget _testResult(BuildContext context, Map<String, dynamic> run) {
    final status = _text(run['status']);
    final counts = [run['passed'], run['failed'], run['skipped']];
    final message = switch (status) {
      'unavailable' || 'error' || 'timeout' => _text(
        run['error_message'],
        _text(run['error_code'], 'Runner 没有返回原因'),
      ),
      'failed' => '存在失败的既定测试；这不代表科研指标失败或环境问题。',
      _ => '所选测试命令在该提交上通过；不代表科研指标复现。',
    };
    return Card(
      margin: const EdgeInsets.only(top: 8),
      child: Padding(
        padding: const EdgeInsets.all(10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    _testStatusLabel(status),
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
                StatusBadge(label: _testStatusLabel(status), tone: _testTone(status)),
              ],
            ),
            const SizedBox(height: 4),
            Text(message),
            Text(
              '命令 ${_text(run['command_text'])} · 语言 ${_text(run['language'])} · '
              'commit ${_text(run['commit']).length > 12 ? _text(run['commit']).substring(0, 12) : _text(run['commit'])} · '
              '快照 ${_int(run['input_file_count'])} 个文件 · '
              '超时 ${_int(run['timeout_seconds'])}s · '
              '耗时 ${run['duration_ms'] == null ? '未知' : '${_int(run['duration_ms'])} ms'} · '
              '退出码 ${run['exit_code'] ?? '未知'}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            Text(
              counts.every((value) => value == null)
                  ? '计数未知：日志中没有可安全解析的数字，服务端没有推断。'
                  : '通过 ${run['passed'] ?? '未知'} · 失败 ${run['failed'] ?? '未知'} · 跳过 ${run['skipped'] ?? '未知'}',
            ),
            if (jsonList(run['failed_cases']).isNotEmpty)
              Text('失败用例：${jsonList(run['failed_cases']).join('、')}'),
            if (_text(run['failed_cases_note']).isNotEmpty)
              Text(_text(run['failed_cases_note'])),
            if (_text(run['log']).isEmpty)
              const Text('没有日志：测试未执行，或 Runner 没有返回文本。')
            else
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: Text(
                  '查看 Runner 日志'
                  '${_bool(run['log_truncated']) ? '（已截断到 64 KiB）' : ''}'
                  '${_bool(run['log_parsed']) ? '' : '（未能解析计数/失败用例）'}',
                ),
                children: [
                  SelectableText(
                    _text(run['log']),
                    style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  ),
                ],
              ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Agent evaluation

const Map<String, String> _taskKindLabels = {
  'retrieval_qa': '文献检索/问答',
  'matrix_writing': '矩阵与写作',
  'experiment_repro': '实验与复现',
  'ppt_meeting': 'PPT 与会议',
  'agent_flow': '完整 Agent 流程',
};

const Map<String, String> _runStatusLabels = {
  'running': '进行中',
  'completed': '已完成',
  'failed': '失败',
  'unavailable': '不可用',
};

const Map<String, String> _verdictLabels = {
  'improved': '有收益：质量未下降，且延迟或费用改善',
  'quality_regressed': '质量下降：不计为收益',
  'no_quality_gain': '质量未下降，但延迟与费用均未改善',
  'inconclusive': '无法判断：没有可比较的质量指标',
};

List<dynamic> _parseJsonArray(String text) {
  final trimmed = text.trim();
  if (trimmed.isEmpty) return const [];
  final value = jsonDecode(trimmed);
  if (value is! List) {
    throw const FormatException('需要 JSON 数组');
  }
  return value;
}

Map<String, dynamic> _parseJsonObject(String text) {
  final trimmed = text.trim();
  if (trimmed.isEmpty) return const {};
  final value = jsonDecode(trimmed);
  if (value is! Map) {
    throw const FormatException('需要 JSON 对象');
  }
  return Map<String, dynamic>.from(value);
}

class _EvaluationTab extends StatefulWidget {
  const _EvaluationTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;

  @override
  State<_EvaluationTab> createState() => _EvaluationTabState();
}

class _EvaluationTabState extends State<_EvaluationTab> {
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  Object? _actionError;
  int _datasetOffset = 0;
  int _runOffset = 0;
  List<Map<String, dynamic>> _datasets = [];
  bool _datasetsMore = false;
  String? _selectedDatasetId;
  Map<String, dynamic>? _detail;
  bool _detailLoading = false;
  Object? _detailError;
  List<Map<String, dynamic>> _runs = [];
  bool _runsLoading = false;
  bool _runsMore = false;
  Object? _runsError;

  final _datasetName = TextEditingController();
  String _taskKind = 'retrieval_qa';
  final _caseJson = TextEditingController();

  final _modelName = TextEditingController();
  final _promptVersion = TextEditingController();
  final _graphVersion = TextEditingController();
  final _toolJson = TextEditingController();
  final _steps = TextEditingController();

  Map<String, dynamic>? _selectedRun;
  List<Map<String, dynamic>> _runCases = [];
  Map<String, dynamic>? _report;
  bool _reportLoading = false;
  Object? _reportError;

  String _resultCase = '';
  final _observed = TextEditingController();
  final _citationJson = TextEditingController();
  final _numberJson = TextEditingController();
  final _fieldJson = TextEditingController();
  final _artifactText = TextEditingController();
  final _toolCalls = TextEditingController(text: '0');
  final _toolErrors = TextEditingController(text: '0');
  final _retries = TextEditingController(text: '0');
  final _latency = TextEditingController(text: '0');
  final _tokens = TextEditingController(text: '0');
  final _cost = TextEditingController(text: '0');
  bool _noAnswer = false;
  bool _completed = false;

  String _baselineId = '';
  String _candidateId = '';
  Map<String, dynamic>? _comparison;
  Object? _compareError;

  ApiClient get _api => AppScope.read(context).api;

  @override
  void initState() {
    super.initState();
    _loadDatasets();
  }

  @override
  void dispose() {
    _datasetName.dispose();
    _caseJson.dispose();
    _modelName.dispose();
    _promptVersion.dispose();
    _graphVersion.dispose();
    _toolJson.dispose();
    _steps.dispose();
    _observed.dispose();
    _citationJson.dispose();
    _numberJson.dispose();
    _fieldJson.dispose();
    _artifactText.dispose();
    _toolCalls.dispose();
    _toolErrors.dispose();
    _retries.dispose();
    _latency.dispose();
    _tokens.dispose();
    _cost.dispose();
    super.dispose();
  }

  Future<void> _loadDatasets() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final page = _map(
        await _withSession(
          context,
          () => _api.get(
            '/projects/${widget.projectId}/agent-evaluation/datasets?offset=$_datasetOffset&limit=20',
          ),
        ),
      );
      if (!mounted) return;
      final items = _maps(page['items']);
      setState(() {
        _datasets = items;
        _datasetsMore = _bool(page['has_more']);
        _loading = false;
      });
      if (items.isNotEmpty && _selectedDatasetId == null) {
        await _openDataset(_text(items.first['id']));
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Future<void> _openDataset(String id) async {
    if (id.isEmpty) return;
    setState(() {
      _selectedDatasetId = id;
      _detailLoading = true;
      _detailError = null;
      _actionError = null;
      _report = null;
      _reportError = null;
      _selectedRun = null;
      _runCases = [];
      _runOffset = 0;
      _baselineId = '';
      _candidateId = '';
      _comparison = null;
      _compareError = null;
    });
    try {
      final detail = _map(
        await _withSession(
          context,
          () => _api.get(
            '/projects/${widget.projectId}/agent-evaluation/datasets/$id',
          ),
        ),
      );
      if (!mounted) return;
      setState(() {
        _detail = detail;
        _detailLoading = false;
      });
      await _loadRuns();
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _detailError = error;
        _detailLoading = false;
      });
    }
  }

  Future<void> _loadRuns() async {
    final datasetId = _selectedDatasetId;
    if (datasetId == null) return;
    setState(() {
      _runsLoading = true;
      _runsError = null;
    });
    try {
      final page = _map(
        await _withSession(
          context,
          () => _api.get(
            '/projects/${widget.projectId}/agent-evaluation/runs?offset=$_runOffset&limit=20&dataset_id=$datasetId',
          ),
        ),
      );
      if (!mounted) return;
      final items = _maps(page['items']);
      setState(() {
        _runs = items;
        _runsMore = _bool(page['has_more']);
        if (_baselineId.isEmpty && items.isNotEmpty) {
          _baselineId = _text(items.first['id']);
        }
        if (_candidateId.isEmpty && items.isNotEmpty) {
          _candidateId = _text(items.first['id']);
        }
      });
    } catch (error) {
      if (!mounted) return;
      setState(() => _runsError = error);
    } finally {
      if (mounted) setState(() => _runsLoading = false);
    }
  }

  Future<void> _act(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _createDataset() async {
    final name = _datasetName.text.trim();
    if (name.isEmpty || name.length > 200) {
      setState(() => _actionError = '数据集名称需要 1–200 个字符');
      return;
    }
    List<dynamic> cases;
    try {
      cases = _parseJsonArray(_caseJson.text);
    } on FormatException {
      setState(() => _actionError = '用例 JSON 无法解析，请检查括号和引号');
      return;
    }
    if (cases.isEmpty || cases.length > 100) {
      setState(() => _actionError = '请提供 1–100 个用例');
      return;
    }
    await _act(() async {
      final created = _map(
        await _api.post(
          '/projects/${widget.projectId}/agent-evaluation/datasets',
          body: {
            'name': name,
            'task_kind': _taskKind,
            'description': '',
            'cases': cases,
          },
        ),
      );
      if (!mounted) return;
      _datasetName.clear();
      _caseJson.clear();
      setState(() => _datasetOffset = 0);
      await _loadDatasets();
      if (!mounted) return;
      await _openDataset(_text(created['id']));
      if (mounted) {
        showSuccessSnack(
          context,
          '已创建数据集「${_text(created['name'])}」，冻结为修订 v${_int(created['latest_revision'])}。',
        );
      }
    });
  }

  Future<void> _createRun() async {
    final detail = _detail;
    if (detail == null) return;
    final latest = _map(detail['latest']);
    final model = _modelName.text.trim();
    final prompt = _promptVersion.text.trim();
    final graph = _graphVersion.text.trim();
    if (model.isEmpty || model.length > 200) {
      setState(() => _actionError = '模型名称需要 1–200 个字符');
      return;
    }
    if (prompt.isEmpty || prompt.length > 100) {
      setState(() => _actionError = '提示词版本需要 1–100 个字符');
      return;
    }
    if (graph.isEmpty || graph.length > 100) {
      setState(() => _actionError = '图版本需要 1–100 个字符');
      return;
    }
    Map<String, dynamic> toolVersions;
    try {
      toolVersions = _parseJsonObject(_toolJson.text);
    } on FormatException {
      setState(() => _actionError = '工具版本 JSON 无法解析');
      return;
    }
    final tools = <String, String>{};
    for (final entry in toolVersions.entries) {
      if (entry.key.isEmpty ||
          entry.key.length > 80 ||
          '${entry.value}'.length > 100) {
        setState(() => _actionError = '工具名需要 1–80 个字符，版本最多 100 个字符');
        return;
      }
      tools[entry.key] = '${entry.value}';
    }
    final steps = _steps.text
        .split(',')
        .map((item) => item.trim())
        .where((item) => item.isNotEmpty)
        .toList();
    if (steps.length > 10 ||
        steps.any((item) => item.length > 64) ||
        steps.toSet().length != steps.length) {
      setState(() => _actionError = '优化步骤最多 10 个、每个不超过 64 个字符且不能重复');
      return;
    }
    final sampleCount = _int(latest['case_count']);
    if (sampleCount < 1 || sampleCount > 100) {
      setState(() => _actionError = '冻结用例数必须在 1–100 之间');
      return;
    }
    await _act(() async {
      final created = _map(
        await _api.post(
          '/projects/${widget.projectId}/agent-evaluation/runs',
          body: {
            'dataset_revision_id': _text(latest['id']),
            'model_name': model,
            'prompt_version': prompt,
            'graph_version': graph,
            'tool_versions': tools,
            'optimization_steps': steps,
            'sample_count': sampleCount,
          },
        ),
      );
      if (!mounted) return;
      setState(() => _runOffset = 0);
      await _loadRuns();
      if (!mounted) return;
      await _openRun(created);
      if (mounted) showSuccessSnack(context, '已创建评测运行');
    });
  }

  Future<void> _openRun(Map<String, dynamic> summary) async {
    setState(() {
      _selectedRun = null;
      _runCases = [];
      _report = null;
      _reportError = null;
      _actionError = null;
    });
    try {
      final run = _map(
        await _api.get(
          '/projects/${widget.projectId}/agent-evaluation/runs/${_text(summary['id'])}',
        ),
      );
      final revision = _map(
        await _api.get(
          '/projects/${widget.projectId}/agent-evaluation/datasets/${_text(run['dataset_id'])}/revisions/${_text(run['dataset_revision_id'])}',
        ),
      );
      if (!mounted) return;
      final cases = _maps(revision['cases']);
      setState(() {
        _selectedRun = run;
        _runCases = cases;
        _resultCase = cases.isEmpty ? '' : _text(cases.first['case_key']);
        _baselineId = _text(run['id']);
        _candidateId = _text(run['id']);
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (mounted) setState(() => _actionError = error);
    }
  }

  Future<void> _submitResult() async {
    final run = _selectedRun;
    if (run == null) return;
    List<dynamic> citations;
    List<dynamic> numbers;
    List<dynamic> fields;
    try {
      citations = _parseJsonArray(_citationJson.text);
      numbers = _parseJsonArray(_numberJson.text);
      fields = _parseJsonArray(_fieldJson.text);
    } on FormatException {
      setState(() => _actionError = '引用、数值或字段 JSON 无法解析');
      return;
    }
    if (_resultCase.isEmpty) {
      setState(() => _actionError = '请选择一个用例');
      return;
    }
    final toolCalls = int.tryParse(_toolCalls.text.trim());
    final toolErrors = int.tryParse(_toolErrors.text.trim());
    final retries = int.tryParse(_retries.text.trim());
    final latency = int.tryParse(_latency.text.trim());
    final tokens = int.tryParse(_tokens.text.trim());
    final cost = double.tryParse(_cost.text.trim());
    if (toolCalls == null ||
        toolErrors == null ||
        retries == null ||
        latency == null ||
        tokens == null ||
        cost == null ||
        toolCalls < 0 ||
        toolErrors < 0 ||
        retries < 0 ||
        latency < 0 ||
        tokens < 0 ||
        cost < 0) {
      setState(() => _actionError = '计数、延迟、Token 与费用必须是非负数');
      return;
    }
    final artifacts = _artifactText.text
        .split(',')
        .map((item) => item.trim())
        .where((item) => item.isNotEmpty)
        .toList();
    await _act(() async {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/agent-evaluation/runs/${_text(run['id'])}/results',
          body: {
            'case_key': _resultCase,
            'observed_output': _observed.text,
            'citations': citations,
            'numbers': numbers,
            'fields': fields,
            'artifacts': artifacts,
            'no_answer_claimed': _noAnswer,
            'completed': _completed,
            'tool_calls': toolCalls,
            'tool_errors': toolErrors,
            'retries': retries,
            'latency_ms': latency,
            'tokens': tokens,
            'cost': cost,
          },
        ),
      );
      if (!mounted) return;
      await _loadRuns();
      if (!mounted) return;
      await _openRun(run);
      if (mounted) {
        showSuccessSnack(
          context,
          _bool(result['created']) ? '结果已显式提交。' : '同一用例的相同结果已存在，未重复写入。',
        );
      }
    });
  }

  Future<void> _finishRun(String status) async {
    final run = _selectedRun;
    if (run == null) return;
    await _act(() async {
      await _api.post(
        '/projects/${widget.projectId}/agent-evaluation/runs/${_text(run['id'])}/finish',
        body: {'status': status},
      );
      if (!mounted) return;
      await _loadRuns();
      if (!mounted) return;
      await _openRun(run);
      if (mounted) showSuccessSnack(context, '运行状态已更新');
    });
  }

  Future<void> _loadReport() async {
    final run = _selectedRun;
    if (run == null) return;
    setState(() {
      _reportLoading = true;
      _reportError = null;
    });
    try {
      final report = _map(
        await _api.get(
          '/projects/${widget.projectId}/agent-evaluation/runs/${_text(run['id'])}/report',
        ),
      );
      if (mounted) setState(() => _report = report);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _reportError = error);
    } catch (error) {
      if (mounted) setState(() => _reportError = error);
    } finally {
      if (mounted) setState(() => _reportLoading = false);
    }
  }

  Future<void> _compareRuns() async {
    if (_baselineId.isEmpty || _candidateId.isEmpty) {
      setState(() => _compareError = '请选择基线与候选运行');
      return;
    }
    setState(() => _compareError = null);
    try {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/agent-evaluation/compare',
          body: {
            'baseline_run_id': _baselineId,
            'candidate_run_id': _candidateId,
          },
        ),
      );
      if (mounted) setState(() => _comparison = result);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _compareError = error);
    } catch (error) {
      if (mounted) setState(() => _compareError = error);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final detail = _detail;
    final latest = detail == null ? null : _map(detail['latest']);
    final selectedRun = _selectedRun;
    final runIds = <String>{for (final run in _runs) _text(run['id'])};
    final baselineValue = runIds.contains(_baselineId) ? _baselineId : null;
    final candidateValue = runIds.contains(_candidateId) ? _candidateId : null;
    final caseKeys = <String>{for (final item in _runCases) _text(item['case_key'])};
    final resultCaseValue = caseKeys.contains(_resultCase) ? _resultCase : null;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          'Agent 执行优化与评测',
          hint: '数据集版本冻结输入引用与期望证据；运行结果必须由调用方显式提交，服务端不生成综合质量分。',
        ),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        if (_actionError != null) _errorBox(context, _actionError!),
        if (widget.canWrite)
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const Text('新建评测数据集'),
            childrenPadding: const EdgeInsets.only(bottom: 8),
            children: [
              TextField(
                controller: _datasetName,
                maxLength: 200,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '数据集名称',
                  border: OutlineInputBorder(),
                ),
              ),
              DropdownButtonFormField<String>(
                initialValue: _taskKind,
                decoration: const InputDecoration(
                  labelText: '评测任务',
                  border: OutlineInputBorder(),
                ),
                items: [
                  for (final entry in _taskKindLabels.entries)
                    DropdownMenuItem(value: entry.key, child: Text(entry.value)),
                ],
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _taskKind = value ?? 'retrieval_qa'),
              ),
              TextField(
                controller: _caseJson,
                maxLines: 8,
                enabled: !_busy,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                decoration: const InputDecoration(
                  labelText: '用例 JSON（冻结引用和期望证据）',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
              ),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton(
                  onPressed: _busy ? null : _createDataset,
                  child: const Text('创建数据集'),
                ),
              ),
            ],
          ),
        if (_datasets.isEmpty && !_loading)
          const EmptyView(message: '还没有评测数据集。', icon: Icons.fact_check_outlined)
        else
          for (final item in _datasets)
            ListTile(
              contentPadding: EdgeInsets.zero,
              title: Text(_text(item['name'], '数据集')),
              subtitle: Text(
                '${_taskKindLabels[_text(item['task_kind'])] ?? _text(item['task_kind'])} · '
                '修订 v${_int(item['latest_revision'])} · ${_int(item['case_count'])} 个用例 · '
                'SHA-256 ${_text(item['input_sha256']).length > 12 ? _text(item['input_sha256']).substring(0, 12) : _text(item['input_sha256'])}',
              ),
              trailing: TextButton(
                onPressed: () => _openDataset(_text(item['id'])),
                child: const Text('查看'),
              ),
            ),
        Row(
          children: [
            TextButton(
              onPressed: _datasetOffset > 0 && !_loading
                  ? () {
                      setState(
                        () => _datasetOffset = math.max(0, _datasetOffset - 20),
                      );
                      _loadDatasets();
                    }
                  : null,
              child: const Text('上一页数据集'),
            ),
            Text('第 ${_datasetOffset ~/ 20 + 1} 页'),
            TextButton(
              onPressed: _datasetsMore && !_loading
                  ? () {
                      setState(() => _datasetOffset += 20);
                      _loadDatasets();
                    }
                  : null,
              child: const Text('下一页数据集'),
            ),
          ],
        ),
        if (_detailLoading) _busyLine(context),
        if (_detailError != null) _errorBox(context, _detailError!),
        if (detail != null && latest != null) ...[
          _sectionTitle(context, _text(detail['name'], '数据集')),
          Text(
            '冻结修订 v${_int(latest['revision_no'])} · ${_int(latest['case_count'])} 个用例 · '
            '输入 SHA-256 ${_text(latest['input_sha256'])}',
            style: theme.textTheme.bodySmall,
          ),
          Text(
            '历史修订：${_maps(detail['revisions']).map((item) => 'v${_int(item['revision_no'])}').join('、')}'
            '（旧运行始终绑定创建时的修订，编辑会生成新修订）',
            style: theme.textTheme.bodySmall,
          ),
          for (final item in _maps(latest['cases']))
            Card(
              margin: const EdgeInsets.only(bottom: 6),
              child: Padding(
                padding: const EdgeInsets.all(10),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            _text(item['case_key']) +
                                (_bool(item['no_answer']) ? '（无答案）' : ''),
                            style: const TextStyle(fontWeight: FontWeight.w700),
                          ),
                        ),
                        Text(
                          _text(item['input_sha256']).length > 12
                              ? _text(item['input_sha256']).substring(0, 12)
                              : _text(item['input_sha256']),
                          style: const TextStyle(fontFamily: 'monospace', fontSize: 10),
                        ),
                      ],
                    ),
                    Text(
                      _text(
                        _map(item['input'])['question'] ??
                            _map(item['input'])['goal'] ??
                            _map(item['input'])['outline'] ??
                            _map(_map(item['input'])['manuscript_version'])['manuscript_id'],
                        '—',
                      ),
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                    ),
                    if (_maps(item['expected_evidence']).isNotEmpty)
                      Text(
                        '期望证据：${_maps(item['expected_evidence']).map((evidence) => '${_text(evidence['source_id'])}: ${_text(evidence['quote'])}').join('；')}',
                        style: theme.textTheme.bodySmall,
                      ),
                    if (_maps(item['expected_numbers']).isNotEmpty)
                      Text(
                        '期望数值：${_maps(item['expected_numbers']).map((number) => number['tolerance'] == null ? '${_text(number['name'])}=${_text(number['value'])}' : '${_text(number['name'])}=${_text(number['value'])}±${_text(number['tolerance'])}').join('；')}',
                        style: theme.textTheme.bodySmall,
                      ),
                  ],
                ),
              ),
            ),
          if (widget.canRun)
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: const Text('新建评测运行'),
              childrenPadding: const EdgeInsets.only(bottom: 8),
              children: [
                TextField(
                  controller: _modelName,
                  maxLength: 200,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '模型名称',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _promptVersion,
                  maxLength: 100,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '提示词版本',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _graphVersion,
                  maxLength: 100,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '图版本',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _toolJson,
                  maxLines: 2,
                  enabled: !_busy,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  decoration: const InputDecoration(
                    labelText: '工具版本 JSON',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _steps,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '优化步骤（逗号分隔）',
                    border: OutlineInputBorder(),
                  ),
                ),
                Text(
                  '样本数固定为冻结用例数：${_int(latest['case_count'])}。',
                  style: theme.textTheme.bodySmall,
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton(
                    onPressed: _busy ? null : _createRun,
                    child: const Text('创建评测运行'),
                  ),
                ),
              ],
            ),
          _sectionTitle(context, '评测运行'),
          if (_runsLoading) _busyLine(context),
          if (_runsError != null) _errorBox(context, _runsError!),
          if (_runs.isEmpty && !_runsLoading)
            const Text('还没有评测运行。')
          else
            for (final run in _runs)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(
                  '${_text(run['model_name'])} · ${_runStatusLabels[_text(run['status'])] ?? _text(run['status'])}',
                ),
                subtitle: Text(
                  '修订 v${_int(run['revision_no'])} · 提示词 ${_text(run['prompt_version'])} · '
                  '图 ${_text(run['graph_version'])} · 已提交 ${_int(run['submitted_results'])}/${_int(run['sample_count'])} · '
                  '${formatTime(dateOf(run['created_at']))}',
                ),
                trailing: TextButton(
                  onPressed: () => _openRun(run),
                  child: const Text('查看运行'),
                ),
              ),
          Row(
            children: [
              TextButton(
                onPressed: _runOffset > 0 && !_runsLoading
                    ? () {
                        setState(
                          () => _runOffset = math.max(0, _runOffset - 20),
                        );
                        _loadRuns();
                      }
                    : null,
                child: const Text('上一页运行'),
              ),
              Text('第 ${_runOffset ~/ 20 + 1} 页'),
              TextButton(
                onPressed: _runsMore && !_runsLoading
                    ? () {
                        setState(() => _runOffset += 20);
                        _loadRuns();
                      }
                    : null,
                child: const Text('下一页运行'),
              ),
            ],
          ),
        ],
        if (selectedRun != null) ...[
          _sectionTitle(context, '运行详情'),
          Text(
            '状态：${_runStatusLabels[_text(selectedRun['status'])] ?? _text(selectedRun['status'])} · '
            '模型 ${_text(selectedRun['model_name'])} · 提示词 ${_text(selectedRun['prompt_version'])} · '
            '图 ${_text(selectedRun['graph_version'])} · 样本 ${_int(selectedRun['sample_count'])} · '
            '输入 SHA-256 ${_text(selectedRun['input_sha256']).length > 12 ? _text(selectedRun['input_sha256']).substring(0, 12) : _text(selectedRun['input_sha256'])}',
            style: theme.textTheme.bodySmall,
          ),
          Text(
            '工具版本：${_pairs(_map(selectedRun['tool_versions']))} · '
            '优化步骤：${jsonList(selectedRun['optimization_steps']).isEmpty ? '未填写' : jsonList(selectedRun['optimization_steps']).join(' → ')}',
            style: theme.textTheme.bodySmall,
          ),
          Wrap(
            spacing: 8,
            children: [
              OutlinedButton(
                onPressed: _reportLoading ? null : _loadReport,
                child: Text(_reportLoading ? '加载中…' : '查看报告'),
              ),
              if (widget.canRun && _text(selectedRun['status']) == 'running') ...[
                OutlinedButton(
                  onPressed: _busy ? null : () => _finishRun('completed'),
                  child: const Text('标记完成'),
                ),
                OutlinedButton(
                  onPressed: _busy ? null : () => _finishRun('failed'),
                  child: const Text('标记失败'),
                ),
                OutlinedButton(
                  onPressed: _busy ? null : () => _finishRun('unavailable'),
                  child: const Text('标记不可用'),
                ),
              ],
            ],
          ),
          if (widget.canRun && _text(selectedRun['status']) == 'running')
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: const Text('提交单个用例的显式结果'),
              childrenPadding: const EdgeInsets.only(bottom: 8),
              children: [
                DropdownButtonFormField<String>(
                  initialValue: resultCaseValue,
                  decoration: const InputDecoration(
                    labelText: '用例',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final item in _runCases)
                      DropdownMenuItem(
                        value: _text(item['case_key']),
                        child: Text(_text(item['case_key'])),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _resultCase = value ?? ''),
                ),
                TextField(
                  controller: _observed,
                  maxLines: 3,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '观察输出',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _citationJson,
                  maxLines: 3,
                  enabled: !_busy,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  decoration: const InputDecoration(
                    labelText: '引用 JSON（source_id + quote）',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _numberJson,
                  maxLines: 2,
                  enabled: !_busy,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  decoration: const InputDecoration(
                    labelText: '数值 JSON（name + value）',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _fieldJson,
                  maxLines: 2,
                  enabled: !_busy,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                  decoration: const InputDecoration(
                    labelText: '字段 JSON（name + value）',
                    border: OutlineInputBorder(),
                  ),
                ),
                TextField(
                  controller: _artifactText,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '产物（逗号分隔）',
                    border: OutlineInputBorder(),
                  ),
                ),
                for (final entry in <String, TextEditingController>{
                  '工具调用': _toolCalls,
                  '工具错误': _toolErrors,
                  '重试': _retries,
                  '延迟（毫秒）': _latency,
                  'Token': _tokens,
                  '费用': _cost,
                }.entries)
                  TextField(
                    controller: entry.value,
                    keyboardType: TextInputType.number,
                    enabled: !_busy,
                    decoration: InputDecoration(
                      labelText: entry.key,
                      border: const OutlineInputBorder(),
                    ),
                  ),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _noAnswer,
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _noAnswer = value ?? false),
                  title: const Text('声称无答案'),
                ),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _completed,
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _completed = value ?? false),
                  title: const Text('任务完成'),
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton(
                    onPressed: _busy ? null : _submitResult,
                    child: const Text('提交结果'),
                  ),
                ),
              ],
            ),
        ],
        if (_reportError != null)
          _errorBox(context, _reportError!),
        if (_report != null) ..._reportSection(context, _report!),
        if (_runs.isNotEmpty) ...[
          _sectionTitle(context, '比较两次运行'),
          const Text('只比较同一冻结修订、相同样本数和相同已提交用例集合；质量不得下降，且延迟或费用改善才计为收益。'),
          Row(
            children: [
              Expanded(
                child: DropdownButtonFormField<String>(
                  initialValue: baselineValue,
                  decoration: const InputDecoration(
                    labelText: '基线运行',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final run in _runs)
                      DropdownMenuItem(
                        value: _text(run['id']),
                        child: Text(
                          '${_text(run['model_name'])} · v${_int(run['revision_no'])} · ${_runStatusLabels[_text(run['status'])] ?? _text(run['status'])}',
                        ),
                      ),
                  ],
                  onChanged: (value) => setState(() => _baselineId = value ?? ''),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: DropdownButtonFormField<String>(
                  initialValue: candidateValue,
                  decoration: const InputDecoration(
                    labelText: '候选运行',
                    border: OutlineInputBorder(),
                  ),
                  items: [
                    for (final run in _runs)
                      DropdownMenuItem(
                        value: _text(run['id']),
                        child: Text(
                          '${_text(run['model_name'])} · v${_int(run['revision_no'])} · ${_runStatusLabels[_text(run['status'])] ?? _text(run['status'])}',
                        ),
                      ),
                  ],
                  onChanged: (value) => setState(() => _candidateId = value ?? ''),
                ),
              ),
            ],
          ),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton(
              onPressed: _compareRuns,
              child: const Text('比较运行'),
            ),
          ),
          if (_compareError != null) _errorBox(context, _compareError!),
          if (_comparison != null) ...[
            ModuleNotice(
              icon: _text(_comparison!['verdict']) == 'improved'
                  ? Icons.check_circle_outline
                  : Icons.warning_amber_outlined,
              message:
                  '${_verdictLabels[_text(_comparison!['verdict'])] ?? _text(_comparison!['verdict'])}。'
                  '${_text(_comparison!['reason_zh'])}',
            ),
            for (final entry in _map(_comparison!['quality']).entries)
              ListTile(
                contentPadding: EdgeInsets.zero,
                dense: true,
                title: Text(
                  _text(_map(entry.value)['label_zh'], entry.key),
                ),
                subtitle: Text(
                  '基线 ${_double(_map(entry.value)['baseline']).toStringAsFixed(4)} · '
                  '候选 ${_double(_map(entry.value)['candidate']).toStringAsFixed(4)} · '
                  '差值 ${_double(_map(entry.value)['delta']).toStringAsFixed(4)}',
                ),
              ),
            Text(
              '延迟变化：${_map(_map(_comparison!['cost'])['avg_latency_ms'])['delta'] == null ? '不可验证' : '${_double(_map(_map(_comparison!['cost'])['avg_latency_ms'])['delta']).toStringAsFixed(1)} 毫秒'} · '
              '费用变化：${_map(_map(_comparison!['cost'])['total_cost'])['delta'] == null ? '不可验证' : _double(_map(_map(_comparison!['cost'])['total_cost'])['delta']).toStringAsFixed(6)}',
              style: theme.textTheme.bodySmall,
            ),
            Text(
              '轨迹导出：${_text(_map(_comparison!['trace_export'])['status'])}',
              style: theme.textTheme.bodySmall,
            ),
          ],
        ],
      ],
    );
  }

  List<Widget> _reportSection(
    BuildContext context,
    Map<String, dynamic> report,
  ) {
    final theme = Theme.of(context);
    final cost = _map(report['cost']);
    final trace = _map(report['trace_export']);
    return [
      _sectionTitle(context, '评测报告'),
      Text(
        '修订 v${_int(report['revision_no'])} · 样本数 ${_int(report['sample_count'])} · '
        '已提交 ${_int(report['submitted_results'])}/${_int(report['case_count'])} · '
        '状态 ${_runStatusLabels[_text(report['status'])] ?? _text(report['status'])}',
        style: theme.textTheme.bodySmall,
      ),
      Text(
        '模型 ${_text(report['model_name'])} · 提示词 ${_text(report['prompt_version'])} · '
        '图 ${_text(report['graph_version'])} · 输入版本 SHA-256 '
        '${_text(report['revision_input_sha256']).length > 12 ? _text(report['revision_input_sha256']).substring(0, 12) : _text(report['revision_input_sha256'])}',
        style: theme.textTheme.bodySmall,
      ),
      ModuleNotice(
        icon: _text(trace['status']) == 'unavailable' || _text(trace['status']) == 'failed'
            ? Icons.warning_amber_outlined
            : Icons.info_outline,
        message:
            '轨迹导出（${_text(trace['adapter'])}）：${_text(trace['status'])}。${_text(trace['detail'])}',
      ),
      for (final metric in _maps(report['metrics']))
        ListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: Text(_text(metric['label_zh'], _text(metric['name']))),
          subtitle: Text(
            '值 ${metric['value'] == null ? '不可验证' : _double(metric['value']).toStringAsFixed(4)} · '
            '可比较用例 ${_int(metric['count'])} · 不可验证 ${_int(metric['unverifiable'])}',
          ),
        ),
      Text(
        '实测用例 ${_int(cost['measured_cases'])} · '
        '平均延迟 ${cost['avg_latency_ms'] == null ? '不可验证' : '${_double(cost['avg_latency_ms']).toStringAsFixed(1)} 毫秒'} · '
        'Token 总数 ${cost['total_tokens'] ?? '不可验证'} · '
        '费用合计 ${cost['total_cost'] == null ? '不可验证' : _double(cost['total_cost']).toStringAsFixed(6)} · '
        '工具调用 ${cost['total_tool_calls'] ?? '不可验证'} · '
        '工具错误 ${cost['total_tool_errors'] ?? '不可验证'} · '
        '重试 ${cost['total_retries'] ?? '不可验证'}',
        style: theme.textTheme.bodySmall,
      ),
      Text(
        '报告只含逐项确定性指标，不含综合质量分或验收概率（no_single_score=${_bool(report['no_single_score'])}）。',
        style: theme.textTheme.bodySmall,
      ),
      for (final item in _maps(report['cases']))
        Card(
          margin: const EdgeInsets.only(bottom: 6),
          child: Padding(
            padding: const EdgeInsets.all(10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${_text(item['case_key'])} · ${_text(item['status']) == 'scored' ? '已检查' : '不可验证'} · '
                  '已提交 ${_bool(item['submitted'])}',
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
                Text(
                  '不可验证项：${jsonList(item['unverifiable']).isEmpty ? '无' : jsonList(item['unverifiable']).join('、')}',
                  style: theme.textTheme.bodySmall,
                ),
                for (final check in _maps(item['numeric_checks']))
                  Text(
                    '数值检查 ${_text(check['name'])} ${_bool(check['passed']) ? '通过' : '未通过'}'
                    '（期望 ${_text(check['expected'])}，观测 ${check['observed'] ?? '缺失'}）',
                    style: theme.textTheme.bodySmall,
                  ),
                for (final check in _maps(item['field_checks']))
                  Text(
                    '字段检查 ${_text(check['name'])} ${_bool(check['passed']) ? '通过' : '未通过'}'
                    '（期望 ${_text(check['expected'])}，观测 ${check['observed'] ?? '缺失'}）',
                    style: theme.textTheme.bodySmall,
                  ),
              ],
            ),
          ),
        ),
      for (final caveat in jsonList(report['caveats']))
        Text('$caveat', style: theme.textTheme.bodySmall),
    ];
  }
}

// ---------------------------------------------------------------------------
// Reproducibility guide

const List<(String, String)> _reproGroups = [
  ('environment', '运行环境与软硬件'),
  ('dataset', '数据集获取与预处理'),
  ('procedure', '训练与评估流程'),
  ('hyperparameters', '超参数'),
  ('seeds', '随机种子'),
  ('artifacts', '代码与制品链接'),
];

const Map<String, String> _reproKindLabels = {
  'author_stated': '作者陈述',
  'inferred': '模型推断',
};

class _ReproTab extends StatefulWidget {
  const _ReproTab({required this.projectId, required this.canAsk});

  final String projectId;
  final bool canAsk;

  @override
  State<_ReproTab> createState() => _ReproTabState();
}

class _ReproTabState extends State<_ReproTab> {
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  Object? _askError;
  List<Map<String, dynamic>> _papers = [];
  String? _paperId;
  String _language = 'zh';
  Map<String, dynamic>? _result;

  ApiClient get _api => AppScope.read(context).api;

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
      final page = _map(
        await _withSession(
          context,
          () => _api.get('/projects/${widget.projectId}/papers?limit=200'),
        ),
      );
      if (!mounted) return;
      final items = _maps(page['items']);
      setState(() {
        _papers = items;
        _loading = false;
      });
      if (items.isNotEmpty) {
        Map<String, dynamic>? chosen;
        for (final paper in items) {
          if (_map(paper['current_version']).isNotEmpty) {
            chosen = paper;
            break;
          }
        }
        setState(() => _paperId = _text((chosen ?? items.first)['id']));
      }
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  Map<String, dynamic>? get _selectedPaper {
    final id = _paperId;
    if (id == null) return null;
    for (final paper in _papers) {
      if (_text(paper['id']) == id) return paper;
    }
    return null;
  }

  Map<String, dynamic> get _currentVersion =>
      _map(_selectedPaper?['current_version']);

  Future<void> _generate() async {
    final paper = _selectedPaper;
    final version = _currentVersion;
    if (paper == null || version.isEmpty) return;
    if (_text(version['current_parse_job_id']).isEmpty) return;
    setState(() {
      _busy = true;
      _askError = null;
    });
    try {
      final result = _map(
        await _api.post(
          '/projects/${widget.projectId}/papers/${_text(paper['id'])}/versions/${_text(version['id'])}/reproducibility',
          body: {'language': _language},
        ),
      );
      if (mounted) setState(() => _result = result);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _askError = error);
    } catch (error) {
      if (mounted) setState(() => _askError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final paper = _selectedPaper;
    final version = _currentVersion;
    final versionId = _text(version['id']);
    final parsed = _text(version['current_parse_job_id']).isNotEmpty;
    final parseJob = paper == null ? <String, dynamic>{} : _map(paper['parse_job']);
    final result = _result;
    final visible = result != null && _text(result['version_id']) == versionId ? result : null;
    final stale = result != null && _text(result['version_id']) != versionId;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        _sectionTitle(
          context,
          '复现指南',
          hint: '只依据一个已解析 PDF 版本生成。作者陈述项必须附服务端校验通过的原句；推断项单独标注；原文未给出的内容进入缺失清单。',
        ),
        if (!widget.canAsk)
          const ModuleNotice(
            icon: Icons.lock_outline,
            message: '当前工作区没有模型运行能力，复现指南生成已禁用。仍可查看文献与解析状态。',
          ),
        if (_loading) _busyLine(context),
        if (_error != null) _errorBox(context, _error!),
        if (_papers.isEmpty && !_loading)
          const EmptyView(message: '项目里还没有文献。', icon: Icons.menu_book_outlined)
        else if (paper != null) ...[
          DropdownButtonFormField<String>(
            initialValue: _paperId,
            decoration: const InputDecoration(
              labelText: '选择文献',
              border: OutlineInputBorder(),
            ),
            items: [
              for (final item in _papers)
                DropdownMenuItem(
                  value: _text(item['id']),
                  child: Text(
                    _text(item['title'], '未命名文献'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
            onChanged: _busy
                ? null
                : (value) {
                    setState(() {
                      _paperId = value;
                      _askError = null;
                    });
                  },
          ),
          Text(
            '${_text(paper['title'], '未命名文献')} · ${_text(paper['year'], '年份未知')} · ${jsonList(paper['authors']).isEmpty ? '作者未知' : jsonList(paper['authors']).join(', ')}',
            style: theme.textTheme.bodySmall,
          ),
          if (version.isEmpty)
            const ModuleNotice(
              icon: Icons.picture_as_pdf_outlined,
              message: '这篇文献还没有 PDF 版本，无法生成复现指南。',
            )
          else ...[
            Text(
              '当前版本 v${_int(version['version_no'])} · '
              '${version['page_count'] == null ? '页数未知' : '${_int(version['page_count'])} 页'} · '
              '${formatBytes(_int(version['size_bytes']))} · '
              'SHA-256 ${_text(version['sha256']).length > 12 ? _text(version['sha256']).substring(0, 12) : _text(version['sha256'])}',
              style: theme.textTheme.bodySmall,
            ),
            if (parseJob.isNotEmpty)
              Text(
                '解析任务：${jobStatusLabel(_text(parseJob['status']))}'
                '${_text(parseJob['stage']).isEmpty ? '' : ' · ${_text(parseJob['stage'])}'}'
                '${_text(parseJob['error_message']).isEmpty ? '' : ' · ${_text(parseJob['error_message'])}'}',
                style: theme.textTheme.bodySmall,
              ),
            if (!parsed)
              const ModuleNotice(
                icon: Icons.hourglass_empty,
                message: '此 PDF 版本尚未解析，无法生成复现指南。请等待解析完成或重新解析。',
              )
            else ...[
              Row(
                children: [
                  Expanded(
                    child: DropdownButtonFormField<String>(
                      initialValue: _language,
                      decoration: const InputDecoration(
                        labelText: '指南语言',
                        border: OutlineInputBorder(),
                      ),
                      items: const [
                        DropdownMenuItem(value: 'zh', child: Text('中文（引用保持原文）')),
                        DropdownMenuItem(value: 'en', child: Text('English（quotes stay original）')),
                      ],
                      onChanged: _busy
                          ? null
                          : (value) => setState(() => _language = value ?? 'zh'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    onPressed: widget.canAsk && !_busy ? _generate : null,
                    child: Text(_busy ? '生成中…' : '生成复现指南'),
                  ),
                ],
              ),
              if (_askError != null) _errorBox(context, _askError!),
              if (stale)
                const ModuleNotice(
                  icon: Icons.warning_amber_outlined,
                  message: '这份复现指南属于另一个 PDF 版本，已隐藏。请为当前版本重新生成。',
                ),
              if (visible != null) ..._reproSection(context, visible),
            ],
          ],
        ],
      ],
    );
  }

  List<Widget> _reproSection(
    BuildContext context,
    Map<String, dynamic> result,
  ) {
    final theme = Theme.of(context);
    final usage = _map(result['usage']);
    final items = _maps(result['items']);
    final missing = _maps(result['missing']);
    return [
      _sectionTitle(context, '生成结果'),
      Text(
        '版本 ${_text(result['version_id']).length > 8 ? _text(result['version_id']).substring(0, 8) : _text(result['version_id'])} · '
        '生成于 ${formatTime(dateOf(result['generated_at']))} · 模型 ${_text(result['model'])}',
        style: theme.textTheme.bodySmall,
      ),
      Text(
        '丢弃项 ${_int(result['dropped_items'])} · 丢弃引用 ${_int(result['dropped_citations'])} · '
        '输入 Token ${usage['input_tokens'] ?? '未知'} · 输出 Token ${usage['output_tokens'] ?? '未知'}',
        style: theme.textTheme.bodySmall,
      ),
      if (items.isEmpty)
        const EmptyView(message: '模型没有返回可展示的条目。', icon: Icons.rule_outlined),
      for (final group in _reproGroups)
        ..._reproGroup(context, group.$1, group.$2, items),
      _sectionTitle(context, '缺失清单'),
      if (missing.isEmpty)
        const Text('模型没有报告缺失项；这不代表论文一定给出了全部细节。')
      else
        for (final item in missing)
          ListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            leading: const Icon(Icons.help_outline, size: 18),
            title: Text(
              '${_text(item['label'])} · ${_text(_groupTitle(_text(item['category'])))}',
            ),
            subtitle: Text(_text(item['reason'])),
          ),
      Text(
        '缺失清单只代表模型没有在原文中找到对应内容，不会用猜测补齐。',
        style: theme.textTheme.bodySmall,
      ),
    ];
  }

  List<Widget> _reproGroup(
    BuildContext context,
    String category,
    String title,
    List<Map<String, dynamic>> items,
  ) {
    final theme = Theme.of(context);
    final groupItems = [
      for (final item in items)
        if (_text(item['category']) == category) item,
    ];
    if (groupItems.isEmpty) return const [];
    return [
      _sectionTitle(context, title),
      for (final item in groupItems)
        Card(
          margin: const EdgeInsets.only(bottom: 8),
          child: Padding(
            padding: const EdgeInsets.all(10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Expanded(
                      child: Text(
                        _text(item['label']),
                        style: const TextStyle(fontWeight: FontWeight.w700),
                      ),
                    ),
                    StatusBadge(
                      label: _reproKindLabels[_text(item['kind'])] ?? _text(item['kind']),
                      tone: _text(item['kind']) == 'author_stated'
                          ? BadgeTone.success
                          : BadgeTone.neutral,
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                if (_text(item['value']).isNotEmpty)
                  SelectableText(_text(item['value'])),
                if (_text(item['quote']).isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: theme.colorScheme.surfaceContainerLow,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: SelectableText(
                      '「${_text(item['quote'])}」',
                      style: theme.textTheme.bodySmall,
                    ),
                  ),
                ],
                if (!_bool(item['supported']))
                  Text(
                    '推断项：没有服务端校验通过的原文引用。',
                    style: theme.textTheme.bodySmall,
                  ),
                for (final evidence in _maps(item['evidence']))
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '证据 · ${_text(evidence['paper_title'], '本文')} · '
                          'v${_text(evidence['version_id'])} · 第 ${_int(evidence['page_no'])} 页 · 块 ${_int(evidence['seq'])}',
                          style: theme.textTheme.bodySmall,
                        ),
                        SelectableText(
                          _text(evidence['text']),
                          style: theme.textTheme.bodySmall,
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ),
    ];
  }

  String _groupTitle(String category) {
    for (final group in _reproGroups) {
      if (group.$1 == category) return group.$2;
    }
    return category;
  }
}
