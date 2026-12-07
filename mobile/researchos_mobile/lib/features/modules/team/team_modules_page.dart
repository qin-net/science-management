import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../state/app_state.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

const _researchRoleOrder = ['student', 'advisor', 'admin', 'owner', 'external'];

const _researchRoleLabels = <String, String>{
  'student': '学生',
  'advisor': '导师',
  'admin': '管理员',
  'owner': '负责人',
  'external': '外部协作者',
};

const _capabilityOrder = ['view', 'edit', 'run', 'share', 'manage'];

const _capabilityLabels = <String, String>{
  'view': '查看',
  'edit': '编辑',
  'run': '运行',
  'share': '分享',
  'manage': '管理',
};

const _grantableCapabilities = <String, List<String>>{
  'student': ['view', 'edit', 'run'],
  'advisor': ['view', 'edit', 'run', 'share', 'manage'],
  'admin': ['view', 'edit', 'run', 'share', 'manage'],
  'owner': ['view', 'edit', 'run', 'share', 'manage'],
  'external': ['view', 'edit', 'run'],
};

const _defaultCapabilities = <String, List<String>>{
  'student': ['view', 'edit', 'run'],
  'advisor': ['view', 'edit', 'run', 'share', 'manage'],
  'admin': ['view', 'edit', 'run', 'share', 'manage'],
  'owner': ['view', 'edit', 'run', 'share', 'manage'],
  'external': ['view'],
};

const _capabilityReasons = <String, String>{
  'no_current_pdfs': '活跃项目里还没有当前 PDF',
  'no_tracked_chapters': '活跃项目还没有记录章节的当前稿件',
  'no_assigned_tasks': '没有分给你的任务',
  'all_tasks_cancelled': '分给你的任务都已取消',
  'no_experiments': '近 90 天没有你登记的实验运行',
  'no_active_projects': '工作区没有活跃项目',
};

const _capabilityBasis = <String, String>{
  'current_versions': '当前 PDF 版本',
  'current_manuscripts': '当前稿件版本',
  'current_tasks': '当前任务列表',
  'last_90_days': '近 90 天',
};

const _notificationEventOrder = [
  'meeting_reminder',
  'task_assignment',
  'task_deadline',
  'task_overdue',
  'experiment_completed',
  'experiment_failed',
  'advisor_feedback',
  'daily_report',
];

const _notificationEventLabels = <String, String>{
  'meeting_reminder': '组会提醒',
  'task_assignment': '任务分配',
  'task_deadline': '任务到期',
  'task_overdue': '任务逾期',
  'experiment_completed': '实验完成',
  'experiment_failed': '实验失败',
  'advisor_feedback': '导师反馈',
  'daily_report': '科研日报',
};

const _commonTimezones = ['UTC', 'Asia/Shanghai', 'Asia/Tokyo', 'Europe/London', 'America/New_York'];

Future<T> _withSession<T>(AppState state, Future<T> Function() action) async {
  try {
    return await action();
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
    }
    rethrow;
  }
}

String _researchRoleLabel(String role) =>
    _researchRoleLabels[role] ?? (role.isEmpty ? '未知角色' : role);

String _capabilityLabel(String capability) =>
    _capabilityLabels[capability] ?? capability;

