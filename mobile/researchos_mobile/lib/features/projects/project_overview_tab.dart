import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../state/app_state.dart';
import '../../ui/widgets.dart';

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

class _ProjectOverviewData {
  const _ProjectOverviewData({
    required this.project,
    required this.events,
    required this.card,
  });

  final Project project;
  final List<dynamic> events;
  final OverviewProject? card;
}

Future<_ProjectOverviewData> _loadProjectOverview(
  AppState state,
  String projectId,
  String workspaceId,
) async {
  final results = await Future.wait<dynamic>([
    state.api.get('/projects/$projectId'),
    state.api.get('/projects/$projectId/events?limit=20'),
    state.api.get('/workspaces/$workspaceId/overview'),
  ]);
  OverviewProject? card;
  for (final item in Overview.fromJson(results[2]).projects) {
    if (item.id == projectId) {
      card = item;
      break;
    }
  }
  return _ProjectOverviewData(
    project: Project.fromJson(results[0], workspaceId: workspaceId),
    events: jsonList(results[1]),
    card: card,
  );
}

Future<Project?> _openEditProjectDialog(
  BuildContext context,
  Project project,
  Future<void> Function() reload,
) async {
  final saved = await showDialog<Project>(
    context: context,
    builder: (_) => _ProjectEditDialog(project: project),
  );
  if (saved != null) {
    if (context.mounted) await reload();
    if (context.mounted) showSuccessSnack(context, '项目信息已更新');
  }
  return saved;
}

Future<Project?> _toggleArchive(
  BuildContext context,
  Project project,
  Future<void> Function() reload, {
  required bool archive,
}) async {
  if (archive) {
    final confirmed = await confirmAction(
      context,
      title: '归档项目',
      message: '归档后项目变为只读，文献、任务和成员仍可查看。确认归档？',
      confirmLabel: '归档',
      destructive: true,
    );
    if (!confirmed) return null;
    if (!context.mounted) return null;
  }
  final state = AppScope.read(context);
  try {
    final data = await state.api.patch('/projects/${project.id}', {
      'expected_version': project.version,
      'status': archive ? 'archived' : 'active',
    });
    if (context.mounted) await reload();
    if (context.mounted) {
      showSuccessSnack(context, archive ? '项目已归档' : '项目已恢复');
    }
    return Project.fromJson(data, workspaceId: project.workspaceId);
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
      return null;
    }
    if (context.mounted) showErrorSnack(context, error);
    return null;
  }
}

class ProjectOverviewTab extends StatelessWidget {
  const ProjectOverviewTab({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
    this.onProjectChanged,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;
  final ValueChanged<Project>? onProjectChanged;

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    return ResourceView<_ProjectOverviewData>(
      key: ValueKey('project-overview:${project.id}'),
      loadingLabel: '正在加载项目概览…',
      load: () => _guard(
        state,
        () => _loadProjectOverview(state, project.id, workspace.id),
      ),
      builder: (context, data, reload) =>
          _buildContent(context, data, reload),
    );
  }

  Widget _buildContent(
    BuildContext context,
    _ProjectOverviewData data,
    Future<void> Function() reload,
  ) {
    final theme = Theme.of(context);
    final live = data.project;
    final canEdit = canWrite && !live.archived;
    final canRestore = live.archived && workspace.canWrite;
    return RefreshIndicator(
      onRefresh: reload,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '项目概览',
            subtitle: workspace.name,
            actions: [
              IconButton(
                tooltip: '刷新概览',
                onPressed: reload,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          if (live.archived || !workspace.canWrite)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: _Notice(
                icon: live.archived ? Icons.lock_outline : Icons.visibility_outlined,
                text: live.archived
                    ? '项目已归档，只读。'
                    : '你是只读成员，可以查看项目内容，但不能修改。',
              ),
            ),
          Panel(
            title: '状态',
            trailing: StatusBadge(
              label: live.archived ? '已归档' : '进行中',
              tone: statusTone(live.status),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                InfoRow(
                  '项目名称',
                  live.name,
                  icon: Icons.folder_outlined,
                ),
                InfoRow(
                  '版本',
                  'v${live.version}',
                  icon: Icons.commit_outlined,
                ),
                InfoRow(
                  '更新时间',
                  formatTime(live.updatedAt),
                  icon: Icons.schedule_outlined,
                ),
                if (data.card != null) ...[
                  InfoRow(
                    '文献',
                    '${data.card!.paperCount}（已解析 ${data.card!.parsedPaperCount}，'
                    '有笔记 ${data.card!.notedPaperCount}）',
                    icon: Icons.menu_book_outlined,
                  ),
                  InfoRow(
                    '任务',
                    _taskSummary(data.card!),
                    icon: Icons.checklist_outlined,
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 12),
          Panel(
            title: '研究目标与背景',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '研究目标',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  live.goal.isEmpty ? '未填写研究目标' : live.goal,
                  style: theme.textTheme.bodyMedium,
                ),
                const SizedBox(height: 14),
                Text(
                  '研究背景',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  live.background.isEmpty ? '未填写研究背景' : live.background,
                  style: theme.textTheme.bodyMedium,
                ),
              ],
            ),
          ),
          if (canEdit || canRestore) ...[
            const SizedBox(height: 12),
            Panel(
              title: '项目操作',
              child: Wrap(
                spacing: 10,
                runSpacing: 10,
                children: [
                  if (canEdit)
                    FilledButton.tonalIcon(
                      onPressed: () async {
                        final updated = await _openEditProjectDialog(
                          context,
                          live,
                          reload,
                        );
                        if (updated != null) onProjectChanged?.call(updated);
                      },
                      icon: const Icon(Icons.edit_outlined),
                      label: const Text('编辑项目'),
                    ),
                  if (canEdit)
                    OutlinedButton.icon(
                      onPressed: () async {
                        final updated = await _toggleArchive(
                          context,
                          live,
                          reload,
                          archive: true,
                        );
                        if (updated != null) onProjectChanged?.call(updated);
                      },
                      icon: const Icon(Icons.archive_outlined),
                      label: const Text('归档项目'),
                    ),
                  if (canRestore)
                    FilledButton.tonalIcon(
                      onPressed: () async {
                        final updated = await _toggleArchive(
                          context,
                          live,
                          reload,
                          archive: false,
                        );
                        if (updated != null) onProjectChanged?.call(updated);
                      },
                      icon: const Icon(Icons.unarchive_outlined),
                      label: const Text('恢复项目'),
                    ),
                ],
              ),
            ),
          ],
          const SizedBox(height: 12),
          _progressPanel(context, data.card),
          const SizedBox(height: 12),
          _eventsPanel(context, data.events, reload),
        ],
      ),
    );
  }

