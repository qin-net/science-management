import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../state/app_state.dart';
import '../../ui/widgets.dart';

List<String> _assignableRoles(Workspace workspace) {
  if (workspace.role == 'owner') return const ['owner', 'admin', 'member', 'viewer'];
  if (workspace.role == 'admin') return const ['admin', 'member', 'viewer'];
  // Advisors may only assign students.
  return const ['member', 'viewer'];
}

bool _canManageRow(Workspace workspace, Member member, String? userId) {
  if (!workspace.canManage) return false;
  if (workspace.role == 'owner') return true;
  if (workspace.role == 'admin') return member.role != 'owner';
  return member.researchRole == 'student' && member.userId != userId;
}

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

Future<List<Member>> _loadMembers(AppState state, String workspaceId) async {
  final payload = await state.api.get('/workspaces/$workspaceId/members');
  return jsonList(payload).map(Member.fromJson).toList();
}

Future<void> _openAddMemberDialog(
  BuildContext context,
  Workspace workspace,
  Future<void> Function() reload,
) async {
  final added = await showDialog<bool>(
    context: context,
    builder: (_) => _AddMemberDialog(workspace: workspace),
  );
  if (added == true) {
    await reload();
    if (context.mounted) showSuccessSnack(context, '成员已添加');
  }
}

Future<void> _changeRole(
  BuildContext context,
  Workspace workspace,
  Member member,
  String role,
  Future<void> Function() reload,
) async {
  // The legacy role is a full assignment: the backend also derives the
  // research role and capability set from it, even when the label looks equal.
  final state = AppScope.read(context);
  try {
    await state.api.patch(
      '/workspaces/${workspace.id}/members/${member.userId}',
      {'role': role},
    );
    await reload();
    if (context.mounted) showSuccessSnack(context, '角色已更新');
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
      return;
    }
    if (context.mounted) showErrorSnack(context, error);
  }
}

Future<void> _removeMember(
  BuildContext context,
  Workspace workspace,
  Member member,
  Future<void> Function() reload,
) async {
  final confirmed = await confirmAction(
    context,
    title: '移除成员',
    message: '将 ${member.displayName}（${member.email}）从工作区移除？'
        '该成员将立即失去此工作区的访问权限。',
    confirmLabel: '移除',
    destructive: true,
  );
  if (!confirmed) return;
  if (!context.mounted) return;
  final state = AppScope.read(context);
  try {
    await state.api.delete(
      '/workspaces/${workspace.id}/members/${member.userId}',
    );
    await reload();
    if (context.mounted) showSuccessSnack(context, '成员已移除');
  } on ApiException catch (error) {
    if (error.status == 401) {
      await state.expireSession();
      return;
    }
    if (context.mounted) showErrorSnack(context, error);
  }
}

class ProjectMembersTab extends StatelessWidget {
  const ProjectMembersTab({
    super.key,
    required this.project,
    required this.workspace,
  });

