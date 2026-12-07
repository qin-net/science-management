import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

const _taskPriorities = ['low', 'normal', 'high'];
const _graphPageSize = 200;
const _scheduleLimit = 200;
const _scheduleDays = 56;
const _scheduleShift = 28;

/// Web parity for TaskDrafts, TaskDependencies, TaskGraph and TaskSchedule.
class TaskModulesPage extends StatelessWidget {
  const TaskModulesPage({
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
    return ModuleGroupScaffold(
      title: '任务工具',
      subtitle: project.name,
      tabs: [
        ModuleTab(
          label: 'AI 草案',
          child: _DraftsPanel(
            project: project,
            workspace: workspace,
            canWrite: writable,
          ),
        ),
        ModuleTab(
          label: '任务依赖',
          child: _DependenciesPanel(project: project, canWrite: writable),
        ),
        ModuleTab(
          label: '依赖图',
          child: _GraphPanel(
            project: project,
            workspace: workspace,
            canWrite: writable,
          ),
        ),
        ModuleTab(
          label: '排期',
          child: _SchedulePanel(
            project: project,
            workspace: workspace,
            canWrite: writable,
          ),
        ),
      ],
    );
  }
}

/* ------------------------------------------------------------------------- */
/* AI task drafts                                                            */
/* ------------------------------------------------------------------------- */

class _DraftsPanel extends StatefulWidget {
  const _DraftsPanel({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_DraftsPanel> createState() => _DraftsPanelState();
}

class _DraftsPanelState extends State<_DraftsPanel> {
  late Future<_DraftChoices> _choicesFuture;
  final Set<String> _paperIds = <String>{};
  final List<_DraftRow> _rows = <_DraftRow>[];
  String _language = 'zh';
  _DraftsResult? _result;
  bool _busy = false;
  ApiException? _error;

  @override
  void initState() {
    super.initState();
    _choicesFuture = _loadChoices();
  }

  Future<_DraftChoices> _loadChoices() async {
    final state = AppScope.read(context);
    try {
      final results = await Future.wait([
        state.api.get('/projects/${widget.project.id}/papers?limit=200'),
        state.api.get('/workspaces/${widget.workspace.id}/members'),
      ]);
      return _DraftChoices(
        papers: jsonList(jsonMap(results[0])['items'])
            .map((item) => Paper.fromJson(item, projectId: widget.project.id))
            .toList(),
        members: jsonList(results[1]).map(Member.fromJson).toList(),
      );
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await state.expireSession();
      }
      rethrow;
    }
  }

  void _reloadChoices() {
    setState(() {
      _choicesFuture = _loadChoices();
    });
  }

  Future<void> _pickPapers(List<Paper> papers) async {
    if (papers.isEmpty) return;
    final selected = Set<String>.from(_paperIds);
    final picked = await showDialog<Set<String>>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setLocal) => AlertDialog(
          title: const Text('选择参考文献'),
          content: SizedBox(
            width: double.maxFinite,
            height: 360,
            child: ListView(
              children: [
                for (final paper in papers)
                  CheckboxListTile(
                    value: selected.contains(paper.id),
                    title: Text(
                      paper.title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                    subtitle: paper.year == null ? null : Text('${paper.year}'),
                    onChanged: (checked) {
                      if (checked == true && selected.length >= 20) {
                        showErrorSnack(context, '最多选择 20 篇文献');
                        return;
                      }
                      setLocal(() {
                        if (checked == true) {
                          selected.add(paper.id);
                        } else {
                          selected.remove(paper.id);
                        }
                      });
                    },
                  ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, selected),
              child: const Text('确定'),
            ),
          ],
        ),
      ),
    );
    if (picked != null && mounted) {
      setState(() {
        _paperIds
          ..clear()
          ..addAll(picked);
      });
    }
  }

