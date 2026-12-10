import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../state/app_state.dart';
import '../../ui/widgets.dart';
import '../projects/project_detail_page.dart';

Future<T> _guard<T>(AppState state, Future<T> Function() action) async {
  try {
    return await action();
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
    }
    rethrow;
  }
}

String _eventLabel(String type) => eventLabel(type.replaceAll('.', '_'));

String _countdown(dynamic seconds) {
  final value = seconds is num
      ? seconds.toInt()
      : int.tryParse('${seconds ?? ''}') ?? 0;
  final minutes = value ~/ 60;
  final days = minutes ~/ 1440;
  final hours = (minutes % 1440) ~/ 60;
  if (days > 0) return '还有 $days 天 $hours 小时';
  if (minutes >= 60) return '还有 $hours 小时 ${minutes % 60} 分钟';
  if (minutes >= 1) return '还有 $minutes 分钟';
  return '不到 1 分钟';
}

class _HomeData {
  const _HomeData({
    required this.overview,
    required this.projects,
    required this.workspaceId,
  });

  final Overview overview;
  final List<Project> projects;
  final String workspaceId;
}

Future<_HomeData> _loadHome(AppState state, String workspaceId) async {
  final results = await Future.wait<dynamic>([
    state.api.get('/workspaces/$workspaceId/overview'),
    state.api.get('/workspaces/$workspaceId/projects'),
  ]);
  return _HomeData(
    overview: Overview.fromJson(results[0]),
    projects: jsonList(results[1])
        .map((item) => Project.fromJson(item, workspaceId: workspaceId))
        .toList(),
    workspaceId: workspaceId,
  );
}

Future<void> _refreshWorkspaces(BuildContext context, AppState state) async {
  try {
    await state.refreshWorkspaces();
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
      return;
    }
    if (context.mounted) showErrorSnack(context, error);
  }
}

Future<void> _openCreateProjectDialog(
  BuildContext context,
  Workspace workspace,
  Future<void> Function() reload,
) async {
  final created = await showDialog<bool>(
    context: context,
    builder: (_) => _CreateProjectDialog(workspace: workspace),
  );
  if (created == true) {
    await reload();
    if (context.mounted) showSuccessSnack(context, '项目已创建');
  }
}

class HomePage extends StatefulWidget {
  const HomePage({super.key});

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace;
    if (workspace == null) {
      return ListView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          const EmptyView(
            message: '你还没有加入任何工作区。请联系管理员邀请你，或刷新重试。',
            icon: Icons.workspaces_outline,
          ),
          Center(
            child: FilledButton.tonalIcon(
              onPressed: () => _refreshWorkspaces(context, state),
              icon: const Icon(Icons.refresh),
              label: const Text('刷新工作区'),
            ),
          ),
        ],
      );
    }
    return ResourceView<_HomeData>(
      key: ValueKey('home:${workspace.id}'),
      loadingLabel: '正在加载工作区…',
      load: () => _guard(state, () => _loadHome(state, workspace.id)),
      builder: (context, data, reload) => _HomeContent(
        data: data,
        workspace: workspace,
        reload: reload,
      ),
    );
  }
}

class _HomeContent extends StatelessWidget {
  const _HomeContent({
    required this.data,
    required this.workspace,
    required this.reload,
  });

  final _HomeData data;
  final Workspace workspace;
  final Future<void> Function() reload;

