import 'package:flutter/material.dart';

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

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace;
    return Scaffold(
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text('ResearchOS'),
            if (workspace != null)
              Text(
                workspace.name,
                style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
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
                        Text(item.role),
                      ],
                    ),
                  ),
              ],
            ),
          IconButton(
            tooltip: '刷新工作区',
            onPressed: () async {
              try {
                await state.refreshWorkspaces();
              } catch (_) {
                // The home page shows its own error state on the next load.
              }
            },
            icon: const Icon(Icons.refresh),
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
