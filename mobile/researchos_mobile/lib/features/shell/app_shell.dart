import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../state/app_scope.dart';
import '../home/home_page.dart';
import '../projects/projects_page.dart';
import '../settings/settings_page.dart';

class AppShell extends StatefulWidget {
  const AppShell({super.key});

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int _index = 0;

  static const _pages = [HomePage(), ProjectsPage(), SettingsPage()];
  static const _titles = ['研究总览', '项目', '设置'];

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace;
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final displayName = state.user?.displayName.trim() ?? '';
    final initial = displayName.isEmpty
        ? '?'
        : displayName.substring(0, 1).toUpperCase();
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_titles[_index]),
            const SizedBox(height: 1),
            Text(
              workspace == null
                  ? 'ResearchOS'
                  : '${workspace.name} · ${roleLabel(workspace.role)}',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(
                color: scheme.onSurfaceVariant,
                fontWeight: FontWeight.w400,
              ),
            ),
          ],
        ),
        actions: [
          if (state.workspaces.length > 1)
            PopupMenuButton<String>(
              tooltip: '切换工作区',
              icon: const Icon(Icons.workspaces_outline),
              onSelected: state.selectWorkspace,
              itemBuilder: (context) => [
                for (final item in state.workspaces)
                  PopupMenuItem(
                    value: item.id,
                    child: Row(
                      children: [
                        Icon(
                          item.id == workspace?.id
                              ? Icons.radio_button_checked
                              : Icons.radio_button_unchecked,
                          size: 18,
                        ),
                        const SizedBox(width: 10),
                        Expanded(child: Text(item.name)),
                        Text(roleLabel(item.role)),
                      ],
                    ),
                  ),
              ],
            ),
          Padding(
            padding: const EdgeInsets.only(right: 6, left: 2),
            child: IconButton(
              tooltip: '账号与设置',
              onPressed: () => setState(() => _index = 2),
              icon: CircleAvatar(
                radius: 16,
                backgroundColor: scheme.primaryContainer,
                child: Text(
                  initial,
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: scheme.onPrimaryContainer,
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
      body: IndexedStack(index: _index, children: _pages),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: (value) => setState(() => _index = value),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.dashboard_outlined),
            selectedIcon: Icon(Icons.dashboard),
            label: '首页',
          ),
          NavigationDestination(
            icon: Icon(Icons.folder_outlined),
            selectedIcon: Icon(Icons.folder),
            label: '项目',
          ),
          NavigationDestination(
            icon: Icon(Icons.tune_outlined),
            selectedIcon: Icon(Icons.tune),
            label: '设置',
          ),
        ],
      ),
    );
  }
}
