import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

const _taskPageSize = 20;
const _taskStatuses = ['todo', 'doing', 'blocked', 'done', 'cancelled'];
const _taskPriorities = ['low', 'normal', 'high'];

class TasksTab extends StatelessWidget {
  const TasksTab({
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
    return _TasksView(
      project: project,
      workspace: workspace,
      canWrite: canWrite && project.active,
    );
  }
}

class _TasksView extends StatefulWidget {
  const _TasksView({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_TasksView> createState() => _TasksViewState();
}

class _TasksViewState extends State<_TasksView> {
  late Future<_TasksData> _future;
  String? _assignee;
  int _offset = 0;

  @override
  void initState() {
    super.initState();
    _future = _fetch();
  }

  Future<_TasksData> _fetch() async {
    final state = AppScope.read(context);
    final query = StringBuffer('?limit=$_taskPageSize&offset=$_offset');
    if (_assignee != null) {
      query.write('&assignee=${Uri.encodeQueryComponent(_assignee!)}');
    }
    try {
      final results = await Future.wait([
        state.api.get('/projects/${widget.project.id}/tasks$query'),
        state.api.get('/workspaces/${widget.workspace.id}/members'),
        state.api.get('/projects/${widget.project.id}/papers?limit=200'),
      ]);
      final page = jsonMap(results[0]);
      final counts = <String, int>{};
      for (final entry in jsonMap(page['counts']).entries) {
        counts[entry.key] = optionalInt(entry.value) ?? 0;
      }
      return _TasksData(
        items: jsonList(page['items']).map(TaskItem.fromJson).toList(),
        total: optionalInt(page['total']) ?? 0,
        limit: optionalInt(page['limit']) ?? _taskPageSize,
        counts: counts,
        members: jsonList(results[1]).map(Member.fromJson).toList(),
        papers: jsonList(jsonMap(results[2])['items'])
            .map((item) => Paper.fromJson(item, projectId: widget.project.id))
            .toList(),
      );
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await state.expireSession();
      }
      rethrow;
    }
  }

  void _reload() {
    setState(() {
      _future = _fetch();
    });
  }

  void _setAssignee(String? value) {
    setState(() {
      _assignee = value;
      _offset = 0;
      _future = _fetch();
    });
  }

  void _goToOffset(int offset) {
    setState(() {
      _offset = offset < 0 ? 0 : offset;
      _future = _fetch();
    });
  }

  Future<void> _refresh() async {
    if (!mounted) return;
    final future = _fetch();
    if (!mounted) return;
    setState(() => _future = future);
    try {
      await future;
    } catch (_) {
      // The FutureBuilder renders the failure with a retry action.
    }
  }

  Future<void> _openCreate(_TasksData data) async {
    final changed = await showDialog<bool>(
      context: context,
      builder: (context) => _TaskEditorDialog(
        project: widget.project,
        members: data.members,
        papers: data.papers,
      ),
    );
    if (changed == true && mounted) {
      setState(() {
        _offset = 0;
        _future = _fetch();
      });
      showSuccessSnack(context, '任务已创建');
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return FutureBuilder<_TasksData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '加载任务…');
        }
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorView(error: snapshot.error!, onRetry: _reload),
          );
        }
        final data = snapshot.data!;
        final grouped = <String, List<TaskItem>>{
          for (final status in _taskStatuses) status: [],
        };
        for (final task in data.items) {
          grouped.putIfAbsent(task.status, () => []).add(task);
        }
        final statusOrder = [
          ..._taskStatuses,
          ...grouped.keys.where((key) => !_taskStatuses.contains(key)),
        ];
        return RefreshIndicator(
          onRefresh: _refresh,
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.all(16),
            children: [
              PageHeader(
                title: '任务',
                subtitle: data.total == 0 ? '项目任务' : '共 ${data.total} 个任务',
                actions: [
                  IconButton(
                    tooltip: '刷新任务',
                    onPressed: _reload,
                    icon: const Icon(Icons.refresh),
                  ),
                ],
              ),
              if (widget.project.archived || !widget.canWrite)
                _ReadOnlyBanner(
                  archived: widget.project.archived,
                  label: widget.project.archived
                      ? '项目已归档，任务只读。'
                      : '当前角色只能查看任务。',
                ),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final status in _taskStatuses)
                    StatusBadge(
                      label:
                          '${taskStatusLabel(status)} ${data.counts[status] ?? 0}',
                      tone: statusTone(status),
                    ),
                  if ((data.counts['overdue'] ?? 0) > 0)
                    StatusBadge(
                      label: '逾期 ${data.counts['overdue']}',
                      tone: BadgeTone.danger,
                    ),
                ],
              ),
              const SizedBox(height: 14),
              Row(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Expanded(
                    child: DropdownButtonFormField<String>(
                      isExpanded: true,
                      initialValue: _assignee ?? '',
                      decoration: const InputDecoration(
                        labelText: '负责人筛选',
                        prefixIcon: Icon(Icons.person_search_outlined),
                      ),
                      items: [
                        const DropdownMenuItem(value: '', child: Text('全部任务')),
                        const DropdownMenuItem(
                          value: 'none',
                          child: Text('未分配'),
                        ),
                        for (final member in data.members)
                          DropdownMenuItem(
                            value: member.userId,
                            child: Text(
                              member.displayName,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                      onChanged: (value) => _setAssignee(
                        value == null || value.isEmpty ? null : value,
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  FilledButton.icon(
                    onPressed: widget.canWrite ? () => _openCreate(data) : null,
                    icon: const Icon(Icons.add),
                    label: const Text('新建'),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              if (data.items.isEmpty)
                EmptyView(
                  message: _assignee == null ? '还没有任务。' : '这个筛选下还没有任务。',
                  icon: Icons.task_alt_outlined,
                )
              else
                for (final status in statusOrder)
                  if ((grouped[status] ?? const []).isNotEmpty) ...[
                    Padding(
                      padding: const EdgeInsets.only(top: 8, bottom: 6),
                      child: Row(
                        children: [
                          StatusBadge(
                            label: taskStatusLabel(status),
                            tone: statusTone(status),
                          ),
                          const SizedBox(width: 8),
                          Text(
                            '${(grouped[status] ?? const []).length} 个',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ),
                    ),
                    for (final task in grouped[status] ?? const <TaskItem>[])
                      _TaskCard(
                        key: ValueKey(task.id),
                        task: task,
                        project: widget.project,
                        canWrite: widget.canWrite,
                        members: data.members,
                        papers: data.papers,
                        onChanged: _refresh,
                      ),
                  ],
              if (data.total > data.limit || _offset > 0)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: Row(
                    children: [
                      TextButton(
                        onPressed: _offset > 0
                            ? () => _goToOffset(_offset - _taskPageSize)
                            : null,
                        child: const Text('上一页'),
                      ),
                      Expanded(
                        child: Text(
                          '第 ${_offset ~/ _taskPageSize + 1} 页 · 共 ${data.total} 条',
                          textAlign: TextAlign.center,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ),
                      TextButton(
                        onPressed: _offset + _taskPageSize < data.total
                            ? () => _goToOffset(_offset + _taskPageSize)
                            : null,
                        child: const Text('下一页'),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

class _TasksData {
  const _TasksData({
    required this.items,
    required this.total,
    required this.limit,
    required this.counts,
    required this.members,
    required this.papers,
  });

  final List<TaskItem> items;
  final int total;
  final int limit;
  final Map<String, int> counts;
  final List<Member> members;
  final List<Paper> papers;
}

class _ReadOnlyBanner extends StatelessWidget {
  const _ReadOnlyBanner({required this.archived, required this.label});

  final bool archived;
  final String label;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: scheme.tertiaryContainer,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        children: [
          Icon(
            archived ? Icons.archive_outlined : Icons.lock_outline,
            size: 18,
            color: scheme.onTertiaryContainer,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              label,
              style: TextStyle(color: scheme.onTertiaryContainer),
            ),
          ),
        ],
      ),
    );
  }
}

class _TaskCard extends StatefulWidget {
  const _TaskCard({
    super.key,
    required this.task,
    required this.project,
    required this.canWrite,
    required this.members,
    required this.papers,
    required this.onChanged,
  });

  final TaskItem task;
  final Project project;
  final bool canWrite;
  final List<Member> members;
  final List<Paper> papers;
  final Future<void> Function() onChanged;

  @override
  State<_TaskCard> createState() => _TaskCardState();
}

class _TaskCardState extends State<_TaskCard> {
  bool _busy = false;
  ApiException? _error;

  String get _url => '/projects/${widget.project.id}/tasks/${widget.task.id}';

  Future<bool> _patch(Map<String, dynamic> body) async {
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api.patch(_url, body);
      if (mounted) await widget.onChanged();
      return true;
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return false;
      }
      if (mounted) {
        setState(() => _error = error);
      }
      return false;
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  Future<void> _changeStatus(String next) async {
    if (next == widget.task.status) return;
    if (next == 'blocked') {
      final changed = await showDialog<bool>(
        context: context,
        builder: (context) => _BlockedReasonDialog(
          projectId: widget.project.id,
          task: widget.task,
        ),
      );
      if (changed == true && mounted) {
        await widget.onChanged();
      }
      return;
    }
    await _patch({'expected_version': widget.task.version, 'status': next});
  }

  Future<void> _edit() async {
    final changed = await showDialog<bool>(
      context: context,
      builder: (context) => _TaskEditorDialog(
        project: widget.project,
        task: widget.task,
        members: widget.members,
        papers: widget.papers,
      ),
    );
    if (changed == true && mounted) {
      await widget.onChanged();
    }
  }

  Future<void> _delete() async {
    final confirmed = await confirmAction(
      context,
      title: '删除任务',
      message: '删除这个任务？此操作不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api.delete(_url);
      if (mounted) await widget.onChanged();
      if (mounted) showSuccessSnack(context, '任务已删除');
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() => _error = error);
      }
    } finally {
      if (mounted) {
        setState(() => _busy = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final task = widget.task;
    final dependencies = jsonList(
      task.raw['dependencies'],
    ).map(_TaskRef.fromJson).toList();
    final blockedReason = optionalText(task.raw['blocked_reason']);
    final paperId = optionalText(task.raw['paper_id']);
    final paperTitle = optionalText(task.raw['paper_title']) ?? '（标题未知）';
    final assigneeActive = task.raw['assignee_active'] != false;
    final origin = textOf(task.raw['origin']);
    final startDate = optionalText(task.raw['start_date']);
    final assignee = task.assigneeId == null
        ? '未分配'
        : '${task.assigneeName ?? '未知用户'}${assigneeActive ? '' : '（已不是成员）'}';

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Text(
                    task.title,
                    style: theme.textTheme.titleMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (_busy)
                  const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                StatusBadge(
                  label: taskStatusLabel(task.status),
                  tone: statusTone(task.status),
                ),
                if (origin == 'ai_draft')
                  const StatusBadge(label: 'AI 草案', tone: BadgeTone.info),
                if (task.overdue)
                  const StatusBadge(label: '已逾期', tone: BadgeTone.danger),
                if (task.priority != 'normal')
                  StatusBadge(
                    label: '优先级 ${priorityLabel(task.priority)}',
                    tone: task.priority == 'high'
                        ? BadgeTone.danger
                        : BadgeTone.warning,
                  ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              assignee,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (startDate != null || task.dueDate != null)
              Text(
                [
                  if (startDate != null) '开始 $startDate',
                  if (task.dueDate != null) '期限 ${task.dueDate}',
                ].join(' · '),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: task.overdue
                      ? theme.colorScheme.error
                      : theme.colorScheme.onSurfaceVariant,
                ),
              ),
            if (paperId != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Row(
                  children: [
                    Icon(
                      Icons.article_outlined,
                      size: 15,
                      color: theme.colorScheme.outline,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        paperTitle,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall,
                      ),
                    ),
                  ],
                ),
              ),
            if (blockedReason != null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  '受阻：$blockedReason',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            if (task.description.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  task.description,
                  style: theme.textTheme.bodyMedium,
                ),
              ),
            if (dependencies.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '前置任务',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 4),
                    for (final dependency in dependencies)
                      Text(
                        '· ${dependency.title}（${taskStatusLabel(dependency.status)}）',
                        style: theme.textTheme.bodySmall,
                      ),
                  ],
                ),
              ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: ErrorView(error: _error!),
              ),
            if (widget.canWrite && task.editable) ...[
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: DropdownButton<String>(
                      value: task.status,
                      isDense: true,
                      underline: const SizedBox.shrink(),
                      items: [
                        for (final status in _taskStatuses)
                          DropdownMenuItem(
                            value: status,
                            child: Text(taskStatusLabel(status)),
                          ),
                      ],
                      onChanged: _busy
                          ? null
                          : (value) {
                              if (value != null) _changeStatus(value);
                            },
                    ),
                  ),
                  IconButton(
                    tooltip: '编辑任务',
                    onPressed: _busy ? null : _edit,
                    icon: const Icon(Icons.edit_outlined),
                  ),
                  if (task.deletable)
                    IconButton(
                      tooltip: '删除任务',
                      onPressed: _busy ? null : _delete,
                      icon: Icon(
                        Icons.delete_outline,
                        color: theme.colorScheme.error,
                      ),
                    ),
                ],
              ),
            ] else if (widget.canWrite && task.deletable) ...[
              const SizedBox(height: 10),
              Align(
                alignment: Alignment.centerRight,
                child: IconButton(
                  tooltip: '删除任务',
                  onPressed: _busy ? null : _delete,
                  icon: Icon(
                    Icons.delete_outline,
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _BlockedReasonDialog extends StatefulWidget {
  const _BlockedReasonDialog({required this.projectId, required this.task});

  final String projectId;
  final TaskItem task;

  @override
  State<_BlockedReasonDialog> createState() => _BlockedReasonDialogState();
}

class _BlockedReasonDialogState extends State<_BlockedReasonDialog> {
  final _formKey = GlobalKey<FormState>();
  final _reason = TextEditingController();
  bool _busy = false;
  ApiException? _error;

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api
          .patch('/projects/${widget.projectId}/tasks/${widget.task.id}', {
            'expected_version': widget.task.version,
            'status': 'blocked',
            'blocked_reason': _reason.text.trim(),
          });
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _busy = false;
          _error = error;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('标为阻塞'),
      content: Form(
        key: _formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextFormField(
              controller: _reason,
              autofocus: true,
              enabled: !_busy,
              maxLength: 500,
              decoration: const InputDecoration(labelText: '受阻原因'),
              validator: (value) =>
                  (value == null || value.trim().isEmpty) ? '请填写受阻原因' : null,
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: ErrorView(error: _error!),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _busy ? null : _save,
          child: _busy
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('标为阻塞'),
        ),
      ],
    );
  }
}

class _TaskRef {
  const _TaskRef({required this.id, required this.title, required this.status});

  final String id;
  final String title;
  final String status;

  factory _TaskRef.fromJson(dynamic value) {
    final map = jsonMap(value);
    return _TaskRef(
      id: textOf(map['id']),
      title: textOf(map['title'], '未命名任务'),
      status: textOf(map['status'], 'todo'),
    );
  }
}

class _TaskEditorDialog extends StatefulWidget {
  const _TaskEditorDialog({
    required this.project,
    required this.members,
    required this.papers,
    this.task,
  });

  final Project project;
  final TaskItem? task;
  final List<Member> members;
  final List<Paper> papers;

  @override
  State<_TaskEditorDialog> createState() => _TaskEditorDialogState();
}

class _TaskEditorDialogState extends State<_TaskEditorDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _title;
  late final TextEditingController _description;
  late final TextEditingController _reason;
  late final TextEditingController _startDate;
  late final TextEditingController _dueDate;
  late String _priority;
  late String _assigneeId;
  late String _paperId;
  final Map<String, String> _selectedDependencies = {};
  late Future<List<_TaskRef>> _dependencyOptions;
  bool _busy = false;
  ApiException? _error;

  bool get _editing => widget.task != null;

  @override
  void initState() {
    super.initState();
    final task = widget.task;
    _title = TextEditingController(text: task?.title ?? '');
    _description = TextEditingController(text: task?.description ?? '');
    _reason = TextEditingController(
      text: optionalText(task?.raw['blocked_reason']) ?? '',
    );
    _startDate = TextEditingController(
      text: optionalText(task?.raw['start_date']) ?? '',
    );
    _dueDate = TextEditingController(text: task?.dueDate ?? '');
    _priority = task?.priority ?? 'normal';
    _assigneeId = task?.assigneeId ?? '';
    _paperId = optionalText(task?.raw['paper_id']) ?? '';
    for (final item in jsonList(task?.raw['dependencies'])) {
      final ref = _TaskRef.fromJson(item);
      if (ref.id.isNotEmpty) _selectedDependencies[ref.id] = ref.title;
    }
    _dependencyOptions = _loadDependencies();
  }

  @override
  void dispose() {
    _title.dispose();
    _description.dispose();
    _reason.dispose();
    _startDate.dispose();
    _dueDate.dispose();
    super.dispose();
  }

  Future<List<_TaskRef>> _loadDependencies() async {
    final state = AppScope.read(context);
    final suffix = _editing ? '?exclude_id=${widget.task!.id}' : '';
    try {
      final payload = await state.api.get(
        '/projects/${widget.project.id}/tasks/dependency-options$suffix',
      );
      return jsonList(payload).map(_TaskRef.fromJson).toList();
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await state.expireSession();
      }
      rethrow;
    }
  }

  void _retryDependencies() {
    setState(() {
      _dependencyOptions = _loadDependencies();
    });
  }

  Future<void> _pickDate(TextEditingController controller) async {
    final current = DateTime.tryParse(controller.text);
    final picked = await showDatePicker(
      context: context,
      initialDate: current ?? DateTime.now(),
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (picked != null && mounted) {
      setState(() {
        controller.text =
            '${picked.year.toString().padLeft(4, '0')}-'
            '${picked.month.toString().padLeft(2, '0')}-'
            '${picked.day.toString().padLeft(2, '0')}';
      });
    }
  }

  Widget _dateField({
    required String label,
    required TextEditingController controller,
  }) {
    return TextFormField(
      controller: controller,
      readOnly: true,
      decoration: InputDecoration(
        labelText: label,
        hintText: 'yyyy-MM-dd',
        suffixIcon: controller.text.isEmpty
            ? const Icon(Icons.calendar_today_outlined)
            : IconButton(
                tooltip: '清除日期',
                icon: const Icon(Icons.clear),
                onPressed: () => setState(controller.clear),
              ),
      ),
      onTap: () => _pickDate(controller),
    );
  }

  List<DropdownMenuItem<String>> _assigneeItems() {
    final memberIds = widget.members.map((member) => member.userId).toSet();
    final items = <DropdownMenuItem<String>>[
      const DropdownMenuItem(value: '', child: Text('未分配')),
      for (final member in widget.members)
        DropdownMenuItem(
          value: member.userId,
          child: Text(
            member.displayName,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ),
    ];
    if (_assigneeId.isNotEmpty && !memberIds.contains(_assigneeId)) {
      items.add(
        DropdownMenuItem(
          value: _assigneeId,
          child: Text('${widget.task?.assigneeName ?? '未知用户'}（已不是成员）'),
        ),
      );
    }
    return items;
  }

  List<DropdownMenuItem<String>> _paperItems() {
    final paperIds = widget.papers.map((paper) => paper.id).toSet();
    return [
      const DropdownMenuItem(value: '', child: Text('不关联文献')),
      if (_paperId.isNotEmpty && !paperIds.contains(_paperId))
        DropdownMenuItem(
          value: _paperId,
          child: Text(
            optionalText(widget.task?.raw['paper_title']) ?? '（当前关联文献）',
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ),
      for (final paper in widget.papers)
        DropdownMenuItem(
          value: paper.id,
          child: Text(
            paper.title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ),
    ];
  }

  Future<void> _save() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    if (widget.task?.status == 'blocked' && _reason.text.trim().isEmpty) {
      setState(() {
        _error = const ApiException(
          422,
          'blocked_reason_required',
          'a blocked task needs a reason',
        );
      });
      return;
    }
    final start = _startDate.text.trim();
    final due = _dueDate.text.trim();
    if (start.isNotEmpty && due.isNotEmpty && start.compareTo(due) > 0) {
      setState(() {
        _error = const ApiException(
          422,
          'invalid_date_range',
          'the start date must not be after the due date',
        );
      });
      return;
    }
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    final body = <String, dynamic>{
      if (_editing) 'expected_version': widget.task!.version,
      'title': _title.text.trim(),
      'description': _description.text.trim(),
      'priority': _priority,
      'assignee_id': _assigneeId.isEmpty ? null : _assigneeId,
      'start_date': start.isEmpty ? null : start,
      'due_date': due.isEmpty ? null : due,
      'paper_id': _paperId.isEmpty ? null : _paperId,
      'dependency_ids': _selectedDependencies.keys.toList(),
    };
    if (widget.task?.status == 'blocked') {
      body['blocked_reason'] = _reason.text.trim();
    }
    try {
      if (_editing) {
        await state.api.patch(
          '/projects/${widget.project.id}/tasks/${widget.task!.id}',
          body,
        );
      } else {
        await state.api.post(
          '/projects/${widget.project.id}/tasks',
          body: body,
        );
      }
      if (mounted) Navigator.pop(context, true);
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _busy = false;
          _error = error;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
      title: Text(_editing ? '编辑任务' : '新建任务'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 480),
        child: SingleChildScrollView(
          child: Form(
            key: _formKey,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              mainAxisSize: MainAxisSize.min,
              children: [
                TextFormField(
                  controller: _title,
                  enabled: !_busy,
                  maxLength: 200,
                  decoration: const InputDecoration(
                    labelText: '标题',
                    counterText: '',
                  ),
                  validator: (value) => (value == null || value.trim().isEmpty)
                      ? '请填写任务标题'
                      : null,
                ),
                const SizedBox(height: 12),
                TextFormField(
                  controller: _description,
                  enabled: !_busy,
                  maxLength: 5000,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: '说明',
                    alignLabelWithHint: true,
                  ),
                ),
                if (widget.task?.status == 'blocked') ...[
                  const SizedBox(height: 4),
                  TextFormField(
                    controller: _reason,
                    enabled: !_busy,
                    maxLength: 500,
                    decoration: const InputDecoration(labelText: '受阻原因'),
                    validator: (value) =>
                        (value == null || value.trim().isEmpty)
                        ? '请填写受阻原因'
                        : null,
                  ),
                ],
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  isExpanded: true,
                  initialValue: _priority,
                  decoration: const InputDecoration(labelText: '优先级'),
                  items: [
                    for (final priority in _taskPriorities)
                      DropdownMenuItem(
                        value: priority,
                        child: Text(priorityLabel(priority)),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) =>
                            setState(() => _priority = value ?? 'normal'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  isExpanded: true,
                  initialValue: _assigneeId,
                  decoration: const InputDecoration(labelText: '负责人'),
                  items: _assigneeItems(),
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _assigneeId = value ?? ''),
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: _dateField(label: '开始日期', controller: _startDate),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: _dateField(label: '期限', controller: _dueDate),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  isExpanded: true,
                  initialValue: _paperId,
                  decoration: const InputDecoration(labelText: '关联文献'),
                  items: _paperItems(),
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _paperId = value ?? ''),
                ),
                const SizedBox(height: 16),
                Text('前置任务', style: theme.textTheme.titleSmall),
                const SizedBox(height: 6),
                if (_selectedDependencies.isNotEmpty)
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final entry in _selectedDependencies.entries)
                        InputChip(
                          label: Text(
                            entry.value,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                          onDeleted: _busy
                              ? null
                              : () => setState(
                                  () => _selectedDependencies.remove(entry.key),
                                ),
                        ),
                    ],
                  ),
                FutureBuilder<List<_TaskRef>>(
                  future: _dependencyOptions,
                  builder: (context, snapshot) {
                    if (snapshot.connectionState != ConnectionState.done) {
                      return const Padding(
                        padding: EdgeInsets.symmetric(vertical: 8),
                        child: LinearProgressIndicator(),
                      );
                    }
                    if (snapshot.hasError) {
                      return Row(
                        children: [
                          Expanded(
                            child: Text(
                              snapshot.error is ApiException
                                  ? (snapshot.error as ApiException).message
                                  : snapshot.error.toString(),
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: theme.colorScheme.error,
                              ),
                            ),
                          ),
                          TextButton(
                            onPressed: _retryDependencies,
                            child: const Text('重试'),
                          ),
                        ],
                      );
                    }
                    final options = (snapshot.data ?? const <_TaskRef>[])
                        .where(
                          (option) =>
                              !_selectedDependencies.containsKey(option.id),
                        )
                        .toList();
                    if (options.isEmpty) {
                      return Text(
                        '没有可添加的前置任务。',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      );
                    }
                    return Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final option in options)
                          ActionChip(
                            label: Text(
                              '${option.title}（${taskStatusLabel(option.status)}）',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                            onPressed: _busy
                                ? null
                                : () => setState(
                                    () => _selectedDependencies[option.id] =
                                        option.title,
                                  ),
                          ),
                      ],
                    );
                  },
                ),
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: ErrorView(error: _error!),
                  ),
              ],
            ),
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _busy ? null : _save,
          child: _busy
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(_editing ? '保存' : '创建'),
        ),
      ],
    );
  }
}