  Future<void> _generate() async {
    if (!widget.canWrite || _busy) return;
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
      _rows.clear();
    });
    try {
      final payload = await state.api.post(
        '/projects/${widget.project.id}/task-drafts',
        body: {'language': _language, 'paper_ids': _paperIds.toList()},
      );
      final map = jsonMap(payload);
      final rows = <_DraftRow>[];
      for (final item in jsonList(map['drafts'])) {
        final draft = _TaskDraft.fromJson(item);
        rows.add(
          _DraftRow(draft: draft, prerequisiteDrafts: draft.afterDrafts),
        );
      }
      if (!mounted) return;
      setState(() {
        _result = _DraftsResult.fromJson(map);
        _rows
          ..clear()
          ..addAll(rows);
        _busy = false;
      });
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  bool _unresolved(_DraftRow row) {
    for (final previous in row.prerequisiteDrafts) {
      if (previous < 0 ||
          previous >= _rows.length ||
          _rows[previous].taskId == null) {
        return true;
      }
    }
    return false;
  }

  Future<void> _accept(int index, _DraftChoices choices) async {
    if (!widget.canWrite) return;
    final row = _rows[index];
    if (row.state != 'open') return;

    final dependencyIds = <String>{};
    for (final reference in row.draft.afterTasks) {
      if (reference.id.isNotEmpty) dependencyIds.add(reference.id);
    }
    final prerequisiteDraftTitles = <String>[];
    for (final previous in row.prerequisiteDrafts) {
      if (previous < 0 || previous >= _rows.length) continue;
      final prerequisite = _rows[previous];
      final taskId = prerequisite.taskId;
      if (taskId != null) dependencyIds.add(taskId);
      prerequisiteDraftTitles.add(prerequisite.draft.title);
    }

    final acceptance = await showDialog<_DraftAcceptance>(
      context: context,
      builder: (context) => _DraftAcceptDialog(
        draft: row.draft,
        members: choices.members,
        papers: choices.papers,
        afterTasks: row.draft.afterTasks,
        prerequisiteDraftTitles: prerequisiteDraftTitles,
      ),
    );
    if (acceptance == null || !mounted) return;

    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final created = await state.api.post(
        '/projects/${widget.project.id}/tasks',
        body: {
          'title': acceptance.title,
          'description': acceptance.description,
          'priority': acceptance.priority,
          'assignee_id': acceptance.assigneeId,
          'start_date': acceptance.startDate,
          'due_date': acceptance.dueDate,
          'paper_id': acceptance.paperId,
          'origin': 'ai_draft',
          'dependency_ids': dependencyIds.take(20).toList(),
        },
      );
      final createdId = textOf(jsonMap(created)['id']);
      if (!mounted) return;
      setState(() {
        row.state = 'accepted';
        row.taskId = createdId.isEmpty ? null : createdId;
        _busy = false;
      });
      showSuccessSnack(context, '草案已加入任务');
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  void _ignore(int index) {
    if (!widget.canWrite) return;
    setState(() {
      _rows[index].state = 'ignored';
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return FutureBuilder<_DraftChoices>(
      future: _choicesFuture,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '加载草案资料…');
        }
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorView(error: snapshot.error!, onRetry: _reloadChoices),
          );
        }
        final choices = snapshot.data!;
        final visible = [
          for (var index = 0; index < _rows.length; index++)
            if (_rows[index].state != 'ignored') index,
        ];
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (!widget.canWrite)
              const ModuleNotice(
                message: '当前角色只能查看，生成与接受草案需要编辑权限。',
                icon: Icons.lock_outline,
              ),
            const ModuleNotice(
              message:
                  '生成时，项目目标、背景、未完成任务的标题和所选文献的全部解析文本会发送给模型的服务器。'
                  '草案由模型生成，不会自动保存，逐条确认后才会加入任务。',
              icon: Icons.privacy_tip_outlined,
            ),
            const SizedBox(height: 12),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            choices.papers.isEmpty
                                ? '参考文献（项目里还没有文献）'
                                : '参考文献（已选 ${_paperIds.length} 篇）',
                            style: theme.textTheme.titleSmall,
                          ),
                        ),
                        TextButton(
                          onPressed: choices.papers.isEmpty
                              ? null
                              : () => _pickPapers(choices.papers),
                          child: const Text('选择'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _language,
                            decoration: const InputDecoration(
                              labelText: '草案语言',
                            ),
                            items: const [
                              DropdownMenuItem(value: 'zh', child: Text('中文')),
                              DropdownMenuItem(
                                value: 'en',
                                child: Text('English'),
                              ),
                            ],
                            onChanged: _busy
                                ? null
                                : (value) =>
                                      setState(() => _language = value ?? 'zh'),
                          ),
                        ),
                        const SizedBox(width: 12),
                        FilledButton.icon(
                          onPressed: widget.canWrite && !_busy
                              ? _generate
                              : null,
                          icon: _busy
                              ? const SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                  ),
                                )
                              : const Icon(Icons.auto_awesome),
                          label: Text(_busy ? '生成中…' : '生成任务草案'),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: ErrorView(error: _error!, onRetry: _generate),
              ),
            if (_result != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (_rows.isEmpty)
                      const EmptyView(
                        message: '模型这次没有提出任务草案。',
                        icon: Icons.lightbulb_outline,
                      ),
                    if (_result!.tasksOpen > _result!.tasksSent)
                      Text(
                        '未完成任务共 ${_result!.tasksOpen} 个，只发送了最紧要的 '
                        '${_result!.tasksSent} 个。',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    if (_result!.droppedDrafts > 0)
                      Text(
                        '另有 ${_result!.droppedDrafts} 条草案不合要求或与已有任务重名，已舍弃。',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    const SizedBox(height: 8),
                    for (final index in visible)
                      _DraftCard(
                        index: index,
                        row: _rows[index],
                        rows: _rows,
                        unresolved: _unresolved(_rows[index]),
                        canWrite: widget.canWrite,
                        busy: _busy,
                        onAccept: () => _accept(index, choices),
                        onIgnore: () => _ignore(index),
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

class _DraftCard extends StatelessWidget {
  const _DraftCard({
    required this.index,
    required this.row,
    required this.rows,
    required this.unresolved,
    required this.canWrite,
    required this.busy,
    required this.onAccept,
    required this.onIgnore,
  });

  final int index;
  final _DraftRow row;
  final List<_DraftRow> rows;
  final bool unresolved;
  final bool canWrite;
  final bool busy;
  final VoidCallback onAccept;
  final VoidCallback onIgnore;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final draft = row.draft;
    if (row.state == 'accepted') {
      return Card(
        margin: const EdgeInsets.only(bottom: 10),
        child: ListTile(
          leading: const Icon(Icons.check_circle_outline),
          title: Text(draft.title),
          subtitle: const Text('已加入任务'),
        ),
      );
    }
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '草案 ${index + 1}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              draft.title.isEmpty ? '（无标题）' : draft.title,
              style: theme.textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                StatusBadge(
                  label: '优先级 ${priorityLabel(draft.priority)}',
                  tone: draft.priority == 'high'
                      ? BadgeTone.danger
                      : draft.priority == 'low'
                      ? BadgeTone.neutral
                      : BadgeTone.info,
                ),
                if (draft.supported)
                  StatusBadge(
                    label: '有文献出处 ${draft.evidence.length}',
                    tone: BadgeTone.success,
                  )
                else
                  const StatusBadge(label: '无文献出处', tone: BadgeTone.warning),
              ],
            ),
            if (draft.rationale.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '理由：${draft.rationale}',
                  style: theme.textTheme.bodySmall,
                ),
              ),
            if (draft.description.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  draft.description,
                  style: theme.textTheme.bodyMedium,
                ),
              ),
            if (draft.afterTasks.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '等待前置任务',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    for (final reference in draft.afterTasks)
                      Text(
                        '· ${reference.title}（${taskStatusLabel(reference.status)}）',
                        style: theme.textTheme.bodySmall,
                      ),
                  ],
                ),
              ),
            if (row.prerequisiteDrafts.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '前置草案',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    for (final previous in row.prerequisiteDrafts)
                      if (previous >= 0 && previous < rows.length)
                        Text(
                          '· 草案 ${previous + 1} · ${rows[previous].draft.title} · '
                          '${_draftStateLabel(rows[previous])}',
                          style: theme.textTheme.bodySmall,
                        ),
                  ],
                ),
              ),
            if (draft.evidence.isNotEmpty)
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                childrenPadding: const EdgeInsets.only(bottom: 8),
                title: Text(
                  '文献出处（${draft.evidence.length}）',
                  style: theme.textTheme.bodySmall,
                ),
                children: [
                  for (final evidence in draft.evidence)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(
                        evidence.paperTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      subtitle: Text(
                        '第 ${evidence.pageNo} 页 · 第 ${evidence.seq} 块\n'
                        '${truncate(evidence.text, 240)}',
                      ),
                    ),
                ],
              ),
            if (unresolved)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '请先接受前置草案，或移除对应关系。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            const SizedBox(height: 10),
            Row(
              children: [
                FilledButton(
                  onPressed: canWrite && !busy && !unresolved ? onAccept : null,
                  child: const Text('接受'),
                ),
                const SizedBox(width: 10),
                TextButton(
                  onPressed: canWrite && !busy ? onIgnore : null,
                  child: const Text('忽略'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  static String _draftStateLabel(_DraftRow row) {
    if (row.taskId != null) return '已接受';
    if (row.state == 'ignored') return '已忽略';
    return '待接受';
  }
}

class _DraftAcceptDialog extends StatefulWidget {
  const _DraftAcceptDialog({
    required this.draft,
    required this.members,
    required this.papers,
    required this.afterTasks,
    required this.prerequisiteDraftTitles,
  });

  final _TaskDraft draft;
  final List<Member> members;
  final List<Paper> papers;
  final List<_TaskRef> afterTasks;
  final List<String> prerequisiteDraftTitles;

  @override
  State<_DraftAcceptDialog> createState() => _DraftAcceptDialogState();
}

class _DraftAcceptDialogState extends State<_DraftAcceptDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _title;
  late final TextEditingController _description;
  late final TextEditingController _start;
  late final TextEditingController _due;
  late String _priority;
  late String _assigneeId;
  late String _paperId;
  String? _error;

  @override
  void initState() {
    super.initState();
    final draft = widget.draft;
    _title = TextEditingController(text: draft.title);
    _description = TextEditingController(text: draft.description);
    _start = TextEditingController();
    _due = TextEditingController();
    _priority = draft.priority;
    _assigneeId = '';
    final firstPaper = draft.evidence.isEmpty
        ? null
        : draft.evidence.first.paperId;
    _paperId =
        firstPaper != null &&
            widget.papers.any((paper) => paper.id == firstPaper)
        ? firstPaper
        : '';
  }

  @override
  void dispose() {
    _title.dispose();
    _description.dispose();
    _start.dispose();
    _due.dispose();
    super.dispose();
  }

  Future<void> _pickDate(TextEditingController controller) async {
    final current = DateTime.tryParse(controller.text);
    final first = DateTime(2000);
    final last = DateTime(2100, 12, 31);
    final initial =
        current != null && !current.isBefore(first) && !current.isAfter(last)
        ? current
        : DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: first,
      lastDate: last,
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

  void _submit() {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    final start = _start.text.trim();
    final due = _due.text.trim();
    if (start.isNotEmpty && due.isNotEmpty && start.compareTo(due) > 0) {
      setState(() => _error = '开始日期不能晚于期限');
      return;
    }
    Navigator.pop(
      context,
      _DraftAcceptance(
        title: _title.text.trim(),
        description: _description.text.trim(),
        priority: _priority,
        assigneeId: _assigneeId.isEmpty ? null : _assigneeId,
        startDate: start.isEmpty ? null : start,
        dueDate: due.isEmpty ? null : due,
        paperId: _paperId.isEmpty ? null : _paperId,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final paperIds = widget.papers.map((paper) => paper.id).toSet();
    return AlertDialog(
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
      title: const Text('接受草案'),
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
                  maxLength: 5000,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: '说明',
                    alignLabelWithHint: true,
                  ),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _priority,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: '优先级'),
                  items: [
                    for (final priority in _taskPriorities)
                      DropdownMenuItem(
                        value: priority,
                        child: Text(priorityLabel(priority)),
                      ),
                  ],
                  onChanged: (value) =>
                      setState(() => _priority = value ?? 'normal'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _assigneeId,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: '负责人'),
                  items: [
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
                  ],
                  onChanged: (value) =>
                      setState(() => _assigneeId = value ?? ''),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _paperId,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: '关联文献'),
                  items: [
                    const DropdownMenuItem(value: '', child: Text('不关联文献')),
                    for (final paper in widget.papers)
                      DropdownMenuItem(
                        value: paper.id,
                        child: Text(
                          paper.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    if (_paperId.isNotEmpty && !paperIds.contains(_paperId))
                      DropdownMenuItem(
                        value: _paperId,
                        child: const Text('当前出处文献'),
                      ),
                  ],
                  onChanged: (value) => setState(() => _paperId = value ?? ''),
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                      child: TextFormField(
                        controller: _start,
                        readOnly: true,
                        decoration: const InputDecoration(
                          labelText: '开始日期',
                          hintText: 'yyyy-MM-dd',
                          suffixIcon: Icon(Icons.calendar_today_outlined),
                        ),
                        onTap: () => _pickDate(_start),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: TextFormField(
                        controller: _due,
                        readOnly: true,
                        decoration: const InputDecoration(
                          labelText: '期限',
                          hintText: 'yyyy-MM-dd',
                          suffixIcon: Icon(Icons.calendar_today_outlined),
                        ),
                        onTap: () => _pickDate(_due),
                      ),
                    ),
                  ],
                ),
                if (widget.afterTasks.isNotEmpty ||
                    widget.prerequisiteDraftTitles.isNotEmpty) ...[
                  const SizedBox(height: 14),
                  Text('随草案加入的前置依赖', style: theme.textTheme.titleSmall),
                  const SizedBox(height: 4),
                  for (final reference in widget.afterTasks)
                    Text(
                      '· ${reference.title}（${taskStatusLabel(reference.status)}）',
                      style: theme.textTheme.bodySmall,
                    ),
                  for (final title in widget.prerequisiteDraftTitles)
                    Text('· 草案：$title', style: theme.textTheme.bodySmall),
                ],
                if (_error != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 12),
                    child: Text(
                      _error!,
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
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
          onPressed: () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _submit, child: const Text('加入任务')),
      ],
    );
  }
}

class _DraftRow {
  _DraftRow({required this.draft, required this.prerequisiteDrafts});

  final _TaskDraft draft;
  final List<int> prerequisiteDrafts;
  String state = 'open';
  String? taskId;
}

class _TaskDraft {
  const _TaskDraft({
    required this.title,
    required this.description,
    required this.priority,
    required this.rationale,
    required this.supported,
    required this.evidence,
    required this.afterTasks,
    required this.afterDrafts,
  });

  final String title;
  final String description;
  final String priority;
  final String rationale;
  final bool supported;
  final List<_Evidence> evidence;
  final List<_TaskRef> afterTasks;
  final List<int> afterDrafts;

  factory _TaskDraft.fromJson(dynamic value) {
    final map = jsonMap(value);
    return _TaskDraft(
      title: textOf(map['title']),
      description: textOf(map['description']),
      priority: textOf(map['priority'], 'normal'),
      rationale: textOf(map['rationale']),
      supported: boolOf(map['supported']),
      evidence: [
        for (final item in jsonList(map['evidence'])) _Evidence.fromJson(item),
      ],
      afterTasks: [
        for (final item in jsonList(map['after_tasks']))
          _TaskRef.fromJson(item),
      ],
      afterDrafts: [
        for (final item in jsonList(map['after_drafts']))
          if (optionalInt(item) != null) optionalInt(item)!,
      ],
    );
  }
}

class _Evidence {
  const _Evidence({
    required this.paperId,
    required this.paperTitle,
    required this.text,
    required this.pageNo,
    required this.seq,
  });

  final String paperId;
  final String paperTitle;
  final String text;
  final int pageNo;
  final int seq;

  factory _Evidence.fromJson(dynamic value) {
    final map = jsonMap(value);
    return _Evidence(
      paperId: textOf(map['paper_id']),
      paperTitle: textOf(map['paper_title'], '文献'),
      text: textOf(map['text']),
      pageNo: moduleInt(map['page_no']),
      seq: moduleInt(map['seq']),
    );
  }
}

class _DraftChoices {
  const _DraftChoices({required this.papers, required this.members});

  final List<Paper> papers;
  final List<Member> members;
}

class _DraftsResult {
  const _DraftsResult({
    required this.droppedDrafts,
    required this.tasksSent,
    required this.tasksOpen,
  });

  final int droppedDrafts;
  final int tasksSent;
  final int tasksOpen;

  factory _DraftsResult.fromJson(dynamic value) {
    final map = jsonMap(value);
    return _DraftsResult(
      droppedDrafts: moduleInt(map['dropped_drafts']),
      tasksSent: moduleInt(map['tasks_sent']),
      tasksOpen: moduleInt(map['tasks_open']),
    );
  }
}

class _DraftAcceptance {
  const _DraftAcceptance({
    required this.title,
    required this.description,
    required this.priority,
    required this.assigneeId,
    required this.startDate,
    required this.dueDate,
    required this.paperId,
  });

  final String title;
  final String description;
  final String priority;
  final String? assigneeId;
  final String? startDate;
  final String? dueDate;
  final String? paperId;
}

/* ------------------------------------------------------------------------- */
/* Task dependencies                                                         */
/* ------------------------------------------------------------------------- */

class _DependenciesPanel extends StatefulWidget {
  const _DependenciesPanel({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_DependenciesPanel> createState() => _DependenciesPanelState();
}

class _DependenciesPanelState extends State<_DependenciesPanel> {
  late Future<_DepsData> _future;
  late Future<List<_TaskRef>> _options;
  final TextEditingController _search = TextEditingController();
  final Map<String, String> _selectedDeps = <String, String>{};
  String? _selectedId;
  bool _busy = false;
  ApiException? _error;

  @override
  void initState() {
    super.initState();
    _future = _loadTasks();
    _options = _loadOptions(null, '');
  }

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Future<_DepsData> _loadTasks() async {
    final state = AppScope.read(context);
    try {
      final payload = await state.api.get(
        '/projects/${widget.project.id}/tasks?limit=200',
      );
      final map = jsonMap(payload);
      final items = [
        for (final item in jsonList(map['items'])) TaskItem.fromJson(item),
      ];
      return _DepsData(
        tasks: items,
        total: optionalInt(map['total']) ?? items.length,
      );
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await state.expireSession();
      }
      rethrow;
    }
  }

  Future<List<_TaskRef>> _loadOptions(String? excludeId, String query) async {
    final state = AppScope.read(context);
    final params = <String>[];
    final term = query.trim();
    if (term.isNotEmpty) {
      params.add('q=${Uri.encodeQueryComponent(term)}');
    }
    if (excludeId != null && excludeId.isNotEmpty) {
      params.add('exclude_id=$excludeId');
    }
    final suffix = params.isEmpty ? '' : '?${params.join('&')}';
    try {
      final payload = await state.api.get(
        '/projects/${widget.project.id}/tasks/dependency-options$suffix',
      );
      return [for (final item in jsonList(payload)) _TaskRef.fromJson(item)];
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await state.expireSession();
      }
      rethrow;
    }
  }

  void _reload() {
    setState(() {
      _future = _loadTasks();
      _options = _loadOptions(_selectedId, _search.text);
    });
  }

  void _selectTask(TaskItem? task) {
    final selected = <String, String>{};
    if (task != null) {
      for (final item in jsonList(task.raw['dependencies'])) {
        final reference = _TaskRef.fromJson(item);
        if (reference.id.isNotEmpty) {
          selected[reference.id] = reference.title;
        }
      }
    }
    setState(() {
      _selectedId = task?.id;
      _selectedDeps
        ..clear()
        ..addAll(selected);
      _error = null;
      _search.clear();
      _options = _loadOptions(task?.id, '');
    });
  }

  void _searchOptions() {
    setState(() {
      _options = _loadOptions(_selectedId, _search.text);
    });
  }

  Future<void> _save(TaskItem task) async {
    if (!widget.canWrite || !task.editable || _busy) return;
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final updated = jsonMap(
        await state.api
            .patch('/projects/${widget.project.id}/tasks/${task.id}', {
              'expected_version': task.version,
              'dependency_ids': _selectedDeps.keys.toList(),
            }),
      );
      final saved = <String, String>{};
      for (final item in jsonList(updated['dependencies'])) {
        final reference = _TaskRef.fromJson(item);
        if (reference.id.isNotEmpty) saved[reference.id] = reference.title;
      }
      if (!mounted) return;
      setState(() {
        _selectedDeps
          ..clear()
          ..addAll(saved);
      });
      showSuccessSnack(context, '前置任务已保存');
      _reload();
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (!mounted) return;
      setState(() => _error = error);
      if (error.code == 'version_conflict') {
        _reload();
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
    return FutureBuilder<_DepsData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '加载任务依赖…');
        }
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorView(error: snapshot.error!, onRetry: _reload),
          );
        }
        final data = snapshot.data!;
        final selected = _selectedTask(data.tasks);
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Text(
              '任务依赖',
              style: theme.textTheme.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              '前置任务全部完成后，这个任务才解除等待。最多可选 20 个前置任务。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              key: ValueKey(_selectedId ?? ''),
              initialValue: _selectedId ?? '',
              isExpanded: true,
              decoration: const InputDecoration(labelText: '查看或编辑某个任务的依赖'),
              items: [
                const DropdownMenuItem(value: '', child: Text('不选择任务')),
                for (final task in data.tasks)
                  DropdownMenuItem(
                    value: task.id,
                    child: Text(
                      '${task.title}（${taskStatusLabel(task.status)}）',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
              onChanged: (value) {
                if (value == null || value.isEmpty) {
                  _selectTask(null);
                  return;
                }
                for (final task in data.tasks) {
                  if (task.id == value) {
                    _selectTask(task);
                    return;
                  }
                }
              },
            ),
            if (selected != null) ...[
              const SizedBox(height: 12),
              _selectedTaskCard(selected, theme),
            ],
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: ErrorView(error: _error!),
              ),
            const SizedBox(height: 16),
            Text(
              selected == null ? '前置任务选项' : '可为所选任务添加的前置任务',
              style: theme.textTheme.titleSmall,
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _search,
                    maxLength: 200,
                    textInputAction: TextInputAction.search,
                    decoration: const InputDecoration(
                      labelText: '搜索任务标题',
                      counterText: '',
                      prefixIcon: Icon(Icons.search),
                    ),
                    onSubmitted: (_) => _searchOptions(),
                  ),
                ),
                const SizedBox(width: 8),
                IconButton(
                  tooltip: '搜索',
                  onPressed: _searchOptions,
                  icon: const Icon(Icons.search),
                ),
              ],
            ),
            FutureBuilder<List<_TaskRef>>(
              future: _options,
              builder: (context, optionsSnapshot) {
                if (optionsSnapshot.connectionState != ConnectionState.done) {
                  return const Padding(
                    padding: EdgeInsets.symmetric(vertical: 12),
                    child: LinearProgressIndicator(),
                  );
                }
                if (optionsSnapshot.hasError) {
                  return ErrorView(
                    error: optionsSnapshot.error!,
                    onRetry: _searchOptions,
                  );
                }
                final canAdd =
                    selected != null && widget.canWrite && selected.editable;
                final offered = (optionsSnapshot.data ?? const <_TaskRef>[])
                    .where((option) => !_selectedDeps.containsKey(option.id))
                    .toList();
                if (offered.isEmpty) {
                  return Text(
                    '没有其他符合的任务。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  );
                }
                return Column(
                  children: [
                    for (final option in offered)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        dense: true,
                        title: Text(
                          option.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                        subtitle: Text(taskStatusLabel(option.status)),
                        trailing: canAdd
                            ? TextButton(
                                onPressed: _selectedDeps.length >= 20
                                    ? null
                                    : () => setState(
                                        () => _selectedDeps[option.id] =
                                            option.title,
                                      ),
                                child: const Text('添加'),
                              )
                            : null,
                      ),
                  ],
                );
              },
            ),
            const SizedBox(height: 16),
            Text('依赖关系总览', style: theme.textTheme.titleSmall),
            const SizedBox(height: 8),
            ..._overview(data.tasks, theme),
          ],
        );
      },
    );
  }

  TaskItem? _selectedTask(List<TaskItem> tasks) {
    if (_selectedId == null) return null;
    for (final task in tasks) {
      if (task.id == _selectedId) return task;
    }
    return null;
  }

  Widget _selectedTaskCard(TaskItem task, ThemeData theme) {
    final dependencies = [
      for (final item in jsonList(task.raw['dependencies']))
        _TaskRef.fromJson(item),
    ];
    final pending = dependencies
        .where((reference) => reference.status != 'done')
        .toList();
    final editable = widget.canWrite && task.editable;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              task.title,
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            if (pending.isNotEmpty)
              Text(
                '等待 ${pending.map((item) => item.title).join('、')}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
            if (_selectedDeps.isEmpty)
              Text(
                '无前置任务',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              )
            else
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final entry in _selectedDeps.entries)
                    InputChip(
                      label: Text(
                        entry.value,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                      onDeleted: editable
                          ? () =>
                                setState(() => _selectedDeps.remove(entry.key))
                          : null,
                    ),
                ],
              ),
            if (editable)
              Align(
                alignment: Alignment.centerRight,
                child: FilledButton(
                  onPressed: _busy ? null : () => _save(task),
                  child: _busy
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('保存依赖'),
                ),
              )
            else
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Text(
                  '当前角色只能查看这个任务的依赖。',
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

  List<Widget> _overview(List<TaskItem> tasks, ThemeData theme) {
    final withDependencies = [
      for (final task in tasks)
        if (jsonList(task.raw['dependencies']).isNotEmpty) task,
    ];
    if (withDependencies.isEmpty) {
      return [
        Text(
          '还没有任务设置前置依赖。',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
      ];
    }
    return [
      for (final task in withDependencies)
        Card(
          margin: const EdgeInsets.only(bottom: 8),
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  task.title,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 4),
                for (final item in jsonList(task.raw['dependencies']))
                  Builder(
                    builder: (context) {
                      final reference = _TaskRef.fromJson(item);
                      return Text(
                        '· ${reference.title}（${taskStatusLabel(reference.status)}）',
                        style: theme.textTheme.bodySmall,
                      );
                    },
                  ),
              ],
            ),
          ),
        ),
    ];
  }
}