  Overview get overview => data.overview;

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: reload,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          _greetingHero(context, workspace),
          const SizedBox(height: 16),
          _totalsPanel(context),
          const SizedBox(height: 16),
          _schedulePanel(context),
          const SizedBox(height: 16),
          _myTasksPanel(context),
          const SizedBox(height: 16),
          _eventsPanel(context),
          const SizedBox(height: 16),
          _projectsPanel(context),
        ],
      ),
    );
  }

  Widget _greetingHero(BuildContext context, Workspace workspace) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final openTasks = optionalInt(overview.totals['open_tasks']) ?? 0;
    final rawName = AppScope.of(context).user?.displayName.trim() ?? '';
    final name = rawName.isEmpty ? '研究者' : rawName;
    final hour = DateTime.now().hour;
    final greeting = hour < 12
        ? '早上好'
        : hour < 18
        ? '下午好'
        : '晚上好';
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: scheme.primaryContainer.withValues(alpha: 0.55),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: scheme.primary.withValues(alpha: 0.12)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      greeting,
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: scheme.onPrimaryContainer,
                        fontWeight: FontWeight.w700,
                        letterSpacing: 0.4,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.headlineSmall?.copyWith(
                        fontWeight: FontWeight.w800,
                        letterSpacing: -0.4,
                      ),
                    ),
                    const SizedBox(height: 5),
                    Text(
                      '${roleLabel(workspace.role)} · '
                      '${openTasks > 0 ? '$openTasks 个待办等你处理' : '今天没有待办'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: scheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 12),
              Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(
                  color: scheme.surface.withValues(alpha: 0.75),
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Icon(
                  Icons.science_outlined,
                  size: 23,
                  color: scheme.primary,
                ),
              ),
            ],
          ),
          if (workspace.canWrite) ...[
            const SizedBox(height: 16),
            FilledButton.icon(
              onPressed: () =>
                  _openCreateProjectDialog(context, workspace, reload),
              icon: const Icon(Icons.add),
              label: const Text('新建项目'),
            ),
          ] else ...[
            const SizedBox(height: 12),
            Text(
              '你是只读成员，可以查看全部内容，但不能创建或修改项目。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _totalsPanel(BuildContext context) {
    final totals = overview.totals;
    final archived = optionalInt(totals['archived_projects']) ?? 0;
    final parsed = formatCount(totals['parsed_papers']);
    final noted = formatCount(totals['noted_papers']);
    final metrics = <Widget>[
      MetricTile(
        label: '活跃项目',
        value: formatCount(totals['active_projects']),
        icon: Icons.folder_outlined,
      ),
      MetricTile(
        label: '未完成任务',
        value: formatCount(totals['open_tasks']),
        icon: Icons.checklist_outlined,
      ),
      MetricTile(
        label: '逾期任务',
        value: formatCount(totals['overdue_tasks']),
        icon: Icons.alarm_outlined,
      ),
      MetricTile(
        label: '文献',
        value: formatCount(totals['papers']),
        icon: Icons.menu_book_outlined,
      ),
    ];
    return Panel(
      title: '工作区概况',
      subtitle: '数字由服务端统计，只含活跃项目的待办。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          LayoutBuilder(
            builder: (context, constraints) {
              final width = (constraints.maxWidth - 10) / 2;
              return Wrap(
                spacing: 10,
                runSpacing: 10,
                children: [
                  for (final metric in metrics)
                    SizedBox(width: width, child: metric),
                ],
              );
            },
          ),
          const SizedBox(height: 12),
          Text(
            '已解析 $parsed 篇 · 有笔记 $noted 篇'
            '${archived > 0 ? ' · 另有 $archived 个已归档项目' : ''}',
            style: Theme.of(context).textTheme.bodySmall?.copyWith(
              color: Theme.of(context).colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  Widget _schedulePanel(BuildContext context) {
    final meeting = overview.nextMeeting;
    final submission = overview.nextSubmission;
    return Panel(
      title: '接下来',
      subtitle: '组会与投稿节点',
      child: Column(
        children: [
          _scheduleRow(
            context,
            icon: Icons.event_outlined,
            label: '下一次组会',
            title: meeting == null
                ? '还没有安排组会'
                : textOf(meeting['title'], '未命名组会'),
            meta: meeting == null
                ? '可以在项目组会页登记'
                : [
                    textOf(meeting['project_name']),
                    formatTime(dateOf(meeting['starts_at'])),
                    optionalText(meeting['location']) ?? '',
                  ].where((part) => part.trim().isNotEmpty).join(' · '),
            trailing: meeting == null
                ? null
                : _countdown(meeting['seconds_until']),
            muted: meeting == null,
          ),
          const Divider(height: 24),
          _scheduleRow(
            context,
            icon: Icons.send_outlined,
            label: '下一次投稿',
            title: submission == null
                ? '还没有登记投稿'
                : textOf(submission['venue'], '未命名投稿'),
            meta: submission == null
                ? '可以在投稿计划中登记'
                : [
                    textOf(submission['project_name']),
                    formatTime(dateOf(submission['deadline_at'])),
                  ].where((part) => part.trim().isNotEmpty).join(' · '),
            trailing: submission == null
                ? null
                : _countdown(submission['seconds_until']),
            muted: submission == null,
          ),
        ],
      ),
    );
  }

  Widget _scheduleRow(
    BuildContext context, {
    required IconData icon,
    required String label,
    required String title,
    required String meta,
    required String? trailing,
    required bool muted,
  }) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: scheme.surfaceContainerLow,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Icon(
            icon,
            size: 20,
            color: muted ? scheme.outline : scheme.primary,
          ),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                label,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: scheme.onSurfaceVariant,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 0.5,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (meta.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 3),
                  child: Text(
                    meta,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ),
            ],
          ),
        ),
        if (trailing != null) ...[
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 5),
            decoration: BoxDecoration(
              color: scheme.primaryContainer,
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              trailing,
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: scheme.onPrimaryContainer,
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _myTasksPanel(BuildContext context) {
    final myTasks = overview.myTasks;
    final items = jsonList(myTasks['items']);
    final total = optionalInt(myTasks['total']) ?? items.length;
    return Panel(
      title: '我的待办',
      subtitle: total > items.length
          ? '共 $total 个，只显示前 ${items.length} 个'
          : null,
      child: items.isEmpty
          ? const EmptyView(
              message: '没有分给你的未完成任务',
              icon: Icons.task_alt,
            )
          : Column(
              children: [
                for (var index = 0; index < items.length; index++) ...[
                  if (index > 0) const Divider(height: 1),
                  _taskTile(context, jsonMap(items[index])),
                ],
              ],
            ),
    );
  }

  Widget _taskTile(BuildContext context, Map<String, dynamic> task) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final projectId = textOf(task['project_id']);
    Project? target;
    for (final item in data.projects) {
      if (item.id == projectId) {
        target = item;
        break;
      }
    }
    final due = optionalText(task['due_date']);
    final subtitle = _join([
      textOf(task['project_name'], target?.name ?? ''),
      taskStatusLabel(textOf(task['status'], 'todo')),
      '${priorityLabel(textOf(task['priority'], 'normal'))}优先级',
      due == null ? '无期限' : '期限 $due',
    ]);
    final project = target;
    VoidCallback? onTap;
    if (project != null) {
      onTap = () async {
        await Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) =>
                ProjectDetailPage(project: project, workspace: workspace),
          ),
        );
        await reload();
      };
    }
    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 2),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Container(
              width: 34,
              height: 34,
              decoration: BoxDecoration(
                color: scheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(
                Icons.task_alt_outlined,
                size: 18,
                color: scheme.primary,
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: Text(
                          textOf(task['title'], '未命名任务'),
                          style: theme.textTheme.bodyMedium?.copyWith(
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      if (boolOf(task['overdue'])) ...[
                        const SizedBox(width: 8),
                        const StatusBadge(label: '已逾期', tone: BadgeTone.danger),
                      ],
                    ],
                  ),
                  const SizedBox(height: 3),
                  Text(
                    subtitle,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: scheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ),
            if (onTap != null) ...[
              const SizedBox(width: 4),
              Icon(Icons.chevron_right, size: 18, color: scheme.outline),
            ],
          ],
        ),
      ),
    );
  }

  Widget _eventsPanel(BuildContext context) {
    final events = overview.recentEvents;
    final theme = Theme.of(context);
    return Panel(
      title: '最近动态',
      child: events.isEmpty
          ? const EmptyView(
              message: '还没有动态',
              icon: Icons.history,
            )
          : Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final raw in events)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Container(
                          width: 6,
                          height: 6,
                          margin: const EdgeInsets.only(top: 6),
                          decoration: BoxDecoration(
                            color: theme.colorScheme.primary.withValues(alpha: 0.55),
                            shape: BoxShape.circle,
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            _eventLine(jsonMap(raw)),
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }

  String _eventLine(Map<String, dynamic> event) {
    final actor = textOf(event['actor_name'], '未知用户');
    final project = textOf(event['project_name'], '已删除的项目');
    final type = _eventLabel(textOf(event['event_type']));
    return '$actor 在 $project：$type · ${formatTime(dateOf(event['created_at']))}';
  }

  Widget _projectsPanel(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final cards = <String, OverviewProject>{};
    for (final card in overview.projects) {
      cards[card.id] = card;
    }
    final visible = data.projects.take(3).toList();
    final more = data.projects.length - visible.length;
    Future<void> open(Project project) async {
      await Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) =>
              ProjectDetailPage(project: project, workspace: workspace),
        ),
      );
      await reload();
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Text(
              '研究项目',
              style: theme.textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(width: 8),
            Text(
              '${data.projects.length} 个',
              style: theme.textTheme.bodySmall?.copyWith(
                color: scheme.onSurfaceVariant,
              ),
            ),
            const Spacer(),
            TextButton(
              onPressed: reload,
              child: const Text('刷新'),
            ),
          ],
        ),
        const SizedBox(height: 8),
        if (data.projects.isEmpty)
          Panel(
            child: EmptyView(
              message: workspace.canWrite
                  ? '还没有项目，先创建一个吧。'
                  : '这个工作区还没有项目。',
              icon: Icons.folder_outlined,
            ),
          )
        else ...[
          for (final project in visible)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: ProjectCard(
                project: project,
                card: cards[project.id],
                onTap: () => open(project),
              ),
            ),
          if (more > 0)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '还有 $more 个项目，可在「项目」页查看全部。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: scheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ],
    );
  }
}

