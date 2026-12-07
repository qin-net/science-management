import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';
import '../modules/account/account_modules_page.dart';
import 'notifications_page.dart';

const String appVersion = '1.0.0';

class SettingsPage extends StatelessWidget {
  const SettingsPage({super.key});

  Future<void> _signOut(BuildContext context) async {
    final state = AppScope.read(context);
    final confirmed = await confirmAction(
      context,
      title: '退出登录',
      message: '确定要退出当前账号吗？本机保存的登录状态会被清除。',
      confirmLabel: '退出',
      destructive: true,
    );
    if (!confirmed) return;
    await state.signOut();
  }

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final user = state.user;
    final workspace = state.selectedWorkspace;
    final theme = Theme.of(context);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        const PageHeader(
          title: '设置',
          subtitle: '账号、服务器与通知偏好',
        ),
        Panel(
          title: '当前账号',
          subtitle: workspace == null ? '尚未加入工作区' : '所在工作区：${workspace.name}',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (user == null)
                const EmptyView(
                  message: '当前没有已登录的账号。',
                  icon: Icons.person_off_outlined,
                )
              else ...[
                Row(
                  children: [
                    CircleAvatar(
                      radius: 22,
                      child: Text(
                        user.displayName.isEmpty
                            ? '?'
                            : user.displayName.substring(0, 1).toUpperCase(),
                      ),
                    ),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            user.displayName.isEmpty ? '未命名用户' : user.displayName,
                            style: theme.textTheme.titleMedium?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            user.email,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                InfoRow('工作区', workspace?.name ?? '—', icon: Icons.workspaces_outline),
                InfoRow(
                  '角色',
                  workspace == null ? '—' : roleLabel(workspace.role),
                  icon: Icons.badge_outlined,
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 14),
        Panel(
          title: '服务器地址',
          subtitle: '修改后会清除本机登录状态，需要重新登录。',
          child: _ServerAddressEditor(currentBaseUrl: state.baseUrl),
        ),
        const SizedBox(height: 14),
        Panel(
          title: '通知',
          subtitle: '查看站内通知并设置投递偏好。',
          child: ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.notifications_outlined),
            title: const Text('通知中心'),
            subtitle: const Text('收件箱、免打扰时段与事件订阅'),
            trailing: const Icon(Icons.chevron_right),
            onTap: () {
              Navigator.of(context).push(
                MaterialPageRoute(builder: (_) => const NotificationsPage()),
              );
            },
          ),
        ),
        const SizedBox(height: 14),
        Panel(
          title: '账号工具',
          subtitle: '找回密码与工作区时间机器。',
          child: ListTile(
            contentPadding: EdgeInsets.zero,
            leading: const Icon(Icons.manage_accounts_outlined),
            title: const Text('找回密码与时间机器'),
            subtitle: const Text('重置账号密码，回看工作区历史快照'),
            trailing: const Icon(Icons.chevron_right),
            onTap: () {
              Navigator.of(context).push(
                MaterialPageRoute(builder: (_) => const AccountModulesPage()),
              );
            },
          ),
        ),
        const SizedBox(height: 14),
        Panel(
          title: '关于',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const InfoRow('版本', appVersion, icon: Icons.info_outline),
              const Padding(
                padding: EdgeInsets.only(top: 10),
                child: Text(
                  '项目详情右上角的「功能中心」按业务域提供 Web 端的全部面板：规划、研究问题、'
                  '任务图、智能分析、关系图、文献检索/矩阵、阅读器深度分析、实验、实验室、组会、'
                  '写作与团队。PDF 画布、Monaco 与 React Flow 使用 Flutter 原生等价实现。',
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 20),
        FilledButton.tonalIcon(
          onPressed: () => _signOut(context),
          icon: const Icon(Icons.logout),
          label: const Text('退出登录'),
        ),
      ],
    );
  }
}

/// The base URL needs a text field, so it keeps its own controller while the page stays stateless.
class _ServerAddressEditor extends StatefulWidget {
  const _ServerAddressEditor({required this.currentBaseUrl});

  final String currentBaseUrl;

  @override
  State<_ServerAddressEditor> createState() => _ServerAddressEditorState();
}

class _ServerAddressEditorState extends State<_ServerAddressEditor> {
  late final TextEditingController _controller;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _controller = TextEditingController(text: widget.currentBaseUrl);
  }

  @override
  void didUpdateWidget(covariant _ServerAddressEditor oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.currentBaseUrl != widget.currentBaseUrl) {
      _controller.text = widget.currentBaseUrl;
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _apply() async {
    if (_busy) return;
    final state = AppScope.read(context);
    final normalized = ApiClient.normalizeBaseUrl(_controller.text);
    if (normalized == state.baseUrl) {
      showSuccessSnack(context, '服务器地址没有变化。');
      return;
    }
    final confirmed = await confirmAction(
      context,
      title: '更改服务器地址',
      message: '将切换到 $normalized。\n\n当前登录状态会被清除，需要在新服务器上重新登录。',
      confirmLabel: '切换并退出',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _busy = true);
    try {
      await state.changeBaseUrl(_controller.text);
      // The app switches to the sign-in screen on success.
    } catch (error) {
      if (!mounted) return;
      showErrorSnack(context, error);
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
        TextField(
          controller: _controller,
          enabled: !_busy,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: 'API 地址',
            hintText: defaultApiBaseUrl,
            border: OutlineInputBorder(),
            prefixIcon: Icon(Icons.link),
          ),
        ),
        const SizedBox(height: 8),
        Text(
          '当前：${widget.currentBaseUrl}',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.icon(
            onPressed: _busy ? null : _apply,
            icon: _busy
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(_busy ? '切换中…' : '保存服务器地址'),
          ),
        ),
      ],
    );
  }
}