BadgeTone _researchRoleTone(String role) => switch (role) {
  'owner' || 'admin' => BadgeTone.info,
  'advisor' => BadgeTone.success,
  'external' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

String _projectStatusLabel(String status) => switch (status) {
  'active' => '进行中',
  'archived' => '已归档',
  _ => status.isEmpty ? '未知状态' : status,
};

StatusBadge _projectStatusBadge(String status) => StatusBadge(
  label: _projectStatusLabel(status),
  tone: status == 'archived' ? BadgeTone.warning : BadgeTone.info,
);

List<String> _orderedCapabilities(Iterable<String> values) {
  final present = values.toSet();
  return [
    for (final capability in _capabilityOrder)
      if (present.contains(capability)) capability,
  ];
}

String _notificationEventLabel(String type) => _notificationEventLabels[type] ??
    (type.isEmpty ? '未知事件' : type.replaceAll('_', ' '));

String _notificationStatusLabel(String status) => switch (status) {
  'pending' => '待发送',
  'sent' => '已发送',
  'failed' => '发送失败',
  'suppressed' => '已抑制',
  'read' => '已读',
  _ => status.isEmpty ? '未知状态' : status,
};

BadgeTone _notificationStatusTone(String status) => switch (status) {
  'sent' => BadgeTone.info,
  'read' => BadgeTone.success,
  'failed' => BadgeTone.danger,
  'suppressed' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

String _minuteLabel(int minutes) {
  final hour = (minutes ~/ 60).toString().padLeft(2, '0');
  final minute = (minutes % 60).toString().padLeft(2, '0');
  return '$hour:$minute';
}

/// Full team workspace replication: research roles, shared literature views,
/// team hub, daily report, collaboration recommendations, capability profile and
/// the signed-in user's notification inbox/preferences.
///
/// Every value comes from `/api/v1`; write actions are hidden when the caller
/// lacks the corresponding workspace capability or the project is archived.
class TeamModulesPage extends StatelessWidget {
  const TeamModulesPage({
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
      title: '团队',
      subtitle: '${workspace.name} · ${project.name}',
      tabs: [
        ModuleTab(
          label: '团队角色',
          child: _TeamRolesTab(workspace: workspace, canWrite: canWrite),
        ),
        ModuleTab(
          label: '共享文献',
          child: _SharedLiteratureTab(
            project: project,
            workspace: workspace,
            canWrite: canWrite,
          ),
        ),
        ModuleTab(label: '团队协作', child: _TeamHubTab(workspace: workspace)),
        ModuleTab(
          label: '日报与推荐',
          child: _ReportAndRecommendationsTab(workspace: workspace),
        ),
        ModuleTab(
          label: '能力画像',
          child: _CapabilityProfileTab(workspace: workspace),
        ),
        const ModuleTab(label: '通知', child: _NotificationsTab()),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Team roles (TeamRolesPanel member section)
// ---------------------------------------------------------------------------

class _TeamRolesTab extends StatefulWidget {
  const _TeamRolesTab({required this.workspace, required this.canWrite});

  final Workspace workspace;
  final bool canWrite;

  @override
  State<_TeamRolesTab> createState() => _TeamRolesTabState();
}

class _TeamRolesTabState extends State<_TeamRolesTab> {
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _members = const [];

  bool get _canManage => widget.workspace.canManage;

  bool get _mayAdd => widget.canWrite && _canManage;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final payload = await _withSession(
        state,
        () => state.api.get('/workspaces/${widget.workspace.id}/members'),
      );
      final members = moduleListOfMaps(payload);
      if (!mounted) return;
      setState(() {
        _members = members;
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

  bool _mayEditRow(Map<String, dynamic> member) {
    if (!widget.canWrite || !_canManage) return false;
    if (widget.workspace.role == 'owner') return true;
    if (widget.workspace.role == 'admin') {
      return moduleText(member['role']) != 'owner';
    }
    final userId = AppScope.read(context).user?.id;
    return moduleText(member['research_role']) == 'student' &&
        moduleText(member['user_id']) != (userId ?? '');
  }

  Future<void> _openEditor(Map<String, dynamic>? member) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _MemberEditorDialog(
        workspace: widget.workspace,
        member: member,
      ),
    );
    if (saved == true && mounted) {
      await _load();
      if (mounted) {
        showSuccessSnack(context, member == null ? '成员已添加' : '成员角色已更新');
      }
    }
  }

  Future<void> _removeMember(Map<String, dynamic> member) async {
    final name = moduleText(
      member['display_name'],
      moduleText(member['email'], '该成员'),
    );
    final confirmed = await confirmAction(
      context,
      title: '移除成员',
      message: '将 $name 从工作区移除？该成员会立即失去此工作区的访问权限。',
      confirmLabel: '移除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    final state = AppScope.read(context);
    try {
      await state.api.delete(
        '/workspaces/${widget.workspace.id}/members/${moduleText(member['user_id'])}',
      );
      await _load();
      if (mounted) showSuccessSnack(context, '成员已移除');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '团队角色与权限',
            subtitle: '工作区一级的科研授权：角色决定默认能力，个人能力可以收紧。',
            actions: [
              IconButton(
                tooltip: '刷新成员',
                onPressed: _load,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          if (!widget.canWrite)
            const ModuleNotice(
              message: '当前项目已归档或你的角色没有写权限，成员角色与共享文献修改不可用。',
              icon: Icons.lock_outline,
            )
          else if (!_canManage)
            const ModuleNotice(
              message: '只有所有者、管理员或持有管理能力的导师可以调整成员角色。',
              icon: Icons.info_outline,
            ),
          const SizedBox(height: 12),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: ErrorView(error: _error!, onRetry: _load),
            ),
          if (_loading && _members.isEmpty && _error == null)
            const Panel(child: LoadingView(label: '正在加载成员…'))
          else if (_members.isEmpty && _error == null)
            const Panel(
              child: EmptyView(
                message: '工作区还没有可显示的成员。',
                icon: Icons.group_outlined,
              ),
            )
          else
            Panel(
              title: '成员',
              subtitle: '共 ${_members.length} 人',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (var index = 0; index < _members.length; index++) ...[
                    if (index > 0) const Divider(height: 1),
                    _memberRow(context, _members[index]),
                  ],
                ],
              ),
            ),
          if (_mayAdd) ...[
            const SizedBox(height: 14),
            Align(
              alignment: Alignment.centerRight,
              child: FilledButton.icon(
                onPressed: () => _openEditor(null),
                icon: const Icon(Icons.person_add_alt_1_outlined),
                label: const Text('添加协作成员'),
              ),
            ),
          ],
          const SizedBox(height: 14),
          Text(
            '外部协作者必须设置有效期；到期后服务端会立即拒绝访问。'
            '负责人角色始终保留全部管理能力。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  Widget _memberRow(BuildContext context, Map<String, dynamic> member) {
    final theme = Theme.of(context);
    final name = moduleText(
      member['display_name'],
      moduleText(member['email'], '未命名成员'),
    );
    final email = moduleText(member['email']);
    final role = moduleText(member['research_role'], 'student');
    final legacyRole = moduleText(member['role']);
    final capabilities = jsonList(member['capabilities'])
        .map((item) => item.toString())
        .toList();
    final expiresAt = dateOf(member['expires_at']);
    final editable = _mayEditRow(member);
    final initial = name.isEmpty ? '?' : name.substring(0, 1);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              CircleAvatar(
                radius: 18,
                child: Text(initial, style: const TextStyle(fontSize: 15)),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      name,
                      style: theme.textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    if (email.isNotEmpty)
                      Text(
                        email,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    if (legacyRole.isNotEmpty)
                      Text(
                        '工作区角色：${roleLabel(legacyRole)}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    if (expiresAt != null)
                      Text(
                        '有效期至 ${formatTime(expiresAt)}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: _researchRoleLabel(role),
                tone: _researchRoleTone(role),
              ),
            ],
          ),
          const SizedBox(height: 7),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            children: [
              for (final capability in capabilities)
                StatusBadge(
                  label: _capabilityLabel(capability),
                  tone: BadgeTone.neutral,
                ),
              if (capabilities.isEmpty)
                const StatusBadge(label: '无能配置', tone: BadgeTone.warning),
            ],
          ),
          if (editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton.icon(
                  onPressed: () => _openEditor(member),
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('调整角色与能力'),
                ),
                TextButton.icon(
                  onPressed: () => _removeMember(member),
                  icon: const Icon(Icons.person_remove_outlined, size: 18),
                  label: const Text('移除'),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }
}

class _MemberEditorDialog extends StatefulWidget {
  const _MemberEditorDialog({required this.workspace, this.member});

  final Workspace workspace;
  final Map<String, dynamic>? member;

  @override
  State<_MemberEditorDialog> createState() => _MemberEditorDialogState();
}

class _MemberEditorDialogState extends State<_MemberEditorDialog> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _email;
  late String _role;
  late Set<String> _capabilities;
  DateTime? _expiry;
  bool _saving = false;
  String? _error;

  bool get _isEditing => widget.member != null;

  bool get _privileged =>
      widget.workspace.role == 'owner' || widget.workspace.role == 'admin';

  List<String> get _roleOptions {
    if (_privileged) {
      if (widget.workspace.role == 'owner') return _researchRoleOrder;
      return ['student', 'advisor', 'admin', 'external'];
    }
    return const ['student'];
  }

  @override
  void initState() {
    super.initState();
    final member = widget.member;
    _email = TextEditingController(
      text: member == null ? '' : moduleText(member['email']),
    );
    _role = member == null
        ? 'student'
        : moduleText(member['research_role'], 'student');
    final existing = member == null
        ? _defaultCapabilities[_role]!
        : jsonList(member['capabilities']).map((item) => item.toString()).toList();
    final grantable = _grantableCapabilities[_role] ?? const <String>[];
    _capabilities = existing.where(grantable.contains).toSet();
    _capabilities.add('view');
    _expiry = member == null ? null : dateOf(member['expires_at']);
  }

  @override
  void dispose() {
    _email.dispose();
    super.dispose();
  }

  void _chooseRole(String role) {
    setState(() {
      _role = role;
      _capabilities = (_defaultCapabilities[role] ?? const ['view']).toSet();
      if (role != 'external') _expiry = null;
      _error = null;
    });
  }

  Future<void> _pickExpiry() async {
    final base = _expiry ?? DateTime.now().add(const Duration(days: 7));
    final date = await showDatePicker(
      context: context,
      initialDate: base,
      firstDate: DateTime(1970),
      lastDate: DateTime(2099, 12, 31),
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(base),
    );
    if (time == null || !mounted) return;
    setState(() {
      _expiry = DateTime(
        date.year,
        date.month,
        date.day,
        time.hour,
        time.minute,
      );
      _error = null;
    });
  }

  Future<void> _submit() async {
    if (_isEditing) {
      // Editing does not touch the email field.
    } else if (!_formKey.currentState!.validate()) {
      return;
    }
    if (_role == 'external' && _expiry == null) {
      setState(() => _error = '外部协作者必须设置有效期');
      return;
    }
    final capabilities = _role == 'owner'
        ? _orderedCapabilities(_capabilityOrder)
        : _orderedCapabilities(_capabilities);
    if (capabilities.isEmpty) {
      setState(() => _error = '至少需要一个能力');
      return;
    }
    final body = <String, dynamic>{
      'research_role': _role,
      'capabilities': capabilities,
      'expires_at': _role == 'external'
          ? _expiry!.toUtc().toIso8601String()
          : null,
    };
    if (!_isEditing) body['email'] = _email.text.trim();

    final state = AppScope.read(context);
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (_isEditing) {
        await state.api.patch(
          '/workspaces/${widget.workspace.id}/members/${moduleText(widget.member!['user_id'])}',
          body,
        );
      } else {
        await state.api.post(
          '/workspaces/${widget.workspace.id}/members',
          body: body,
        );
      }
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        if (mounted) Navigator.of(context).pop(false);
        return;
      }
      setState(() {
        _saving = false;
        _error = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = error.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final grantable = _grantableCapabilities[_role] ?? const <String>[];
    return AlertDialog(
      title: Text(_isEditing ? '调整成员角色' : '添加协作成员'),
      content: SizedBox(
        width: 520,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_isEditing)
                  Text(
                    '${moduleText(widget.member!['display_name'], moduleText(widget.member!['email']))}'
                    ' · ${moduleText(widget.member!['email'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  )
                else
                  TextFormField(
                    controller: _email,
                    autofocus: true,
                    enabled: !_saving,
                    keyboardType: TextInputType.emailAddress,
                    maxLength: 254,
                    decoration: const InputDecoration(
                      labelText: '已注册用户的邮箱',
                      border: OutlineInputBorder(),
                    ),
                    validator: (value) {
                      final text = value?.trim() ?? '';
                      if (text.isEmpty) return '请填写邮箱';
                      if (!text.contains('@')) return '邮箱格式不正确';
                      return null;
                    },
                  ),
                const SizedBox(height: 12),
                InputDecorator(
                  decoration: const InputDecoration(
                    labelText: '科研角色',
                    border: OutlineInputBorder(),
                  ),
                  child: DropdownButtonHideUnderline(
                    child: DropdownButton<String>(
                      isExpanded: true,
                      value: _role,
                      onChanged: _saving
                          ? null
                          : (value) {
                              if (value != null) _chooseRole(value);
                            },
                      items: [
                        for (final role in _roleOptions)
                          DropdownMenuItem<String>(
                            value: role,
                            child: Text(_researchRoleLabel(role)),
                          ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                Text(
                  '细粒度能力',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    for (final capability in grantable)
                      FilterChip(
                        label: Text(_capabilityLabel(capability)),
                        selected: _capabilities.contains(capability),
                        onSelected: _saving ||
                                _role == 'owner' ||
                                capability == 'view'
                            ? null
                            : (selected) {
                                setState(() {
                                  if (selected) {
                                    _capabilities.add(capability);
                                  } else {
                                    _capabilities.remove(capability);
                                  }
                                  _error = null;
                                });
                              },
                      ),
                  ],
                ),
                if (_role == 'owner')
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      '负责人始终保留全部能力。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                if (_role == 'external') ...[
                  const SizedBox(height: 14),
                  InkWell(
                    onTap: _saving ? null : _pickExpiry,
                    borderRadius: BorderRadius.circular(4),
                    child: InputDecorator(
                      decoration: const InputDecoration(
                        labelText: '有效期（UTC 保存，必填）',
                        border: OutlineInputBorder(),
                        suffixIcon: Icon(Icons.event_outlined),
                      ),
                      child: Text(
                        _expiry == null ? '选择到期时间' : formatTime(_expiry),
                      ),
                    ),
                  ),
                ],
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  Container(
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
                ],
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
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(_isEditing ? '保存' : '添加'),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared literature views (TeamRolesPanel shared-literature section)
// ---------------------------------------------------------------------------

class _SharedLiteratureTab extends StatefulWidget {
  const _SharedLiteratureTab({
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<_SharedLiteratureTab> createState() => _SharedLiteratureTabState();
}

class _SharedLiteratureTabState extends State<_SharedLiteratureTab> {
  final _name = TextEditingController();
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _lists = const [];
  bool _creating = false;

  bool get _canShare => widget.workspace.hasCapability('share');
  bool get _canEdit => widget.workspace.hasCapability('edit');
  bool get _writesAllowed => widget.canWrite && widget.project.active;
  bool get _mayCreate => _writesAllowed && _canShare;
  bool get _mayAddItems => _writesAllowed && _canShare && _canEdit;

  @override
  void initState() {
    super.initState();
    _loadLists();
  }

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  Future<void> _loadLists() async {
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final payload = await _withSession(
        state,
        () => state.api.get(
          '/workspaces/${widget.workspace.id}/shared-literature',
        ),
      );
      final lists = moduleListOfMaps(payload);
      if (!mounted) return;
      setState(() {
        _lists = lists;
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

  Future<void> _createList() async {
    if (_creating) return;
    final name = _name.text.trim();
    if (name.isEmpty) {
      showErrorSnack(context, '请填写共享视图名称');
      return;
    }
    if (name.length > 200) {
      showErrorSnack(context, '共享视图名称不能超过 200 个字符');
      return;
    }
    final state = AppScope.read(context);
    setState(() => _creating = true);
    try {
      await state.api.post(
        '/workspaces/${widget.workspace.id}/shared-literature',
        body: {'name': name, 'description': ''},
      );
      if (!mounted) return;
      _name.clear();
      await _loadLists();
      if (mounted) showSuccessSnack(context, '共享视图已创建');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _creating = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: _loadLists,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '共享文献视图',
            subtitle: '共享的是现有文献的授权引用，不复制原文；视图内搜索只返回仍有权阅读的文献。',
            actions: [
              IconButton(
                tooltip: '刷新共享视图',
                onPressed: _loadLists,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          if (!_writesAllowed)
            const ModuleNotice(
              message: '当前项目已归档或你的角色没有写权限，不能创建或修改共享视图。',
              icon: Icons.lock_outline,
            )
          else if (!_canShare)
            const ModuleNotice(
              message: '创建共享视图需要分享能力；你仍可以查看已有的共享视图。',
              icon: Icons.info_outline,
            ),
          if (_mayCreate) ...[
            const SizedBox(height: 12),
            Panel(
              title: '创建共享视图',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  TextField(
                    controller: _name,
                    enabled: !_creating,
                    maxLength: 200,
                    decoration: const InputDecoration(
                      labelText: '共享视图名称',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 4),
                  Align(
                    alignment: Alignment.centerRight,
                    child: FilledButton.icon(
                      onPressed: _creating ? null : _createList,
                      icon: _creating
                          ? const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.add),
                      label: const Text('创建'),
                    ),
                  ),
                ],
              ),
            ),
          ],
          const SizedBox(height: 12),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: ErrorView(error: _error!, onRetry: _loadLists),
            ),
          if (_loading && _lists.isEmpty && _error == null)
            const Panel(child: LoadingView(label: '正在加载共享视图…'))
          else if (_lists.isEmpty && _error == null)
            const Panel(
              child: EmptyView(
                message: '这个工作区还没有共享文献视图。',
                icon: Icons.collections_bookmark_outlined,
              ),
            )
          else
            for (final list in _lists)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: _SharedListViewCard(
                  key: ValueKey('shared:${moduleText(list['id'])}'),
                  project: widget.project,
                  workspace: widget.workspace,
                  list: list,
                  canAddItems: _mayAddItems,
                  onListsChanged: _loadLists,
                ),
              ),
          const SizedBox(height: 6),
          Text(
            '视图只保存文献引用；成员移除、协作到期或项目归档会立即影响可见范围。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _SharedListViewCard extends StatefulWidget {
  const _SharedListViewCard({
    super.key,
    required this.project,
    required this.workspace,
    required this.list,
    required this.canAddItems,
    required this.onListsChanged,
  });

  final Project project;
  final Workspace workspace;
  final Map<String, dynamic> list;
  final bool canAddItems;
  final Future<void> Function() onListsChanged;

  @override
  State<_SharedListViewCard> createState() => _SharedListViewCardState();
}

class _SharedListViewCardState extends State<_SharedListViewCard> {
  bool _open = false;

  @override
  Widget build(BuildContext context) {
    final description = moduleText(widget.list['description']);
    final count = moduleInt(widget.list['item_count']);
    return Panel(
      title: moduleText(widget.list['name'], '共享视图'),
      subtitle: description.isEmpty ? null : description,
      trailing: StatusBadge(
        label: '$count 篇',
        tone: count > 0 ? BadgeTone.info : BadgeTone.neutral,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Text(
                '版本 ${moduleInt(widget.list['version'], 1)}',
                style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
              ),
              const Spacer(),
              TextButton(
                onPressed: () => setState(() => _open = !_open),
                child: Text(_open ? '收起文献' : '查看文献'),
              ),
            ],
          ),
          if (_open)
            _SharedListItems(
              workspaceId: widget.workspace.id,
              projectId: widget.project.id,
              listId: moduleText(widget.list['id']),
              canAddItems: widget.canAddItems,
              onListsChanged: widget.onListsChanged,
            ),
        ],
      ),
    );
  }
}

class _SharedListItems extends StatefulWidget {
  const _SharedListItems({
    required this.workspaceId,
    required this.projectId,
    required this.listId,
    required this.canAddItems,
    required this.onListsChanged,
  });

  final String workspaceId;
  final String projectId;
  final String listId;
  final bool canAddItems;
  final Future<void> Function() onListsChanged;

  @override
  State<_SharedListItems> createState() => _SharedListItemsState();
}

class _SharedListItemsState extends State<_SharedListItems> {
  final _query = TextEditingController();
  bool _loading = true;
  Object? _error;
  List<Map<String, dynamic>> _items = const [];
  int _total = 0;

  bool _papersLoading = false;
  Object? _papersError;
  List<Map<String, dynamic>> _papers = const [];
  String? _selectedPaper;
  bool _adding = false;

  @override
  void initState() {
    super.initState();
    _loadItems();
    if (widget.canAddItems) _loadPapers();
  }

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  Future<void> _loadItems({String? query}) async {
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    final trimmed = query?.trim() ?? '';
    final path = trimmed.isEmpty
        ? '/workspaces/${widget.workspaceId}/shared-literature/${widget.listId}?limit=100'
        : '/workspaces/${widget.workspaceId}/shared-literature/${widget.listId}/search'
            '?q=${Uri.encodeQueryComponent(trimmed)}&limit=50';
    try {
      final payload = await _withSession(state, () => state.api.get(path));
      final data = moduleMap(payload);
      if (!mounted) return;
      setState(() {
        _items = moduleListOfMaps(data['items']);
        _total = moduleInt(data['total'], _items.length);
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
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _papersLoading = true;
        _papersError = null;
      });
    }
    try {
      final payload = await _withSession(
        state,
        () => state.api.get('/projects/${widget.projectId}/papers?limit=200'),
      );
      final data = moduleMap(payload);
      if (!mounted) return;
      setState(() {
        _papers = moduleListOfMaps(data['items']);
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

  Future<void> _runSearch() async {
    final query = _query.text.trim();
    if (query.isEmpty) {
      await _loadItems();
      return;
    }
    await _loadItems(query: query);
  }

  Future<void> _addPaper() async {
    final paperId = _selectedPaper;
    if (paperId == null || paperId.isEmpty || _adding) return;
    final state = AppScope.read(context);
    setState(() => _adding = true);
    try {
      await state.api.post(
        '/workspaces/${widget.workspaceId}/shared-literature/${widget.listId}/items',
        body: {'paper_id': paperId},
      );
      if (!mounted) return;
      setState(() => _selectedPaper = null);
      await _loadItems();
      await widget.onListsChanged();
      if (mounted) showSuccessSnack(context, '已加入共享视图');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _adding = false);
    }
  }

  String _paperTitle(Map<String, dynamic> paper) {
    return moduleText(
      paper['title'],
      moduleText(
        paper['doi'],
        moduleText(paper['arxiv_id'], moduleText(paper['paper_id'], '未命名文献')),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final selectedPaper = _papers.any(
      (paper) => moduleText(paper['id']) == _selectedPaper,
    )
        ? _selectedPaper
        : null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _query,
                enabled: !_loading,
                maxLength: 200,
                decoration: const InputDecoration(
                  labelText: '视图内搜索',
                  border: OutlineInputBorder(),
                  counterText: '',
                ),
                onSubmitted: (_) => _runSearch(),
              ),
            ),
            const SizedBox(width: 8),
            IconButton.filledTonal(
              tooltip: '搜索',
              onPressed: _loading ? null : _runSearch,
              icon: const Icon(Icons.search),
            ),
          ],
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ErrorView(
              error: _error!,
              onRetry: () => _loadItems(query: _query.text),
            ),
          ),
        if (_loading && _items.isEmpty && _error == null)
          const LoadingView(label: '正在加载共享文献…')
        else if (_items.isEmpty && _error == null)
          const EmptyView(message: '该共享视图还没有匹配的文献。')
        else ...[
          const SizedBox(height: 6),
          for (var index = 0; index < _items.length; index++) ...[
            if (index > 0) const Divider(height: 1),
            _itemRow(context, _items[index]),
          ],
          if (_items.length < _total)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '共 $_total 篇，当前显示 ${_items.length} 篇。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
        if (widget.canAddItems) ...[
          const Divider(height: 24),
          Text(
            '从当前项目加入文献',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          if (_papersError != null)
            Row(
              children: [
                Expanded(
                  child: Text(
                    moduleFailureText(_papersError!),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ),
                TextButton(
                  onPressed: _papersLoading ? null : _loadPapers,
                  child: const Text('重试'),
                ),
              ],
            )
          else if (_papersLoading)
            const LinearProgressIndicator()
          else if (_papers.isEmpty)
            Text(
              '当前项目还没有可加入的文献。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            InputDecorator(
              decoration: const InputDecoration(
                labelText: '项目文献',
                border: OutlineInputBorder(),
              ),
              child: DropdownButtonHideUnderline(
                child: DropdownButton<String>(
                  isExpanded: true,
                  value: selectedPaper,
                  hint: const Text('选择文献'),
                  onChanged: _adding
                      ? null
                      : (value) => setState(() => _selectedPaper = value),
                  items: [
                    for (final paper in _papers)
                      if (moduleText(paper['id']).isNotEmpty)
                        DropdownMenuItem<String>(
                          value: moduleText(paper['id']),
                          child: Text(
                            _paperTitle(paper),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                  ],
                ),
              ),
            ),
          const SizedBox(height: 8),
          Align(
            alignment: Alignment.centerRight,
            child: FilledButton.icon(
              onPressed: _adding || selectedPaper == null ? null : _addPaper,
              icon: _adding
                  ? const SizedBox(
                      width: 16,
                      height: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.playlist_add),
              label: const Text('加入共享视图'),
            ),
          ),
        ],
      ],
    );
  }

  Widget _itemRow(BuildContext context, Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final meta = [
      moduleText(item['doi']),
      moduleText(item['arxiv_id']),
      if (item['year'] != null) '${moduleInt(item['year'])}',
      moduleText(item['venue']),
    ].where((value) => value.trim().isNotEmpty).join(' · ');
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            moduleText(
              item['title'],
              moduleText(
                item['doi'],
                moduleText(item['arxiv_id'], moduleText(item['paper_id'], '未命名文献')),
              ),
            ),
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          if (meta.isNotEmpty)
            Text(
              meta,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          if (moduleText(item['paper_id']).isNotEmpty)
            Text(
              '项目 ${moduleText(item['project_id'])}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Team hub
// ---------------------------------------------------------------------------

class _TeamHubTab extends StatefulWidget {
  const _TeamHubTab({required this.workspace});

  final Workspace workspace;

  @override
  State<_TeamHubTab> createState() => _TeamHubTabState();
}

class _TeamHubTabState extends State<_TeamHubTab> {
  String _status = 'all';
  int _recentDays = 14;

  @override
  Widget build(BuildContext context) {
    final state = AppScope.read(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
      children: [
        const PageHeader(
          title: '团队协作中心',
          subtitle: '聚合本工作区内共享的项目、组会、成果与实验资源。',
        ),
        Panel(
          title: '筛选',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InputDecorator(
                decoration: const InputDecoration(
                  labelText: '项目范围',
                  border: OutlineInputBorder(),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<String>(
                    isExpanded: true,
                    value: _status,
                    onChanged: (value) {
                      if (value != null) setState(() => _status = value);
                    },
                    items: const [
                      DropdownMenuItem(value: 'all', child: Text('全部')),
                      DropdownMenuItem(value: 'active', child: Text('进行中')),
                      DropdownMenuItem(value: 'archived', child: Text('已归档')),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 12),
              InputDecorator(
                decoration: const InputDecoration(
                  labelText: '最近组会回看',
                  border: OutlineInputBorder(),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<int>(
                    isExpanded: true,
                    value: _recentDays,
                    onChanged: (value) {
                      if (value != null) setState(() => _recentDays = value);
                    },
                    items: const [
                      DropdownMenuItem(value: 7, child: Text('7 天')),
                      DropdownMenuItem(value: 14, child: Text('14 天')),
                      DropdownMenuItem(value: 30, child: Text('30 天')),
                      DropdownMenuItem(value: 0, child: Text('不显示最近组会')),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        ResourceView<Map<String, dynamic>>(
          key: ValueKey('team-hub:$_status:$_recentDays'),
          loadingLabel: '正在汇总团队协作中心…',
          load: () => _withSession(
            state,
            () => state.api.get(
              '/workspaces/${widget.workspace.id}/team-hub'
              '?project_status=$_status&recent_days=$_recentDays',
            ),
          ).then(moduleMap),
          builder: (context, data, reload) => _TeamHubContent(data: data),
        ),
      ],
    );
  }
}

class _TeamHubContent extends StatelessWidget {
  const _TeamHubContent({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final projects = moduleMap(data['projects']);
    final meetings = moduleMap(data['meetings']);
    final outcomes = moduleMap(data['outcomes']);
    final resources = moduleMap(data['resources']);
    final feedback = moduleMap(data['feedback']);
    final privacy = moduleText(
      data['privacy_note'],
      '只聚合本工作区内共享的团队对象，不读取笔记正文、私人记忆或其他工作区。',
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ModuleNotice(message: privacy),
        const SizedBox(height: 12),
        Panel(
          title: '项目',
          subtitle: '项目 ${moduleInt(projects['total'])} 个'
              '（进行中 ${moduleInt(projects['active'])}，'
              '已归档 ${moduleInt(projects['archived'])}）',
          child: _projectList(projects, theme),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '组会',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _subheading(context, '即将开始'),
              _meetingList(
                context,
                meetings['upcoming'],
                '没有即将开始的组会。',
              ),
              if (moduleBool(meetings['truncated_upcoming']))
                _truncatedNote(context, '即将开始的组会只显示最近的若干场。'),
              const Divider(height: 24),
              _subheading(context, '最近组会'),
              moduleInt(data['recent_days']) == 0
                  ? Text(
                      '当前选择不显示最近组会。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    )
                  : _meetingList(
                      context,
                      meetings['recent'],
                      '所选时间内没有已开始的组会。',
                    ),
              if (moduleBool(meetings['truncated_recent']))
                _truncatedNote(context, '最近组会只显示最近的若干场。'),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '成果',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _subheading(context, '稿件'),
              _outcomeList(
                context,
                outcomes['manuscripts'],
                '还没有已保存的稿件版本。',
              ),
              if (moduleBool(outcomes['truncated_manuscripts']))
                _truncatedNote(context, '稿件只显示最近保存的若干条。'),
              const Divider(height: 24),
              _subheading(context, '组会成果包'),
              _outcomeList(
                context,
                outcomes['deliveries'],
                '还没有归档的组会成果包。',
              ),
              if (moduleBool(outcomes['truncated_deliveries']))
                _truncatedNote(context, '组会成果包只显示最近的若干条。'),
              const Divider(height: 24),
              _subheading(context, '投稿目标'),
              _outcomeList(
                context,
                outcomes['submissions'],
                '还没有登记投稿目标。',
              ),
              if (moduleBool(outcomes['truncated_submissions']))
                _truncatedNote(context, '投稿目标只显示最近的若干条。'),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '资源',
          subtitle: '数据集 ${moduleInt(resources['datasets'])} · '
              '环境 ${moduleInt(resources['environments'])} · '
              '结果附件 ${moduleInt(resources['artifacts'])}',
          child: _resourceList(resources, theme),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '反馈',
          subtitle: moduleText(feedback['note']),
          child: _feedbackList(feedback, theme),
        ),
      ],
    );
  }

  Widget _projectList(Map<String, dynamic> projects, ThemeData theme) {
    final items = moduleListOfMaps(projects['items']);
    if (items.isEmpty) {
      return const EmptyView(
        message: '这个工作区还没有项目。',
        icon: Icons.science_outlined,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(items[index]['name'], '未命名项目'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _projectStatusBadge(moduleText(items[index]['status'])),
                  ],
                ),
                Text(
                  '更新于 ${formatTime(dateOf(items[index]['updated_at']))}'
                  '${moduleBool(items[index]['read_only']) ? ' · 只读' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
        ],
        if (moduleBool(projects['truncated']))
          _truncatedNoteFromTheme(theme, '项目列表只显示最近的若干项。'),
      ],
    );
  }

  Widget _meetingList(
    BuildContext context,
    dynamic raw,
    String empty,
  ) {
    final theme = Theme.of(context);
    final items = moduleListOfMaps(raw);
    if (items.isEmpty) {
      return Text(
        empty,
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(items[index]['title'], '未命名组会'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _projectStatusBadge(moduleText(items[index]['project_status'])),
                  ],
                ),
                Text(
                  '${moduleText(items[index]['project_name'])} · '
                  '${formatTime(dateOf(items[index]['starts_at']))}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _outcomeList(
    BuildContext context,
    dynamic raw,
    String empty,
  ) {
    final theme = Theme.of(context);
    final items = moduleListOfMaps(raw);
    if (items.isEmpty) {
      return Text(
        empty,
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(items[index]['title'], '未命名成果'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _projectStatusBadge(moduleText(items[index]['project_status'])),
                  ],
                ),
                Text(
                  [
                    moduleText(items[index]['project_name']),
                    moduleText(items[index]['detail']),
                    if (items[index]['version'] != null)
                      '第 ${moduleInt(items[index]['version'])} 版',
                  ].where((value) => value.isNotEmpty).join(' · '),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                Text(
                  formatTime(dateOf(items[index]['at'])),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _resourceList(Map<String, dynamic> resources, ThemeData theme) {
    final items = moduleListOfMaps(resources['items']);
    if (items.isEmpty) {
      return const EmptyView(message: '这些项目还没有登记数据集、环境或结果附件。');
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(items[index]['project_name'], '未命名项目'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _projectStatusBadge(moduleText(items[index]['project_status'])),
                  ],
                ),
                Text(
                  '数据集 ${moduleInt(items[index]['datasets'])} · '
                  '环境 ${moduleInt(items[index]['environments'])} · '
                  '结果附件 ${moduleInt(items[index]['artifacts'])}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
        ],
        if (moduleBool(resources['truncated']))
          _truncatedNoteFromTheme(theme, '资源列表只显示计数最多的若干项目。'),
      ],
    );
  }

  Widget _feedbackList(Map<String, dynamic> feedback, ThemeData theme) {
    final items = moduleListOfMaps(feedback['items']);
    if (items.isEmpty) {
      return const EmptyView(message: '还没有已保存的组会问题或待讨论事项。');
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var index = 0; index < items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        moduleText(items[index]['label'], '未命名反馈'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    _projectStatusBadge(moduleText(items[index]['project_status'])),
                  ],
                ),
                Text(
                  '${moduleText(items[index]['project_name'])} · '
                  '第 ${moduleInt(items[index]['version'])} 版 · '
                  '${moduleText(items[index]['period_start'])} 至 '
                  '${moduleText(items[index]['period_end'])}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 4),
                _NoteBody(
                  body: moduleText(items[index]['text']),
                  format: 'plain',
                ),
                if (moduleBool(items[index]['text_truncated']))
                  Text(
                    '（已截断）',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
              ],
            ),
          ),
        ],
        if (moduleBool(feedback['truncated']))
          _truncatedNoteFromTheme(theme, '反馈只显示最新的若干条。'),
      ],
    );
  }

  Widget _subheading(BuildContext context, String text) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Text(
        text,
        style: Theme.of(context).textTheme.titleSmall?.copyWith(
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  Widget _truncatedNote(BuildContext context, String text) =>
      _truncatedNoteFromTheme(Theme.of(context), text);

  Widget _truncatedNoteFromTheme(ThemeData theme, String text) {
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Text(
        text,
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Daily report and collaboration recommendations
// ---------------------------------------------------------------------------

class _ReportAndRecommendationsTab extends StatefulWidget {
  const _ReportAndRecommendationsTab({required this.workspace});

  final Workspace workspace;

  @override
  State<_ReportAndRecommendationsTab> createState() =>
      _ReportAndRecommendationsTabState();
}

class _ReportAndRecommendationsTabState
    extends State<_ReportAndRecommendationsTab> {
  DateTime _start = DateTime.now().subtract(const Duration(days: 6));
  DateTime _end = DateTime.now();
  String _zone = 'Asia/Shanghai';
  int _refresh = 0;

  Future<void> _pickDate({required bool start}) async {
    final base = start ? _start : _end;
    final picked = await showDatePicker(
      context: context,
      initialDate: base,
      firstDate: DateTime(1970),
      lastDate: DateTime(2099, 12, 31),
    );
    if (picked == null || !mounted) return;
    setState(() {
      if (start) {
        _start = picked;
        if (_end.isBefore(_start)) _end = _start;
      } else {
        _end = picked;
        if (_end.isBefore(_start)) _start = _end;
      }
    });
  }

  Widget _dateField(String label, DateTime value, VoidCallback onTap) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(4),
      child: InputDecorator(
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
          suffixIcon: const Icon(Icons.event_outlined),
        ),
        child: Text(formatDay(value)),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final state = AppScope.read(context);
    final start = formatDay(_start);
    final end = formatDay(_end);
    return RefreshIndicator(
      onRefresh: () async => setState(() => _refresh++),
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '团队日报与合作推荐',
            subtitle: '只统计本工作区内共享的项目活动；推荐基于确定性的共享字段交集。',
            actions: [
              IconButton(
                tooltip: '刷新',
                onPressed: () => setState(() => _refresh++),
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          Panel(
            title: '日报时间范围',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: _dateField(
                        '起始日期',
                        _start,
                        () => _pickDate(start: true),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: _dateField(
                        '结束日期',
                        _end,
                        () => _pickDate(start: false),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                InputDecorator(
                  decoration: const InputDecoration(
                    labelText: '显示时区',
                    border: OutlineInputBorder(),
                  ),
                  child: DropdownButtonHideUnderline(
                    child: DropdownButton<String>(
                      isExpanded: true,
                      value: _zone,
                      onChanged: (value) {
                        if (value != null) setState(() => _zone = value);
                      },
                      items: const [
                        DropdownMenuItem(
                          value: 'Asia/Shanghai',
                          child: Text('Asia/Shanghai'),
                        ),
                        DropdownMenuItem(value: 'UTC', child: Text('UTC')),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  '日期按所选时区解释，后端最多接受 32 个连续自然日。',
                  style: Theme.of(context).textTheme.bodySmall?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          ResourceView<Map<String, dynamic>>(
            key: ValueKey('team-report:$start:$end:$_zone:$_refresh'),
            loadingLabel: '正在汇总团队日报…',
            load: () => _withSession(
              state,
              () => state.api.get(
                '/workspaces/${widget.workspace.id}/team-daily-report'
                '?start=$start&end=$end'
                '&timezone=${Uri.encodeQueryComponent(_zone)}',
              ),
            ).then(moduleMap),
            builder: (context, data, reload) => _TeamReportContent(data: data),
          ),
          const SizedBox(height: 14),
          ResourceView<Map<String, dynamic>>(
            key: ValueKey('team-recommendations:${widget.workspace.id}:$_refresh'),
            loadingLabel: '正在计算合作推荐…',
            load: () => _withSession(
              state,
              () => state.api.get(
                '/workspaces/${widget.workspace.id}/collaboration-recommendations?limit=10',
              ),
            ).then(moduleMap),
            builder: (context, data, reload) =>
                _CollaborationContent(data: data),
          ),
        ],
      ),
    );
  }
}

class _TeamReportContent extends StatelessWidget {
  const _TeamReportContent({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final totals = moduleMap(data['totals']);
    final status = moduleText(data['status']);
    final items = moduleListOfMaps(data['items']);
    final byId = <String, Map<String, dynamic>>{
      for (final item in items) moduleText(item['event_id']): item,
    };
    final byMember = moduleListOfMaps(data['by_member']);
    final byProject = moduleListOfMaps(data['by_project']);
    final privacy = moduleText(
      data['privacy_note'],
      '只统计本工作区内共享的项目活动；个人阅读标记、私人记忆和其他工作区不会出现。',
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ModuleNotice(message: privacy),
        const SizedBox(height: 10),
        Panel(
          title: '日报',
          subtitle: '${moduleInt(totals['events'])} 条活动 · '
              '${moduleInt(totals['members'])} 位成员 · '
              '${moduleInt(totals['projects'])} 个项目 · '
              '${moduleInt(totals['days'])} 天'
              '${moduleBool(totals['truncated']) ? '（已截断）' : ''}',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (moduleText(totals['note']).isNotEmpty)
                Text(
                  moduleText(totals['note']),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              if (moduleBool(totals['truncated']))
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '活动超过 200 条，只返回前 200 条。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.tertiary,
                    ),
                  ),
                ),
              if (status == 'empty')
                const EmptyView(
                  message: '该窗口没有团队活动。',
                  icon: Icons.event_note_outlined,
                ),
            ],
          ),
        ),
        if (status != 'empty') ...[
          const SizedBox(height: 12),
          Panel(
            title: '按成员',
            child: byMember.isEmpty
                ? const EmptyView(message: '该窗口没有按成员分组的活动。')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (var index = 0; index < byMember.length; index++) ...[
                        if (index > 0) const Divider(height: 1),
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 8),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(
                                children: [
                                  Expanded(
                                    child: Text(
                                      moduleText(
                                        byMember[index]['actor_name'],
                                        '未知成员',
                                      ),
                                      style: theme.textTheme.bodyMedium?.copyWith(
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                  ),
                                  Text(
                                    '${moduleInt(byMember[index]['event_count'])} 条',
                                    style: theme.textTheme.bodySmall?.copyWith(
                                      color: theme.colorScheme.onSurfaceVariant,
                                    ),
                                  ),
                                ],
                              ),
                              for (final eventId in jsonList(byMember[index]['event_ids']))
                                if (byId[eventId.toString()] != null)
                                  _reportItem(context, byId[eventId.toString()]!),
                            ],
                          ),
                        ),
                      ],
                    ],
                  ),
          ),
          const SizedBox(height: 12),
          Panel(
            title: '按项目',
            child: byProject.isEmpty
                ? const EmptyView(message: '该窗口没有按项目分组的活动。')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (var index = 0; index < byProject.length; index++) ...[
                        if (index > 0) const Divider(height: 1),
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 8),
                          child: Row(
                            children: [
                              Expanded(
                                child: Text(
                                  moduleText(
                                    byProject[index]['project_name'],
                                    '未命名项目',
                                  ),
                                  style: theme.textTheme.bodyMedium?.copyWith(
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                              _projectStatusBadge(
                                moduleText(byProject[index]['project_status']),
                              ),
                              const SizedBox(width: 8),
                              Text(
                                '${moduleInt(byProject[index]['event_count'])} 条',
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: theme.colorScheme.onSurfaceVariant,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ],
                  ),
          ),
        ],
      ],
    );
  }

  Widget _reportItem(BuildContext context, Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final label = moduleText(item['label'], moduleText(item['event_type'], '活动'));
    final title = moduleText(item['title']);
    return Padding(
      padding: const EdgeInsets.only(top: 6, left: 4),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  title.isEmpty ? label : '$label · $title',
                  style: theme.textTheme.bodySmall,
                ),
              ),
              const SizedBox(width: 6),
              _projectStatusBadge(moduleText(item['project_status'])),
            ],
          ),
          Text(
            '${moduleText(item['project_name'])} · '
            '${moduleText(item['actor_name'])} · '
            '${formatTime(dateOf(item['created_at']))}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _CollaborationContent extends StatelessWidget {
  const _CollaborationContent({required this.data});

  final Map<String, dynamic> data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final privacy = moduleMap(data['privacy']);
    final items = moduleListOfMaps(data['items']);
    final reason = moduleText(data['reason']);
    final privacyNote = moduleText(
      privacy['note'],
      '只使用工作区内共享字段的确定性关键词交集，不调用模型，也不授予访问权限。',
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ModuleNotice(message: privacyNote),
        if (items.isEmpty)
          Panel(
            child: EmptyView(
              message: reason == 'no_members'
                  ? '这个工作区还没有其他成员。'
                  : '暂时没有找到有真实研究交集的成员。',
              icon: Icons.people_alt_outlined,
            ),
          )
        else
          for (final item in items)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Panel(
                title: moduleText(
                  moduleMap(item['member'])['display_name'],
                  '未命名成员',
                ),
                subtitle: '交集分数 ${moduleInt(item['score'])}',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      moduleText(item['reason']),
                      style: theme.textTheme.bodyMedium,
                    ),
                    const SizedBox(height: 6),
                    _overlap(context, moduleMap(item['overlap'])),
                    if (moduleText(item['privacy_note']).isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Text(
                          moduleText(item['privacy_note']),
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
        if (moduleBool(data['truncated']))
          _footnote(theme, '候选较多，只显示分数最高的若干位。'),
        if (moduleBool(data['signals_truncated']))
          _footnote(theme, '共享资料很多，推荐只基于有界的一部分对象。'),
        const SizedBox(height: 6),
        if (moduleText(privacy['note']).isNotEmpty)
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: EdgeInsets.zero,
            title: const Text('隐私范围'),
            children: [
              Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  '使用：${jsonList(privacy['uses']).map((item) => item.toString()).join('、')}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
              Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  '排除：${jsonList(privacy['excludes']).map((item) => item.toString()).join('、')}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            ],
          ),
      ],
    );
  }

  Widget _overlap(BuildContext context, Map<String, dynamic> overlap) {
    final theme = Theme.of(context);
    final projects = moduleListOfMaps(overlap['projects']);
    final topics = moduleListOfMaps(overlap['topics']);
    final papers = moduleListOfMaps(overlap['papers']);
    final methods = moduleListOfMaps(overlap['methods']);
    final lines = <String>[
      if (projects.isNotEmpty)
        '共同项目：${projects.map((item) => moduleText(item['name'])).where((value) => value.isNotEmpty).join('、')}',
      if (topics.isNotEmpty)
        '共同主题：${topics.map((item) => '「${moduleText(item['label'])}」').join(' ')}',
      if (papers.isNotEmpty)
        '共同文献：${papers.map((item) => '《${moduleText(item['title'])}》').join(' ')}',
      if (methods.isNotEmpty)
        '相近方法：${methods.map((item) => '${moduleText(item['dimension'])} · ${moduleText(item['term'])}').join('、')}',
    ];
    if (lines.isEmpty) {
      return Text(
        '没有可展示的共享交集。',
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final line in lines)
          Padding(
            padding: const EdgeInsets.only(bottom: 3),
            child: Text(line, style: theme.textTheme.bodySmall),
          ),
      ],
    );
  }

  Widget _footnote(ThemeData theme, String text) {
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Text(
        text,
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Capability profile
// ---------------------------------------------------------------------------

class _CapabilityProfileTab extends StatelessWidget {
  const _CapabilityProfileTab({required this.workspace});

  final Workspace workspace;

  Future<Map<String, dynamic>> _load(BuildContext context) {
    final state = AppScope.read(context);
    return _withSession(
      state,
      () => state.api.get('/workspaces/${workspace.id}/capability-profile'),
    ).then(moduleMap);
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在计算科研能力画像…',
      load: () => _load(context),
      builder: (context, data, reload) {
        final theme = Theme.of(context);
        final summary = moduleMap(data['summary']);
        final dimensions = moduleListOfMaps(data['dimensions']);
        final measured = dimensions
            .where(
              (item) =>
                  moduleText(item['status']) == 'ok' &&
                  optionalInt(item['percent']) != null,
            )
            .toList();
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
          children: [
            PageHeader(
              title: '科研能力画像',
              subtitle: '只统计你个人的阅读、笔记、写作、任务、实验与协作活动。',
              actions: [
                IconButton(
                  tooltip: '刷新画像',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            Panel(
              title: '概览',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    moduleText(summary['headline'], '暂无能力画像摘要。'),
                    style: theme.textTheme.bodyMedium,
                  ),
                  const SizedBox(height: 6),
                  Text(
                    '共 ${moduleInt(summary['total'])} 个维度 · '
                    '有足够数据 ${moduleInt(summary['measured'])} · '
                    '数据不足 ${moduleInt(summary['insufficient'])} · '
                    '生成于 ${formatTime(dateOf(data['generated_at']))}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                  if (moduleText(summary['rule']).isNotEmpty) ...[
                    const SizedBox(height: 4),
                    Text(
                      moduleText(summary['rule']),
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '雷达图',
              child: measured.length < 3
                  ? Text(
                      '有足够数据的维度少于 3 个，暂不绘制雷达图，避免用少量样本画出误导形状。'
                      '以下表格列出全部维度。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    )
                  : SizedBox(
                      height: 330,
                      child: CustomPaint(
                        painter: _CapabilityRadarPainter(
                          items: measured,
                          gridColor: theme.colorScheme.outlineVariant,
                          axisColor: theme.colorScheme.outline,
                          areaColor: theme.colorScheme.primary.withValues(alpha: 0.22),
                          lineColor: theme.colorScheme.primary,
                          pointColor: theme.colorScheme.primary,
                          labelColor: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '维度明细',
              child: dimensions.isEmpty
                  ? const EmptyView(message: '暂时没有可用的能力维度。')
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (final dimension in dimensions)
                          _dimensionCard(context, dimension),
                      ],
                    ),
            ),
          ],
        );
      },
    );
  }

  Widget _dimensionCard(BuildContext context, Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final status = moduleText(item['status']);
    final label = moduleText(item['label'], moduleText(item['key'], '未命名维度'));
    final scope = moduleText(item['scope']);
    final unit = moduleText(item['unit']);
    final percent = optionalInt(item['percent']);
    final window = moduleMap(item['window']);
    final basis = moduleText(window['basis']);
    final since = dateOf(window['since']);
    final until = dateOf(window['until']);
    final evidence = moduleListOfMaps(item['evidence']);
    final reason = _capabilityReason(item);
    final windowText =
        '${_capabilityBasis[basis] ?? (basis.isEmpty ? '数据窗口' : basis)}'
        '（${since == null ? '' : '${formatTime(since)} 至 '}${formatTime(until)}）';

    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  '$label（${scope == 'user' ? '个人' : '活跃项目'}）',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: status == 'ok' ? '有足够数据' : '数据不足',
                tone: status == 'ok' ? BadgeTone.success : BadgeTone.warning,
              ),
            ],
          ),
          const SizedBox(height: 6),
          InfoRow(
            '值',
            '${moduleInt(item['numerator'])} / ${moduleInt(item['denominator'])} $unit'
            '${percent == null ? '' : ' · $percent%'}',
          ),
          InfoRow('数据窗口', windowText),
          InfoRow(
            '样本',
            '${moduleInt(item['sample_size'])} / 最小 ${moduleInt(item['minimum_sample'])}',
          ),
          if (evidence.isNotEmpty)
            InfoRow(
              '证据',
              evidence
                  .map(
                    (entry) =>
                        '${moduleText(entry['label'], moduleText(entry['key']))} '
                        '${moduleInt(entry['count'])}',
                  )
                  .join(' · '),
            ),
          if (reason.isNotEmpty) InfoRow('说明', reason),
          if (moduleText(item['rule']).isNotEmpty)
            InfoRow('计算规则', moduleText(item['rule'])),
        ],
      ),
    );
  }

  String _capabilityReason(Map<String, dynamic> item) {
    if (moduleText(item['status']) == 'ok') return '';
    final reason = moduleText(item['reason']);
    if (reason == 'small_sample') {
      return '样本不足：分母 ${moduleInt(item['denominator'])}，'
          '至少需要 ${moduleInt(item['minimum_sample'])}';
    }
    return _capabilityReasons[reason] ?? '数据不足';
  }
}

class _CapabilityRadarPainter extends CustomPainter {
  _CapabilityRadarPainter({
    required this.items,
    required this.gridColor,
    required this.axisColor,
    required this.areaColor,
    required this.lineColor,
    required this.pointColor,
    required this.labelColor,
  });

  final List<Map<String, dynamic>> items;
  final Color gridColor;
  final Color axisColor;
  final Color areaColor;
  final Color lineColor;
  final Color pointColor;
  final Color labelColor;

  @override
  void paint(Canvas canvas, Size size) {
    if (items.length < 3) return;
    final center = Offset(size.width / 2, size.height / 2);
    final radius = math.max(
      0.0,
      math.min(size.width, size.height) / 2 - 42,
    );
    if (radius <= 0) return;

    Offset point(int index, double value) {
      final angle = -math.pi / 2 + (index * 2 * math.pi) / items.length;
      return Offset(
        center.dx + math.cos(angle) * radius * value,
        center.dy + math.sin(angle) * radius * value,
      );
    }

    final gridPaint = Paint()
      ..color = gridColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1;
    for (final ring in const [0.25, 0.5, 0.75, 1.0]) {
      final path = Path();
      for (var index = 0; index < items.length; index++) {
        final offset = point(index, ring);
        if (index == 0) {
          path.moveTo(offset.dx, offset.dy);
        } else {
          path.lineTo(offset.dx, offset.dy);
        }
      }
      path.close();
      canvas.drawPath(path, gridPaint);
    }

    final axisPaint = Paint()
      ..color = axisColor
      ..strokeWidth = 1;
    for (var index = 0; index < items.length; index++) {
      canvas.drawLine(center, point(index, 1), axisPaint);
    }

    final areaPath = Path();
    for (var index = 0; index < items.length; index++) {
      final value =
          (optionalInt(items[index]['percent']) ?? 0).clamp(0, 100) / 100.0;
      final offset = point(index, value);
      if (index == 0) {
        areaPath.moveTo(offset.dx, offset.dy);
      } else {
        areaPath.lineTo(offset.dx, offset.dy);
      }
    }
    areaPath.close();
    canvas.drawPath(areaPath, Paint()..color = areaColor);
    canvas.drawPath(
      areaPath,
      Paint()
        ..color = lineColor
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );

    final pointPaint = Paint()..color = pointColor;
    final labelStyle = TextStyle(color: labelColor, fontSize: 10);
    final valueStyle = TextStyle(
      color: labelColor,
      fontSize: 10,
      fontWeight: FontWeight.w700,
    );
    for (var index = 0; index < items.length; index++) {
      final value =
          (optionalInt(items[index]['percent']) ?? 0).clamp(0, 100) / 100.0;
      final dot = point(index, value);
      canvas.drawCircle(dot, 3, pointPaint);

      final labelPoint = point(index, 1.26);
      final label = moduleText(
        items[index]['label'],
        moduleText(items[index]['key'], '维度'),
      );
      final percent = optionalInt(items[index]['percent']) ?? 0;
      final labelPainter = TextPainter(
        text: TextSpan(text: label, style: labelStyle),
        textDirection: TextDirection.ltr,
        maxLines: 1,
        ellipsis: '…',
      )..layout(maxWidth: 96);
      final valuePainter = TextPainter(
        text: TextSpan(text: '$percent%', style: valueStyle),
        textDirection: TextDirection.ltr,
        maxLines: 1,
      )..layout(maxWidth: 96);

      final labelDx = _anchorX(labelPoint.dx, center.dx, labelPainter.width);
      labelPainter.paint(
        canvas,
        Offset(labelDx, labelPoint.dy - labelPainter.height / 2 - 6),
      );
      valuePainter.paint(
        canvas,
        Offset(
          _anchorX(labelPoint.dx, center.dx, valuePainter.width),
          labelPoint.dy + valuePainter.height / 2,
        ),
      );
    }
  }

  double _anchorX(double x, double centerX, double width) {
    if (x > centerX + 4) return x;
    if (x < centerX - 4) return x - width;
    return x - width / 2;
  }

  @override
  bool shouldRepaint(covariant _CapabilityRadarPainter oldDelegate) {
    return oldDelegate.items != items ||
        oldDelegate.gridColor != gridColor ||
        oldDelegate.areaColor != areaColor ||
        oldDelegate.lineColor != lineColor;
  }
}

// ---------------------------------------------------------------------------
// Notifications (inbox + preferences for the signed-in user)
// ---------------------------------------------------------------------------

class _NotificationsTab extends StatefulWidget {
  const _NotificationsTab();

  @override
  State<_NotificationsTab> createState() => _NotificationsTabState();
}

class _NotificationsTabState extends State<_NotificationsTab> {
  int _limit = 20;

  bool _loading = true;
  Object? _loadError;
  List<Map<String, dynamic>> _items = const [];
  int _unreadCount = 0;
  bool _hasMore = false;

  bool _preferencesLoading = true;
  Object? _preferencesError;
  Map<String, dynamic>? _preferences;

  bool _actionBusy = false;

  @override
  void initState() {
    super.initState();
    _loadInbox();
    _loadPreferences();
  }

  Future<void> _loadInbox() async {
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _loading = true;
        _loadError = null;
      });
    }
    try {
      final payload = await _withSession(
        state,
        () => state.api.get('/notifications?limit=$_limit'),
      );
      final data = moduleMap(payload);
      if (!mounted) return;
      setState(() {
        _items = moduleListOfMaps(data['items']);
        _unreadCount = moduleInt(data['unread_count']);
        _hasMore = moduleBool(data['has_more']);
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loadError = error;
        _loading = false;
      });
    }
  }

  Future<void> _loadPreferences() async {
    final state = AppScope.read(context);
    if (mounted) {
      setState(() {
        _preferencesLoading = true;
        _preferencesError = null;
      });
    }
    try {
      final payload = await _withSession(
        state,
        () => state.api.get('/notifications/preferences'),
      );
      if (!mounted) return;
      setState(() {
        _preferences = moduleMap(payload);
        _preferencesLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _preferencesError = error;
        _preferencesLoading = false;
      });
    }
  }

  Future<void> _refreshAll() async {
    await _loadInbox();
    await _loadPreferences();
  }

  Future<void> _markRead(String id) async {
    if (_actionBusy) return;
    final state = AppScope.read(context);
    setState(() => _actionBusy = true);
    try {
      await state.api.post('/notifications/$id/read');
      if (!mounted) return;
      await _loadInbox();
      if (!mounted) return;
      showSuccessSnack(context, '已标记为已读。');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _markAllRead() async {
    if (_actionBusy) return;
    final state = AppScope.read(context);
    setState(() => _actionBusy = true);
    try {
      final payload = await state.api.post('/notifications/read-all');
      if (!mounted) return;
      await _loadInbox();
      if (!mounted) return;
      final updated = moduleInt(moduleMap(payload)['updated']);
      showSuccessSnack(context, '已全部标为已读（$updated 条）。');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _loadMore() async {
    if (_loading || _limit >= 100) return;
    _limit = (_limit + 30) > 100 ? 100 : _limit + 30;
    await _loadInbox();
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: _refreshAll,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '通知中心',
            subtitle: _unreadCount > 0 ? '$_unreadCount 条未读通知' : '没有未读通知',
            actions: [
              IconButton(
                tooltip: '刷新通知',
                onPressed: _refreshAll,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          Panel(
            title: '收件箱',
            trailing: TextButton.icon(
              onPressed: _actionBusy || _unreadCount == 0 ? null : _markAllRead,
              icon: const Icon(Icons.done_all, size: 18),
              label: const Text('全部已读'),
            ),
            child: _buildInbox(),
          ),
          const SizedBox(height: 14),
          Panel(
            title: '通知偏好',
            subtitle: '通知偏好属于当前登录用户；邮件投递需要服务端配置 SMTP。',
            child: _buildPreferences(),
          ),
        ],
      ),
    );
  }

  Widget _buildInbox() {
    if (_loading && _items.isEmpty) {
      return const LoadingView(label: '加载通知…');
    }
    if (_loadError != null) {
      return ErrorView(error: _loadError!, onRetry: _loadInbox);
    }
    if (_items.isEmpty) {
      return const EmptyView(
        message: '暂时没有通知。',
        icon: Icons.notifications_none_outlined,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_loading)
          const Padding(
            padding: EdgeInsets.only(bottom: 8),
            child: LinearProgressIndicator(),
          ),
        for (var index = 0; index < _items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          _notificationItem(_items[index]),
        ],
        if (_hasMore)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: _actionBusy || _limit >= 100 ? null : _loadMore,
                icon: const Icon(Icons.expand_more),
                label: Text(
                  _limit >= 100 ? '仅显示最近 100 条通知' : '加载更多',
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _notificationItem(Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final id = moduleText(item['id']);
    final status = moduleText(item['status'], 'sent');
    final unread = item['read_at'] == null && status != 'read';
    final available = moduleBool(item['content_available'], true);
    final eventType = moduleText(item['event_type']);
    final title = moduleText(item['title'], '通知');
    final body = moduleText(item['body']);
    final createdAt = dateOf(item['created_at']);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label: _notificationEventLabel(eventType),
                tone: unread ? BadgeTone.info : BadgeTone.neutral,
              ),
              if (unread) ...[
                const SizedBox(width: 6),
                const StatusBadge(label: '未读', tone: BadgeTone.danger),
              ],
              if (!available) ...[
                const SizedBox(width: 6),
                const StatusBadge(label: '内容不可用', tone: BadgeTone.warning),
              ],
              const Spacer(),
              Text(
                formatRelative(createdAt),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            title,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (body.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: _NoteBody(body: body, format: 'plain'),
            ),
          const SizedBox(height: 6),
          Row(
            children: [
              StatusBadge(
                label: _notificationStatusLabel(status),
                tone: _notificationStatusTone(status),
              ),
              const Spacer(),
              Text(
                formatTime(createdAt),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              if (unread) ...[
                const SizedBox(width: 4),
                TextButton(
                  onPressed: _actionBusy || id.isEmpty
                      ? null
                      : () => _markRead(id),
                  child: const Text('标记已读'),
                ),
              ],
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildPreferences() {
    if (_preferencesLoading && _preferences == null) {
      return const LoadingView(label: '加载通知偏好…');
    }
    if (_preferencesError != null) {
      return ErrorView(
        error: _preferencesError!,
        onRetry: _loadPreferences,
      );
    }
    final preferences = _preferences;
    if (preferences == null) {
      return const EmptyView(message: '没有可用的通知偏好。');
    }
    return _NotificationPreferencesForm(
      key: ValueKey(preferences),
      initial: preferences,
      onSaved: (saved) {
        if (!mounted) return;
        setState(() => _preferences = saved);
        _loadInbox();
      },
    );
  }
}

class _NotificationPreferencesForm extends StatefulWidget {
  const _NotificationPreferencesForm({
    super.key,
    required this.initial,
    required this.onSaved,
  });

  final Map<String, dynamic> initial;
  final ValueChanged<Map<String, dynamic>> onSaved;

  @override
  State<_NotificationPreferencesForm> createState() =>
      _NotificationPreferencesFormState();
}

class _NotificationPreferencesFormState
    extends State<_NotificationPreferencesForm> {
  late bool _inappEnabled;
  late bool _emailEnabled;
  late bool _unsubscribed;
  late int? _quietStartMinute;
  late int? _quietEndMinute;
  late Set<String> _optOuts;
  late final TextEditingController _timezone;

  bool _busy = false;
  bool _saved = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final initial = widget.initial;
    _inappEnabled = moduleBool(initial['inapp_enabled'], true);
    _emailEnabled = moduleBool(initial['email_enabled']);
    _unsubscribed = moduleBool(initial['unsubscribed']);
    _quietStartMinute = optionalInt(initial['quiet_start_minute']);
    _quietEndMinute = optionalInt(initial['quiet_end_minute']);
    _optOuts = jsonList(initial['event_opt_outs'])
        .map((item) => item.toString())
        .toSet();
    _timezone = TextEditingController(
      text: moduleText(initial['timezone'], 'UTC'),
    );
  }

  @override
  void dispose() {
    _timezone.dispose();
    super.dispose();
  }

  Future<void> _pickQuietTime({required bool start}) async {
    final current = start ? _quietStartMinute : _quietEndMinute;
    final initialTime = current == null
        ? TimeOfDay(hour: start ? 22 : 8, minute: 0)
        : TimeOfDay(hour: current ~/ 60, minute: current % 60);
    final picked = await showTimePicker(
      context: context,
      initialTime: initialTime,
      helpText: start ? '选择免打扰开始时间' : '选择免打扰结束时间',
    );
    if (picked == null || !mounted) return;
    setState(() {
      final value = picked.hour * 60 + picked.minute;
      if (start) {
        _quietStartMinute = value;
      } else {
        _quietEndMinute = value;
      }
      _saved = false;
      _error = null;
    });
  }

  Future<void> _save() async {
    if (_busy) return;
    final start = _quietStartMinute;
    final end = _quietEndMinute;
    if ((start == null) != (end == null)) {
      setState(() {
        _error = '免打扰的开始和结束时间必须同时填写，或同时留空。';
        _saved = false;
      });
      return;
    }
    if (start != null && start == end) {
      setState(() {
        _error = '免打扰的开始和结束时间不能相同。';
        _saved = false;
      });
      return;
    }
    final timezone = _timezone.text.trim().isEmpty
        ? 'UTC'
        : _timezone.text.trim();
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
      _saved = false;
    });
    try {
      final payload = await state.api.put('/notifications/preferences', {
        'inapp_enabled': _inappEnabled,
        'email_enabled': _emailEnabled,
        'quiet_start_minute': start,
        'quiet_end_minute': end,
        'timezone': timezone,
        'event_opt_outs': _optOuts.toList(),
        'unsubscribed': _unsubscribed,
      });
      if (!mounted) return;
      setState(() => _saved = true);
      showSuccessSnack(context, '通知偏好已保存。');
      widget.onSaved(moduleMap(payload));
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('站内通知'),
          subtitle: const Text('在应用内接收提醒'),
          value: _inappEnabled,
          onChanged: _unsubscribed
              ? null
              : (value) => setState(() {
                  _inappEnabled = value;
                  _saved = false;
                }),
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('邮件通知'),
          subtitle: const Text('服务器配置 SMTP 后才投递'),
          value: _emailEnabled,
          onChanged: _unsubscribed
              ? null
              : (value) => setState(() {
                  _emailEnabled = value;
                  _saved = false;
                }),
        ),
        const SizedBox(height: 8),
        Text(
          '免打扰时段',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        ListTile(
          contentPadding: EdgeInsets.zero,
          enabled: !_unsubscribed,
          leading: const Icon(Icons.bedtime_outlined),
          title: const Text('免打扰开始'),
          subtitle: Text(
            _quietStartMinute == null ? '未设置' : _minuteLabel(_quietStartMinute!),
          ),
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_quietStartMinute != null)
                IconButton(
                  tooltip: '清除',
                  onPressed: _unsubscribed
                      ? null
                      : () => setState(() {
                          _quietStartMinute = null;
                          _saved = false;
                        }),
                  icon: const Icon(Icons.close, size: 18),
                ),
              const Icon(Icons.schedule),
            ],
          ),
          onTap: _unsubscribed ? null : () => _pickQuietTime(start: true),
        ),
        ListTile(
          contentPadding: EdgeInsets.zero,
          enabled: !_unsubscribed,
          leading: const Icon(Icons.wb_sunny_outlined),
          title: const Text('免打扰结束'),
          subtitle: Text(
            _quietEndMinute == null ? '未设置' : _minuteLabel(_quietEndMinute!),
          ),
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_quietEndMinute != null)
                IconButton(
                  tooltip: '清除',
                  onPressed: _unsubscribed
                      ? null
                      : () => setState(() {
                          _quietEndMinute = null;
                          _saved = false;
                        }),
                  icon: const Icon(Icons.close, size: 18),
                ),
              const Icon(Icons.schedule),
            ],
          ),
          onTap: _unsubscribed ? null : () => _pickQuietTime(start: false),
        ),
        const SizedBox(height: 8),
        TextField(
          controller: _timezone,
          enabled: !_unsubscribed,
          maxLength: 128,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: '时区',
            hintText: '例如 Asia/Shanghai',
            border: OutlineInputBorder(),
            counterText: '',
          ),
          onChanged: (_) => setState(() {
            _saved = false;
          }),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final zone in _commonTimezones)
              ActionChip(
                label: Text(zone),
                onPressed: _unsubscribed
                    ? null
                    : () => setState(() {
                        _timezone.text = zone;
                        _saved = false;
                      }),
              ),
          ],
        ),
        const SizedBox(height: 12),
        Text(
          '不接收这些事件',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        for (final eventType in _notificationEventOrder)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            controlAffinity: ListTileControlAffinity.leading,
            title: Text(_notificationEventLabel(eventType)),
            value: _optOuts.contains(eventType),
            onChanged: _unsubscribed
                ? null
                : (checked) => setState(() {
                    if (checked == true) {
                      _optOuts.add(eventType);
                    } else {
                      _optOuts.remove(eventType);
                    }
                    _saved = false;
                  }),
          ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('退订所有通知'),
          subtitle: const Text('开启后将停止站内与邮件投递'),
          value: _unsubscribed,
          onChanged: (value) => setState(() {
            _unsubscribed = value;
            _saved = false;
          }),
        ),
        if (_error != null)
          Container(
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.errorContainer.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  Icons.error_outline,
                  size: 18,
                  color: theme.colorScheme.onErrorContainer,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _error!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onErrorContainer,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (_saved)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              '通知偏好已保存。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
          ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.icon(
            onPressed: _busy ? null : _save,
            icon: _busy
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(_busy ? '保存中…' : '保存通知偏好'),
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// NoteBody child renderer (plain text and the Markdown subset)
// ---------------------------------------------------------------------------

class _NoteBody extends StatelessWidget {
  const _NoteBody({required this.body, this.format = 'plain'});

  final String body;
  final String format;

  @override
  Widget build(BuildContext context) {
    if (body.trim().isEmpty) return const SizedBox.shrink();
    if (format == 'markdown') {
      return ModuleMarkdown(data: body);
    }
    return SelectableText(
      body,
      style: Theme.of(context).textTheme.bodySmall?.copyWith(
        color: Theme.of(context).colorScheme.onSurfaceVariant,
      ),
    );
  }
}