String _join(List<String> parts) =>
    parts.where((part) => part.trim().isNotEmpty).join(' · ');

class _CreateProjectDialog extends StatefulWidget {
  const _CreateProjectDialog({required this.workspace});

  final Workspace workspace;

  @override
  State<_CreateProjectDialog> createState() => _CreateProjectDialogState();
}

class _CreateProjectDialogState extends State<_CreateProjectDialog> {
  final _formKey = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _goal = TextEditingController();
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _goal.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    final state = AppScope.read(context);
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await state.api.post(
        '/workspaces/${widget.workspace.id}/projects',
        body: {
          'name': _name.text.trim(),
          'goal': _goal.text.trim(),
        },
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      if (mounted) {
        setState(() {
          _saving = false;
          _error = error.message;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('新建项目'),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextFormField(
                  controller: _name,
                  autofocus: true,
                  maxLength: 200,
                  decoration: const InputDecoration(labelText: '项目名称'),
                  validator: (value) =>
                      (value == null || value.trim().isEmpty) ? '请填写项目名称' : null,
                ),
                const SizedBox(height: 8),
                TextFormField(
                  controller: _goal,
                  minLines: 3,
                  maxLines: 6,
                  decoration: const InputDecoration(
                    labelText: '研究目标（可选）',
                    alignLabelWithHint: true,
                  ),
                ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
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
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('创建'),
        ),
      ],
    );
  }
}
