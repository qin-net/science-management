import 'package:flutter/material.dart';

import '../../core/models.dart';
import '../modules/project_modules_page.dart';
import 'manuscripts_tab.dart';
import 'meetings_tab.dart';
import 'notes_tab.dart';
import 'paperagent_tab.dart';
import 'papers_tab.dart';
import 'project_members_tab.dart';
import 'project_overview_tab.dart';
import 'tasks_tab.dart';

class ProjectDetailPage extends StatefulWidget {
  const ProjectDetailPage({
    super.key,
    required this.project,
    required this.workspace,
  });

  final Project project;
  final Workspace workspace;

  @override
  State<ProjectDetailPage> createState() => _ProjectDetailPageState();
}

class _ProjectDetailPageState extends State<ProjectDetailPage> {
  late Project _project;

  @override
  void initState() {
    super.initState();
    _project = widget.project;
  }

  void _updateProject(Project project) {
    if (!mounted) return;
    setState(() => _project = project);
  }

  @override
  Widget build(BuildContext context) {
    final workspace = widget.workspace;
    final project = _project;
    final canWrite = workspace.canWrite && project.active;
    // Search and parsing need the run capability; asking/summarizing is gated
    // in the reader itself because archived projects may still be queried.
    final canRun = workspace.canRun && project.active;
    final theme = Theme.of(context);
    return DefaultTabController(
      length: 8,
      child: Scaffold(
        appBar: AppBar(
          title: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(project.name, maxLines: 1, overflow: TextOverflow.ellipsis),
              Text(
                project.archived ? '已归档 · 只读' : workspace.name,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                  fontWeight: FontWeight.w400,
                ),
              ),
            ],
          ),
          actions: [
            IconButton(
              tooltip: '功能中心',
              icon: const Icon(Icons.apps),
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => ProjectModulesPage(
                    project: project,
                    workspace: workspace,
                  ),
                ),
              ),
            ),
          ],
          bottom: const TabBar(
            isScrollable: true,
            tabAlignment: TabAlignment.start,
            tabs: [
              Tab(text: '概览'),
              Tab(text: '文献'),
              Tab(text: '任务'),
              Tab(text: '笔记'),
              Tab(text: '组会'),
              Tab(text: '稿件'),
              Tab(text: 'PaperAgent'),
              Tab(text: '成员'),
            ],
          ),
        ),
        body: TabBarView(
          children: [
            ProjectOverviewTab(
              project: project,
              workspace: workspace,
              canWrite: canWrite,
              onProjectChanged: _updateProject,
            ),
            PapersTab(
              project: project,
              canWrite: canWrite,
              canRun: canRun,
            ),
            TasksTab(
              project: project,
              workspace: workspace,
              canWrite: canWrite,
            ),
            NotesTab(project: project, canWrite: canWrite),
            MeetingsTab(project: project, canWrite: canWrite),
            ManuscriptsTab(project: project, canWrite: canWrite),
            PaperAgentTab(project: project, canWrite: canWrite),
            ProjectMembersTab(project: project, workspace: workspace),
          ],
        ),
      ),
    );
  }
}