class _DepsData {
  const _DepsData({required this.tasks, required this.total});

  final List<TaskItem> tasks;
  final int total;
}

/* ------------------------------------------------------------------------- */
/* Task graph                                                                */
/* ------------------------------------------------------------------------- */

class _GraphPanel extends StatefulWidget {
  const _GraphPanel({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_GraphPanel> createState() => _GraphPanelState();
}

class _GraphPanelState extends State<_GraphPanel> {
  late Future<_GraphData> _future;
  int _offset = 0;
  String? _assignee;
  String? _selectedId;

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<_GraphData> _load() async {
    final state = AppScope.read(context);
    final query = StringBuffer('?limit=$_graphPageSize&offset=$_offset');
    if (_assignee != null) {
      query.write('&assignee=${Uri.encodeQueryComponent(_assignee!)}');
    }
    try {
      final results = await Future.wait([
        state.api.get('/projects/${widget.project.id}/tasks$query'),
        state.api.get('/workspaces/${widget.workspace.id}/members'),
      ]);
      final page = jsonMap(results[0]);
      return _GraphData(
        items: [
          for (final item in jsonList(page['items'])) TaskItem.fromJson(item),
        ],
        total: optionalInt(page['total']) ?? 0,
        limit: optionalInt(page['limit']) ?? _graphPageSize,
        members: jsonList(results[1]).map(Member.fromJson).toList(),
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
      _future = _load();
    });
  }

  void _setAssignee(String? value) {
    setState(() {
      _assignee = value;
      _offset = 0;
      _selectedId = null;
      _future = _load();
    });
  }

  void _goToOffset(int offset) {
    setState(() {
      _offset = offset < 0 ? 0 : offset;
      _future = _load();
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return FutureBuilder<_GraphData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '加载依赖图…');
        }
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorView(error: snapshot.error!, onRetry: _reload),
          );
        }
        final data = snapshot.data!;
        final layout = _arrangeGraph(data.items);
        TaskItem? selected;
        for (final task in data.items) {
          if (task.id == _selectedId) selected = task;
        }
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    '节点连线由前置任务指向后续任务。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
                IconButton(
                  tooltip: '刷新依赖图',
                  onPressed: _reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: DropdownButtonFormField<String>(
                    key: ValueKey(_assignee ?? ''),
                    initialValue: _assignee ?? '',
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: '负责人筛选',
                      prefixIcon: Icon(Icons.person_search_outlined),
                    ),
                    items: [
                      const DropdownMenuItem(value: '', child: Text('全部任务')),
                      const DropdownMenuItem(value: 'none', child: Text('未分配')),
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
              ],
            ),
            const SizedBox(height: 12),
            if (data.items.isEmpty)
              const EmptyView(
                message: '这一页没有任务。',
                icon: Icons.account_tree_outlined,
              )
            else
              Card(
                clipBehavior: Clip.antiAlias,
                child: SizedBox(
                  height: math.min(layout.height, 560),
                  child: InteractiveViewer(
                    constrained: false,
                    minScale: 0.4,
                    maxScale: 2.5,
                    boundaryMargin: const EdgeInsets.all(120),
                    child: SizedBox(
                      width: layout.width,
                      height: layout.height,
                      child: Stack(
                        children: [
                          Positioned.fill(
                            child: CustomPaint(
                              painter: _GraphEdgePainter(
                                layout: layout,
                                doneColor: theme.colorScheme.primary,
                                pendingColor: theme.colorScheme.error,
                              ),
                            ),
                          ),
                          for (final node in layout.nodes.values)
                            Positioned(
                              left: node.x,
                              top: node.y,
                              width: _GraphNode.width,
                              height: _GraphNode.height,
                              child: _graphNode(node, theme),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            if (selected != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: _selectedDetail(selected, layout, theme),
              ),
            if (data.total > data.limit || _offset > 0)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Row(
                  children: [
                    TextButton(
                      onPressed: _offset > 0
                          ? () => _goToOffset(_offset - _graphPageSize)
                          : null,
                      child: const Text('上一页'),
                    ),
                    Expanded(
                      child: Text(
                        '第 ${_offset ~/ _graphPageSize + 1} 页 · 共 ${data.total} 项',
                        textAlign: TextAlign.center,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                    TextButton(
                      onPressed: _offset + _graphPageSize < data.total
                          ? () => _goToOffset(_offset + _graphPageSize)
                          : null,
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

  Widget _graphNode(_GraphNode node, ThemeData theme) {
    final task = node.task;
    final dependencies = [
      for (final item in jsonList(task.raw['dependencies']))
        _TaskRef.fromJson(item),
    ];
    final waiting = dependencies.any((reference) => reference.status != 'done');
    final selected = task.id == _selectedId;
    return Material(
      color: selected
          ? theme.colorScheme.primaryContainer
          : theme.colorScheme.surfaceContainerHigh,
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: () => setState(() => _selectedId = task.id),
        child: Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: waiting
                  ? theme.colorScheme.error
                  : theme.colorScheme.primary,
              width: selected ? 2 : 1,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Text(
                task.title,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodySmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                '${taskStatusLabel(task.status)}${waiting ? ' · 等待前置' : ''}',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _selectedDetail(TaskItem task, _GraphLayout layout, ThemeData theme) {
    final dependencies = [
      for (final item in jsonList(task.raw['dependencies']))
        _TaskRef.fromJson(item),
    ];
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              task.title,
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            if (dependencies.isEmpty)
              Text(
                '无前置任务',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              )
            else
              for (final reference in dependencies)
                Text(
                  '${reference.title} · ${taskStatusLabel(reference.status)}'
                  '${layout.nodes.containsKey(reference.id) ? '' : ' · 画布外'}',
                  style: theme.textTheme.bodySmall,
                ),
          ],
        ),
      ),
    );
  }
}

class _GraphData {
  const _GraphData({
    required this.items,
    required this.total,
    required this.limit,
    required this.members,
  });

  final List<TaskItem> items;
  final int total;
  final int limit;
  final List<Member> members;
}

class _GraphNode {
  const _GraphNode({required this.task, required this.x, required this.y});

  static const width = 210.0;
  static const height = 76.0;

  final TaskItem task;
  final double x;
  final double y;
}

class _GraphEdge {
  const _GraphEdge({required this.from, required this.to, required this.done});

  final String from;
  final String to;
  final bool done;
}

class _GraphLayout {
  const _GraphLayout({
    required this.nodes,
    required this.edges,
    required this.width,
    required this.height,
  });

  final Map<String, _GraphNode> nodes;
  final List<_GraphEdge> edges;
  final double width;
  final double height;
}

_GraphLayout _arrangeGraph(List<TaskItem> tasks) {
  final byId = {for (final task in tasks) task.id: task};
  final incoming = <String, int>{};
  final following = <String, List<String>>{};
  final depth = <String, int>{};
  final edges = <_GraphEdge>[];
  for (final task in tasks) {
    final dependencies = [
      for (final item in jsonList(task.raw['dependencies']))
        _TaskRef.fromJson(item),
    ];
    final visible = dependencies
        .where((reference) => byId.containsKey(reference.id))
        .toList();
    incoming[task.id] = visible.length;
    for (final reference in visible) {
      following.putIfAbsent(reference.id, () => <String>[]).add(task.id);
      edges.add(
        _GraphEdge(
          from: reference.id,
          to: task.id,
          done: reference.status == 'done',
        ),
      );
    }
  }
  final queue = [
    for (final task in tasks)
      if ((incoming[task.id] ?? 0) == 0) task.id,
  ];
  for (var index = 0; index < queue.length; index++) {
    final id = queue[index];
    for (final next in following[id] ?? const <String>[]) {
      depth[next] = math.max(depth[next] ?? 0, (depth[id] ?? 0) + 1);
      final remaining = (incoming[next] ?? 0) - 1;
      incoming[next] = remaining;
      if (remaining == 0) queue.add(next);
    }
  }

  final rowCounts = <int, int>{};
  final nodes = <String, _GraphNode>{};
  var maxColumn = 0;
  var maxRow = 0;
  for (final task in tasks) {
    final column = depth[task.id] ?? 0;
    final row = rowCounts[column] ?? 0;
    rowCounts[column] = row + 1;
    maxColumn = math.max(maxColumn, column);
    maxRow = math.max(maxRow, row);
    nodes[task.id] = _GraphNode(
      task: task,
      x: 16 + column * (_GraphNode.width + 40),
      y: 16 + row * (_GraphNode.height + 22),
    );
  }
  return _GraphLayout(
    nodes: nodes,
    edges: edges,
    width: 16 * 2 + (maxColumn + 1) * (_GraphNode.width + 40) - 24,
    height: 16 * 2 + (maxRow + 1) * (_GraphNode.height + 22) - 6,
  );
}

class _GraphEdgePainter extends CustomPainter {
  _GraphEdgePainter({
    required this.layout,
    required this.doneColor,
    required this.pendingColor,
  });

  final _GraphLayout layout;
  final Color doneColor;
  final Color pendingColor;

  @override
  void paint(Canvas canvas, Size size) {
    for (final edge in layout.edges) {
      final from = layout.nodes[edge.from];
      final to = layout.nodes[edge.to];
      if (from == null || to == null) continue;
      final start = Offset(
        from.x + _GraphNode.width,
        from.y + _GraphNode.height / 2,
      );
      final end = Offset(to.x, to.y + _GraphNode.height / 2);
      final color = edge.done ? doneColor : pendingColor;
      final stroke = Paint()
        ..color = color
        ..strokeWidth = 2
        ..style = PaintingStyle.stroke;
      final midX = (start.dx + end.dx) / 2;
      final path = Path()
        ..moveTo(start.dx, start.dy)
        ..cubicTo(midX, start.dy, midX, end.dy, end.dx, end.dy);
      canvas.drawPath(path, stroke);
      final arrow = Path()
        ..moveTo(end.dx, end.dy)
        ..lineTo(end.dx - 8, end.dy - 4)
        ..lineTo(end.dx - 8, end.dy + 4)
        ..close();
      canvas.drawPath(
        arrow,
        Paint()
          ..color = color
          ..style = PaintingStyle.fill,
      );
    }
  }

  @override
  bool shouldRepaint(covariant _GraphEdgePainter oldDelegate) => true;
}

/* ------------------------------------------------------------------------- */
/* Task schedule                                                             */
/* ------------------------------------------------------------------------- */

class _SchedulePanel extends StatefulWidget {
  const _SchedulePanel({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_SchedulePanel> createState() => _SchedulePanelState();
}

class _SchedulePanelState extends State<_SchedulePanel> {
  late Future<_ScheduleData> _future;
  String? _assignee;
  late String _windowStart;
  _DragSelection? _drag;
  String? _savingTaskId;

  @override
  void initState() {
    super.initState();
    _windowStart = _mondayOf(_todayIso());
    _future = _load();
  }

  Future<_ScheduleData> _load() async {
    final state = AppScope.read(context);
    final query = StringBuffer('?limit=$_scheduleLimit');
    if (_assignee != null) {
      query.write('&assignee=${Uri.encodeQueryComponent(_assignee!)}');
    }
    try {
      final results = await Future.wait([
        state.api.get('/projects/${widget.project.id}/tasks$query'),
        state.api.get('/workspaces/${widget.workspace.id}/members'),
      ]);
      final page = jsonMap(results[0]);
      return _ScheduleData(
        items: [
          for (final item in jsonList(page['items'])) TaskItem.fromJson(item),
        ],
        total: optionalInt(page['total']) ?? 0,
        members: jsonList(results[1]).map(Member.fromJson).toList(),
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
      _future = _load();
    });
  }

  void _setAssignee(String? value) {
    setState(() {
      _assignee = value;
      _future = _load();
    });
  }

  void _shiftWindow(int days) {
    setState(() {
      _windowStart = _addDays(_windowStart, days);
    });
  }

  Future<void> _editDates(TaskItem task) async {
    if (!widget.canWrite || !task.editable) return;
    final changed = await showDialog<bool>(
      context: context,
      builder: (context) =>
          _TaskDateDialog(projectId: widget.project.id, task: task),
    );
    if (changed == true && mounted) {
      _reload();
      showSuccessSnack(context, '任务日期已保存');
    }
  }

  ({String? start, String? due}) _dragFields(
    _DragSelection drag,
    int delta,
  ) {
    switch (drag.mode) {
      case _DragMode.move:
        return (
          start: _addDays(drag.originStart, delta),
          due: _addDays(drag.originDue, delta),
        );
      case _DragMode.start:
        final next = _addDays(drag.originStart, delta);
        return (
          start: next.compareTo(drag.originDue) > 0
              ? drag.originDue
              : next,
          due: drag.originDue,
        );
      case _DragMode.due:
        final next = _addDays(drag.originDue, delta);
        return (
          start: drag.originStart,
          due: next.compareTo(drag.originStart) < 0
              ? drag.originStart
              : next,
        );
    }
  }

  ({String start, String due}) _previewSpan(_DragSelection drag) {
    final fields = _dragFields(drag, drag.delta);
    return (
      start: fields.start ?? drag.originStart,
      due: fields.due ?? drag.originDue,
    );
  }

  void _beginDrag(
    TaskItem task,
    _DragMode mode,
    double dayWidth,
    ({String start, String due}) span,
  ) {
    if (!widget.canWrite || !task.editable) return;
    setState(() {
      _drag = _DragSelection(
        task: task,
        mode: mode,
        dayWidth: dayWidth <= 0 ? 1 : dayWidth,
        originStart: span.start,
        originDue: span.due,
      );
    });
  }

  void _updateDrag(double dx) {
    final drag = _drag;
    if (drag == null) return;
    drag.pixels += dx;
    final next = (drag.pixels / drag.dayWidth).round();
    if (next == drag.delta) return;
    setState(() => drag.delta = next);
  }

  Future<void> _endDrag() async {
    final drag = _drag;
    if (drag == null) return;
    setState(() => _drag = null);
    if (drag.delta == 0) return;
    final fields = _dragFields(drag, drag.delta);
    await _saveDraggedDates(drag.task, fields.start, fields.due);
  }

  Future<void> _saveDraggedDates(
    TaskItem task,
    String? start,
    String? due,
  ) async {
    if (!widget.canWrite || !task.editable) return;
    final api = AppScope.read(context).api;
    setState(() => _savingTaskId = task.id);
    try {
      await api.patch('/projects/${widget.project.id}/tasks/${task.id}', {
        'expected_version': task.version,
        'start_date': start,
        'due_date': due,
      });
      if (!mounted) return;
      _reload();
      showSuccessSnack(context, '任务日期已保存');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      if (error.status == 409 || error.code == 'version_conflict') {
        _reload();
        showErrorSnack(context, '任务已被他人修改，已重新加载。');
      } else {
        showErrorSnack(context, error);
      }
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _savingTaskId = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return FutureBuilder<_ScheduleData>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView(label: '加载排期…');
        }
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(16),
            child: ErrorView(error: snapshot.error!, onRetry: _reload),
          );
        }
        final data = snapshot.data!;
        final timed = <_TimedTask>[];
        final undated = <TaskItem>[];
        for (final task in data.items) {
          final span = _taskSpan(task);
          if (span == null) {
            undated.add(task);
          } else {
            timed.add(_TimedTask(task: task, span: span));
          }
        }
        final windowEnd = _addDays(_windowStart, _scheduleDays - 1);
        final visible =
            timed
                .where(
                  (entry) =>
                      entry.span.start.compareTo(windowEnd) <= 0 &&
                      entry.span.due.compareTo(_windowStart) >= 0,
                )
                .toList()
              ..sort((left, right) {
                final byStart = left.span.start.compareTo(right.span.start);
                if (byStart != 0) return byStart;
                return textOf(
                  right.task.raw['created_at'],
                ).compareTo(textOf(left.task.raw['created_at']));
              });
        final today = _todayIso();
        final todayIndex = _daysBetween(_windowStart, today);
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (data.total > _scheduleLimit)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Text(
                  '项目有 ${data.total} 个符合条件的任务，时间线只显示前 $_scheduleLimit 个。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: DropdownButtonFormField<String>(
                    key: ValueKey(_assignee ?? ''),
                    initialValue: _assignee ?? '',
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: '负责人筛选',
                      prefixIcon: Icon(Icons.person_search_outlined),
                    ),
                    items: [
                      const DropdownMenuItem(value: '', child: Text('全部任务')),
                      const DropdownMenuItem(value: 'none', child: Text('未分配')),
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
              ],
            ),
            const SizedBox(height: 12),
            if (data.items.isEmpty)
              const EmptyView(
                message: '还没有任务。',
                icon: Icons.event_note_outlined,
              )
            else ...[
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              '${_shortDate(_windowStart)} — ${_shortDate(windowEnd)}',
                              style: theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                          TextButton(
                            onPressed: () => _shiftWindow(-_scheduleShift),
                            child: const Text('上一段'),
                          ),
                          TextButton(
                            onPressed: () => setState(
                              () => _windowStart = _mondayOf(_todayIso()),
                            ),
                            child: const Text('本周'),
                          ),
                          TextButton(
                            onPressed: () => _shiftWindow(_scheduleShift),
                            child: const Text('下一段'),
                          ),
                        ],
                      ),
                      _weekHeader(theme, todayIndex),
                      if (visible.isEmpty)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 18),
                          child: Text(
                            '这个时间窗口没有排期任务。',
                            textAlign: TextAlign.center,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        )
                      else
                        for (final entry in visible) _timelineRow(entry, theme),
                    ],
                  ),
                ),
              ),
              if (undated.isNotEmpty) ...[
                const SizedBox(height: 12),
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Text(
                          '未安排日期',
                          style: theme.textTheme.titleSmall?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        for (final task in undated)
                          Padding(
                            padding: const EdgeInsets.only(top: 8),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Text(
                                        task.title,
                                        style: theme.textTheme.bodyMedium,
                                      ),
                                      Text(
                                        '${taskStatusLabel(task.status)}'
                                        '${task.overdue ? ' · 已逾期' : ''}',
                                        style: theme.textTheme.bodySmall
                                            ?.copyWith(
                                              color: task.overdue
                                                  ? theme.colorScheme.error
                                                  : theme
                                                        .colorScheme
                                                        .onSurfaceVariant,
                                            ),
                                      ),
                                    ],
                                  ),
                                ),
                                if (widget.canWrite && task.editable)
                                  TextButton(
                                    onPressed: () => _editDates(task),
                                    child: const Text('调整日期'),
                                  ),
                              ],
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ],
            ],
          ],
        );
      },
    );
  }

  Widget _weekHeader(ThemeData theme, int todayIndex) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = constraints.maxWidth;
        return SizedBox(
          height: 24,
          child: Stack(
            children: [
              for (var week = 0; week < 8; week++)
                Positioned(
                  left: width * (week * 7) / _scheduleDays,
                  top: 4,
                  child: Text(
                    _shortDate(_addDays(_windowStart, week * 7)),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (todayIndex >= 0 && todayIndex < _scheduleDays)
                Positioned(
                  left: width * todayIndex / _scheduleDays,
                  top: 0,
                  bottom: 0,
                  child: Container(
                    width: 1.5,
                    color: theme.colorScheme.primary,
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  Widget _timelineRow(_TimedTask entry, ThemeData theme) {
    final task = entry.task;
    final span = entry.span;
    final drag = _drag != null && _drag!.task.id == task.id ? _drag : null;
    final shownSpan = drag == null ? span : _previewSpan(drag);
    final windowEnd = _addDays(_windowStart, _scheduleDays - 1);
    final from = shownSpan.start.compareTo(_windowStart) < 0
        ? _windowStart
        : shownSpan.start;
    final to = shownSpan.due.compareTo(windowEnd) > 0
        ? windowEnd
        : shownSpan.due;
    final saving = _savingTaskId == task.id;
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  task.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              StatusBadge(
                label: taskStatusLabel(task.status),
                tone: statusTone(task.status),
              ),
            ],
          ),
          Row(
            children: [
              Expanded(
                child: Text(
                  '${_shortDate(shownSpan.start)} → '
                  '${_shortDate(shownSpan.due)}'
                  '${saving ? ' · 保存中' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: task.overdue
                        ? theme.colorScheme.error
                        : theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
              if (task.overdue)
                const StatusBadge(label: '已逾期', tone: BadgeTone.danger),
            ],
          ),
          const SizedBox(height: 6),
          LayoutBuilder(
            builder: (context, constraints) {
              final width = constraints.maxWidth;
              final dayWidth = width / _scheduleDays;
              final left =
                  (width * _daysBetween(_windowStart, from) / _scheduleDays)
                      .clamp(0.0, width)
                      .toDouble();
              final barWidth =
                  (width * (_daysBetween(from, to) + 1) / _scheduleDays)
                      .clamp(6.0, width)
                      .toDouble();
              final editable =
                  widget.canWrite && task.editable && !saving;
              return SizedBox(
                height: 30,
                child: Stack(
                  children: [
                    Positioned(
                      left: 0,
                      right: 0,
                      top: 12,
                      child: Container(
                        height: 6,
                        decoration: BoxDecoration(
                          color: theme.colorScheme.surfaceContainerHighest,
                          borderRadius: BorderRadius.circular(3),
                        ),
                      ),
                    ),
                    Positioned(
                      left: left,
                      top: 4,
                      width: barWidth,
                      height: 22,
                      child: GestureDetector(
                        behavior: HitTestBehavior.opaque,
                        onTap: editable ? () => _editDates(task) : null,
                        onHorizontalDragStart: editable
                            ? (_) => _beginDrag(
                                task,
                                _DragMode.move,
                                dayWidth,
                                span,
                              )
                            : null,
                        onHorizontalDragUpdate: editable
                            ? (details) => _updateDrag(details.delta.dx)
                            : null,
                        onHorizontalDragEnd: editable
                            ? (_) => unawaited(_endDrag())
                            : null,
                        onHorizontalDragCancel: editable
                            ? () => setState(() => _drag = null)
                            : null,
                        child: Material(
                          color: task.overdue
                              ? theme.colorScheme.errorContainer
                              : theme.colorScheme.primaryContainer,
                          borderRadius: BorderRadius.circular(6),
                          child: Padding(
                            padding:
                                const EdgeInsets.symmetric(horizontal: 6),
                            child: Center(
                              child: Text(
                                task.title,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: task.overdue
                                      ? theme.colorScheme.onErrorContainer
                                      : theme.colorScheme.onPrimaryContainer,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                    if (editable) ...[
                      Positioned(
                        left: left,
                        top: 4,
                        width: 12,
                        height: 22,
                        child: _dragHandle(
                          theme,
                          task,
                          _DragMode.start,
                          dayWidth,
                          span,
                          leftEdge: true,
                        ),
                      ),
                      Positioned(
                        left: math.max(left, left + barWidth - 12),
                        top: 4,
                        width: 12,
                        height: 22,
                        child: _dragHandle(
                          theme,
                          task,
                          _DragMode.due,
                          dayWidth,
                          span,
                          leftEdge: false,
                        ),
                      ),
                    ],
                  ],
                ),
              );
            },
          ),
          if (widget.canWrite && task.editable)
            Align(
              alignment: Alignment.centerRight,
              child: TextButton(
                onPressed: saving ? null : () => _editDates(task),
                child: const Text('调整日期'),
              ),
            ),
        ],
      ),
    );
  }

  Widget _dragHandle(
    ThemeData theme,
    TaskItem task,
    _DragMode mode,
    double dayWidth,
    ({String start, String due}) span, {
    required bool leftEdge,
  }) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onHorizontalDragStart: (_) =>
          _beginDrag(task, mode, dayWidth, span),
      onHorizontalDragUpdate: (details) => _updateDrag(details.delta.dx),
      onHorizontalDragEnd: (_) => unawaited(_endDrag()),
      onHorizontalDragCancel: () => setState(() => _drag = null),
      child: Container(
        decoration: BoxDecoration(
          color: theme.colorScheme.primary.withValues(alpha: 0.25),
          borderRadius: BorderRadius.horizontal(
            left: leftEdge ? const Radius.circular(6) : Radius.zero,
            right: leftEdge ? Radius.zero : const Radius.circular(6),
          ),
        ),
        alignment: Alignment.center,
        child: Icon(
          Icons.drag_handle,
          size: 10,
          color: theme.colorScheme.primary,
        ),
      ),
    );
  }
}

class _ScheduleData {
  const _ScheduleData({
    required this.items,
    required this.total,
    required this.members,
  });

  final List<TaskItem> items;
  final int total;
  final List<Member> members;
}

class _TimedTask {
  const _TimedTask({required this.task, required this.span});

  final TaskItem task;
  final ({String start, String due}) span;
}

enum _DragMode { move, start, due }

class _DragSelection {
  _DragSelection({
    required this.task,
    required this.mode,
    required this.dayWidth,
    required this.originStart,
    required this.originDue,
  });

  final TaskItem task;
  final _DragMode mode;
  final double dayWidth;
  final String originStart;
  final String originDue;
  double pixels = 0;
  int delta = 0;
}

class _TaskDateDialog extends StatefulWidget {
  const _TaskDateDialog({required this.projectId, required this.task});

  final String projectId;
  final TaskItem task;

  @override
  State<_TaskDateDialog> createState() => _TaskDateDialogState();
}

class _TaskDateDialogState extends State<_TaskDateDialog> {
  late final TextEditingController _start;
  late final TextEditingController _due;
  bool _busy = false;
  ApiException? _error;

  @override
  void initState() {
    super.initState();
    _start = TextEditingController(
      text: optionalText(widget.task.raw['start_date']) ?? '',
    );
    _due = TextEditingController(text: widget.task.dueDate ?? '');
  }

  @override
  void dispose() {
    _start.dispose();
    _due.dispose();
    super.dispose();
  }

  Future<void> _pickDate(TextEditingController controller) async {
    final current = DateTime.tryParse(controller.text);
    final first = DateTime(2000);
    final last = DateTime(2100, 12, 31);
    final initial =
        current != null && !current.isBefore(first) && !current.isAfter(last)
        ? current
        : DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: first,
      lastDate: last,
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

  Future<void> _save() async {
    final start = _start.text.trim();
    final due = _due.text.trim();
    if (start.isNotEmpty && due.isNotEmpty && start.compareTo(due) > 0) {
      setState(
        () => _error = const ApiException(
          422,
          'invalid_date_range',
          'the start date must not be after the due date',
        ),
      );
      return;
    }
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api
          .patch('/projects/${widget.projectId}/tasks/${widget.task.id}', {
            'expected_version': widget.task.version,
            'start_date': start.isEmpty ? null : start,
            'due_date': due.isEmpty ? null : due,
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
      title: const Text('调整任务日期'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Expanded(
                child: TextFormField(
                  controller: _start,
                  readOnly: true,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '开始日期',
                    hintText: 'yyyy-MM-dd',
                    suffixIcon: Icon(Icons.calendar_today_outlined),
                  ),
                  onTap: () => _pickDate(_start),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: TextFormField(
                  controller: _due,
                  readOnly: true,
                  enabled: !_busy,
                  decoration: const InputDecoration(
                    labelText: '期限',
                    hintText: 'yyyy-MM-dd',
                    suffixIcon: Icon(Icons.calendar_today_outlined),
                  ),
                  onTap: () => _pickDate(_due),
                ),
              ),
            ],
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: ErrorView(error: _error!),
            ),
        ],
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
              : const Text('保存日期'),
        ),
      ],
    );
  }
}

/* ------------------------------------------------------------------------- */
/* Shared                                                                    */
/* ------------------------------------------------------------------------- */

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

({String start, String due})? _taskSpan(TaskItem task) {
  final start = optionalText(task.raw['start_date']) ?? task.dueDate;
  final due = task.dueDate ?? optionalText(task.raw['start_date']);
  if (start == null || due == null) return null;
  return (start: start, due: due);
}

String _todayIso() {
  final now = DateTime.now();
  return '${now.year.toString().padLeft(4, '0')}-'
      '${now.month.toString().padLeft(2, '0')}-'
      '${now.day.toString().padLeft(2, '0')}';
}

DateTime? _parseIsoDay(String value) {
  final parts = value.split('-');
  if (parts.length != 3) return null;
  final year = int.tryParse(parts[0]);
  final month = int.tryParse(parts[1]);
  final day = int.tryParse(parts[2]);
  if (year == null || month == null || day == null) return null;
  return DateTime.utc(year, month, day);
}

String _isoOf(DateTime date) =>
    '${date.year.toString().padLeft(4, '0')}-'
    '${date.month.toString().padLeft(2, '0')}-'
    '${date.day.toString().padLeft(2, '0')}';

String _addDays(String value, int days) {
  final date = _parseIsoDay(value);
  if (date == null) return value;
  return _isoOf(date.add(Duration(days: days)));
}

int _daysBetween(String from, String to) {
  final start = _parseIsoDay(from);
  final end = _parseIsoDay(to);
  if (start == null || end == null) return 0;
  return end.difference(start).inDays;
}

String _mondayOf(String value) {
  final date = _parseIsoDay(value);
  if (date == null) return value;
  final offset = (date.weekday + 6) % 7;
  return _addDays(value, -offset);
}

String _shortDate(String value) {
  final date = _parseIsoDay(value);
  if (date == null) return value;
  return '${date.month}月${date.day}日';
}
