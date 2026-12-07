import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Group "intelligence": Copilot, project analytics, research pulse, next
/// steps, literature radar, reports and workspace reminders.
///
/// Every value shown is read from the matching `/api/v1` endpoint. The page
/// never supplies fallback rows or fake successes; when the server has nothing
/// to say the real empty/error state is shown instead.
class IntelligenceModulesPage extends StatelessWidget {
  const IntelligenceModulesPage({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  /// Model, run and search operations additionally require an active project
  /// and the workspace `run` capability.
  bool get _canRun => workspace.canRun && project.active;

  @override
  Widget build(BuildContext context) {
    return ModuleGroupScaffold(
      title: '智能与洞察',
      subtitle: '${project.name} · ${workspace.name}',
      tabs: [
        ModuleTab(
          label: 'Copilot',
          child: _CopilotTab(
            project: project,
            workspace: workspace,
            canRun: _canRun,
          ),
        ),
        ModuleTab(
          label: '项目分析',
          child: _AnalyticsTab(project: project),
        ),
        ModuleTab(
          label: '研究脉冲',
          child: _PulseTab(workspace: workspace, canRun: _canRun),
        ),
        ModuleTab(
          label: '建议与提醒',
          child: _AdviceTab(workspace: workspace),
        ),
        ModuleTab(
          label: '文献雷达',
          child: _RadarTab(
            project: project,
            canWrite: canWrite,
            canRun: _canRun,
          ),
        ),
        ModuleTab(
          label: '雷达概览',
          child: _RadarSummaryTab(workspace: workspace),
        ),
        ModuleTab(
          label: 'AI 日报',
          child: _DailyReportTab(workspace: workspace, canRun: _canRun),
        ),
        ModuleTab(
          label: '项目周报',
          child: _WeeklyReportTab(project: project, canWrite: canWrite),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Shared helpers and labels
// ---------------------------------------------------------------------------

Future<T> _withSession<T>(
  BuildContext context,
  Future<T> Function() action,
) async {
  try {
    return await action();
  } on ApiException catch (error) {
    if (error.status == 401 && context.mounted) {
      await AppScope.read(context).expireSession();
    }
    rethrow;
  }
}

const _copilotKindLabels = <String, String>{
  'project': '项目',
  'paper': '文献',
  'task': '任务',
  'note': '笔记',
  'meeting': '组会',
  'event': '活动',
};

const _copilotToolLabels = <String, String>{
  'projects': '项目',
  'papers': '文献',
  'tasks': '任务',
  'notes': '笔记',
  'meetings': '组会',
  'events': '活动',
};

const _pulseSeverityLabels = <String, String>{
  'critical': '严重',
  'warning': '提醒',
  'info': '提示',
};

const _pulseKindLabels = <String, String>{'risk': '风险', 'opportunity': '机会'};

const _pulseRuleLabels = <String, String>{
  'overdue_tasks': '任务逾期',
  'overdue_milestones': '里程碑逾期',
  'repeated_experiment_failures': '实验连续失败',
  'stalled_project': '项目停滞',
  'submission_due_soon': '投稿临近',
  'workload_spike': '工作量集中',
  'reading_momentum': '阅读推进',
  'manuscript_submission_window': '稿件可投稿',
  'reusable_dataset': '可复用数据集',
};

const _pulseFactLabels = <String, String>{
  'overdue_tasks': '逾期任务',
  'overdue_milestones': '逾期里程碑',
  'failed_runs': '失败运行',
  'window_days': '窗口（天）',
  'threshold': '阈值',
  'today': 'UTC 日期',
  'earliest_due_date': '最早期限',
  'latest_failed_at': '最近失败',
  'last_activity_at': '最近活动',
  'days_since_activity': '停滞天数',
  'due_soon_submissions': '临期投稿',
  'days_left': '剩余天数',
  'earliest_deadline_at': '最早截止',
  'open_tasks_created': '新建未完成任务',
  'read_versions': '已读论文',
  'latest_read_at': '最近标记',
  'manuscripts': '稿件',
  'due_submissions': '临期投稿',
  'reusable_datasets': '可复用数据集',
};

const _pulseEvidenceLabels = <String, String>{
  'task': '任务',
  'milestone': '里程碑',
  'submission': '投稿',
  'experiment_run': '实验运行',
  'project': '项目',
  'paper_version': '论文版本',
  'manuscript': '稿件',
  'experiment_input': '实验输入',
};

const _nextStepPriorityLabels = <String, String>{
  'high': '高优先级',
  'medium': '中优先级',
  'low': '低优先级',
};

const _nextStepKindLabels = <String, String>{
  'task': '任务',
  'milestone': '里程碑',
  'submission': '投稿',
  'writing': '写作',
  'reading': '阅读',
};

const _nextStepEvidenceLabels = <String, String>{
  'task': '任务',
  'prerequisite': '前置任务',
  'milestone': '里程碑',
  'submission': '投稿目标',
  'project': '项目',
};

const _radarSourceLabels = <String, String>{
  'arxiv': 'arXiv',
  'crossref': 'Crossref',
  'openalex': 'OpenAlex',
  'pubmed': 'PubMed',
  'dblp': 'DBLP',
  'semantic_scholar': 'Semantic Scholar',
  'ieee': 'IEEE Xplore',
  'acm': 'ACM Digital Library',
  'github': 'GitHub 代码',
  'zenodo': 'Zenodo 数据集',
  'conference': '会议论文',
};

const _radarSourceNames = <String>[
  'arxiv',
  'crossref',
  'openalex',
  'pubmed',
  'dblp',
  'semantic_scholar',
  'ieee',
  'acm',
  'github',
  'zenodo',
  'conference',
];

const _radarDefaultSources = <String>['arxiv', 'crossref', 'openalex'];
const _radarNoYearSources = <String>{'dblp', 'github', 'zenodo'};

const _radarRunStateLabels = <String, String>{
  'running': '采样中',
  'complete': '采样完整',
  'incomplete': '来源不完整',
  'rate_limited': '搜索额度已用完',
  'failed': '采样失败',
  'skipped': '已取消或无权采样',
  'outcome_unknown': '结果未知，未重复采样',
};

const _weeklySectionKeys = <String>[
  'results',
  'problems',
  'next_steps',
  'discussion',
];

const _weeklySectionLabels = <String, String>{
  'results': '结果',
  'problems': '问题',
  'next_steps': '下周计划',
  'discussion': '待讨论事项',
};

const _weeklyEventLabels = <String, String>{
  'paper.imported': '导入文献',
  'paper.parsed': '解析文献',
  'task.created': '创建任务',
  'task.updated': '更新任务',
  'note.created': '创建笔记',
  'note.updated': '更新笔记',
  'meeting.created': '登记组会',
  'meeting.updated': '更新组会',
};

BadgeTone _severityTone(String severity) => switch (severity) {
  'critical' => BadgeTone.danger,
  'warning' => BadgeTone.warning,
  'info' => BadgeTone.info,
  _ => BadgeTone.neutral,
};

BadgeTone _priorityTone(String priority) => switch (priority) {
  'high' => BadgeTone.danger,
  'medium' => BadgeTone.warning,
  'low' => BadgeTone.neutral,
  _ => BadgeTone.neutral,
};

String _sourceNames(List<dynamic> names) =>
    names.map((name) => _radarSourceLabels['$name'] ?? '$name').join(' / ');

String _clock(int minute) {
  final hour = minute ~/ 60;
  final rest = minute % 60;
  return '${hour.toString().padLeft(2, '0')}:${rest.toString().padLeft(2, '0')}';
}

DateTime _shanghaiToday() {
  final shanghai = DateTime.now().toUtc().add(const Duration(hours: 8));
  return DateTime(shanghai.year, shanghai.month, shanghai.day);
}

String _dateQuery(DateTime start, DateTime end, String timezone) {
  final formatter = DateFormat('yyyy-MM-dd');
  return 'start=${formatter.format(start)}&end=${formatter.format(end)}'
      '&timezone=$timezone';
}

// ---------------------------------------------------------------------------
// Copilot
// ---------------------------------------------------------------------------

class _CopilotTurn {
  const _CopilotTurn(this.question, this.answer);

  final String question;
  final Map<String, dynamic> answer;
}

class _CopilotTab extends StatefulWidget {
  const _CopilotTab({
    required this.project,
    required this.workspace,
    required this.canRun,
  });

  final Project project;
  final Workspace workspace;
  final bool canRun;

  @override
  State<_CopilotTab> createState() => _CopilotTabState();
}

class _CopilotTabState extends State<_CopilotTab> {
  final TextEditingController _question = TextEditingController();
  final List<_CopilotTurn> _turns = [];

  int? _activeTurn;
  bool _workspaceScope = false;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _question.addListener(_onQuestionChanged);
  }

  void _onQuestionChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _question.removeListener(_onQuestionChanged);
    _question.dispose();
    super.dispose();
  }

  _CopilotTurn? get _current {
    if (_turns.isEmpty) return null;
    return _turns[_activeTurn ?? _turns.length - 1];
  }

  void _reset() {
    setState(() {
      _turns.clear();
      _activeTurn = null;
      _error = null;
    });
  }

  void _changeScope(bool value) {
    setState(() {
      _workspaceScope = value;
      _turns.clear();
      _activeTurn = null;
      _error = null;
    });
  }

  Future<void> _run() async {
    final asked = _question.text.trim();
    if (asked.isEmpty || _busy) return;
    if (!widget.canRun) {
      setState(() => _error = '项目已归档或当前角色没有运行模型的能力。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });

    final recent = _turns.length > 4
        ? _turns.sublist(_turns.length - 4)
        : _turns;
    final history = <Map<String, dynamic>>[];
    for (final turn in recent) {
      final text = jsonList(turn.answer['segments'])
          .map(jsonMap)
          .where((segment) => boolOf(segment['supported']))
          .map((segment) => textOf(segment['text']))
          .where((value) => value.isNotEmpty)
          .join('\n');
      history.add({
        'question': turn.question,
        'answer': text.length > 2400 ? text.substring(0, 2400) : text,
      });
    }
    // CopilotRequest caps the whole history at 12,000 characters; keep the
    // newest turns if a long conversation would exceed that.
    var historyChars = history.fold<int>(
      0,
      (sum, turn) =>
          sum + '${turn['question']}'.length + '${turn['answer']}'.length,
    );
    while (history.length > 1 && historyChars > 12000) {
      final removed = history.removeAt(0);
      historyChars -=
          '${removed['question']}'.length + '${removed['answer']}'.length;
    }

    try {
      final payload = await AppScope.read(context).api.post(
        '/workspaces/${widget.workspace.id}/copilot',
        body: {
          'question': asked,
          // CopilotRequest forbids extra fields, so only add project_id when
          // the scope really is a single project.
          if (!_workspaceScope) 'project_id': widget.project.id,
          if (history.isNotEmpty) 'history': history,
        },
        timeout: const Duration(minutes: 2),
      );
      if (!mounted) return;
      _question.clear();
      if (!mounted) return;
      setState(() {
        _turns.add(_CopilotTurn(asked, moduleMap(payload)));
        if (_turns.length > 5) _turns.removeAt(0);
        _activeTurn = null;
        _busy = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _busy = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final current = _current;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: 'Research Copilot 全局助手',
          subtitle: '只读的工作区 / 项目助手，回答附带服务端核对过的依据。',
          actions: [
            if (_turns.isNotEmpty)
              TextButton.icon(
                onPressed: _busy ? null : _reset,
                icon: const Icon(Icons.add_comment_outlined, size: 18),
                label: const Text('新对话'),
              ),
          ],
        ),
        if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(
              message: '项目已归档或当前角色没有运行模型的能力，无法提问。',
              icon: Icons.lock_outline,
            ),
          ),
        const Padding(
          padding: EdgeInsets.only(bottom: 12),
          child: ModuleNotice(
            message:
                '提问时，你的问题和这里的项目、文献、任务、笔记、组会与活动摘要会发送给配置的模型服务；'
                '追问还会发送最近四轮上下文。每个回答都附带服务端核对过的依据，请以依据为准。',
            icon: Icons.privacy_tip_outlined,
          ),
        ),
        Panel(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InputDecorator(
                decoration: const InputDecoration(
                  labelText: '范围',
                  border: OutlineInputBorder(),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<bool>(
                    isExpanded: true,
                    value: _workspaceScope,
                    onChanged: _busy
                        ? null
                        : (value) => _changeScope(value ?? false),
                    items: [
                      DropdownMenuItem<bool>(
                        value: false,
                        child: Text('本项目 · ${widget.project.name}'),
                      ),
                      const DropdownMenuItem<bool>(
                        value: true,
                        child: Text('整个工作区'),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _question,
                enabled: !_busy,
                maxLength: 2000,
                maxLines: 4,
                minLines: 2,
                decoration: InputDecoration(
                  labelText: _turns.isEmpty ? '问题' : '追问',
                  hintText: '例如：这周有哪些任务还没完成？',
                  border: const OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 4),
              Align(
                alignment: Alignment.centerRight,
                child: FilledButton.icon(
                  onPressed:
                      _busy || !widget.canRun || _question.text.trim().isEmpty
                      ? null
                      : _run,
                  icon: _busy
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.send_outlined, size: 18),
                  label: Text(
                    _busy
                        ? '等待回答…'
                        : _turns.isEmpty
                        ? '提问'
                        : '继续追问',
                  ),
                ),
              ),
            ],
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: ErrorView(
              error: _error!,
              onRetry: _question.text.trim().isEmpty || !widget.canRun
                  ? null
                  : _run,
            ),
          ),
        if (_turns.length > 1) ...[
          const SizedBox(height: 12),
          Panel(
            title: '本次对话（${_turns.length} 轮）',
            child: Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (var index = 0; index < _turns.length; index++)
                  ChoiceChip(
                    label: Text(
                      truncate(_turns[index].question, 24),
                      overflow: TextOverflow.ellipsis,
                    ),
                    selected: index == (_activeTurn ?? _turns.length - 1),
                    onSelected: _busy
                        ? null
                        : (_) => setState(() => _activeTurn = index),
                  ),
              ],
            ),
          ),
        ],
        if (current != null) ...[
          const SizedBox(height: 12),
          _answerView(context, theme, current.answer),
        ],
      ],
    );
  }

  Widget _answerView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic> answer,
  ) {
    final scope = moduleMap(answer['scope']);
    final scopeName = moduleText(scope['project_name']) == ''
        ? '${moduleText(scope['workspace_name'])}（整个工作区）'
        : moduleText(scope['project_name']);
    final segments = moduleListOfMaps(answer['segments']);
    final tools = moduleListOfMaps(
      answer['tools'],
    ).where((tool) => moduleInt(tool['count']) > 0).toList();
    final usage = answer['usage'] == null ? null : moduleMap(answer['usage']);
    final status = moduleText(answer['status']);

    return Panel(
      title: '回答',
      subtitle: '范围：$scopeName',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (status == 'empty')
            const EmptyView(
              message: '这个工作区还没有可用的项目、文献、任务、笔记、组会或活动。',
              icon: Icons.inbox_outlined,
            ),
          if (status == 'completed' && !boolOf(answer['answerable']))
            const EmptyView(
              message: '工作区里没有找到能回答这个问题的依据。',
              icon: Icons.search_off,
            ),
          for (var index = 0; index < segments.length; index++) ...[
            if (index > 0) const Divider(),
            _segmentView(context, theme, segments[index]),
          ],
          if (moduleInt(answer['dropped_citations']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '模型给出了 ${moduleInt(answer['dropped_citations'])} 个无效的出处，已丢弃。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (tools.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '已读取：${tools.map((tool) => '${_copilotToolLabels[moduleText(tool['name'])] ?? moduleText(tool['name'])} ${moduleInt(tool['count'])}').join('、')}'
                '${tools.any((tool) => moduleBool(tool['truncated'])) ? '（部分内容超出上限未发送）' : ''}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (status == 'completed')
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '模型：${moduleText(answer['model'], '—')}'
                '${usage != null && usage['input_tokens'] != null ? ' · 输入 ${usage['input_tokens']} token' : ''}'
                '${usage != null && usage['output_tokens'] != null ? ' · 输出 ${usage['output_tokens']} token' : ''}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _segmentView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic> segment,
  ) {
    final evidence = moduleListOfMaps(segment['evidence']);
    final supported = moduleBool(segment['supported']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SelectableText(
          moduleText(segment['text']),
          style: theme.textTheme.bodyMedium,
        ),
        const SizedBox(height: 6),
        if (supported)
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: const EdgeInsets.only(bottom: 8),
            title: Text(
              '有依据（${evidence.length} 条）',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
            children: [
              for (final item in evidence)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${_copilotKindLabels[moduleText(item['kind'])] ?? moduleText(item['kind'])}'
                        ' · ${moduleText(item['project_name'], '工作区')}'
                        '${moduleText(item['occurred_at']) == '' ? '' : ' · ${formatTime(dateOf(item['occurred_at']))}'}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      Text(
                        moduleText(item['title'], '未命名依据'),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      SelectableText(
                        moduleText(item['detail']),
                        style: theme.textTheme.bodySmall,
                      ),
                    ],
                  ),
                ),
            ],
          )
        else
          const Align(
            alignment: Alignment.centerLeft,
            child: StatusBadge(label: '无出处', tone: BadgeTone.warning),
          ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Project analytics
// ---------------------------------------------------------------------------

class _AnalyticsTab extends StatelessWidget {
  const _AnalyticsTab({required this.project});

  final Project project;

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在计算项目分析…',
      load: () => _withSession(
        context,
        () async => moduleMap(
          await AppScope.read(
            context,
          ).api.get('/projects/${project.id}/analytics'),
        ),
      ),
      builder: (context, data, reload) {
        final theme = Theme.of(context);
        final tasks = moduleMap(data['tasks']);
        final milestones = moduleMap(data['milestones']);
        final submission = moduleMap(data['submission']);
        final experiments = moduleMap(data['experiments']);
        final risks = moduleListOfMaps(data['risks']);
        final upcoming = submission['upcoming'] == null
            ? null
            : moduleMap(submission['upcoming']);
        final percent = optionalInt(tasks['percent']);
        final emptyReason = moduleText(tasks['empty_reason']);
        final awaitable = [
          for (final run in moduleListOfMaps(experiments['latest'])) run,
        ];

        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '进度与风险',
              subtitle: moduleBool(data['read_only']) ? '已归档，只读' : null,
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            Panel(
              title: '统计依据',
              child: Text(
                '统计于 ${formatTime(dateOf(data['generated_at']))}'
                '（UTC 日期 ${moduleText(data['today'])}）。'
                '逾期 = 未完成且期限早于 UTC 今天；等待前置 = 未完成任务存在未完成前置'
                '（已取消的前置仍未满足）；里程碑 = 仅当前版本；投稿 = 项目内最早未过期的一条；'
                '实验 = 全部已登记运行。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '任务',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ModuleBarChart(
                    height: 160,
                    values: {
                      '待办': moduleInt(tasks['todo']).toDouble(),
                      '进行中': moduleInt(tasks['doing']).toDouble(),
                      '受阻': moduleInt(tasks['blocked']).toDouble(),
                      '已完成': moduleInt(tasks['done']).toDouble(),
                      '已取消': moduleInt(tasks['cancelled']).toDouble(),
                    },
                  ),
                  const Divider(),
                  ModuleFacts(
                    values: {
                      '未完成': moduleInt(tasks['open']),
                      '逾期': moduleInt(tasks['overdue']),
                      '受阻': moduleInt(tasks['blocked_count']),
                      '等待前置': moduleInt(tasks['waiting_prerequisite']),
                      '前置已取消': moduleInt(tasks['cancelled_prerequisite']),
                    },
                  ),
                  const SizedBox(height: 8),
                  Text(
                    percent == null
                        ? '任务进度：未开始统计'
                              '${emptyReason == 'all_cancelled' ? '（任务均已取消）' : '（暂无任务）'}'
                        : '任务进度 $percent% · 已完成 '
                              '${moduleInt(tasks['completed_tasks'])} / '
                              '${moduleInt(tasks['eligible_tasks'])}',
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '里程碑',
              child: moduleText(milestones['empty_reason']) == 'no_milestones'
                  ? const EmptyView(message: '暂无可跟踪的里程碑')
                  : ModuleFacts(
                      values: {
                        '待验收': moduleInt(milestones['planned']),
                        '已验收': moduleInt(milestones['accepted']),
                        '已归档': moduleInt(milestones['archived']),
                        '逾期待验收': moduleInt(milestones['overdue']),
                      },
                    ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '下一次投稿',
              child: upcoming == null
                  ? const EmptyView(message: '没有登记未过期的投稿')
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                moduleText(upcoming['venue'], '未命名投稿'),
                                style: theme.textTheme.titleSmall,
                              ),
                            ),
                            Text(
                              '还有 ${moduleInt(upcoming['days_left'])} 天',
                              style: theme.textTheme.titleSmall?.copyWith(
                                color: theme.colorScheme.primary,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 6),
                        InfoRow(
                          '截止',
                          formatTime(dateOf(upcoming['deadline_at'])),
                          icon: Icons.event_outlined,
                        ),
                        if (moduleText(upcoming['timezone']) != '')
                          InfoRow(
                            '时区',
                            moduleText(upcoming['timezone']),
                            icon: Icons.public,
                          ),
                        if (moduleText(upcoming['date_source']) != '')
                          InfoRow(
                            '日期来源',
                            moduleText(upcoming['date_source']),
                            icon: Icons.source_outlined,
                          ),
                      ],
                    ),
            ),
            const SizedBox(height: 12),
            Panel(
              title: '实验运行',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ModuleFacts(
                    values: {
                      '完成': moduleInt(experiments['completed']),
                      '失败': moduleInt(experiments['failed']),
                      '合计': moduleInt(experiments['total']),
                    },
                  ),
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      '窗口：全部已登记运行，最近 '
                      '${moduleInt(experiments['example_limit'])} 条',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                  if (awaitable.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    for (final run in awaitable)
                      Padding(
                        padding: const EdgeInsets.symmetric(vertical: 3),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(moduleText(run['name'], '未命名运行')),
                            ),
                            StatusBadge(
                              label: moduleText(run['outcome']) == 'failed'
                                  ? '失败'
                                  : '完成',
                              tone: moduleText(run['outcome']) == 'failed'
                                  ? BadgeTone.danger
                                  : BadgeTone.success,
                            ),
                            const SizedBox(width: 8),
                            Text(
                              formatTime(dateOf(run['created_at'])),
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
            const SizedBox(height: 12),
            Panel(
              title: '风险',
              child: risks.isEmpty
                  ? const EmptyView(message: '未发现风险')
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        for (var index = 0; index < risks.length; index++) ...[
                          if (index > 0) const Divider(),
                          _riskView(context, risks[index]),
                        ],
                      ],
                    ),
            ),
          ],
        );
      },
    );
  }

  Widget _riskView(BuildContext context, Map<String, dynamic> risk) {
    final theme = Theme.of(context);
    final severity = moduleText(risk['severity']);
    final examples = moduleListOfMaps(risk['examples']);
    final affected = optionalInt(risk['affected_papers']);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleText(risk['message_zh'], '未命名风险'),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: severity == 'critical'
                    ? '严重'
                    : severity == 'warning'
                    ? '警告'
                    : '提示',
                tone: _severityTone(severity),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '规则 ${moduleText(risk['id'])} · 命中 ${moduleInt(risk['count'])}'
            '${affected == null ? '' : ' · 涉及 $affected 篇论文'}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (examples.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                examples
                    .map((example) => moduleText(example['name']))
                    .join(' · '),
                style: theme.textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Research pulse
// ---------------------------------------------------------------------------

class _PulseTab extends StatefulWidget {
  const _PulseTab({required this.workspace, required this.canRun});

  final Workspace workspace;
  final bool canRun;

  @override
  State<_PulseTab> createState() => _PulseTabState();
}

class _PulseTabState extends State<_PulseTab> {
  final Map<String, Map<String, dynamic>> _explanations = {};
  final Map<String, String> _feedback = {};
  final Map<String, String> _explainErrors = {};
  String? _explaining;

  Future<void> _explain(String itemId) async {
    if (!widget.canRun || _explaining != null) return;
    setState(() {
      _explaining = itemId;
      _explainErrors.remove(itemId);
    });
    try {
      final payload = await AppScope.read(context).api.post(
        '/workspaces/${widget.workspace.id}/research-pulse/explain',
        body: {'item_id': itemId},
        timeout: const Duration(minutes: 2),
      );
      if (!mounted) return;
      setState(() {
        _explanations[itemId] = moduleMap(payload);
        _explaining = null;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _explaining = null);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _explaining = null;
        _explainErrors[itemId] = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _explaining = null;
        _explainErrors[itemId] = '$error';
      });
    }
  }

  void _mark(String itemId, String value) {
    setState(() {
      if (_feedback[itemId] == value) {
        _feedback.remove(itemId);
      } else {
        _feedback[itemId] = value;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在计算研究脉冲…',
      load: () => _withSession(
        context,
        () async => moduleMap(
          await AppScope.read(
            context,
          ).api.get('/workspaces/${widget.workspace.id}/research-pulse'),
        ),
      ),
      builder: (context, data, reload) {
        final theme = Theme.of(context);
        final items = moduleListOfMaps(data['items']);
        final visible = items
            .where((item) => _feedback[moduleText(item['id'])] != 'dismissed')
            .toList();
        final risks = visible
            .where((item) => moduleText(item['kind']) != 'opportunity')
            .toList();
        final opportunities = visible
            .where((item) => moduleText(item['kind']) == 'opportunity')
            .toList();
        final emptyReason = moduleText(data['empty_reason']);

        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: 'Research Pulse',
              subtitle: items.isNotEmpty
                  ? '规则命中 ${items.length} 项'
                        '${moduleBool(data['truncated']) ? '（最多显示 ${moduleInt(data['cap'])} 项）' : ''}'
                  : null,
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            if (!widget.canRun)
              const Padding(
                padding: EdgeInsets.only(bottom: 12),
                child: ModuleNotice(
                  message: '项目已归档或当前角色没有运行模型的能力，无法生成 AI 解释。',
                  icon: Icons.lock_outline,
                ),
              ),
            if (items.isEmpty)
              Panel(
                child: EmptyView(
                  message: emptyReason == 'no_active_projects'
                      ? '没有进行中的项目，暂无可计算的提醒。'
                      : '规则没有发现需要提醒的风险信号。',
                  icon: Icons.radar_outlined,
                ),
              )
            else if (visible.isEmpty)
              const Panel(
                child: EmptyView(
                  message: '全部提醒已忽略（仅本会话，刷新页面数据仍会重新计算）。',
                  icon: Icons.visibility_off_outlined,
                ),
              ),
            if (risks.isNotEmpty) ...[
              const Padding(
                padding: EdgeInsets.only(bottom: 8),
                child: Text(
                  '风险',
                  style: TextStyle(fontWeight: FontWeight.w700),
                ),
              ),
              for (final item in risks) _itemView(context, theme, item),
            ],
            if (opportunities.isNotEmpty) ...[
              const SizedBox(height: 8),
              const Padding(
                padding: EdgeInsets.only(bottom: 8),
                child: Text(
                  '机会',
                  style: TextStyle(fontWeight: FontWeight.w700),
                ),
              ),
              for (final item in opportunities) _itemView(context, theme, item),
            ],
            const SizedBox(height: 12),
            Panel(
              child: Text(
                '提醒由确定性规则根据任务、里程碑、投稿和实验记录计算；'
                '生成解释时才可选调用模型，模型不会改写事实。'
                '反馈（有帮助 / 没帮助 / 忽略）仅保存在当前会话，不会上传服务器，'
                '也不会改变接口返回的证据。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          ],
        );
      },
    );
  }

  Widget _itemView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic> item,
  ) {
    final itemId = moduleText(item['id']);
    final kind = moduleText(item['kind']);
    final severity = moduleText(item['severity']);
    final facts = moduleMap(item['facts']);
    final factText = facts.entries
        .where((entry) => entry.value != null)
        .map(
          (entry) =>
              '${_pulseFactLabels[entry.key] ?? entry.key} ${entry.value}',
        )
        .join(' · ');
    final evidence = moduleListOfMaps(item['evidence']);
    final explanation = _explanations[itemId];
    final feedback = _feedback[itemId];

    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        StatusBadge(
                          label:
                              '${_pulseKindLabels[kind] ?? kind} · '
                              '${_pulseSeverityLabels[severity] ?? severity} · '
                              '${_pulseRuleLabels[moduleText(item['rule_id'])] ?? moduleText(item['rule_id'])}',
                          tone: kind == 'opportunity'
                              ? BadgeTone.success
                              : _severityTone(severity),
                        ),
                        Text(
                          moduleText(item['project_name'], '未命名项目'),
                          style: theme.textTheme.bodySmall?.copyWith(
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(moduleText(item['message_zh'])),
              if (factText.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '计算事实：$factText（UTC）',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (evidence.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '证据：${evidence.map((ref) => '${_pulseEvidenceLabels[moduleText(ref['kind'])] ?? moduleText(ref['kind'])}「${moduleText(ref['name'])}」').join('、')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  if (widget.canRun && explanation == null)
                    OutlinedButton.icon(
                      onPressed: _explaining == null
                          ? () => _explain(itemId)
                          : null,
                      icon: const Icon(Icons.auto_awesome, size: 16),
                      label: Text(_explaining == itemId ? '生成中…' : 'AI 解释'),
                    ),
                  if (feedback == 'helpful')
                    FilledButton.tonal(
                      onPressed: () => _mark(itemId, 'helpful'),
                      child: const Text('有帮助'),
                    )
                  else
                    OutlinedButton(
                      onPressed: () => _mark(itemId, 'helpful'),
                      child: const Text('有帮助'),
                    ),
                  if (feedback == 'unhelpful')
                    FilledButton.tonal(
                      onPressed: () => _mark(itemId, 'unhelpful'),
                      child: const Text('没帮助'),
                    )
                  else
                    OutlinedButton(
                      onPressed: () => _mark(itemId, 'unhelpful'),
                      child: const Text('没帮助'),
                    ),
                  TextButton(
                    onPressed: () => _mark(itemId, 'dismissed'),
                    child: const Text('忽略'),
                  ),
                ],
              ),
              if (feedback != null && feedback != 'dismissed')
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '${feedback == 'helpful' ? '已标记有帮助' : '已标记没帮助'}（仅本会话）',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (_explainErrors[itemId] != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    _explainErrors[itemId]!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ),
              if (explanation != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    '${moduleText(explanation['source']) == 'model' ? 'AI 解释' : '规则解释'}'
                    ' · ${moduleText(explanation['explanation'])}'
                    '${moduleText(explanation['source']) == 'fallback' ? '（模型未配置、不可用或输出未通过校验）' : ''}',
                    style: theme.textTheme.bodySmall,
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Next steps + workspace reminders
// ---------------------------------------------------------------------------

class _AdviceTab extends StatefulWidget {
  const _AdviceTab({required this.workspace});

  final Workspace workspace;

  @override
  State<_AdviceTab> createState() => _AdviceTabState();
}

class _AdviceTabState extends State<_AdviceTab> {
  Map<String, dynamic>? _nextSteps;
  Map<String, dynamic>? _reminders;
  bool _loading = true;
  Object? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        api.get('/workspaces/${widget.workspace.id}/next-steps'),
        api.get(
          '/workspaces/${widget.workspace.id}/reminders?horizon_days=30&limit=20',
        ),
      ]);
      if (!mounted) return;
      setState(() {
        _nextSteps = moduleMap(results[0]);
        _reminders = moduleMap(results[1]);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _loading = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final steps = moduleListOfMaps(_nextSteps?['items']);
    final reminders = moduleListOfMaps(_reminders?['items']);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '建议与长期提醒',
          subtitle: '规则根据任务、里程碑、投稿、写作和阅读数据计算；提醒来自工作区决策复查日期。',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _loading ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (_loading) const LoadingView(label: '正在计算建议与提醒…'),
        if (_error != null)
          ErrorView(error: _error!, onRetry: _loading ? null : _load),
        if (!_loading && _error == null) ...[
          Panel(
            title: '下一步科研建议',
            subtitle: steps.isEmpty ? null : '按规则排出 ${steps.length} 项',
            child: steps.isEmpty
                ? const EmptyView(message: '没有需要立刻处理的事项', icon: Icons.task_alt)
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (var index = 0; index < steps.length; index++) ...[
                        if (index > 0) const Divider(),
                        _stepView(context, theme, steps[index]),
                      ],
                    ],
                  ),
          ),
          const SizedBox(height: 12),
          Panel(
            title: '长期提醒',
            subtitle: reminders.isEmpty
                ? null
                : '共 ${moduleInt(_reminders?['total'])} 条',
            child: reminders.isEmpty
                ? const EmptyView(
                    message: '没有到期的长期提醒。',
                    icon: Icons.notifications_none,
                  )
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (
                        var index = 0;
                        index < reminders.length;
                        index++
                      ) ...[
                        if (index > 0) const Divider(),
                        _reminderView(theme, reminders[index]),
                      ],
                    ],
                  ),
          ),
        ],
      ],
    );
  }

  Widget _stepView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic> item,
  ) {
    final priority = moduleText(item['priority']);
    final kind = moduleText(item['kind']);
    final evidence = moduleListOfMaps(item['evidence']);
    final deadline = dateOf(item['deadline_at']);
    final due = moduleText(item['due_date']);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleText(item['title'], '未命名建议'),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: _nextStepPriorityLabels[priority] ?? priority,
                tone: _priorityTone(priority),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '${_nextStepKindLabels[kind] ?? kind} · ${moduleText(item['project_name'], '未命名项目')}'
            '${deadline != null
                ? ' · 截止 ${formatTime(deadline)}'
                : due.isNotEmpty
                ? ' · 期限 $due'
                : ''}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(moduleText(item['rationale'])),
          ),
          if (evidence.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '依据：${evidence.map((ref) => '${_nextStepEvidenceLabels[moduleText(ref['kind'])] ?? moduleText(ref['kind'])}「${moduleText(ref['name'])}」').join('、')}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _reminderView(ThemeData theme, Map<String, dynamic> item) {
    final due = moduleBool(item['due']);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label: due ? '已到期' : '即将到期',
                tone: due ? BadgeTone.danger : BadgeTone.warning,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  moduleText(item['title'], '未命名决策'),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '${moduleText(item['project_name'], '未命名项目')} · 复查时间 '
            '${item['review_at'] == null ? '未设置' : formatTime(dateOf(item['review_at']))}',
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
// Literature radar (project)
// ---------------------------------------------------------------------------

class _RadarTab extends StatefulWidget {
  const _RadarTab({
    required this.project,
    required this.canWrite,
    required this.canRun,
  });

  final Project project;
  final bool canWrite;
  final bool canRun;

  @override
  State<_RadarTab> createState() => _RadarTabState();
}

class _RadarTabState extends State<_RadarTab> {
  final TextEditingController _query = TextEditingController();
  final TextEditingController _yearFrom = TextEditingController();
  final TextEditingController _yearTo = TextEditingController();
  final TextEditingController _limit = TextEditingController(text: '20');
  final Set<String> _sources = {..._radarDefaultSources};

  List<Map<String, dynamic>> _snapshots = [];
  List<Map<String, dynamic>> _watches = [];
  String? _selectedId;
  bool _loading = true;
  bool _busy = false;
  Object? _error;
  String? _formError;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _load();
    });
  }

  @override
  void dispose() {
    _query.dispose();
    _yearFrom.dispose();
    _yearTo.dispose();
    _limit.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        api.get('/projects/${widget.project.id}/radar'),
        api.get('/projects/${widget.project.id}/radar/watches'),
      ]);
      if (!mounted) return;
      final snapshots = jsonList(results[0]).map(moduleMap).toList();
      setState(() {
        _snapshots = snapshots;
        _watches = jsonList(results[1]).map(moduleMap).toList();
        if (_selectedId == null ||
            !snapshots.any((item) => moduleText(item['id']) == _selectedId)) {
          _selectedId = snapshots.isEmpty
              ? null
              : moduleText(snapshots.first['id']);
        }
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _loading = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Map<String, dynamic>? get _currentSnapshot {
    if (_snapshots.isEmpty) return null;
    for (final item in _snapshots) {
      if (moduleText(item['id']) == _selectedId) return item;
    }
    return _snapshots.first;
  }

  Map<String, dynamic>? _formPayload() {
    String? problem;
    final query = _query.text.trim();
    if (query.isEmpty) {
      problem = '请填写雷达关键词';
    } else if (query.length > 300) {
      problem = '雷达关键词最多 300 个字符';
    }
    if (problem == null && _sources.isEmpty) {
      problem = '至少选择一个雷达来源';
    }
    final limit = int.tryParse(_limit.text.trim());
    if (problem == null && (limit == null || limit < 1 || limit > 25)) {
      problem = '每源上限必须为 1 至 25';
    }
    int? from;
    int? to;
    final fromText = _yearFrom.text.trim();
    final toText = _yearTo.text.trim();
    if (problem == null && fromText.isNotEmpty) {
      from = int.tryParse(fromText);
      if (from == null || from < 1500) problem = '起始年份必须不小于 1500';
    }
    if (problem == null && toText.isNotEmpty) {
      to = int.tryParse(toText);
      if (to == null || to < 1500) problem = '结束年份必须不小于 1500';
    }
    if (problem == null &&
        (from != null || to != null) &&
        _sources.any(_radarNoYearSources.contains)) {
      problem = 'DBLP、GitHub 和 Zenodo 不支持年份范围，请清除年份或取消选择这些来源。';
    }
    if (problem == null && from != null && to != null && from > to) {
      problem = '起始年份不能晚于结束年份';
    }
    if (problem != null) {
      setState(() => _formError = problem);
      return null;
    }
    setState(() => _formError = null);
    return {
      'query': query,
      'sources': _sources.toList()..sort(),
      'limit': limit,
      'year_from': from,
      'year_to': to,
    };
  }

  Future<void> _sample() async {
    if (_busy) return;
    final body = _formPayload();
    if (body == null) return;
    if (!widget.canRun) {
      setState(() => _formError = '项目已归档或当前角色没有运行检索的权限。');
      return;
    }
    setState(() => _busy = true);
    try {
      final payload = await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/radar',
        body: body,
        timeout: const Duration(minutes: 2),
      );
      if (!mounted) return;
      final newId = moduleText(moduleMap(payload)['id']);
      await _load();
      if (!mounted) return;
      setState(() {
        _busy = false;
        if (newId.isNotEmpty) _selectedId = newId;
      });
      if (_error == null) showSuccessSnack(context, '已采集检索快照');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _busy = false;
        _formError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _formError = '$error';
      });
    }
  }

  Future<void> _saveWatch() async {
    if (_busy) return;
    final body = _formPayload();
    if (body == null) return;
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/radar/watches',
        body: body,
        timeout: const Duration(minutes: 2),
      );
      if (!mounted) return;
      await _load();
      if (!mounted) return;
      setState(() => _busy = false);
      showSuccessSnack(context, '已保存追踪范围');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _busy = false;
        _formError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _formError = '$error';
      });
    }
  }

  void _useScope(Map<String, dynamic> watch) {
    final scope = moduleMap(watch['scope']);
    final names = jsonList(scope['sources']).map((item) => '$item').toList();
    setState(() {
      _query.text = moduleText(scope['query']);
      _yearFrom.text = scope['year_from']?.toString() ?? '';
      _yearTo.text = scope['year_to']?.toString() ?? '';
      _limit.text = '${moduleInt(scope['limit'], 20)}';
      _sources
        ..clear()
        ..addAll(names.isEmpty ? _radarDefaultSources : names);
    });
  }

  Future<void> _deleteWatch(Map<String, dynamic> watch) async {
    if (_busy) return;
    final confirmed = await confirmAction(
      context,
      title: '取消追踪',
      message: '删除这个追踪范围？历史快照不会被删除。',
      confirmLabel: '取消追踪',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.project.id}/radar/watches/${moduleText(watch['id'])}',
      );
      if (!mounted) return;
      await _load();
      if (!mounted) return;
      setState(() => _busy = false);
      showSuccessSnack(context, '已取消追踪');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _busy = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      showErrorSnack(context, error);
    }
  }

  Future<void> _openSubscription(Map<String, dynamic> watch) async {
    final subscription = watch['subscription'] == null
        ? null
        : moduleMap(watch['subscription']);
    final choice = await showDialog<Map<String, dynamic>>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _RadarSubscriptionDialog(
        timezone: moduleText(subscription?['timezone'], 'Asia/Shanghai'),
        minuteOfDay: moduleInt(subscription?['minute_of_day'], 540),
      ),
    );
    if (choice == null || !mounted) return;
    await _putSubscription(
      watch,
      enabled: true,
      timezone: moduleText(choice['timezone'], 'Asia/Shanghai'),
      minuteOfDay: moduleInt(choice['minute_of_day'], 540),
      consent: true,
    );
  }

  Future<void> _pauseSubscription(Map<String, dynamic> watch) async {
    final subscription = watch['subscription'] == null
        ? null
        : moduleMap(watch['subscription']);
    final zone = moduleText(subscription?['timezone'], 'Asia/Shanghai');
    await _putSubscription(
      watch,
      enabled: false,
      timezone: zone == 'UTC' ? 'UTC' : 'Asia/Shanghai',
      minuteOfDay: moduleInt(subscription?['minute_of_day'], 540),
      consent: false,
    );
  }

  Future<void> _putSubscription(
    Map<String, dynamic> watch, {
    required bool enabled,
    required String timezone,
    required int minuteOfDay,
    required bool consent,
  }) async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await AppScope.read(context).api.put(
        '/projects/${widget.project.id}/radar/watches/${moduleText(watch['id'])}/subscription',
        {
          'enabled': enabled,
          'timezone': timezone,
          'minute_of_day': minuteOfDay,
          'allow_public_search': enabled && consent,
        },
      );
      if (!mounted) return;
      await _load();
      if (!mounted) return;
      setState(() => _busy = false);
      showSuccessSnack(context, enabled ? '已保存每日采样' : '已暂停每日采样');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _busy = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _busy = false);
      showErrorSnack(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final current = _currentSnapshot;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '文献雷达',
          subtitle: '同一检索范围下比较两次完整采样；移出仅表示不在本次返回窗口。',
          actions: [
            IconButton(
              tooltip: '刷新雷达',
              onPressed: _loading || _busy ? null : _load,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (_loading) const LoadingView(label: '正在加载雷达…'),
        if (_error != null && !_loading)
          ErrorView(error: _error!, onRetry: _busy ? null : _load),
        if (!_loading && _error == null) ...[
          if (widget.canWrite) _formView(context, theme),
          if (_watches.isNotEmpty) ...[
            const SizedBox(height: 12),
            _watchesView(context, theme),
          ],
          const SizedBox(height: 12),
          _snapshotView(context, theme, current),
        ],
      ],
    );
  }

  Widget _formView(BuildContext context, ThemeData theme) {
    final noYearSelected = _sources.any(_radarNoYearSources.contains);
    return Panel(
      title: '采集与追踪',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _query,
            enabled: !_busy,
            maxLength: 300,
            decoration: const InputDecoration(
              labelText: '雷达关键词',
              border: OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 4),
          Text('雷达来源', style: theme.textTheme.bodySmall),
          const SizedBox(height: 6),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            children: [
              for (final name in _radarSourceNames)
                FilterChip(
                  label: Text(_radarSourceLabels[name] ?? name),
                  selected: _sources.contains(name),
                  onSelected: _busy
                      ? null
                      : (selected) => setState(() {
                          if (selected) {
                            _sources.add(name);
                          } else {
                            _sources.remove(name);
                          }
                        }),
                ),
            ],
          ),
          if (noYearSelected)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                'DBLP、GitHub 和 Zenodo 不支持年份范围。采样前请清除年份或取消选择这些来源。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
            ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _yearFrom,
                  enabled: !_busy,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: '起始年份',
                    hintText: '1500',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: TextField(
                  controller: _yearTo,
                  enabled: !_busy,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: '结束年份',
                    hintText: '不限',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              SizedBox(
                width: 96,
                child: TextField(
                  controller: _limit,
                  enabled: !_busy,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: '每源上限',
                    hintText: '1–25',
                    border: OutlineInputBorder(),
                  ),
                ),
              ),
            ],
          ),
          if (!widget.canRun)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '当前角色没有运行检索的权限，可以保存追踪范围但不能采样。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (_formError != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                _formError!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
            ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton.icon(
                onPressed: _busy || !widget.canRun ? null : _sample,
                icon: const Icon(Icons.radar, size: 18),
                label: Text(_busy ? '正在处理' : '采集检索快照'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : _saveWatch,
                icon: const Icon(Icons.bookmark_add_outlined, size: 18),
                label: const Text('保存追踪范围'),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _watchesView(BuildContext context, ThemeData theme) {
    return Panel(
      title: '已保存追踪范围',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var index = 0; index < _watches.length; index++) ...[
            if (index > 0) const Divider(),
            _watchView(context, theme, _watches[index]),
          ],
        ],
      ),
    );
  }

  Widget _watchView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic> watch,
  ) {
    final scope = moduleMap(watch['scope']);
    final latest = watch['latest'] == null ? null : moduleMap(watch['latest']);
    final subscription = watch['subscription'] == null
        ? null
        : moduleMap(watch['subscription']);
    final enabled = moduleBool(subscription?['enabled']);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '${moduleText(scope['query'], '未命名范围')} · ${_sourceNames(jsonList(scope['sources']))}',
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            latest == null
                ? '尚未采样'
                : '最近采样 ${formatTime(dateOf(latest['created_at']))}'
                      '（${moduleBool(latest['complete']) ? '完整' : '不完整'}）',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (subscription != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '${enabled ? '每日 ${_clock(moduleInt(subscription['minute_of_day'], 540))}'
                          '（${moduleText(subscription['timezone']) == 'UTC' ? 'UTC' : '北京时间'}）' : '每日采样已暂停'}'
                '${subscription['next_run_at'] != null ? ' · 下次 ${formatTime(dateOf(subscription['next_run_at']))}' : ''}'
                '${moduleText(subscription['last_state']) == '' ? '' : ' · 上次定时采样：${_radarRunStateLabels[moduleText(subscription['last_state'])] ?? moduleText(subscription['last_state'])}'}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (widget.canWrite) ...[
            const SizedBox(height: 4),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              children: [
                OutlinedButton.icon(
                  onPressed: _busy ? null : () => _useScope(watch),
                  icon: const Icon(Icons.upload_outlined, size: 18),
                  label: const Text('加载追踪范围'),
                ),
                TextButton.icon(
                  onPressed: _busy ? null : () => _deleteWatch(watch),
                  icon: const Icon(Icons.delete_outline, size: 18),
                  label: const Text('取消追踪'),
                ),
                if (enabled)
                  TextButton.icon(
                    onPressed: _busy ? null : () => _openSubscription(watch),
                    icon: const Icon(Icons.edit_calendar_outlined, size: 18),
                    label: const Text('调整每日采样'),
                  )
                else
                  TextButton.icon(
                    onPressed: _busy ? null : () => _openSubscription(watch),
                    icon: const Icon(Icons.schedule_outlined, size: 18),
                    label: Text(subscription == null ? '启用每日采样' : '恢复每日采样'),
                  ),
                if (enabled)
                  TextButton.icon(
                    onPressed: _busy ? null : () => _pauseSubscription(watch),
                    icon: const Icon(Icons.pause_circle_outline, size: 18),
                    label: const Text('暂停每日采样'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _snapshotView(
    BuildContext context,
    ThemeData theme,
    Map<String, dynamic>? current,
  ) {
    if (_snapshots.isEmpty) {
      return const Panel(
        child: EmptyView(
          message: '尚无雷达快照。可在上方采集，或在工作区概览查看其它项目。',
          icon: Icons.radar_outlined,
        ),
      );
    }
    final snapshot = current ?? _snapshots.first;
    final scope = moduleMap(snapshot['scope']);
    final sources = moduleMap(snapshot['sources']);
    final diff = snapshot['diff'] == null ? null : moduleMap(snapshot['diff']);
    final results = moduleListOfMaps(snapshot['results']);
    final schedule = snapshot['schedule'] == null
        ? null
        : moduleMap(snapshot['schedule']);
    final complete = moduleBool(snapshot['complete']);

    return Panel(
      title: '采样历史',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          InputDecorator(
            decoration: const InputDecoration(
              labelText: '历史快照',
              border: OutlineInputBorder(),
            ),
            child: DropdownButtonHideUnderline(
              child: DropdownButton<String>(
                isExpanded: true,
                value: moduleText(snapshot['id']),
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _selectedId = value),
                items: [
                  for (final item in _snapshots)
                    DropdownMenuItem<String>(
                      value: moduleText(item['id']),
                      child: Text(
                        '${formatTime(dateOf(item['created_at']))} · '
                        '${moduleText(moduleMap(item['scope'])['query'])} · '
                        '${moduleBool(item['complete']) ? '完整' : '不完整'}',
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 8),
          Text(
            '查询「${moduleText(scope['query'])}」 · 年份 '
            '${scope['year_from'] ?? '不限'} 至 ${scope['year_to'] ?? '不限'}'
            ' · 每源最多 ${moduleInt(scope['limit'], 20)} 条'
            '${schedule == null || schedule['at'] == null ? '' : ' · 定时采样（计划 ${formatTime(dateOf(schedule['at']))}）'}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 6),
          for (final name in jsonList(scope['sources']))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 2),
              child: Text(
                '${_radarSourceLabels['$name'] ?? '$name'} · '
                '${moduleText(moduleMap(sources['$name'])['status']) == 'ok' ? '成功' : moduleText(moduleMap(sources['$name'])['status'], '无报告')} · '
                '${moduleInt(moduleMap(sources['$name'])['count'])} 条'
                '${moduleBool(moduleMap(sources['$name'])['cached']) ? '（缓存）' : ''}'
                '${moduleMap(sources['$name'])['fetched_at'] == null ? '' : ' · 拉取时间 ${formatTime(dateOf(moduleMap(sources['$name'])['fetched_at']))}'}',
                style: theme.textTheme.bodySmall,
              ),
            ),
          const SizedBox(height: 8),
          if (!complete)
            Text(
              '有来源未成功，本次不比较，也不替换完整基线。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.error,
              ),
            )
          else if (diff != null) ...[
            Text(
              '基线：${formatTime(dateOf(diff['baseline_at']))}',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: 6),
            Text(
              '本窗口新增（${jsonList(diff['added']).length}）',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            _papersView(theme, moduleListOfMaps(diff['added'])),
            const SizedBox(height: 6),
            Text(
              '本窗口移出（${jsonList(diff['removed']).length}）',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            _papersView(theme, moduleListOfMaps(diff['removed'])),
          ] else
            Text(
              '这是此范围的基线，暂无差异。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          const SizedBox(height: 4),
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            childrenPadding: EdgeInsets.zero,
            title: Text(
              '本次结果（${results.length}）',
              style: theme.textTheme.bodyMedium,
            ),
            children: [_papersView(theme, results)],
          ),
        ],
      ),
    );
  }

  Widget _papersView(ThemeData theme, List<Map<String, dynamic>> rows) {
    if (rows.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 4),
        child: Text('无。', style: theme.textTheme.bodySmall),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final row in rows)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  moduleText(row['title'], '未命名文献'),
                  style: theme.textTheme.bodySmall?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                Text(
                  '${row['year'] == null ? '' : '${row['year']} · '}'
                  '${_sourceNames(jsonList(row['sources']))}'
                  '${row['doi'] == null && row['arxiv_id'] == null ? ' · 无稳定标识，不参与比较' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

class _RadarSubscriptionDialog extends StatefulWidget {
  const _RadarSubscriptionDialog({
    required this.timezone,
    required this.minuteOfDay,
  });

  final String timezone;
  final int minuteOfDay;

  @override
  State<_RadarSubscriptionDialog> createState() =>
      _RadarSubscriptionDialogState();
}

class _RadarSubscriptionDialogState extends State<_RadarSubscriptionDialog> {
  late final TextEditingController _time;
  late String _timezone;
  bool _consent = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _timezone = widget.timezone == 'UTC' ? 'UTC' : 'Asia/Shanghai';
    _time = TextEditingController(text: _clock(widget.minuteOfDay));
  }

  @override
  void dispose() {
    _time.dispose();
    super.dispose();
  }

  void _submit() {
    final match = RegExp(
      r'^([01]\d|2[0-3]):([0-5]\d)$',
    ).firstMatch(_time.text.trim());
    if (match == null) {
      setState(() => _error = '时间格式应为 HH:mm');
      return;
    }
    if (!_consent) {
      setState(() => _error = '请确认此范围的关键词可以发送给所选公开来源');
      return;
    }
    final minute = int.parse(match.group(1)!) * 60 + int.parse(match.group(2)!);
    Navigator.pop(context, {'timezone': _timezone, 'minute_of_day': minute});
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('每日采样设置'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            InputDecorator(
              decoration: const InputDecoration(
                labelText: '采样时区',
                border: OutlineInputBorder(),
              ),
              child: DropdownButtonHideUnderline(
                child: DropdownButton<String>(
                  isExpanded: true,
                  value: _timezone,
                  onChanged: (value) =>
                      setState(() => _timezone = value ?? 'Asia/Shanghai'),
                  items: const [
                    DropdownMenuItem(
                      value: 'Asia/Shanghai',
                      child: Text('北京时间'),
                    ),
                    DropdownMenuItem(value: 'UTC', child: Text('UTC')),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _time,
              decoration: const InputDecoration(
                labelText: '每日采样时间',
                hintText: 'HH:mm',
                border: OutlineInputBorder(),
              ),
            ),
            const SizedBox(height: 8),
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              value: _consent,
              onChanged: (value) => setState(() => _consent = value ?? false),
              title: const Text(
                '确认此范围的关键词可以发送给所选公开来源',
                style: TextStyle(fontSize: 13),
              ),
              controlAffinity: ListTileControlAffinity.leading,
            ),
            if (_error != null)
              Text(
                _error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('取消'),
        ),
        FilledButton(onPressed: _submit, child: const Text('保存每日采样')),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Literature radar (workspace summary)
// ---------------------------------------------------------------------------

class _RadarSummaryTab extends StatelessWidget {
  const _RadarSummaryTab({required this.workspace});

  final Workspace workspace;

  @override
  Widget build(BuildContext context) {
    return ResourceView<List<dynamic>>(
      loadingLabel: '正在加载雷达概览…',
      load: () => _withSession(
        context,
        () async => jsonList(
          await AppScope.read(
            context,
          ).api.get('/workspaces/${workspace.id}/radar'),
        ),
      ),
      builder: (context, items, reload) {
        final theme = Theme.of(context);
        final rows = items.map(moduleMap).toList();
        return ListView(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '学术热点雷达',
              subtitle: rows.isEmpty ? null : '工作区最新的 ${rows.length} 个范围',
              actions: [
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            if (rows.isEmpty)
              const Panel(
                child: EmptyView(
                  message: '工作区还没有文献快照。可在项目页手动采样或启用每日采样。',
                  icon: Icons.radar_outlined,
                ),
              ),
            for (final item in rows) ...[
              Panel(
                title:
                    '${moduleText(item['project_name'], '未命名项目')} ·「${moduleText(moduleMap(item['scope'])['query'])}」',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${formatTime(dateOf(item['created_at']))} · 年份 '
                      '${moduleMap(item['scope'])['year_from'] ?? '不限'} 至 '
                      '${moduleMap(item['scope'])['year_to'] ?? '不限'} · 每源最多 '
                      '${moduleInt(moduleMap(item['scope'])['limit'], 20)} 条'
                      '${item['schedule'] == null ? '' : ' · 定时采样'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      _summarySources(item),
                      style: theme.textTheme.bodySmall,
                    ),
                    const SizedBox(height: 4),
                    Text(
                      !moduleBool(item['complete'])
                          ? '来源不完整，未比较'
                          : item['changes'] == null
                          ? '此范围的基线，暂无差异'
                          : '窗口新增 ${moduleInt(moduleMap(item['changes'])['added'])} · '
                                '移出 ${moduleInt(moduleMap(item['changes'])['removed'])}',
                      style: theme.textTheme.bodySmall,
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
            ],
          ],
        );
      },
    );
  }

  String _summarySources(Map<String, dynamic> item) {
    final scope = moduleMap(item['scope']);
    final reports = moduleMap(item['sources']);
    return jsonList(scope['sources'])
        .map((name) {
          final report = moduleMap(reports['$name']);
          final status = moduleText(report['status']) == 'ok' ? '成功' : '未成功';
          return '${_radarSourceLabels['$name'] ?? '$name'}：$status'
              '${moduleBool(report['cached']) ? '（缓存）' : ''}';
        })
        .join(' · ');
  }
}

// ---------------------------------------------------------------------------
// Daily report
// ---------------------------------------------------------------------------

class _DailyReportTab extends StatefulWidget {
  const _DailyReportTab({required this.workspace, required this.canRun});

  final Workspace workspace;
  final bool canRun;

  @override
  State<_DailyReportTab> createState() => _DailyReportTabState();
}

class _DailyReportTabState extends State<_DailyReportTab> {
  Map<String, dynamic>? _data;
  Object? _error;
  bool _busy = false;

  Future<void> _generate() async {
    if (!widget.canRun || _busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _data = null;
    });
    try {
      final payload = await AppScope.read(context).api.get(
        '/workspaces/${widget.workspace.id}/daily-report',
        timeout: const Duration(minutes: 3),
      );
      if (!mounted) return;
      setState(() {
        _data = moduleMap(payload);
        _busy = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _busy = false);
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _busy = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = error;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final data = _data;
    final status = moduleText(data?['status']);
    final report = data?['report'] == null ? null : moduleMap(data!['report']);
    final sources = moduleListOfMaps(data?['sources']);
    final sourceById = {
      for (final source in sources) moduleText(source['id']): source,
    };
    final usage = report?['usage'] == null ? null : moduleMap(report!['usage']);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: 'AI 科研日报',
          subtitle: data == null ? null : '${moduleText(data['date'])}（UTC）',
          actions: [
            if (widget.canRun)
              FilledButton.icon(
                onPressed: _busy ? null : _generate,
                icon: _busy
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.auto_awesome, size: 18),
                label: Text(
                  _busy
                      ? '生成中…'
                      : data == null
                      ? '生成今日日报'
                      : '重新生成',
                ),
              ),
          ],
        ),
        if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(
              message: '项目已归档或当前角色没有运行模型的能力，无法生成日报。',
              icon: Icons.lock_outline,
            ),
          ),
        const Padding(
          padding: EdgeInsets.only(bottom: 12),
          child: ModuleNotice(
            message:
                '生成时，当天的项目事件摘要（类型、项目名、对象标题、操作者、时间）会发送给配置的模型服务。'
                '内容由模型生成，请对照来源核对。',
            icon: Icons.privacy_tip_outlined,
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: ErrorView(
              error: _error!,
              onRetry: widget.canRun ? _generate : null,
            ),
          ),
        if (data != null && status == 'empty')
          const Panel(
            child: EmptyView(
              message: '今天没有活动，未生成日报。',
              icon: Icons.event_available_outlined,
            ),
          ),
        if (data != null && status == 'completed' && report != null) ...[
          Panel(
            title: '${moduleText(data['date'])}（UTC）',
            subtitle: '生成于 ${formatTime(dateOf(data['generated_at']))}',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (moduleBool(data['truncated']))
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Text(
                      '当天事件超过 200 条，只使用并列出前 200 条。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                Text(
                  moduleText(report['summary'], '模型没有生成摘要。'),
                  style: theme.textTheme.bodyMedium,
                ),
                for (final section in moduleListOfMaps(report['sections'])) ...[
                  const SizedBox(height: 12),
                  Text(
                    moduleText(section['heading']),
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  for (final item in moduleListOfMaps(section['items']))
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          SelectableText(moduleText(item['text'])),
                          if (jsonList(item['source_ids']).isNotEmpty)
                            Wrap(
                              spacing: 8,
                              children: [
                                for (final id in jsonList(item['source_ids']))
                                  if (sourceById['$id'] != null)
                                    Text(
                                      '[${moduleText(sourceById['$id']!['label'], '$id')}]',
                                      style: theme.textTheme.bodySmall
                                          ?.copyWith(
                                            color: theme.colorScheme.primary,
                                          ),
                                    ),
                              ],
                            ),
                        ],
                      ),
                    ),
                ],
                if (moduleInt(report['dropped_sources']) > 0 ||
                    moduleInt(report['dropped_items']) > 0)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      '模型另引用了 ${moduleInt(report['dropped_sources'])} 个不存在的来源，已丢弃；'
                      '${moduleInt(report['dropped_items'])} 条内容没有真实来源，未显示。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                const SizedBox(height: 8),
                Text(
                  '模型：${moduleText(report['model'], '—')}'
                  '${usage != null && usage['input_tokens'] != null ? ' · 输入 ${usage['input_tokens']} token' : ''}'
                  '${usage != null && usage['output_tokens'] != null ? ' · 输出 ${usage['output_tokens']} token' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          if (sources.isNotEmpty) ...[
            const SizedBox(height: 12),
            Panel(
              title: '来源事件',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final source in sources)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 4),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            moduleText(source['title']) == ''
                                ? moduleText(source['label'], '事件')
                                : '${moduleText(source['label'])} · ${moduleText(source['title'])}',
                            style: theme.textTheme.bodySmall,
                          ),
                          Text(
                            '${moduleText(source['project_name'], '未知项目')} · '
                            '${moduleText(source['actor_name'], '系统')} · '
                            '${formatTime(dateOf(source['created_at']))}',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
          ],
        ],
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Weekly report (project)
// ---------------------------------------------------------------------------

class _WeeklyReportTab extends StatefulWidget {
  const _WeeklyReportTab({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_WeeklyReportTab> createState() => _WeeklyReportTabState();
}

class _WeeklyReportTabState extends State<_WeeklyReportTab> {
  late DateTime _start;
  late DateTime _end;
  String _timezone = 'Asia/Shanghai';

  DateTime? _appliedStart;
  DateTime? _appliedEnd;
  String _appliedTimezone = 'Asia/Shanghai';
  bool _hasPeriod = false;

  Map<String, dynamic>? _latest;
  Map<String, dynamic>? _shown;
  Map<String, dynamic>? _preview;
  bool _loading = false;
  bool _notSaved = false;
  Object? _error;
  Object? _previewError;
  String? _formError;

  @override
  void initState() {
    super.initState();
    final today = _shanghaiToday();
    _start = today.subtract(const Duration(days: 6));
    _end = today;
  }

  String get _appliedQuery =>
      _dateQuery(_appliedStart!, _appliedEnd!, _appliedTimezone);

  Future<void> _applyPeriod() async {
    final start = DateTime.utc(_start.year, _start.month, _start.day);
    final end = DateTime.utc(_end.year, _end.month, _end.day);
    if (end.isBefore(start)) {
      setState(() => _formError = '结束日期不能早于起始日期');
      return;
    }
    if (end.difference(start).inDays > 6) {
      setState(() => _formError = '请选择 1 至 7 个连续自然日');
      return;
    }
    setState(() {
      _formError = null;
      _appliedStart = _start;
      _appliedEnd = _end;
      _appliedTimezone = _timezone;
      _hasPeriod = true;
      _latest = null;
      _shown = null;
      _preview = null;
      _previewError = null;
      _notSaved = false;
      _error = null;
    });
    await _load();
  }

  Future<void> _load({int? version}) async {
    if (!_hasPeriod) return;
    final start = _appliedStart!;
    final end = _appliedEnd!;
    final timezone = _appliedTimezone;
    setState(() {
      _loading = true;
      _error = null;
      _notSaved = false;
    });
    try {
      var path =
          '/projects/${widget.project.id}/weekly-report?'
          '${_dateQuery(start, end, timezone)}';
      if (version != null) path += '&version=$version';
      final payload = await AppScope.read(context).api.get(path);
      if (!mounted) return;
      final report = moduleMap(payload);
      setState(() {
        _loading = false;
        if (version == null) {
          _latest = report;
          _shown = report;
        } else {
          _shown = report;
        }
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        setState(() => _loading = false);
        await AppScope.read(context).expireSession();
        return;
      }
      if (version == null &&
          error.status == 404 &&
          error.code == 'weekly_report_not_saved') {
        setState(() {
          _loading = false;
          _latest = null;
          _shown = null;
          _notSaved = true;
        });
        return;
      }
      setState(() {
        _loading = false;
        _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _previewEvents() async {
    if (!widget.canWrite || !_hasPeriod) return;
    setState(() => _previewError = null);
    try {
      final payload = await AppScope.read(context).api.get(
        '/projects/${widget.project.id}/weekly-report/preview?$_appliedQuery',
      );
      if (!mounted) return;
      setState(() {
        _preview = moduleMap(moduleMap(payload)['snapshot']);
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _previewError = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _previewError = error);
    }
  }

  Future<void> _download() async {
    final report = _shown;
    if (report == null) return;
    final version = optionalInt(report['version']);
    try {
      var path =
          '/projects/${widget.project.id}/weekly-report/file?$_appliedQuery';
      if (version != null) path += '&version=$version';
      final bytes = await AppScope.read(context).api.fetchBytes(path);
      if (!mounted) return;
      final text = utf8.decode(bytes.bytes, allowMalformed: true);
      await showDialog<void>(
        context: context,
        builder: (context) => AlertDialog(
          title: Text('周报第 ${version ?? '?'} 版文件'),
          content: SizedBox(
            width: double.maxFinite,
            height: 420,
            child: SingleChildScrollView(
              child: SelectableText(
                text,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('关闭'),
            ),
          ],
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }

  Future<void> _edit() async {
    final latest = _latest;
    final saved = await showDialog<Map<String, dynamic>>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _WeeklyEditorDialog(
        api: AppScope.read(context).api,
        projectId: widget.project.id,
        query: _appliedQuery,
        initial: latest,
      ),
    );
    if (saved == null || !mounted) return;
    setState(() {
      _latest = saved;
      _shown = saved;
      _notSaved = false;
      _preview = null;
      _previewError = null;
      _error = null;
    });
    showSuccessSnack(context, '周报已保存为新版本');
  }

  Future<void> _openHistory() async {
    final latestVersion = optionalInt(_latest?['version']);
    if (latestVersion == null || latestVersion < 1) return;
    final controller = TextEditingController();
    final version = await showDialog<int>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('打开历史周报'),
        content: TextField(
          controller: controller,
          keyboardType: TextInputType.number,
          autofocus: true,
          decoration: InputDecoration(
            labelText: '版号（1–$latestVersion）',
            border: const OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () {
              final value = int.tryParse(controller.text.trim());
              if (value == null || value < 1 || value > latestVersion) return;
              Navigator.pop(dialogContext, value);
            },
            child: const Text('打开'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (version == null || !mounted) return;
    await _load(version: version);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final shown = _shown;
    final shownPeriod = shown == null ? null : moduleMap(shown['period']);
    final latestVersion = optionalInt(_latest?['version']);
    final isHistorical =
        shown != null &&
        moduleInt(shown['version']) != moduleInt(_latest?['version']);
    final canEdit = widget.canWrite && _latest != null && !isHistorical;

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '项目周报',
          subtitle: '周报从显式事件快照派生；保存会生成新版本。',
          actions: [
            if (_hasPeriod)
              IconButton(
                tooltip: '刷新已保存版',
                onPressed: _loading ? null : () => _load(),
                icon: const Icon(Icons.refresh),
              ),
          ],
        ),
        Panel(
          title: '选择周报范围',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: InkWell(
                      onTap: () => _pickDate(start: true),
                      borderRadius: BorderRadius.circular(4),
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '起始日期',
                          border: OutlineInputBorder(),
                          suffixIcon: Icon(Icons.event_outlined),
                        ),
                        child: Text(DateFormat('yyyy-MM-dd').format(_start)),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: InkWell(
                      onTap: () => _pickDate(start: false),
                      borderRadius: BorderRadius.circular(4),
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '结束日期',
                          border: OutlineInputBorder(),
                          suffixIcon: Icon(Icons.event_outlined),
                        ),
                        child: Text(DateFormat('yyyy-MM-dd').format(_end)),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              InputDecorator(
                decoration: const InputDecoration(
                  labelText: '日期时区',
                  border: OutlineInputBorder(),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<String>(
                    isExpanded: true,
                    value: _timezone,
                    onChanged: (value) =>
                        setState(() => _timezone = value ?? 'Asia/Shanghai'),
                    items: const [
                      DropdownMenuItem(
                        value: 'Asia/Shanghai',
                        child: Text('北京时间'),
                      ),
                      DropdownMenuItem(value: 'UTC', child: Text('UTC')),
                    ],
                  ),
                ),
              ),
              if (_formError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    _formError!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _loading ? null : _applyPeriod,
                  icon: const Icon(Icons.search_outlined, size: 18),
                  label: const Text('加载周报范围'),
                ),
              ),
            ],
          ),
        ),
        if (!_hasPeriod)
          const Padding(
            padding: EdgeInsets.only(top: 12),
            child: Panel(child: Text('请选择 1 至 7 个连续自然日，然后加载周报。')),
          ),
        if (_hasPeriod) ...[
          const SizedBox(height: 12),
          if (_loading) const LoadingView(label: '正在加载周报…'),
          if (_error != null && !_loading)
            ErrorView(error: _error!, onRetry: _load),
          if (!_loading && _error == null) ...[
            if (_notSaved || shown == null)
              Panel(
                title: '该范围还没有已保存的周报。',
                child: Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (widget.canWrite)
                      FilledButton.icon(
                        onPressed: _edit,
                        icon: const Icon(Icons.edit_outlined, size: 18),
                        label: const Text('新建周报'),
                      ),
                    if (widget.canWrite)
                      OutlinedButton.icon(
                        onPressed: _previewEvents,
                        icon: const Icon(Icons.visibility_outlined, size: 18),
                        label: const Text('预览实时事件'),
                      ),
                  ],
                ),
              ),
            if (shown != null) ...[
              Panel(
                title: '周报第 ${moduleInt(shown['version'])} 版',
                subtitle: shownPeriod == null
                    ? null
                    : '${moduleText(shownPeriod['start'])} 至 '
                          '${moduleText(shownPeriod['end'])}'
                          '（${moduleText(shownPeriod['timezone'])}，含首尾）',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        OutlinedButton.icon(
                          onPressed: _download,
                          icon: const Icon(
                            Icons.description_outlined,
                            size: 18,
                          ),
                          label: const Text('查看周报文件'),
                        ),
                        if (canEdit)
                          FilledButton.icon(
                            onPressed: _edit,
                            icon: const Icon(Icons.edit_outlined, size: 18),
                            label: const Text('编辑当前周报'),
                          ),
                        if (canEdit)
                          OutlinedButton.icon(
                            onPressed: _previewEvents,
                            icon: const Icon(
                              Icons.visibility_outlined,
                              size: 18,
                            ),
                            label: const Text('预览实时事件'),
                          ),
                        if (isHistorical)
                          OutlinedButton.icon(
                            onPressed: () => setState(() => _shown = _latest),
                            icon: const Icon(
                              Icons.history_toggle_off,
                              size: 18,
                            ),
                            label: const Text('返回当前版'),
                          ),
                        if (latestVersion != null && latestVersion > 1)
                          OutlinedButton.icon(
                            onPressed: _openHistory,
                            icon: const Icon(Icons.history, size: 18),
                            label: const Text('打开历史周报'),
                          ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    _snapshotView(theme, shown),
                    const SizedBox(height: 12),
                    for (final key in _weeklySectionKeys) ...[
                      Text(
                        _weeklySectionLabels[key] ?? key,
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        moduleText(moduleMap(shown['sections'])[key], '未填写'),
                        style: theme.textTheme.bodyMedium,
                      ),
                      const SizedBox(height: 8),
                    ],
                  ],
                ),
              ),
            ],
            if (_preview != null) ...[
              const SizedBox(height: 12),
              Panel(title: '实时预览（未保存）', child: _snapshotView(theme, _preview!)),
            ],
            if (_previewError != null)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: ErrorView(
                  error: _previewError!,
                  onRetry: _previewEvents,
                ),
              ),
          ],
        ],
      ],
    );
  }

  Future<void> _pickDate({required bool start}) async {
    final initial = start ? _start : _end;
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: DateTime(1970),
      lastDate: DateTime(2099, 12, 31),
    );
    if (picked == null || !mounted) return;
    setState(() {
      if (start) {
        _start = picked;
      } else {
        _end = picked;
      }
    });
  }

  Widget _snapshotView(ThemeData theme, Map<String, dynamic> snapshot) {
    final sources = moduleListOfMaps(snapshot['sources']);
    final counts = moduleMap(snapshot['counts']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text('纳入 ${sources.length} 条系统事件。', style: theme.textTheme.bodySmall),
        if (moduleBool(snapshot['truncated']))
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(
              '来源列表已截断，以下计数不是区间总量。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.error,
              ),
            ),
          ),
        if (counts.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Wrap(
              spacing: 10,
              runSpacing: 4,
              children: [
                for (final entry in counts.entries)
                  Text(
                    '${_weeklyEventLabels[entry.key] ?? entry.key}：${entry.value}',
                    style: theme.textTheme.bodySmall,
                  ),
              ],
            ),
          ),
        if (sources.isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              '该范围未发现符合条件的项目事件。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          )
        else
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final source in sources)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 2),
                    child: Text(
                      '${formatTime(dateOf(source['created_at']))} · '
                      '${_weeklyEventLabels[moduleText(source['event_type'])] ?? moduleText(source['event_type'])}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
              ],
            ),
          ),
      ],
    );
  }
}

class _WeeklyEditorDialog extends StatefulWidget {
  const _WeeklyEditorDialog({
    required this.api,
    required this.projectId,
    required this.query,
    required this.initial,
  });

  final ApiClient api;
  final String projectId;
  final String query;
  final Map<String, dynamic>? initial;

  @override
  State<_WeeklyEditorDialog> createState() => _WeeklyEditorDialogState();
}

class _WeeklyEditorDialogState extends State<_WeeklyEditorDialog> {
  final Map<String, TextEditingController> _controllers = {};
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final sections = widget.initial == null
        ? const <String, dynamic>{}
        : moduleMap(widget.initial!['sections']);
    for (final key in _weeklySectionKeys) {
      _controllers[key] = TextEditingController(
        text: moduleText(sections[key]),
      );
    }
  }

  @override
  void dispose() {
    for (final controller in _controllers.values) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _submit() async {
    final values = <String, String>{};
    for (final key in _weeklySectionKeys) {
      final value = _controllers[key]!.text.trim();
      if (value.length > 2000) {
        setState(() => _error = '${_weeklySectionLabels[key]}最多 2000 个字符');
        return;
      }
      values[key] = value;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final payload = await widget.api
          .put('/projects/${widget.projectId}/weekly-report?${widget.query}', {
            ...values,
            'expected_version': widget.initial == null
                ? 0
                : moduleInt(widget.initial!['version']),
          });
      if (!mounted) return;
      Navigator.pop(context, moduleMap(payload));
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        if (mounted) Navigator.pop(context);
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
        _error = '$error';
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: Text(widget.initial == null ? '新建周报' : '编辑周报'),
      content: SizedBox(
        width: double.maxFinite,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text('保存为新版本，并重新采样该日期范围的项目事件。'),
              for (final key in _weeklySectionKeys) ...[
                const SizedBox(height: 8),
                TextField(
                  controller: _controllers[key],
                  enabled: !_saving,
                  maxLength: 2000,
                  maxLines: 5,
                  minLines: 2,
                  decoration: InputDecoration(
                    labelText: _weeklySectionLabels[key],
                    border: const OutlineInputBorder(),
                  ),
                ),
              ],
              if (_error != null)
                Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
              if (_error != null && _error!.contains('刷新'))
                const Padding(
                  padding: EdgeInsets.only(top: 4),
                  child: Text('已有人保存新版本。请复制未保存内容，再关闭编辑并刷新。'),
                ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context),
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
              : const Text('保存周报新版本'),
        ),
      ],
    );
  }
}