  final Project project;
  final Workspace workspace;

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    return ResourceView<List<Member>>(
      key: ValueKey('members:${workspace.id}'),
      loadingLabel: '正在加载成员…',
      load: () => _guard(state, () => _loadMembers(state, workspace.id)),
      builder: (context, members, reload) => _buildContent(
        context,
        members,
        reload,
        canManage: workspace.canManage,
      ),
    );
  }

  Widget _buildContent(
    BuildContext context,
    List<Member> members,
    Future<void> Function() reload, {
    required bool canManage,
  }) {
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: reload,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
        children: [
          PageHeader(
            title: '工作区成员',
            subtitle: '${workspace.name} · 权限在工作区一级：成员可见全部项目。',
            actions: [
              IconButton(
                tooltip: '刷新成员',
                onPressed: reload,
                icon: const Icon(Icons.refresh),
              ),
              if (canManage)
                FilledButton.icon(
                  onPressed: () =>
                      _openAddMemberDialog(context, workspace, reload),
                  icon: const Icon(Icons.person_add_alt_1_outlined),
                  label: const Text('添加成员'),
                ),
            ],
          ),
          if (!canManage)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: Text(
                '只有所有者和管理员可以添加、调整或移除成员。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          Panel(
            title: '成员',
            subtitle: '共 ${members.length} 人',
            child: members.isEmpty
                ? const EmptyView(
                    message: '工作区还没有成员。',
                    icon: Icons.group_outlined,
                  )
                : Column(
                    children: [
                      for (var index = 0; index < members.length; index++) ...[
                        if (index > 0) const Divider(height: 1),
                        _memberRow(
                          context,
                          members[index],
                          reload,
                          canManage: canManage,
                        ),
                      ],
                    ],
                  ),
          ),
        ],
      ),
    );
  }

  Widget _memberRow(
    BuildContext context,
    Member member,
    Future<void> Function() reload, {
    required bool canManage,
  }) {
    final theme = Theme.of(context);
    final rowManage = _canManageRow(
      workspace,
      member,
      AppScope.of(context).user?.id,
    );
    final initial =
        member.displayName.isEmpty ? '?' : member.displayName.substring(0, 1);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 9, horizontal: 2),
      child: Row(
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
                  member.displayName,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                Text(
                  member.email,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                if (member.expiresAt != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Text(
                      '协作到期：${member.expiresAt}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          if (rowManage) ...[
            PopupMenuButton<String>(
              tooltip: '更改角色',
              onSelected: (role) =>
                  _changeRole(context, workspace, member, role, reload),
              itemBuilder: (context) => [
                for (final role in _assignableRoles(workspace))
                  PopupMenuItem<String>(
                    value: role,
                    child: Text(roleLabel(role)),
                  ),
              ],
              child: StatusBadge(
                label: roleLabel(member.role),
                tone: member.role == 'owner' || member.role == 'admin'
                    ? BadgeTone.info
                    : BadgeTone.neutral,
              ),
            ),
            IconButton(
              tooltip: '移除成员',
              onPressed: () =>
                  _removeMember(context, workspace, member, reload),
              icon: const Icon(Icons.person_remove_outlined),
            ),
          ] else
            StatusBadge(
              label: roleLabel(member.role),
              tone: member.role == 'owner' || member.role == 'admin'
                  ? BadgeTone.info
                  : BadgeTone.neutral,
            ),
        ],
      ),
    );
  }
}

class _AddMemberDialog extends StatefulWidget {
  const _AddMemberDialog({required this.workspace});

  final Workspace workspace;

  @override
  State<_AddMemberDialog> createState() => _AddMemberDialogState();
}

class _AddMemberDialogState extends State<_AddMemberDialog> {
  final _formKey = GlobalKey<FormState>();
  final _email = TextEditingController();
  String _role = 'member';
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _email.dispose();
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
        '/workspaces/${widget.workspace.id}/members',
        body: {
          'email': _email.text.trim(),
          'role': _role,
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
      title: const Text('添加成员'),
      content: SizedBox(
        width: 420,
        child: Form(
          key: _formKey,
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextFormField(
                  controller: _email,
                  autofocus: true,
                  keyboardType: TextInputType.emailAddress,
                  decoration: const InputDecoration(
                    labelText: '已注册用户的邮箱',
                  ),
                  validator: (value) {
                    final text = value?.trim() ?? '';
                    if (text.isEmpty) return '请填写邮箱';
                    if (!text.contains('@')) return '邮箱格式不正确';
                    return null;
                  },
                ),
                const SizedBox(height: 14),
                DropdownButtonFormField<String>(
                  initialValue: _role,
                  decoration: const InputDecoration(labelText: '角色'),
                  items: [
                    for (final role in _assignableRoles(widget.workspace))
                      DropdownMenuItem<String>(
                        value: role,
                        child: Text(roleLabel(role)),
                      ),
                  ],
                  onChanged: _saving
                      ? null
                      : (value) {
                          if (value != null) setState(() => _role = value);
                        },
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
              : const Text('添加'),
        ),
      ],
    );
  }
}
