import 'package:flutter/material.dart';

import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/module_widgets.dart';
import '../../ui/widgets.dart';
import 'module_utils.dart';
import 'account/account_modules_page.dart';
import 'experiments/experiment_modules_page.dart';
import 'intelligence/graph_modules_page.dart';
import 'intelligence/intelligence_modules_page.dart';
import 'lab/lab_modules_page.dart';
import 'literature/browser_worker_page.dart';
import 'literature/matrix_modules_page.dart';
import 'literature/search_modules_page.dart';
import 'meetings/meeting_modules_page.dart';
import 'planning/planning_modules_page.dart';
import 'planning/research_questions_page.dart';
import 'planning/task_modules_page.dart';
import 'reader/reader_deep_modules_page.dart';
import 'team/team_modules_page.dart';
import 'writing/writing_modules_page.dart';

/// Entry point for the Web project page's long tail of panels.
///
/// The Flutter client keeps the eight core tabs, then groups the remaining
/// Web components by business domain here.
class ProjectModulesPage extends StatelessWidget {
  const ProjectModulesPage({
    super.key,
    required this.project,
    required this.workspace,
  });

  final Project project;
  final Workspace workspace;

  @override
  Widget build(BuildContext context) {
    final canWrite = workspace.canWrite && project.active;
    return Scaffold(
      appBar: AppBar(
        title: Text('${project.name} · 功能中心'),
        actions: [
          IconButton(
            tooltip: '账号与时间机器',
            icon: const Icon(Icons.history),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (_) => const AccountModulesPage(),
              ),
            ),
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (project.archived)
            const Padding(
              padding: EdgeInsets.only(bottom: 12),
              child: ModuleNotice(message: '项目已归档：以下页面可查看，写操作已禁用。'),
            ),
          _Section(
            title: '研究与规划',
            children: [
              _ModuleCard(
                icon: Icons.inventory_2_outlined,
                title: '资料 · 计划 · 成果 · 投稿',
                subtitle: '项目资料、里程碑、决策、术语、成果与投稿流程',
                onTap: () => _open(
                  context,
                  PlanningModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.help_outline,
                title: '研究问题与方案',
                subtitle: '研究问题、版本化研究方案与实验室机会',
                onTap: () => _open(
                  context,
                  ResearchQuestionsPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.account_tree_outlined,
                title: '任务草稿 · 依赖图 · 排期',
                subtitle: 'AI 任务草稿、依赖关系图与任务排期视图',
                onTap: () => _open(
                  context,
                  TaskModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
            ],
          ),
          _Section(
            title: '智能与洞察',
            children: [
              _ModuleCard(
                icon: Icons.auto_awesome_outlined,
                title: 'Copilot · 分析 · 雷达 · 报告',
                subtitle: '工作区助手、项目分析、研究脉冲、下一步与日报周报',
                onTap: () => _open(
                  context,
                  IntelligenceModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.hub_outlined,
                title: '图谱与思维工具',
                subtitle: '脑图、星图、研究 DNA、数字孪生、想法星系、思维导图与辩论',
                onTap: () => _open(
                  context,
                  GraphModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
            ],
          ),
          _Section(
            title: '文献',
            children: [
              _ModuleCard(
                icon: Icons.manage_search_outlined,
                title: '检索 · 综述 · 引用',
                subtitle: '多轮检索、检索计划、综述、批量总结、引用导出与参考文献',
                onTap: () => _open(
                  context,
                  LiteratureSearchModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.grid_on_outlined,
                title: '文献矩阵与对比',
                subtitle: '矩阵、趋势、文献对比、相关工作、冲突与引文网络',
                onTap: () => _open(
                  context,
                  LiteratureMatrixModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.menu_book_outlined,
                title: '阅读器深度分析',
                subtitle: '结构、图表、公式、翻译、代码、局限、动机与方法动画',
                onTap: () => _pickPaperForReader(context, canWrite),
              ),
              _ModuleCard(
                icon: Icons.language_outlined,
                title: '网页抓取与下载导入',
                subtitle: '抓取网页、查看下载文件并把 PDF 导入文献库',
                onTap: () => _open(
                  context,
                  BrowserWorkerPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
            ],
          ),
          _Section(
            title: '实验与实验室',
            children: [
              _ModuleCard(
                icon: Icons.science_outlined,
                title: '实验管理',
                subtitle: '协议、运行、记忆、一致性、进度、设计、数据与指标',
                onTap: () => _open(
                  context,
                  ExperimentModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.biotech_outlined,
                title: '实验室工具',
                subtitle: 'Notebook、AutoML、实验流、代码、评估与可复现性',
                onTap: () => _open(
                  context,
                  LabModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
            ],
          ),
          _Section(
            title: '组会 · 写作 · 团队',
            children: [
              _ModuleCard(
                icon: Icons.record_voice_over_outlined,
                title: '组会智能',
                subtitle: '组会理解、录音会话、转写与 PPT 导入',
                onTap: () => _open(
                  context,
                  MeetingModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.edit_document,
                title: '写作与质量',
                subtitle: '稿件章节、LaTeX 源码、协同写作与质量报告',
                onTap: () => _open(
                  context,
                  WritingModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
              _ModuleCard(
                icon: Icons.groups_outlined,
                title: '团队与权限',
                subtitle: '团队角色、能力档案、协作中心与通知',
                onTap: () => _open(
                  context,
                  TeamModulesPage(
                    project: project,
                    workspace: workspace,
                    canWrite: canWrite,
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  void _open(BuildContext context, Widget page) {
    Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => page));
  }

  Future<void> _pickPaperForReader(BuildContext context, bool canWrite) async {
    final api = AppScope.read(context).api;
    try {
      final payload = await api.get('/projects/${project.id}/papers?limit=100');
      final papers = [
        for (final item in moduleItems(payload, key: 'papers'))
          Paper.fromJson(item, projectId: project.id),
      ];
      if (!context.mounted) return;
      if (papers.isEmpty) {
        showErrorSnack(context, '项目里还没有文献');
        return;
      }
      final selected = await showModalBottomSheet<Paper>(
        context: context,
        showDragHandle: true,
        builder: (context) => SafeArea(
          child: ListView(
            shrinkWrap: true,
            children: [
              const ListTile(
                title: Text('选择要深度分析的文献'),
                subtitle: Text('阅读器深度分析需要一份具体文献'),
              ),
              for (final paper in papers)
                ListTile(
                  title: Text(paper.title, maxLines: 2, overflow: TextOverflow.ellipsis),
                  subtitle: Text(
                    [
                      if (paper.year != null) '${paper.year}',
                      if (paper.authors.isNotEmpty) paper.authors.take(3).join(', '),
                    ].join(' · '),
                  ),
                  onTap: () => Navigator.of(context).pop(paper),
                ),
            ],
          ),
        ),
      );
      if (selected == null || !context.mounted) return;
      _open(
        context,
        ReaderDeepModulesPage(
          project: project,
          paper: selected,
          workspace: workspace,
          canWrite: canWrite,
        ),
      );
    } catch (error) {
      if (context.mounted) showErrorSnack(context, error);
    }
  }
}

class _Section extends StatelessWidget {
  const _Section({required this.title, required this.children});

  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            style: theme.textTheme.titleSmall?.copyWith(
              color: theme.colorScheme.primary,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 8),
          ...children,
        ],
      ),
    );
  }
}

class _ModuleCard extends StatelessWidget {
  const _ModuleCard({
    required this.icon,
    required this.title,
    required this.subtitle,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        leading: Icon(icon, color: theme.colorScheme.primary),
        title: Text(title, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text(subtitle),
        trailing: const Icon(Icons.chevron_right),
        onTap: onTap,
      ),
    );
  }
}
