import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../state/app_state.dart';
import '../../ui/widgets.dart';
import 'project_detail_page.dart';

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

class _ProjectsData {
  const _ProjectsData({required this.projects, required this.overview});

  final List<Project> projects;
  final Overview overview;

  Map<String, OverviewProject> get cards {
    final result = <String, OverviewProject>{};
    for (final card in overview.projects) {
      result[card.id] = card;
    }
    return result;
  }
}

Future<_ProjectsData> _loadProjects(AppState state, String workspaceId) async {
  final results = await Future.wait<dynamic>([
    state.api.get('/workspaces/$workspaceId/projects'),
    state.api.get('/workspaces/$workspaceId/overview'),
  ]);
  return _ProjectsData(
    projects: jsonList(results[0])
        .map((item) => Project.fromJson(item, workspaceId: workspaceId))
        .toList(),
    overview: Overview.fromJson(results[1]),
  );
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

class ProjectsPage extends StatefulWidget {
  const ProjectsPage({super.key});

  @override
  State<ProjectsPage> createState() => _ProjectsPageState();
}

class _ProjectsPageState extends State<ProjectsPage> {
  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace;
    if (workspace == null) {
      return ListView(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          const PageHeader(title: '项目', subtitle: '按工作区查看研究项目'),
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
    return ResourceView<_ProjectsData>(
      key: ValueKey('projects:${workspace.id}'),
      loadingLabel: '正在加载项目…',
      load: () => _guard(state, () => _loadProjects(state, workspace.id)),
      builder: (context, data, reload) => _ProjectsList(
        data: data,
        workspace: workspace,
        reload: reload,
      ),
    );
  }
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

class _ProjectsList extends StatelessWidget {
  const _ProjectsList({
    required this.data,
    required this.workspace,
    required this.reload,
  });

  final _ProjectsData data;
  final Workspace workspace;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    final cards = data.cards;
    return RefreshIndicator(
      onRefresh: reload,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '项目',
            subtitle: '${workspace.name} · ${roleLabel(workspace.role)} · '
                '共 ${data.projects.length} 个项目',
            actions: [
              IconButton(
                tooltip: '刷新项目',
                onPressed: reload,
                icon: const Icon(Icons.refresh),
              ),
              if (workspace.canWrite)
                FilledButton.icon(
                  onPressed: () =>
                      _openCreateProjectDialog(context, workspace, reload),
                  icon: const Icon(Icons.add),
                  label: const Text('新建项目'),
                ),
            ],
          ),
          if (!workspace.canWrite)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: Text(
                '你是只读成员，可以浏览全部项目，但不能创建项目。',
                style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (data.projects.isEmpty)
            Panel(
              child: EmptyView(
                message: workspace.canWrite
                    ? '还没有项目，先创建一个吧。'
                    : '这个工作区还没有项目。',
                icon: Icons.folder_outlined,
              ),
            )
          else
            Panel(
              title: '全部项目',
              subtitle: '下拉可刷新，点击项目进入详情。',
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
              child: Column(
                children: [
                  for (var index = 0;
                      index < data.projects.length;
                      index++) ...[
                    if (index > 0) const Divider(height: 1),
                    _ProjectTile(
                      project: data.projects[index],
                      card: cards[data.projects[index].id],
                      workspace: workspace,
                      reload: reload,
                    ),
                  ],
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _ProjectTile extends StatelessWidget {
  const _ProjectTile({
    required this.project,
    required this.card,
    required this.workspace,
    required this.reload,
  });

  final Project project;
  final OverviewProject? card;
  final Workspace workspace;
  final Future<void> Function() reload;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return InkWell(
      borderRadius: BorderRadius.circular(10),
      onTap: () async {
        await Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) =>
                ProjectDetailPage(project: project, workspace: workspace),
          ),
        );
        await reload();
      },
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 2),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Text(
                    project.name,
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                StatusBadge(
                  label: project.archived ? '已归档' : '进行中',
                  tone: statusTone(project.status),
                ),
                const SizedBox(width: 4),
                Icon(
                  Icons.chevron_right,
                  size: 20,
                  color: theme.colorScheme.outline,
                ),
              ],
            ),
            if (project.goal.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  project.goal,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            const SizedBox(height: 5),
            Text(
              _countsText(card),
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (card?.progressPercent != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Row(
                  children: [
                    Expanded(
                      child: ClipRRect(
                        borderRadius: BorderRadius.circular(999),
                        child: LinearProgressIndicator(
                          value:
                              (card!.progressPercent! / 100).clamp(0, 1).toDouble(),
                          minHeight: 6,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      '${card!.progressPercent!.round()}%',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(
                '更新于 ${formatTime(project.updatedAt)}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

String _countsText(OverviewProject? card) {
  if (card == null) return '暂无项目统计';
  final tasks = card.tasks;
  final open = (tasks['todo'] ?? 0) +
      (tasks['doing'] ?? 0) +
      (tasks['blocked'] ?? 0);
  return '文献 ${card.paperCount} · 已解析 ${card.parsedPaperCount} · '
      '有笔记 ${card.notedPaperCount} · 未完成 $open · 逾期 ${tasks['overdue'] ?? 0}';
}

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