  Widget _progressPanel(BuildContext context, OverviewProject? card) {
    final theme = Theme.of(context);
    if (card == null) {
      return const Panel(
        title: '任务进度',
        child: EmptyView(
          message: '暂时无法获取项目统计',
          icon: Icons.insights_outlined,
        ),
      );
    }
    final progress = jsonMap(card.raw['progress']);
    final percent = card.progressPercent;
    final completed = optionalInt(progress['completed_tasks']) ?? 0;
    final eligible = optionalInt(progress['eligible_tasks']) ?? 0;
    final waiting = optionalInt(progress['waiting_tasks']) ?? 0;
    final overdue = optionalInt(progress['overdue_tasks']) ?? 0;
    final milestones = jsonMap(progress['milestones']);
    final accepted = optionalInt(milestones['accepted']) ?? 0;
    final planned = optionalInt(milestones['planned']) ?? 0;
    final milestoneOverdue = optionalInt(milestones['overdue']) ?? 0;
    return Panel(
      title: '任务进度',
      subtitle: '统计口径由服务端计算。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (percent == null)
            Text(
              '未开始统计（暂无任务或任务均已取消）',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else ...[
            Row(
              children: [
                Expanded(
                  child: Text(
                    '任务进度 ${percent.round()}%',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Text(
                  '已完成 $completed / $eligible',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: (percent / 100).clamp(0, 1).toDouble(),
                minHeight: 8,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '等待前置 $waiting · 逾期 $overdue',
              style: theme.textTheme.bodySmall?.copyWith(
                color: waiting + overdue > 0
                    ? theme.colorScheme.error
                    : theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          const SizedBox(height: 10),
          Text(
            accepted + planned > 0
                ? '里程碑：已验收 $accepted / ${accepted + planned} · '
                    '待验收 $planned · 逾期 $milestoneOverdue'
                : '里程碑：暂无里程碑',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  Widget _eventsPanel(
    BuildContext context,
    List<dynamic> events,
    Future<void> Function() reload,
  ) {
    final theme = Theme.of(context);
    return Panel(
      title: '最近动态',
      trailing: TextButton.icon(
        onPressed: reload,
        icon: const Icon(Icons.refresh, size: 18),
        label: const Text('刷新'),
      ),
      child: events.isEmpty
          ? const EmptyView(message: '还没有活动。', icon: Icons.history)
          : Column(
              children: [
                for (final raw in events)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(
                          child: Text(
                            _eventLabel(textOf(jsonMap(raw)['event_type'])),
                            style: theme.textTheme.bodyMedium,
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          formatTime(dateOf(jsonMap(raw)['created_at'])),
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }

  String _taskSummary(OverviewProject card) {
    final tasks = card.tasks;
    final open = (tasks['todo'] ?? 0) +
        (tasks['doing'] ?? 0) +
        (tasks['blocked'] ?? 0);
    final done = tasks['done'] ?? 0;
    return '未完成 $open · 已完成 $done · 逾期 ${tasks['overdue'] ?? 0}';
  }
}

class _Notice extends StatelessWidget {
  const _Notice({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.tertiaryContainer.withValues(alpha: 0.6),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 18, color: theme.colorScheme.onTertiaryContainer),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onTertiaryContainer,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _ProjectEditDialog extends StatefulWidget {
  const _ProjectEditDialog({required this.project});

  final Project project;

  @override
  State<_ProjectEditDialog> createState() => _ProjectEditDialogState();
}

class _ProjectEditDialogState extends State<_ProjectEditDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _name;
  late final TextEditingController _goal;
  late final TextEditingController _background;
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _name = TextEditingController(text: widget.project.name);
    _goal = TextEditingController(text: widget.project.goal);
    _background = TextEditingController(text: widget.project.background);
  }

  @override
  void dispose() {
    _name.dispose();
    _goal.dispose();
    _background.dispose();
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
      final data = await state.api.patch('/projects/${widget.project.id}', {
        'expected_version': widget.project.version,
        'name': _name.text.trim(),
        'goal': _goal.text.trim(),
        'background': _background.text.trim(),
      });
      if (!mounted) return;
      Navigator.of(context).pop(
        Project.fromJson(data, workspaceId: widget.project.workspaceId),
      );
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        if (mounted) Navigator.of(context).pop();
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
      title: const Text('编辑项目'),
      content: SizedBox(
        width: 460,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextFormField(
                  controller: _name,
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
                    labelText: '研究目标',
                    alignLabelWithHint: true,
                  ),
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _background,
                  minLines: 3,
                  maxLines: 8,
                  decoration: const InputDecoration(
                    labelText: '研究背景',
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
          onPressed: _saving ? null : () => Navigator.of(context).pop(),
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
              : const Text('保存'),
        ),
      ],
    );
  }
}
