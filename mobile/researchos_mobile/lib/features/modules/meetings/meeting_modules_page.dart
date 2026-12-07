import 'dart:async';
import 'dart:math';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:record/record.dart';
import 'package:speech_to_text/speech_to_text.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Full-replication screens for the Web meeting components:
/// MeetingIntelligence, MeetingRecordingPanel, MeetingPptImport and the
/// browser SpeechControls fallback.
///
/// Every value comes from a real /api/v1 response. The recording panel never
/// fabricates audio: it exposes the real consent/session/chunk/transcript APIs,
/// captures PCM from the device microphone in five-second WAV chunks, and also
/// accepts manually picked audio files. The virtual advisor uses the device
/// SpeechRecognizer for voice input and device TTS for reading answers, matching
/// the Web SpeechRecognition/SpeechSynthesis fallbacks.
class MeetingModulesPage extends StatefulWidget {
  const MeetingModulesPage({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<MeetingModulesPage> createState() => _MeetingModulesPageState();
}

class _MeetingBundle {
  const _MeetingBundle({required this.meetings, required this.members});

  final List<Map<String, dynamic>> meetings;
  final List<Map<String, dynamic>> members;
}

class _MeetingModulesPageState extends State<MeetingModulesPage> {
  Future<_MeetingBundle>? _future;
  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    _future = _load();
  }

  Future<_MeetingBundle> _load() async {
    final api = AppScope.read(context).api;
    try {
      final meetings = moduleItems(
        await api.get(
          '/projects/${widget.project.id}/meetings?limit=200&offset=0',
        ),
      );
      final members = moduleItems(
        await api.get('/workspaces/${widget.workspace.id}/members'),
      );
      return _MeetingBundle(meetings: meetings, members: members);
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      rethrow;
    }
  }

  void _retry() {
    setState(() => _future = _load());
  }

  @override
  Widget build(BuildContext context) {
    final writable = widget.canWrite && widget.project.active;
    final canModel = writable && widget.workspace.canRun;
    return FutureBuilder<_MeetingBundle>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return Scaffold(
            appBar: AppBar(title: const Text('组会智能')),
            body: const LoadingView(label: '正在加载组会与成员…'),
          );
        }
        if (snapshot.hasError) {
          return Scaffold(
            appBar: AppBar(title: const Text('组会智能')),
            body: Padding(
              padding: const EdgeInsets.all(16),
              child: ErrorView(error: snapshot.error!, onRetry: _retry),
            ),
          );
        }
        final data = snapshot.data!;
        return ModuleGroupScaffold(
          title: '组会智能',
          subtitle: widget.project.name,
          tabs: [
            ModuleTab(
              label: '智能提炼',
              child: _IntelligenceTab(
                project: widget.project,
                meetings: data.meetings,
                members: data.members,
                writable: writable,
                canModel: canModel,
              ),
            ),
            ModuleTab(
              label: '录音与转写',
              child: _RecordingTab(
                project: widget.project,
                meetings: data.meetings,
                writable: writable,
                canModel: canModel,
              ),
            ),
            ModuleTab(
              label: '纪要与导师',
              child: _MinutesAdvisorTab(
                project: widget.project,
                meetings: data.meetings,
                writable: writable,
                canModel: canModel,
              ),
            ),
            ModuleTab(
              label: 'PPT 导入',
              child: _PptImportTab(
                project: widget.project,
                meetings: data.meetings,
                writable: writable,
                canModel: canModel,
              ),
            ),
          ],
        );
      },
    );
  }
}

// ---------------------------------------------------------------------------
// Shared bits
// ---------------------------------------------------------------------------

String _meetingLabel(Map<String, dynamic> meeting) {
  final title = moduleText(meeting['title'], '未命名组会');
  final starts = moduleDate(meeting['starts_at']);
  return starts == null ? title : '$title · ${formatTime(starts)}';
}

String _defaultMeetingId(List<Map<String, dynamic>> meetings) {
  for (final meeting in meetings) {
    if (meeting['cancelled_at'] == null) {
      final id = moduleText(meeting['id']);
      if (id.isNotEmpty) return id;
    }
  }
  if (meetings.isEmpty) return '';
  return moduleText(meetings.first['id']);
}

String _clock(int? milliseconds) {
  final total = ((milliseconds ?? 0) ~/ 1000).clamp(0, 86400);
  final minutes = (total ~/ 60).toString().padLeft(2, '0');
  final seconds = (total % 60).toString().padLeft(2, '0');
  return '$minutes:$seconds';
}

String _sourceLabel(String source) => switch (source) {
  'asr' => '服务器 ASR',
  'browser_speech' => '浏览器语音识别（回退）',
  'manual' => '人工录入',
  _ => source,
};

Widget _dropdownField<T>({
  required String label,
  required T value,
  required List<DropdownMenuItem<T>> items,
  required ValueChanged<T?>? onChanged,
  bool enabled = true,
}) {
  return InputDecorator(
    decoration: InputDecoration(
      labelText: label,
      border: const OutlineInputBorder(),
      isDense: true,
    ),
    child: DropdownButtonHideUnderline(
      child: DropdownButton<T>(
        value: value,
        isExpanded: true,
        items: items,
        onChanged: enabled ? onChanged : null,
      ),
    ),
  );
}

Widget _warningsWidget(dynamic raw) {
  final warnings = [
    for (final item in jsonList(raw))
      if (item.toString().trim().isNotEmpty) item.toString(),
  ];
  if (warnings.isEmpty) return const SizedBox.shrink();
  return ModuleNotice(
    message: warnings.join('\n'),
    icon: Icons.warning_amber_outlined,
  );
}

class _MeetingPicker extends StatelessWidget {
  const _MeetingPicker({
    required this.value,
    required this.meetings,
    required this.onChanged,
    this.enabled = true,
  });

  final String value;
  final List<Map<String, dynamic>> meetings;
  final ValueChanged<String?> onChanged;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    return _dropdownField<String>(
      label: '选择组会',
      value: value,
      enabled: enabled,
      items: [
        const DropdownMenuItem(value: '', child: Text('请选择一场组会')),
        for (final meeting in meetings)
          DropdownMenuItem(
            value: moduleText(meeting['id']),
            child: Text(
              _meetingLabel(meeting),
              overflow: TextOverflow.ellipsis,
            ),
          ),
      ],
      onChanged: onChanged,
    );
  }
}

// ---------------------------------------------------------------------------
// Meeting intelligence: proposals and answer diagnosis
// ---------------------------------------------------------------------------

class _IntelligenceTab extends StatefulWidget {
  const _IntelligenceTab({
    required this.project,
    required this.meetings,
    required this.members,
    required this.writable,
    required this.canModel,
  });

  final Project project;
  final List<Map<String, dynamic>> meetings;
  final List<Map<String, dynamic>> members;
  final bool writable;
  final bool canModel;

  @override
  State<_IntelligenceTab> createState() => _IntelligenceTabState();
}

class _IntelligenceTabState extends State<_IntelligenceTab> {
  static const _transcriptMax = 40000;
  static const _kindOrder = [
    'advisor_suggestion',
    'experiment_task',
    'research_decision',
    'open_question',
  ];
  static const _kindLabels = {
    'advisor_suggestion': '导师建议',
    'experiment_task': '实验任务',
    'research_decision': '研究决策',
    'open_question': '待解决问题',
  };
  static const _dimensionOrder = [
    'completeness',
    'weak_argument',
    'missing_comparison',
    'suggested_experiment',
    'clarity',
  ];
  static const _dimensionLabels = {
    'completeness': '回答完整性',
    'weak_argument': '论证薄弱点',
    'missing_comparison': '缺失对照/证据',
    'suggested_experiment': '建议补充实验',
    'clarity': '表达清晰度',
  };

  final _transcript = TextEditingController();
  final Set<String> _applied = {};
  String _meetingId = '';
  Map<String, dynamic>? _extraction;
  Map<String, dynamic>? _diagnosis;
  Object? _extractError;
  Object? _diagnoseError;
  bool _extracting = false;
  bool _diagnosing = false;

  @override
  void initState() {
    super.initState();
    _meetingId = _defaultMeetingId(widget.meetings);
  }

  @override
  void dispose() {
    _transcript.dispose();
    super.dispose();
  }

  bool get _ready => _meetingId.isNotEmpty && _transcript.text.trim().isNotEmpty;

  void _resetAtMeeting(String? id) {
    if (id == null) return;
    setState(() {
      _meetingId = id;
      _extraction = null;
      _diagnosis = null;
      _extractError = null;
      _diagnoseError = null;
      _applied.clear();
    });
  }

  Future<void> _extract() async {
    if (!widget.canModel || !_ready || _extracting) return;
    final transcript = _transcript.text.trim();
    if (transcript.length > _transcriptMax) {
      _snack('组会记录不能超过 $_transcriptMax 字');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _extracting = true;
      _extractError = null;
    });
    try {
      final result = moduleMap(
        await api.post(
          '/projects/${widget.project.id}/meetings/$_meetingId/extract',
          body: {'transcript': transcript},
        ),
      );
      if (!mounted) return;
      setState(() {
        _extraction = result;
        _applied.clear();
        _extracting = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _extraction = null;
        _extractError = error;
        _extracting = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _extraction = null;
        _extractError = error;
        _extracting = false;
      });
    }
  }

  Future<void> _diagnose() async {
    if (!widget.canModel || !_ready || _diagnosing) return;
    final transcript = _transcript.text.trim();
    if (transcript.length > _transcriptMax) {
      _snack('问答文本不能超过 $_transcriptMax 字');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _diagnosing = true;
      _diagnoseError = null;
    });
    try {
      final result = moduleMap(
        await api.post(
          '/projects/${widget.project.id}/meetings/$_meetingId/diagnose',
          body: {'transcript': transcript},
        ),
      );
      if (!mounted) return;
      setState(() {
        _diagnosis = result;
        _diagnosing = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _diagnosis = null;
        _diagnoseError = error;
        _diagnosing = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _diagnosis = null;
        _diagnoseError = error;
        _diagnosing = false;
      });
    }
  }

  void _snack(String message) {
    if (!mounted) return;
    showErrorSnack(context, message);
  }

  void _markApplied(String proposalId) {
    if (!mounted) return;
    setState(() => _applied.add(proposalId));
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (widget.meetings.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '还没有登记组会。请先在组会列表登记一场组会，再运行智能提炼。',
              icon: Icons.event_busy_outlined,
            ),
          ),
        ],
      );
    }
    final results = <Widget>[];
    if (!widget.writable) {
      results.add(
        ModuleNotice(
          message: widget.project.archived
              ? '项目已归档：可以查看分析结果，但不能创建任务或决策。'
              : '当前角色为只读，不能创建任务或决策。',
        ),
      );
    } else if (!widget.canModel) {
      results.add(const ModuleNotice(
        message: '运行 AI 提炼/诊断需要工作区的运行权限；你仍可以查看已有结果与提议。',
      ));
    }
    if (_extractError != null) {
      results.add(ErrorView(error: _extractError!));
    }
    if (_extraction != null) {
      results.add(_buildExtraction(theme));
    }
    if (_diagnoseError != null) {
      results.add(ErrorView(error: _diagnoseError!));
    }
    if (_diagnosis != null) {
      results.add(_buildDiagnosis(theme));
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Panel(
          title: '组会智能提炼与回答诊断',
          subtitle:
              '粘贴组会记录或问答文本，让服务端模型提炼提议，或按固定 rubric 做自查。'
              '分析本身不写入任务或决策；提议需要逐条确认后才会通过任务/决策接口创建。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _MeetingPicker(
                value: _meetingId,
                meetings: widget.meetings,
                enabled: !_extracting && !_diagnosing,
                onChanged: _resetAtMeeting,
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _transcript,
                maxLength: _transcriptMax,
                minLines: 5,
                maxLines: 10,
                enabled: widget.canModel && !_extracting && !_diagnosing,
                decoration: const InputDecoration(
                  labelText: '组会记录 / 问答文本',
                  hintText: '粘贴组会记录，或按“问：… 答：…”粘贴问答文本。',
                  border: OutlineInputBorder(),
                  alignLabelWithHint: true,
                ),
                onChanged: (_) => setState(() {}),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  FilledButton.icon(
                    onPressed: widget.canModel && _ready && !_extracting
                        ? _extract
                        : null,
                    icon: const Icon(Icons.auto_awesome_outlined),
                    label: Text(_extracting ? '提炼中…' : '提炼提议'),
                  ),
                  OutlinedButton.icon(
                    onPressed: widget.canModel && _ready && !_diagnosing
                        ? _diagnose
                        : null,
                    icon: const Icon(Icons.fact_check_outlined),
                    label: Text(_diagnosing ? '诊断中…' : '生成回答诊断'),
                  ),
                ],
              ),
            ],
          ),
        ),
        ...results,
      ],
    );
  }

  Widget _buildExtraction(ThemeData theme) {
    final extraction = _extraction!;
    final items = moduleListOfMaps(extraction['items']);
    final groups = <Widget>[];
    for (final kind in _kindOrder) {
      final entries = items
          .where((item) => moduleText(item['kind']) == kind)
          .toList();
      if (entries.isEmpty) continue;
      groups.add(
        Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Text(
            _kindLabels[kind] ?? kind,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
      );
      for (final proposal in entries) {
        groups.add(_proposalCard(theme, kind, proposal));
      }
    }
    return Panel(
      title: '提炼结果',
      subtitle:
          '模型 ${moduleText(extraction['model'], '—')} · 提示 v${moduleInt(extraction['prompt_version'])}'
          ' · 生成于 ${formatTime(moduleDate(extraction['generated_at']))}',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _warningsWidget(extraction['warnings']),
          if (items.isEmpty)
            const EmptyView(message: '没有找到带原文引用的提议，可以换一段记录再试。')
          else
            ...groups,
          if (moduleInt(extraction['dropped_unsupported']) > 0 ||
              moduleInt(extraction['dropped_owner']) > 0 ||
              moduleInt(extraction['dropped_due']) > 0 ||
              moduleInt(extraction['dropped_overflow']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '服务端丢弃：无原文支持 ${moduleInt(extraction['dropped_unsupported'])}、'
                '负责人无法核对 ${moduleInt(extraction['dropped_owner'])}、'
                '期限无法核对 ${moduleInt(extraction['dropped_due'])}、'
                '超出上限 ${moduleInt(extraction['dropped_overflow'])}。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _proposalCard(
    ThemeData theme,
    String kind,
    Map<String, dynamic> proposal,
  ) {
    final proposalId = moduleText(proposal['proposal_id']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Align(
            alignment: Alignment.centerLeft,
            child: StatusBadge(
              label: _kindLabels[kind] ?? kind,
              tone: BadgeTone.info,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            moduleText(proposal['text'], '（无文本）'),
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            '原文：${moduleText(proposal['quote'])}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (kind == 'experiment_task') ...[
            const SizedBox(height: 4),
            Text(
              '负责人：${moduleText(proposal['owner'], '需确认')} · '
              '期限：${moduleText(proposal['due'], '需确认')}'
              '${moduleBool(proposal['needs_confirmation']) ? '（需确认后才能创建）' : ''}',
              style: theme.textTheme.bodySmall,
            ),
            if (widget.writable && proposalId.isNotEmpty)
              _TaskApplyForm(
                key: ValueKey('task-$proposalId'),
                projectId: widget.project.id,
                proposal: proposal,
                members: widget.members,
                applied: _applied.contains(proposalId),
                onApplied: () => _markApplied(proposalId),
              ),
          ],
          if (kind == 'research_decision' && widget.writable &&
              proposalId.isNotEmpty)
            _DecisionApplyForm(
              key: ValueKey('decision-$proposalId'),
              projectId: widget.project.id,
              proposal: proposal,
              applied: _applied.contains(proposalId),
              onApplied: () => _markApplied(proposalId),
            ),
        ],
      ),
    );
  }

  Widget _buildDiagnosis(ThemeData theme) {
    final diagnosis = _diagnosis!;
    final findings = moduleListOfMaps(diagnosis['findings']);
    final groups = <Widget>[];
    for (final dimension in _dimensionOrder) {
      final entries = findings
          .where((item) => moduleText(item['dimension']) == dimension)
          .toList();
      groups.add(
        Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Text(
            '${_dimensionLabels[dimension] ?? dimension} · ${entries.length}',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
      );
      if (entries.isEmpty) {
        groups.add(
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              '这一维度没有可核对的问题。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        );
        continue;
      }
      for (final finding in entries) {
        final severity = moduleText(finding['severity'], 'low');
        final (tone, label) = switch (severity) {
          'high' => (BadgeTone.danger, '严重'),
          'medium' => (BadgeTone.warning, '中等'),
          _ => (BadgeTone.neutral, '轻微'),
        };
        final experimentIds = [
          for (final id in jsonList(finding['experiment_ids'])) id.toString(),
        ];
        final datasetIds = [
          for (final id in jsonList(finding['dataset_ids'])) id.toString(),
        ];
        groups.add(
          Container(
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerLow,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Align(
                  alignment: Alignment.centerLeft,
                  child: StatusBadge(label: label, tone: tone),
                ),
                const SizedBox(height: 6),
                Text(moduleText(finding['rationale'], '（无说明）')),
                const SizedBox(height: 4),
                Text(
                  '原文：${moduleText(finding['quote'])}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                if (moduleText(finding['suggestion']).isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text('建议：${moduleText(finding['suggestion'])}'),
                  ),
                if (experimentIds.isNotEmpty || datasetIds.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      [
                        if (experimentIds.isNotEmpty)
                          '实验：${experimentIds.join('、')}',
                        if (datasetIds.isNotEmpty)
                          '数据集：${datasetIds.join('、')}',
                      ].join(' '),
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
    }
    return Panel(
      title: '回答诊断',
      subtitle:
          'rubric ${moduleText(diagnosis['rubric_version'], '—')} · '
          '提示 v${moduleInt(diagnosis['prompt_version'])} · '
          '模型 ${moduleText(diagnosis['model'], '—')} · '
          '生成于 ${formatTime(moduleDate(diagnosis['generated_at']))}',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ModuleNotice(
            message: moduleText(
              diagnosis['disclaimer'],
              '本诊断由 AI 模拟生成，不代表真实导师或评审人的评价。',
            ),
            icon: Icons.info_outline,
          ),
          const SizedBox(height: 8),
          _warningsWidget(diagnosis['warnings']),
          if (findings.isEmpty)
            const EmptyView(message: '没有找到带原文证据的问题，可以换一段问答再试。')
          else
            ...groups,
          if (moduleInt(diagnosis['dropped_unsupported']) > 0 ||
              moduleInt(diagnosis['dropped_references']) > 0 ||
              moduleInt(diagnosis['dropped_overflow']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '服务端丢弃：无原文支持 ${moduleInt(diagnosis['dropped_unsupported'])}、'
                '引用无法核对 ${moduleInt(diagnosis['dropped_references'])}、'
                '超出上限 ${moduleInt(diagnosis['dropped_overflow'])}。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _TaskApplyForm extends StatefulWidget {
  const _TaskApplyForm({
    super.key,
    required this.projectId,
    required this.proposal,
    required this.members,
    required this.applied,
    required this.onApplied,
  });

  final String projectId;
  final Map<String, dynamic> proposal;
  final List<Map<String, dynamic>> members;
  final bool applied;
  final VoidCallback onApplied;

  @override
  State<_TaskApplyForm> createState() => _TaskApplyFormState();
}

class _TaskApplyFormState extends State<_TaskApplyForm> {
  late final TextEditingController _title;
  String _assignee = '';
  DateTime? _due;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    final text = moduleText(widget.proposal['text']);
    _title = TextEditingController(
      text: text.length > 200 ? text.substring(0, 200) : text,
    );
    final owner = moduleText(widget.proposal['owner']);
    if (owner.isNotEmpty) {
      for (final member in widget.members) {
        final name = moduleText(
          member['display_name'],
          moduleText(member['email']),
        );
        if (name.isNotEmpty &&
            (owner.contains(name) || name.contains(owner))) {
          _assignee = moduleText(member['user_id']);
          break;
        }
      }
    }
  }

  @override
  void dispose() {
    _title.dispose();
    super.dispose();
  }

  Future<void> _pickDue() async {
    final picked = await showDatePicker(
      context: context,
      initialDate: _due ?? DateTime.now(),
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (picked != null && mounted) setState(() => _due = picked);
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写任务标题');
      return;
    }
    if (title.length > 200) {
      setState(() => _error = '任务标题不能超过 200 字');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await api.post(
        '/projects/${widget.projectId}/tasks',
        body: {
          'title': title,
          'description': '组会记录原文：${moduleText(widget.proposal['quote'])}',
          'assignee_id': _assignee.isEmpty ? null : _assignee,
          'due_date': _due == null ? null : formatDay(_due),
          'origin': 'ai_draft',
        },
      );
      if (!mounted) return;
      setState(() => _busy = false);
      widget.onApplied();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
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
    if (widget.applied) {
      return const Padding(
        padding: EdgeInsets.only(top: 6),
        child: Text('已创建任务。'),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 8),
        TextField(
          controller: _title,
          maxLength: 200,
          enabled: !_busy,
          onChanged: (_) => setState(() {}),
          decoration: const InputDecoration(
            labelText: '任务标题',
            border: OutlineInputBorder(),
            isDense: true,
          ),
        ),
        const SizedBox(height: 8),
        _dropdownField<String>(
          label: '负责人（需确认）',
          value: _assignee,
          enabled: !_busy,
          items: [
            const DropdownMenuItem(value: '', child: Text('未指定')),
            for (final member in widget.members)
              DropdownMenuItem(
                value: moduleText(member['user_id']),
                child: Text(
                  moduleText(
                    member['display_name'],
                    moduleText(member['email']),
                  ),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
          ],
          onChanged: (value) => setState(() => _assignee = value ?? ''),
        ),
        const SizedBox(height: 8),
        InkWell(
          onTap: _busy ? null : _pickDue,
          child: InputDecorator(
            decoration: const InputDecoration(
              labelText: '期限（需确认）',
              border: OutlineInputBorder(),
              isDense: true,
              suffixIcon: Icon(Icons.event_outlined),
            ),
            child: Text(_due == null ? '未设置（需确认）' : formatDay(_due)),
          ),
        ),
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerLeft,
          child: FilledButton.icon(
            onPressed: _busy || _title.text.trim().isEmpty ? null : _submit,
            icon: const Icon(Icons.check),
            label: Text(_busy ? '创建中…' : '确认创建任务'),
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ErrorView(error: _error!),
          ),
      ],
    );
  }
}

class _DecisionApplyForm extends StatefulWidget {
  const _DecisionApplyForm({
    super.key,
    required this.projectId,
    required this.proposal,
    required this.applied,
    required this.onApplied,
  });

  final String projectId;
  final Map<String, dynamic> proposal;
  final bool applied;
  final VoidCallback onApplied;

  @override
  State<_DecisionApplyForm> createState() => _DecisionApplyFormState();
}

class _DecisionApplyFormState extends State<_DecisionApplyForm> {
  late final TextEditingController _title;
  bool _busy = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    final text = moduleText(widget.proposal['text']);
    _title = TextEditingController(
      text: text.length > 200 ? text.substring(0, 200) : text,
    );
  }

  @override
  void dispose() {
    _title.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写决策标题');
      return;
    }
    if (title.length > 200) {
      setState(() => _error = '决策标题不能超过 200 字');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await api.post(
        '/projects/${widget.projectId}/decisions',
        body: {
          'title': title,
          'decision': moduleText(widget.proposal['text']),
          'rationale': '组会记录原文：${moduleText(widget.proposal['quote'])}',
        },
      );
      if (!mounted) return;
      setState(() => _busy = false);
      widget.onApplied();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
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
    if (widget.applied) {
      return const Padding(
        padding: EdgeInsets.only(top: 6),
        child: Text('已创建研究决策。'),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 8),
        TextField(
          controller: _title,
          maxLength: 200,
          enabled: !_busy,
          onChanged: (_) => setState(() {}),
          decoration: const InputDecoration(
            labelText: '决策标题',
            border: OutlineInputBorder(),
            isDense: true,
          ),
        ),
        Align(
          alignment: Alignment.centerLeft,
          child: FilledButton.icon(
            onPressed: _busy || _title.text.trim().isEmpty ? null : _submit,
            icon: const Icon(Icons.check),
            label: Text(_busy ? '创建中…' : '确认创建决策'),
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ErrorView(error: _error!),
          ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Recording, transcript and speaker names
// ---------------------------------------------------------------------------

class _RecordingTab extends StatefulWidget {
  const _RecordingTab({
    required this.project,
    required this.meetings,
    required this.writable,
    required this.canModel,
  });

  final Project project;
  final List<Map<String, dynamic>> meetings;
  final bool writable;
  final bool canModel;

  @override
  State<_RecordingTab> createState() => _RecordingTabState();
}

class _RecordingTabState extends State<_RecordingTab> {
  static const _chunkLimit = 2 * 1024 * 1024;
  static const _speakerPattern = r'^speaker_[1-9][0-9]{0,2}$';

  final _startCtrl = TextEditingController(text: '0');
  final _endCtrl = TextEditingController(text: '5');
  final _speakerCtrl = TextEditingController(text: 'speaker_1');
  final _segmentCtrl = TextEditingController();
  final Map<String, String> _names = {};

  String _meetingId = '';
  Map<String, dynamic>? _status;
  Object? _statusError;
  Object? _transcriptError;
  Object? _actionError;
  List<Map<String, dynamic>> _segments = [];
  List<Map<String, dynamic>> _speakers = [];
  int _total = 0;
  int _nextOffset = 0;
  bool _hasMore = false;
  bool _loadingStatus = false;
  bool _loadingTranscript = false;
  bool _busy = false;
  String _note = '';

  final AudioRecorder _recorder = AudioRecorder();
  StreamSubscription<Uint8List>? _micSubscription;
  final BytesBuilder _micBuffer = BytesBuilder(copy: false);
  bool _micOn = false;
  bool _micBusy = false;
  String _micNote = '';
  Future<void> _micUploadChain = Future<void>.value();
  int _micSequence = 0;
  int _micChunks = 0;

  String get _base =>
      '/projects/${widget.project.id}/meetings/$_meetingId/recording';

  @override
  void initState() {
    super.initState();
    _meetingId = _defaultMeetingId(widget.meetings);
    if (_meetingId.isNotEmpty) {
      _loadingStatus = true;
      _loadingTranscript = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _refreshAll();
      });
    }
  }

  @override
  void dispose() {
    _micSubscription?.cancel();
    unawaited(_recorder.dispose());
    _startCtrl.dispose();
    _endCtrl.dispose();
    _speakerCtrl.dispose();
    _segmentCtrl.dispose();
    super.dispose();
  }

  Map<String, dynamic>? get _activeSession {
    final value = _status?['active_session'];
    final map = moduleMap(value);
    return map.isEmpty ? null : map;
  }

  Map<String, dynamic>? get _latestSession {
    final rows = moduleItems(_status?['sessions']);
    return rows.isEmpty ? null : rows.first;
  }

  Map<String, dynamic>? get _session => _activeSession ?? _latestSession;

  void _changeMeeting(String? id) {
    if (id == null || id == _meetingId) return;
    setState(() {
      _meetingId = id;
      _status = null;
      _statusError = null;
      _transcriptError = null;
      _actionError = null;
      _segments = [];
      _speakers = [];
      _names.clear();
      _total = 0;
      _nextOffset = 0;
      _hasMore = false;
      _note = '';
    });
    _refreshAll();
  }

  Future<void> _refreshAll() async {
    await Future.wait([_loadStatus(), _loadTranscript(reset: true)]);
  }

  Future<void> _loadStatus() async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) return;
    final api = AppScope.read(context).api;
    setState(() {
      _loadingStatus = true;
      _statusError = null;
    });
    try {
      final data = moduleMap(
        await api.get(
          '/projects/${widget.project.id}/meetings/$meetingId/recording',
        ),
      );
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _status = data;
        _statusError = null;
        _loadingStatus = false;
      });
    } on ApiException catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _statusError = error;
        _loadingStatus = false;
      });
    } catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _statusError = error;
        _loadingStatus = false;
      });
    }
  }

  Future<void> _loadTranscript({bool reset = false}) async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) return;
    final api = AppScope.read(context).api;
    final offset = reset ? 0 : _nextOffset;
    setState(() {
      _loadingTranscript = true;
      _transcriptError = null;
    });
    try {
      final data = moduleMap(
        await api.get(
          '/projects/${widget.project.id}/meetings/$meetingId/transcript'
          '?limit=500&offset=$offset',
        ),
      );
      if (!mounted || _meetingId != meetingId) return;
      final items = moduleItems(data);
      final speakers = moduleListOfMaps(data['speakers']);
      setState(() {
        if (reset) {
          _segments = items;
        } else {
          final seen = _segments.map((row) => moduleText(row['id'])).toSet();
          _segments = [
            ..._segments,
            ...items.where((row) => !seen.contains(moduleText(row['id']))),
          ];
        }
        _speakers = speakers;
        _total = moduleInt(data['total'], _segments.length);
        _hasMore = moduleBool(data['has_more']);
        _nextOffset =
            optionalInt(data['next_offset']) ?? (offset + items.length);
        _loadingTranscript = false;
        _transcriptError = null;
        for (final speaker in speakers) {
          final id = moduleText(speaker['speaker_id']);
          if (id.isEmpty) continue;
          _names.putIfAbsent(
            id,
            () => moduleText(speaker['display_name']),
          );
        }
      });
    } on ApiException catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _transcriptError = error;
        _loadingTranscript = false;
      });
    } catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _transcriptError = error;
        _loadingTranscript = false;
      });
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _grantConsent() async {
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post('$_base/consent', body: {'granted': true});
      if (!mounted) return;
      await _loadStatus();
    });
  }

  Future<void> _revokeConsent() async {
    final confirmed = await confirmAction(
      context,
      title: '撤销录音同意',
      message: '撤销同意后不能再开始新的录音；你已开始的录音会话会停止。继续？',
      confirmLabel: '撤销同意',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post('$_base/consent', body: {'granted': false});
      if (!mounted) return;
      await _loadStatus();
    });
  }

  Future<void> _startSession() async {
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post('$_base/sessions');
      if (!mounted) return;
      await _loadStatus();
    });
  }

  Future<void> _stopSession(Map<String, dynamic> active) async {
    final api = AppScope.read(context).api;
    if (_micOn) await _stopMic();
    await _run(() async {
      await api.post('$_base/sessions/${moduleText(active['id'])}/stop');
      if (!mounted) return;
      await _loadStatus();
    });
  }

  String _idempotencyKey() {
    final raw =
        '${DateTime.now().microsecondsSinceEpoch}-${Random().nextInt(1 << 32)}';
    return raw.replaceAll(RegExp(r'[^A-Za-z0-9_-]'), '').padRight(8, '0');
  }

  String? _audioContentType(PlatformFile file) {
    final ext = (file.extension ?? '').toLowerCase();
    return switch (ext) {
      'webm' => 'audio/webm',
      'ogg' || 'oga' => 'audio/ogg',
      'wav' => 'audio/wav',
      'mp4' || 'm4a' => 'audio/mp4',
      'mp3' || 'mpeg' || 'mpga' => 'audio/mpeg',
      'aac' => 'audio/aac',
      _ => null,
    };
  }

  Future<void> _uploadChunk() async {
    final active = _activeSession;
    if (active == null || !widget.writable) return;
    PlatformFile file;
    try {
      final picked = await FilePicker.pickFile(type: FileType.audio);
      if (picked == null) return;
      file = picked;
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
      return;
    }
    if (!mounted) return;
    final bytes = await file.readAsBytes();
    if (!mounted) return;
    if (bytes.length > _chunkLimit) {
      showErrorSnack(context, '分片不能超过 2 MiB（当前 ${formatBytes(bytes.length)}）');
      return;
    }
    final contentType = _audioContentType(file);
    if (contentType == null) {
      showErrorSnack(context, '不支持的音频格式：服务端只接受 webm/ogg/wav/mp4/mpeg/aac');
      return;
    }
    final sequence = moduleInt(active['next_sequence'], 1);
    final api = AppScope.read(context).api;
    await _run(() async {
      final result = moduleMap(
        await api.request(
          '$_base/sessions/${moduleText(active['id'])}/chunks'
          '?sequence=$sequence&idempotency_key=${_idempotencyKey()}',
          method: 'POST',
          bytes: bytes,
          contentType: contentType,
        ),
      );
      if (!mounted) return;
      setState(() {
        _note = moduleBool(result['duplicate'])
            ? '第 ${moduleInt(result['sequence'])} 段已存在（幂等重传）。'
            : '第 ${moduleInt(result['sequence'])} 段已上传；'
                  '断线后从第 ${moduleInt(result['next_sequence'])} 段继续。';
      });
      await _loadStatus();
    });
  }

  static const _micSampleRate = 16000;
  static const _micChunkBytes = _micSampleRate * 2 * 5;

  Uint8List _wavFromPcm(Uint8List pcm) {
    final header = ByteData(44);
    header.setUint32(0, 0x52494646, Endian.big); // RIFF
    header.setUint32(4, 36 + pcm.length, Endian.little);
    header.setUint32(8, 0x57415645, Endian.big); // WAVE
    header.setUint32(12, 0x666d7420, Endian.big); // fmt
    header.setUint32(16, 16, Endian.little);
    header.setUint16(20, 1, Endian.little);
    header.setUint16(22, 1, Endian.little);
    header.setUint32(24, _micSampleRate, Endian.little);
    header.setUint32(28, _micSampleRate * 2, Endian.little);
    header.setUint16(32, 2, Endian.little);
    header.setUint16(34, 16, Endian.little);
    header.setUint32(36, 0x64617461, Endian.big); // data
    header.setUint32(40, pcm.length, Endian.little);
    final bytes = BytesBuilder(copy: false)
      ..add(header.buffer.asUint8List())
      ..add(pcm);
    return bytes.takeBytes();
  }

  void _enqueueMicChunk(Uint8List pcm) {
    if (pcm.isEmpty) return;
    final sequence = _micSequence++;
    final wav = _wavFromPcm(pcm);
    _micUploadChain = _micUploadChain.then((_) async {
      if (!mounted) return;
      final active = _activeSession;
      if (active == null) return;
      final api = AppScope.read(context).api;
      try {
        await api.request(
          '$_base/sessions/${moduleText(active['id'])}/chunks'
          '?sequence=$sequence&idempotency_key=${_idempotencyKey()}',
          method: 'POST',
          bytes: wav,
          contentType: 'audio/wav',
        );
        _micChunks += 1;
        if (mounted) {
          setState(
            () => _micNote = '设备麦克风：已自动上传 $_micChunks 段。',
          );
        }
        await _loadStatus();
      } catch (error) {
        if (mounted) setState(() => _actionError = error);
      }
    });
  }

  void _onMicData(Uint8List chunk) {
    if (!_micOn) return;
    _micBuffer.add(chunk);
    if (_micBuffer.length >= _micChunkBytes) {
      _enqueueMicChunk(_micBuffer.takeBytes());
    }
  }

  Future<void> _startMic() async {
    final active = _activeSession;
    if (active == null || !widget.writable || _micBusy) return;
    setState(() {
      _micBusy = true;
      _micNote = '正在请求麦克风权限…';
      _actionError = null;
    });
    try {
      final granted = await _recorder.hasPermission();
      if (!mounted) return;
      if (!granted) {
        setState(() => _micNote = '麦克风权限被拒绝；可改用音频分片上传。');
        return;
      }
      final stream = await _recorder.startStream(
        const RecordConfig(
          encoder: AudioEncoder.pcm16bits,
          sampleRate: _micSampleRate,
          numChannels: 1,
          autoGain: true,
          echoCancel: true,
          noiseSuppress: true,
        ),
      );
      _micBuffer.clear();
      _micChunks = 0;
      _micSequence = moduleInt(active['next_sequence'], 1);
      _micSubscription = stream.listen(
        _onMicData,
        onError: (Object error) {
          if (!mounted) return;
          setState(() {
            _micOn = false;
            _micNote = '麦克风录音中断：$error';
          });
        },
      );
      if (!mounted) return;
      setState(() {
        _micOn = true;
        _micNote = '设备麦克风正在录音，每约 5 秒上传一段。';
      });
    } catch (error) {
      if (mounted) {
        setState(() => _micNote = '无法使用麦克风：$error');
      }
    } finally {
      if (mounted) setState(() => _micBusy = false);
    }
  }

  Future<void> _stopMic() async {
    if (!_micOn || _micBusy) return;
    setState(() {
      _micBusy = true;
      _micOn = false;
    });
    try {
      await _recorder.stop();
      await _micSubscription?.cancel();
      _micSubscription = null;
      if (_micBuffer.isNotEmpty) {
        _enqueueMicChunk(_micBuffer.takeBytes());
      }
      await _micUploadChain;
      if (!mounted) return;
      setState(() => _micNote = '设备麦克风已停止。');
    } catch (error) {
      if (mounted) {
        setState(() => _micNote = '停止录音失败：$error');
      }
    } finally {
      if (mounted) setState(() => _micBusy = false);
    }
  }

  Future<void> _toggleMic() =>
      _micOn ? _stopMic() : _startMic();

  Future<void> _transcribe(Map<String, dynamic> session) async {
    if (!widget.canModel) return;
    final api = AppScope.read(context).api;
    await _run(() async {
      final data = moduleMap(
        await api.post(
          '$_base/sessions/${moduleText(session['id'])}/transcribe',
        ),
      );
      if (!mounted) return;
      setState(() {
        _note = '转写完成：${moduleInt(data['persisted'])} 段，'
            '提供方 ${moduleText(data['provider'], '—')}。';
      });
      await _loadStatus();
      await _loadTranscript(reset: true);
    });
  }

  Future<void> _saveSpeaker(String speakerId, String name) async {
    final cleaned = name.trim();
    if (cleaned.isEmpty) {
      showErrorSnack(context, '请填写说话人姓名');
      return;
    }
    if (cleaned.length > 50) {
      showErrorSnack(context, '姓名不能超过 50 字');
      return;
    }
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.put(
        '/projects/${widget.project.id}/meetings/$_meetingId/speakers/$speakerId',
        {'display_name': cleaned},
      );
      if (!mounted) return;
      await _loadTranscript(reset: true);
    });
  }

  Future<void> _resetSpeaker(String speakerId) async {
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.delete(
        '/projects/${widget.project.id}/meetings/$_meetingId/speakers/$speakerId',
      );
      if (!mounted) return;
      await _loadTranscript(reset: true);
    });
  }

  Future<void> _addSegment() async {
    final session = _session;
    if (session == null) {
      showErrorSnack(context, '请先开始录音会话，再补充转写');
      return;
    }
    final start = double.tryParse(_startCtrl.text.trim());
    final end = double.tryParse(_endCtrl.text.trim());
    final speaker = _speakerCtrl.text.trim();
    final text = _segmentCtrl.text.trim();
    if (start == null ||
        end == null ||
        start < 0 ||
        end < start ||
        text.isEmpty) {
      showErrorSnack(context, '请填写有效的开始/结束秒数和文本');
      return;
    }
    if (text.length > 2000) {
      showErrorSnack(context, '转写文本不能超过 2000 字');
      return;
    }
    if (!RegExp(_speakerPattern).hasMatch(speaker)) {
      showErrorSnack(context, '匿名说话人应形如 speaker_1');
      return;
    }
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post(
        '$_base/sessions/${moduleText(session['id'])}/segments',
        body: {
          'segments': [
            {
              'start_ms': (start * 1000).round().clamp(0, 86400000),
              'end_ms': (end * 1000).round().clamp(0, 86400000),
              'speaker_id': speaker,
              'text': text,
              'source': 'manual',
            },
          ],
        },
      );
      if (!mounted) return;
      _segmentCtrl.clear();
      await _loadTranscript(reset: true);
      await _loadStatus();
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (widget.meetings.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '还没有登记组会。请先在组会列表登记一场组会。',
              icon: Icons.event_busy_outlined,
            ),
          ),
        ],
      );
    }
    final status = _status;
    final consent = moduleMap(status?['consent']);
    final granted = moduleBool(consent['granted']);
    final active = _activeSession;
    final session = _session;
    final sessions = moduleItems(status?['sessions']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Panel(
          title: '录音与转写',
          subtitle:
              '服务端不提供 ASR/TTS 适配时，录音分片只保存在部署内部；'
              '转写可来自服务器 ASR 或人工录入。本客户端不支持设备麦克风录音，'
              '请用下方“上传音频分片”提交已录好的音频文件。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _MeetingPicker(
                value: _meetingId,
                meetings: widget.meetings,
                enabled: !_busy,
                onChanged: _changeMeeting,
              ),
              if (!widget.writable)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: ModuleNotice(
                    message: '你只有只读权限，可以查看录音状态、转写、纪要和问答历史。',
                  ),
                ),
              if (_actionError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _actionError!),
                ),
              if (_note.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ModuleNotice(
                    message: _note,
                    icon: Icons.cloud_done_outlined,
                  ),
                ),
              if (_loadingStatus && status == null)
                const Padding(
                  padding: EdgeInsets.only(top: 12),
                  child: LoadingView(label: '正在加载录音状态…'),
                ),
              if (_statusError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: ErrorView(error: _statusError!, onRetry: _loadStatus),
                ),
              if (status != null) ...[
                const SizedBox(height: 12),
                _consentPanel(theme, consent, granted),
                const SizedBox(height: 12),
                _adapterPanel(theme, status),
                const SizedBox(height: 12),
                _sessionPanel(theme, active, session, sessions),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        _transcriptPanel(theme),
        if (widget.writable) ...[
          const SizedBox(height: 12),
          _segmentForm(theme, session),
        ],
      ],
    );
  }

  Widget _consentPanel(
    ThemeData theme,
    Map<String, dynamic> consent,
    bool granted,
  ) {
    final revokedAt = moduleDate(consent['revoked_at']);
    final text = granted
        ? '已同意：${moduleText(consent['granted_by_name'], '成员')} · '
              '${formatTime(moduleDate(consent['granted_at']))}'
        : revokedAt != null
            ? '已撤销：${formatTime(revokedAt)}'
            : '尚未记录同意';
    return Panel(
      title: '录音同意',
      trailing: StatusBadge(
        label: granted ? '已同意' : '未同意',
        tone: granted ? BadgeTone.success : BadgeTone.warning,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(text, style: theme.textTheme.bodyMedium),
          const SizedBox(height: 8),
          if (widget.writable)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (!granted)
                  FilledButton.icon(
                    onPressed: _busy ? null : _grantConsent,
                    icon: const Icon(Icons.mic_none_outlined),
                    label: Text(revokedAt != null ? '重新同意录音' : '我已知悉并同意录音'),
                  ),
                if (granted)
                  OutlinedButton.icon(
                    onPressed: _busy ? null : _revokeConsent,
                    icon: const Icon(Icons.mic_off_outlined),
                    label: const Text('撤销同意'),
                  ),
              ],
            ),
        ],
      ),
    );
  }

  Widget _adapterPanel(ThemeData theme, Map<String, dynamic> status) {
    final asr = moduleMap(status['asr']);
    final tts = moduleMap(status['tts']);
    return Panel(
      title: '服务端语音能力',
      child: Column(
        children: [
          InfoRow(
            'ASR',
            moduleBool(asr['available'])
                ? '可用 · ${moduleText(asr['provider'], '—')}'
                : '不可用 · ${moduleText(asr['reason'], '未配置')}',
            icon: Icons.record_voice_over_outlined,
          ),
          InfoRow(
            'TTS',
            moduleBool(tts['available'])
                ? '可用 · ${moduleText(tts['provider'], '—')}'
                : '不可用 · ${moduleText(tts['reason'], '未配置')}',
            icon: Icons.volume_up_outlined,
          ),
        ],
      ),
    );
  }

  Widget _sessionPanel(
    ThemeData theme,
    Map<String, dynamic>? active,
    Map<String, dynamic>? session,
    List<Map<String, dynamic>> sessions,
  ) {
    return Panel(
      title: '录音会话',
      trailing: StatusBadge(
        label: active != null ? '录音中' : '空闲',
        tone: active != null ? BadgeTone.success : BadgeTone.neutral,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (active != null) ...[
            InfoRow(
              '下一段序号',
              '${moduleInt(active['next_sequence'], 1)}',
              icon: Icons.tag,
            ),
            InfoRow(
              '已收到',
              '${moduleInt(active['chunk_count'])} 段 · '
                  '${formatBytes(moduleInt(active['total_bytes']))}',
              icon: Icons.data_usage_outlined,
            ),
          ] else
            Text(
              session == null ? '尚未开始录音。' : '最近一次录音已停止。',
              style: theme.textTheme.bodyMedium,
            ),
          const SizedBox(height: 8),
          if (widget.writable)
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (active == null)
                  FilledButton.icon(
                    onPressed: _busy ? null : _startSession,
                    icon: const Icon(Icons.fiber_manual_record_outlined),
                    label: const Text('开始录音会话'),
                  ),
                if (active != null) ...[
                  OutlinedButton.icon(
                    onPressed: _busy ? null : () => _stopSession(active),
                    icon: const Icon(Icons.stop_circle_outlined),
                    label: const Text('停止录音会话'),
                  ),
                  FilledButton.icon(
                    onPressed: _micBusy ? null : _toggleMic,
                    icon: Icon(
                      _micOn ? Icons.stop_circle_outlined : Icons.mic,
                    ),
                    label: Text(_micOn ? '停止设备录音' : '设备麦克风录音'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _busy ? null : _uploadChunk,
                    icon: const Icon(Icons.upload_file_outlined),
                    label: const Text('上传音频分片（≤ 2 MiB）'),
                  ),
                ],
                if (session != null)
                  TextButton.icon(
                    onPressed: widget.canModel && !_busy
                        ? () => _transcribe(session)
                        : null,
                    icon: const Icon(Icons.record_voice_over_outlined),
                    label: const Text('运行服务器 ASR 转写'),
                  ),
              ],
            ),
          if (_micNote.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                _micNote,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: _micOn
                      ? theme.colorScheme.primary
                      : theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (sessions.isNotEmpty) ...[
            const SizedBox(height: 10),
            Text(
              '最近会话',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            for (final row in sessions)
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: Text(
                  '${moduleText(row['status']) == 'recording' ? '录音中' : '已停止'} · '
                  '${formatTime(moduleDate(row['started_at']))}',
                ),
                subtitle: Text(
                  '${moduleText(row['started_by_name'], '—')} · '
                  '${moduleInt(row['chunk_count'])} 段 · '
                  '${formatBytes(moduleInt(row['total_bytes']))}',
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _transcriptPanel(ThemeData theme) {
    return Panel(
      title: '转写片段',
      subtitle: '服务器 ASR 不可用时，以下片段来自人工录入；说话人是匿名编号。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_loadingTranscript && _segments.isEmpty)
            const LoadingView(label: '正在加载转写…')
          else if (_transcriptError != null)
            ErrorView(error: _transcriptError!, onRetry: _loadTranscript)
          else if (_segments.isEmpty)
            const EmptyView(message: '还没有转写片段。可以运行服务器 ASR，或手动补充一条。')
          else
            for (final segment in _segments)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${_clock(optionalInt(segment['start_ms']))}–'
                      '${_clock(optionalInt(segment['end_ms']))} · '
                      '${_speakerLabel(segment)} · '
                      '${_sourceLabel(moduleText(segment['source']))}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(moduleText(segment['text'])),
                  ],
                ),
              ),
          if (_segments.isNotEmpty && _hasMore)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: _loadingTranscript
                    ? null
                    : () => _loadTranscript(),
                child: Text(
                  _loadingTranscript
                      ? '加载中…'
                      : '加载更多（已显示 ${_segments.length} / $_total 段）',
                ),
              ),
            ),
          if (_speakers.isNotEmpty) ...[
            const SizedBox(height: 10),
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: const Text('说话人（匿名编号，可手动对应姓名）'),
              children: [
                for (final speaker in _speakers)
                  _SpeakerRow(
                    key: ValueKey(
                      'speaker-${moduleText(speaker['speaker_id'])}',
                    ),
                    speakerId: moduleText(speaker['speaker_id']),
                    segmentCount: moduleInt(speaker['segment_count']),
                    displayName: moduleText(speaker['display_name']),
                    editable: widget.writable,
                    onSave: (name) => _saveSpeaker(
                      moduleText(speaker['speaker_id']),
                      name,
                    ),
                    onReset: () => _resetSpeaker(
                      moduleText(speaker['speaker_id']),
                    ),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  String _speakerLabel(Map<String, dynamic> segment) {
    final id = moduleText(segment['speaker_id']);
    final name = moduleText(segment['speaker_name']);
    if (id.isEmpty) return '未标注说话人';
    return name.isEmpty ? id : '$name（$id）';
  }

  Widget _segmentForm(ThemeData theme, Map<String, dynamic>? session) {
    return Panel(
      title: '手动补充转写',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (session == null)
            const ModuleNotice(
              message: '请先开始一个录音会话，再补充转写片段。',
            )
          else ...[
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                SizedBox(
                  width: 130,
                  child: TextField(
                    controller: _startCtrl,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '开始（秒）',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                SizedBox(
                  width: 130,
                  child: TextField(
                    controller: _endCtrl,
                    keyboardType: const TextInputType.numberWithOptions(
                      decimal: true,
                    ),
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '结束（秒）',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                SizedBox(
                  width: 170,
                  child: TextField(
                    controller: _speakerCtrl,
                    enabled: !_busy,
                    decoration: const InputDecoration(
                      labelText: '匿名说话人',
                      hintText: 'speaker_1',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            TextField(
              controller: _segmentCtrl,
              maxLength: 2000,
              minLines: 2,
              maxLines: 4,
              enabled: !_busy,
              onChanged: (_) => setState(() {}),
              decoration: const InputDecoration(
                labelText: '文本',
                border: OutlineInputBorder(),
                alignLabelWithHint: true,
              ),
            ),
            Align(
              alignment: Alignment.centerLeft,
              child: FilledButton.icon(
                onPressed: _busy || _segmentCtrl.text.trim().isEmpty
                    ? null
                    : _addSegment,
                icon: const Icon(Icons.add_comment_outlined),
                label: const Text('添加片段'),
              ),
            ),
            const SizedBox(height: 8),
            Text(
              '来源固定为人工录入：本客户端没有设备麦克风或浏览器语音识别，'
              '不会把未经确认的语音标记为 ASR 结果。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _SpeakerRow extends StatefulWidget {
  const _SpeakerRow({
    super.key,
    required this.speakerId,
    required this.segmentCount,
    required this.displayName,
    required this.editable,
    required this.onSave,
    required this.onReset,
  });

  final String speakerId;
  final int segmentCount;
  final String displayName;
  final bool editable;
  final Future<void> Function(String name) onSave;
  final Future<void> Function() onReset;

  @override
  State<_SpeakerRow> createState() => _SpeakerRowState();
}

class _SpeakerRowState extends State<_SpeakerRow> {
  late final TextEditingController _controller;

  @override
  void initState() {
    super.initState();
    _controller = TextEditingController(text: widget.displayName);
  }

  @override
  void didUpdateWidget(covariant _SpeakerRow oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.displayName != widget.displayName) {
      _controller.text = widget.displayName;
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '${widget.speakerId} · ${widget.segmentCount} 段',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (widget.editable) ...[
            const SizedBox(height: 4),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _controller,
                    maxLength: 50,
                    decoration: const InputDecoration(
                      labelText: '姓名（可选）',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Column(
                  children: [
                    TextButton(
                      onPressed: () => widget.onSave(_controller.text),
                      child: const Text('保存'),
                    ),
                    if (widget.displayName.isNotEmpty)
                      TextButton(
                        onPressed: widget.onReset,
                        child: const Text('恢复匿名'),
                      ),
                  ],
                ),
              ],
            ),
          ] else
            Text(
              widget.displayName.isEmpty ? '未命名' : widget.displayName,
              style: theme.textTheme.bodyMedium,
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Minutes and virtual advisor
// ---------------------------------------------------------------------------

class _MinuteDraft {
  _MinuteDraft({required this.text, required this.at});

  String text;
  String at;
}

class _MinutesAdvisorTab extends StatefulWidget {
  const _MinutesAdvisorTab({
    required this.project,
    required this.meetings,
    required this.writable,
    required this.canModel,
  });

  final Project project;
  final List<Map<String, dynamic>> meetings;
  final bool writable;
  final bool canModel;

  @override
  State<_MinutesAdvisorTab> createState() => _MinutesAdvisorTabState();
}

class _MinutesAdvisorTabState extends State<_MinutesAdvisorTab> {
  final _minutesCtrl = TextEditingController();
  final _questionCtrl = TextEditingController();
  final _questionAtCtrl = TextEditingController();
  final _highlightCtrl = TextEditingController();
  final _highlightAtCtrl = TextEditingController();
  final _advisorCtrl = TextEditingController();

  String _meetingId = '';
  Map<String, dynamic>? _minutes;
  Object? _minutesError;
  Object? _advisorError;
  Object? _actionError;
  List<Map<String, dynamic>> _turns = [];
  List<_MinuteDraft> _questions = [];
  List<_MinuteDraft> _highlights = [];
  int _advisorTotal = 0;
  bool _loadingMinutes = false;
  bool _loadingAdvisor = false;
  bool _busy = false;
  String _note = '';

  final SpeechToText _speech = SpeechToText();
  final FlutterTts _tts = FlutterTts();
  bool _speechReady = false;
  bool _listening = false;
  bool _asrUsed = false;
  String _speechBase = '';

  String get _base =>
      '/projects/${widget.project.id}/meetings/$_meetingId';

  @override
  void initState() {
    super.initState();
    _meetingId = _defaultMeetingId(widget.meetings);
    if (_meetingId.isNotEmpty) {
      _loadingMinutes = true;
      _loadingAdvisor = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _refreshAll();
      });
    }
  }

  @override
  void dispose() {
    _minutesCtrl.dispose();
    _questionCtrl.dispose();
    _questionAtCtrl.dispose();
    _highlightCtrl.dispose();
    _highlightAtCtrl.dispose();
    _advisorCtrl.dispose();
    unawaited(_speech.cancel());
    unawaited(_tts.stop());
    super.dispose();
  }

  Map<String, dynamic>? get _provisional {
    final map = moduleMap(_minutes?['provisional']);
    return map.isEmpty ? null : map;
  }

  Map<String, dynamic>? get _final {
    final map = moduleMap(_minutes?['final']);
    return map.isEmpty ? null : map;
  }

  void _changeMeeting(String? id) {
    if (id == null || id == _meetingId) return;
    setState(() {
      _meetingId = id;
      _minutes = null;
      _minutesError = null;
      _advisorError = null;
      _actionError = null;
      _turns = [];
      _advisorTotal = 0;
      _note = '';
      _minutesCtrl.clear();
      _questions = [];
      _highlights = [];
    });
    _refreshAll();
  }

  Future<void> _refreshAll() async {
    await Future.wait([_loadMinutes(), _loadAdvisor()]);
  }

  Future<void> _loadMinutes() async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) return;
    final api = AppScope.read(context).api;
    setState(() {
      _loadingMinutes = true;
      _minutesError = null;
    });
    try {
      final data = moduleMap(await api.get('$_base/minutes'));
      if (!mounted || _meetingId != meetingId) return;
      final provisional = moduleMap(data['provisional']);
      setState(() {
        _minutes = data;
        _loadingMinutes = false;
        if (provisional.isEmpty) {
          _minutesCtrl.clear();
          _questions = [];
          _highlights = [];
        } else {
          _minutesCtrl.text = moduleText(provisional['minutes']);
          _questions = _draftsFrom(provisional['key_questions']);
          _highlights = _draftsFrom(provisional['highlights']);
        }
      });
    } on ApiException catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _minutesError = error;
        _loadingMinutes = false;
      });
    } catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _minutesError = error;
        _loadingMinutes = false;
      });
    }
  }

  Future<void> _loadAdvisor() async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) return;
    final api = AppScope.read(context).api;
    setState(() {
      _loadingAdvisor = true;
      _advisorError = null;
    });
    try {
      final data = moduleMap(await api.get('$_base/advisor/turns'));
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _turns = moduleItems(data);
        _advisorTotal = moduleInt(data['total'], _turns.length);
        _loadingAdvisor = false;
      });
    } on ApiException catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _advisorError = error;
        _loadingAdvisor = false;
      });
    } catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _advisorError = error;
        _loadingAdvisor = false;
      });
    }
  }

  List<_MinuteDraft> _draftsFrom(dynamic raw) {
    return [
      for (final item in moduleListOfMaps(raw))
        _MinuteDraft(
          text: moduleText(item['text']),
          at: item['at_ms'] == null
              ? ''
              : (moduleInt(item['at_ms']) / 1000).toString(),
        ),
    ];
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
      _note = '';
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _actionError = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _actionError = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _addQuestion() {
    final text = _questionCtrl.text.trim();
    final at = _questionAtCtrl.text.trim();
    if (text.isEmpty) {
      showErrorSnack(context, '请填写关键问题');
      return;
    }
    if (text.length > 500) {
      showErrorSnack(context, '关键问题不能超过 500 字');
      return;
    }
    if (at.isEmpty || double.tryParse(at) == null) {
      showErrorSnack(context, '请填写有效的时间（秒）');
      return;
    }
    if (_questions.length >= 50) {
      showErrorSnack(context, '关键问题最多 50 条');
      return;
    }
    setState(() => _questions.add(_MinuteDraft(text: text, at: at)));
    _questionCtrl.clear();
    _questionAtCtrl.clear();
  }

  void _addHighlight() {
    final text = _highlightCtrl.text.trim();
    final at = _highlightAtCtrl.text.trim();
    if (text.isEmpty) {
      showErrorSnack(context, '请填写重点标记');
      return;
    }
    if (text.length > 500) {
      showErrorSnack(context, '重点标记不能超过 500 字');
      return;
    }
    if (at.isEmpty || double.tryParse(at) == null) {
      showErrorSnack(context, '请填写有效的时间（秒）');
      return;
    }
    if (_highlights.length >= 50) {
      showErrorSnack(context, '重点标记最多 50 条');
      return;
    }
    setState(() => _highlights.add(_MinuteDraft(text: text, at: at)));
    _highlightCtrl.clear();
    _highlightAtCtrl.clear();
  }

  List<Map<String, dynamic>> _itemPayload(List<_MinuteDraft> drafts) {
    final result = <Map<String, dynamic>>[];
    for (final draft in drafts) {
      final text = draft.text.trim();
      if (text.isEmpty) continue;
      final seconds = double.tryParse(draft.at.trim());
      if (seconds == null || seconds < 0) {
        throw const FormatException('请为每条纪要条目填写有效的秒数');
      }
      result.add({
        'text': text,
        'at_ms': (seconds * 1000).round().clamp(0, 86400000),
      });
    }
    return result;
  }

  List<Map<String, dynamic>> _storedItemPayload(dynamic raw) {
    return [
      for (final item in moduleListOfMaps(raw))
        {
          'text': moduleText(item['text']),
          if (item['at_ms'] != null) 'at_ms': moduleInt(item['at_ms']),
          if (moduleText(item['segment_id']).isNotEmpty)
            'segment_id': moduleText(item['segment_id']),
        },
    ];
  }

  Future<void> _saveDraft() async {
    if (!widget.writable) return;
    if (_minutesCtrl.text.length > 20000) {
      showErrorSnack(context, '纪要正文不能超过 20000 字');
      return;
    }
    final claimed = _provisional;
    List<Map<String, dynamic>> questions;
    List<Map<String, dynamic>> highlights;
    try {
      questions = _itemPayload(_questions);
      highlights = _itemPayload(_highlights);
    } on FormatException catch (error) {
      showErrorSnack(context, error.message);
      return;
    }
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.put('$_base/minutes/draft', {
        if (claimed != null)
          'expected_revision': moduleInt(claimed['revision_no']),
        'minutes': _minutesCtrl.text,
        'key_questions': questions,
        'highlights': highlights,
      });
      if (!mounted) return;
      setState(() => _note = '临时纪要已保存。');
      await _loadMinutes();
    });
  }

  Future<void> _finalize() async {
    final provisional = _provisional;
    if (provisional == null || !widget.writable) return;
    final confirmed = await confirmAction(
      context,
      title: '定为最终版',
      message: '把临时修订 v${moduleInt(provisional['revision_no'])} 定为最终版？'
          '最终版不可修改，再次编辑会新建临时修订。',
      confirmLabel: '定为最终版',
    );
    if (!confirmed || !mounted) return;
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post(
        '$_base/minutes/finalize',
        body: {'expected_revision': moduleInt(provisional['revision_no'])},
      );
      if (!mounted) return;
      setState(() => _note = '已保存最终版。');
      await _loadMinutes();
    });
  }

  Future<void> _editFinal() async {
    final finalRevision = _final;
    if (finalRevision == null || !widget.writable) return;
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.patch(
        '$_base/minutes/revisions/${moduleInt(finalRevision['revision_no'])}',
        {
          'minutes': moduleText(finalRevision['minutes']),
          'key_questions': _storedItemPayload(
            finalRevision['key_questions'],
          ),
          'highlights': _storedItemPayload(finalRevision['highlights']),
        },
      );
      if (!mounted) return;
      setState(() => _note = '已基于最终版新建临时修订。');
      await _loadMinutes();
    });
  }

  Future<void> _voiceInput() async {
    if (_listening) {
      await _speech.stop();
      if (mounted) setState(() => _listening = false);
      return;
    }
    try {
      if (!_speechReady) {
        _speechReady = await _speech.initialize(
          onError: (error) {
            if (!mounted) return;
            setState(() => _listening = false);
            showErrorSnack(
              context,
              '设备语音识别失败：${error.errorMsg}',
            );
          },
        );
      }
      if (!mounted) return;
      if (!_speechReady) {
        showErrorSnack(context, '此设备没有可用的语音识别服务，请直接输入文字');
        return;
      }
      final locale = await _speech.systemLocale();
      _speechBase = _advisorCtrl.text;
      setState(() => _listening = true);
      await _speech.listen(
        onResult: (result) {
          if (!mounted) return;
          setState(() {
            _advisorCtrl.text = '$_speechBase${result.recognizedWords}';
            _asrUsed = true;
          });
        },
        listenOptions: SpeechListenOptions(
          partialResults: true,
          listenFor: const Duration(seconds: 60),
          pauseFor: const Duration(seconds: 5),
          localeId: locale?.localeId,
        ),
      );
      if (mounted) {
        showSuccessSnack(
          context,
          '正在听取语音；再次点按麦克风停止。',
        );
      }
    } catch (error) {
      if (!mounted) return;
      setState(() => _listening = false);
      showErrorSnack(context, '无法启动设备语音识别：$error');
    }
  }

  Future<void> _speak(Map<String, dynamic> turn) async {
    final text = moduleText(turn['answer']).trim();
    if (text.isEmpty) {
      showErrorSnack(context, '这条回答没有可朗读的文本');
      return;
    }
    try {
      await _tts.stop();
      await _tts.setLanguage('zh-CN');
      await _tts.setSpeechRate(0.5);
      await _tts.speak(text);
    } catch (error) {
      if (mounted) showErrorSnack(context, '设备语音合成失败：$error');
    }
  }

  Future<void> _ask() async {
    final question = _advisorCtrl.text.trim();
    if (!widget.canModel) return;
    if (question.isEmpty) {
      showErrorSnack(context, '请填写问题');
      return;
    }
    if (question.length > 2000) {
      showErrorSnack(context, '问题不能超过 2000 字');
      return;
    }
    final inputKind = _asrUsed ? 'asr' : 'text';
    final api = AppScope.read(context).api;
    await _run(() async {
      await api.post(
        '$_base/advisor/ask',
        body: {'question': question, 'input_kind': inputKind},
      );
      if (!mounted) return;
      _advisorCtrl.clear();
      _asrUsed = false;
      await _loadAdvisor();
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (widget.meetings.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '还没有登记组会。请先在组会列表登记一场组会。',
              icon: Icons.event_busy_outlined,
            ),
          ),
        ],
      );
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Panel(
          child: _MeetingPicker(
            value: _meetingId,
            meetings: widget.meetings,
            enabled: !_busy,
            onChanged: _changeMeeting,
          ),
        ),
        if (_actionError != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _actionError!),
        ],
        if (_note.isNotEmpty) ...[
          const SizedBox(height: 12),
          ModuleNotice(message: _note, icon: Icons.check_circle_outline),
        ],
        const SizedBox(height: 12),
        _minutesPanel(theme),
        const SizedBox(height: 12),
        _advisorPanel(theme),
      ],
    );
  }

  Widget _minutesPanel(ThemeData theme) {
    final provisional = _provisional;
    final finalRevision = _final;
    final showEditor =
        widget.writable && (provisional != null || finalRevision == null);
    final revisions = moduleListOfMaps(_minutes?['revisions']);
    return Panel(
      title: '纪要与重点标记',
      subtitle: '临时稿可增量保存；最终稿只读，编辑会新建临时修订。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_loadingMinutes && _minutes == null)
            const LoadingView(label: '正在加载纪要…')
          else if (_minutesError != null)
            ErrorView(error: _minutesError!, onRetry: _loadMinutes)
          else ...[
            if (provisional == null && finalRevision == null && !widget.writable)
              const EmptyView(message: '还没有纪要。'),
            if (provisional != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: StatusBadge(
                    label: '临时修订 v${moduleInt(provisional['revision_no'])}',
                    tone: BadgeTone.warning,
                  ),
                ),
              ),
            if (provisional != null && !widget.writable)
              _revisionView(theme, provisional),
            if (showEditor) _draftEditor(theme, provisional),
            if (finalRevision != null) ...[
              const SizedBox(height: 12),
              _finalView(theme, finalRevision),
            ],
            if (finalRevision != null && provisional == null && widget.writable)
              Align(
                alignment: Alignment.centerLeft,
                child: TextButton.icon(
                  onPressed: _busy ? null : _editFinal,
                  icon: const Icon(Icons.edit_note_outlined),
                  label: const Text('在临时修订中继续编辑'),
                ),
              ),
            if (revisions.isNotEmpty) ...[
              const SizedBox(height: 10),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                title: Text('全部修订（${revisions.length}）'),
                children: [
                  for (final revision in revisions)
                    ListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      title: Text(
                        'v${moduleInt(revision['revision_no'])} · '
                        '${moduleText(revision['status']) == 'final' ? '最终' : '临时'}',
                      ),
                      subtitle: Text(
                        formatTime(moduleDate(revision['created_at'])),
                      ),
                    ),
                ],
              ),
            ],
          ],
        ],
      ),
    );
  }

  Widget _draftEditor(
    ThemeData theme,
    Map<String, dynamic>? provisional,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (provisional == null)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Align(
              alignment: Alignment.centerLeft,
              child: Text(
                '新建临时纪要',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          ),
        TextField(
          controller: _minutesCtrl,
          maxLength: 20000,
          minLines: 4,
          maxLines: 8,
          enabled: !_busy,
          decoration: const InputDecoration(
            labelText: '临时纪要正文',
            border: OutlineInputBorder(),
            alignLabelWithHint: true,
          ),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            SizedBox(
              width: 220,
              child: TextField(
                controller: _questionCtrl,
                maxLength: 500,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '关键问题',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            SizedBox(
              width: 120,
              child: TextField(
                controller: _questionAtCtrl,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '时间（秒）',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            OutlinedButton(
              onPressed: _busy ? null : _addQuestion,
              child: const Text('添加关键问题'),
            ),
          ],
        ),
        for (var index = 0; index < _questions.length; index++)
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            title: Text(
              '${_questions[index].at}s · ${_questions[index].text}',
            ),
            trailing: IconButton(
              tooltip: '移除',
              onPressed: _busy
                  ? null
                  : () => setState(() => _questions.removeAt(index)),
              icon: const Icon(Icons.close),
            ),
          ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            SizedBox(
              width: 220,
              child: TextField(
                controller: _highlightCtrl,
                maxLength: 500,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '重点标记',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            SizedBox(
              width: 120,
              child: TextField(
                controller: _highlightAtCtrl,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: '时间（秒）',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
              ),
            ),
            OutlinedButton(
              onPressed: _busy ? null : _addHighlight,
              child: const Text('添加重点'),
            ),
          ],
        ),
        for (var index = 0; index < _highlights.length; index++)
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            title: Text(
              '${_highlights[index].at}s · ${_highlights[index].text}',
            ),
            trailing: IconButton(
              tooltip: '移除',
              onPressed: _busy
                  ? null
                  : () => setState(() => _highlights.removeAt(index)),
              icon: const Icon(Icons.close),
            ),
          ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.icon(
              onPressed: _busy ? null : _saveDraft,
              icon: const Icon(Icons.save_outlined),
              label: const Text('保存临时稿'),
            ),
            if (provisional != null)
              OutlinedButton.icon(
                onPressed: _busy ? null : _finalize,
                icon: const Icon(Icons.lock_outline),
                label: const Text('定为最终版'),
              ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          '每条关键问题/重点标记都需要一个落在转写片段内的秒数，'
          '服务端会按时间回查原文。',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }

  Widget _revisionView(ThemeData theme, Map<String, dynamic> revision) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          moduleText(revision['minutes'], '（没有纪要正文）'),
          style: theme.textTheme.bodyMedium,
        ),
        const SizedBox(height: 8),
        _itemsView(theme, '关键问题', revision['key_questions']),
        _itemsView(theme, '重点标记', revision['highlights']),
      ],
    );
  }

  Widget _itemsView(ThemeData theme, String title, dynamic raw) {
    final items = moduleListOfMaps(raw);
    if (items.isEmpty) return const SizedBox.shrink();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 6),
        Text(
          title,
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        for (final item in items)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(
              '${item['at_ms'] == null ? '' : '${_clock(moduleInt(item['at_ms']))} · '}'
              '${moduleText(item['text'])}',
              style: theme.textTheme.bodySmall,
            ),
          ),
      ],
    );
  }

  Widget _finalView(ThemeData theme, Map<String, dynamic> revision) {
    return Panel(
      title: '最终修订 v${moduleInt(revision['revision_no'])}（只读）',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _revisionView(theme, revision),
          const SizedBox(height: 6),
          Text(
            '${moduleText(revision['created_by_name'], '—')} · '
            '${formatTime(moduleDate(revision['finalized_at'] ?? revision['created_at']))}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }

  Widget _advisorPanel(ThemeData theme) {
    final latest = _turns.isEmpty ? null : _turns.last;
    return Panel(
      title: '虚拟导师',
      subtitle: '回答只依据本场转写，并引用可回查的转写片段。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ModuleNotice(
            message: '虚拟导师是 AI 模拟，不是真实导师。'
                '可使用设备语音识别输入问题，并用设备语音合成朗读回答；'
                '回答与引用仍来自服务器真实转写。',
            icon: Icons.smart_toy_outlined,
          ),
          const SizedBox(height: 8),
          if (_loadingAdvisor && _turns.isEmpty)
            const LoadingView(label: '正在加载问答…')
          else if (_advisorError != null)
            ErrorView(error: _advisorError!, onRetry: _loadAdvisor)
          else if (_turns.isEmpty)
            const EmptyView(message: '还没有问答。提问会保存轮次，并引用转写片段作为证据。'),
          if (widget.canModel) ...[
            const SizedBox(height: 8),
            TextField(
              controller: _advisorCtrl,
              maxLength: 2000,
              minLines: 2,
              maxLines: 4,
              enabled: !_busy,
              onChanged: (_) => setState(() {}),
              decoration: const InputDecoration(
                labelText: '向虚拟导师提问',
                border: OutlineInputBorder(),
                alignLabelWithHint: true,
              ),
            ),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  onPressed: _busy || _advisorCtrl.text.trim().isEmpty
                      ? null
                      : _ask,
                  icon: const Icon(Icons.question_answer_outlined),
                  label: const Text('提问'),
                ),
                OutlinedButton.icon(
                  onPressed: _busy ? null : _voiceInput,
                  icon: Icon(_listening ? Icons.stop : Icons.mic),
                  label: Text(_listening ? '停止语音输入' : '设备语音输入'),
                ),
              ],
            ),
          ] else
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: ModuleNotice(
                message: '提问是模型运行操作，需要工作区运行权限。',
              ),
            ),
          if (latest != null) ...[
            const SizedBox(height: 10),
            _turnView(theme, latest),
          ],
          if (_turns.length > 1) ...[
            const SizedBox(height: 10),
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: Text('历史问答（$_advisorTotal）'),
              children: [
                for (final turn in _turns)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(moduleText(turn['question'])),
                    subtitle: Text(
                      moduleText(turn['answer']),
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _turnView(ThemeData theme, Map<String, dynamic> turn) {
    final citations = moduleListOfMaps(turn['citations']);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Align(
            alignment: Alignment.centerLeft,
            child: StatusBadge(
              label: moduleText(turn['label'], '虚拟导师，非真实导师'),
              tone: BadgeTone.info,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            moduleText(turn['question']),
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 4),
          Text(moduleText(turn['answer'])),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: () => _speak(turn),
              icon: const Icon(Icons.volume_up_outlined, size: 18),
              label: const Text('朗读回答'),
            ),
          ),
          if (!moduleBool(turn['answerable'], true))
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '转写中没有足够信息回答这个问题。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (moduleText(turn['input_note']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                moduleText(turn['input_note']),
                style: theme.textTheme.bodySmall,
              ),
            ),
          for (final citation in citations)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '${_clock(optionalInt(citation['start_ms']))} · '
                '${moduleText(citation['speaker_id'], '—')} · '
                '“${moduleText(citation['quote'])}”',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (moduleInt(turn['dropped_citations']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '已丢弃 ${moduleInt(turn['dropped_citations'])} 条无法回查的引用。',
                style: theme.textTheme.bodySmall,
              ),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Presentation import and simulated audience questions
// ---------------------------------------------------------------------------

class _PptImportTab extends StatefulWidget {
  const _PptImportTab({
    required this.project,
    required this.meetings,
    required this.writable,
    required this.canModel,
  });

  final Project project;
  final List<Map<String, dynamic>> meetings;
  final bool writable;
  final bool canModel;

  @override
  State<_PptImportTab> createState() => _PptImportTabState();
}

class _PptImportTabState extends State<_PptImportTab> {
  static const _maxBytes = 8 * 1024 * 1024;

  String _meetingId = '';
  String _presentationId = '';
  List<Map<String, dynamic>>? _presentations;
  Map<String, dynamic>? _detail;
  Object? _error;
  bool _busy = false;
  int? _generationDropped;

  String get _base =>
      '/projects/${widget.project.id}/meetings/$_meetingId/presentations';

  @override
  void initState() {
    super.initState();
    _meetingId = _defaultMeetingId(widget.meetings);
    if (_meetingId.isEmpty) {
      _presentations = const [];
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadPresentations();
      });
    }
  }

  void _changeMeeting(String? id) {
    if (id == null || id == _meetingId) return;
    setState(() {
      _meetingId = id;
      _presentationId = '';
      _presentations = null;
      _detail = null;
      _error = null;
      _generationDropped = null;
    });
    _loadPresentations();
  }

  Future<void> _loadPresentations() async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) {
      setState(() => _presentations = const []);
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _presentations = null;
      _presentationId = '';
      _detail = null;
      _error = null;
    });
    try {
      final rows = moduleListOfMaps(
        await api.get(
          '/projects/${widget.project.id}/meetings/$meetingId/presentations',
        ),
      );
      if (!mounted || _meetingId != meetingId) return;
      setState(() {
        _presentations = rows;
        if (rows.isNotEmpty) {
          _presentationId = moduleText(rows.last['id']);
        }
      });
      if (_presentationId.isNotEmpty) {
        await _loadDetail();
      }
    } on ApiException catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (!mounted || _meetingId != meetingId) return;
      setState(() => _error = error);
    }
  }

  Future<void> _loadDetail() async {
    final meetingId = _meetingId;
    final presentationId = _presentationId;
    if (meetingId.isEmpty || presentationId.isEmpty) return;
    final api = AppScope.read(context).api;
    try {
      final data = moduleMap(
        await api.get(
          '/projects/${widget.project.id}/meetings/$meetingId'
          '/presentations/$presentationId',
        ),
      );
      if (!mounted ||
          _meetingId != meetingId ||
          _presentationId != presentationId) {
        return;
      }
      setState(() {
        _detail = data;
        _error = null;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    }
  }

  Future<void> _run(Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _upload() async {
    if (!widget.writable || _meetingId.isEmpty) return;
    PlatformFile file;
    try {
      final picked = await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: const ['pptx', 'pdf', 'txt', 'md'],
      );
      if (picked == null) return;
      file = picked;
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
      return;
    }
    if (!mounted) return;
    final extension = (file.extension ?? '').toLowerCase();
    if (!const ['pptx', 'pdf', 'txt', 'md'].contains(extension)) {
      showErrorSnack(context, '只支持 .pptx / .pdf / .txt / .md');
      return;
    }
    final bytes = await file.readAsBytes();
    if (!mounted) return;
    if (bytes.length > _maxBytes) {
      showErrorSnack(
        context,
        '演示文稿不能超过 8 MiB（当前 ${formatBytes(bytes.length)}）',
      );
      return;
    }
    final filename = file.name;
    if (filename.length > 255) {
      showErrorSnack(context, '文件名不能超过 255 个字符');
      return;
    }
    final api = AppScope.read(context).api;
    await _run(() async {
      final data = moduleMap(
        await api.request(
          '$_base?filename=${Uri.encodeQueryComponent(filename)}',
          method: 'POST',
          bytes: bytes,
          contentType: 'application/octet-stream',
          timeout: const Duration(minutes: 2),
        ),
      );
      if (!mounted) return;
      final presentation = moduleMap(data['presentation']);
      setState(() {
        _detail = data;
        _presentationId = moduleText(presentation['id']);
        _generationDropped = null;
      });
      await _loadPresentations();
    });
  }

  Future<void> _generate() async {
    if (!widget.canModel || _presentationId.isEmpty) return;
    final presentationId = _presentationId;
    final api = AppScope.read(context).api;
    await _run(() async {
      final data = moduleMap(
        await api.post('$_base/$presentationId/questions'),
      );
      if (!mounted) return;
      final questions = moduleListOfMaps(data['questions']);
      setState(() {
        _generationDropped = optionalInt(data['dropped_citations']);
        final detail = _detail;
        if (detail != null) {
          _detail = {
            ...detail,
            'questions': questions,
            'presentation': {
              ...moduleMap(detail['presentation']),
              'question_count': questions.length,
            },
          };
        }
      });
      await _loadPresentationsListOnly();
    });
  }

  Future<void> _loadPresentationsListOnly() async {
    final meetingId = _meetingId;
    if (meetingId.isEmpty) return;
    final api = AppScope.read(context).api;
    try {
      final rows = moduleListOfMaps(
        await api.get(
          '/projects/${widget.project.id}/meetings/$meetingId/presentations',
        ),
      );
      if (!mounted || _meetingId != meetingId) return;
      setState(() => _presentations = rows);
    } catch (_) {
      // The detail view already reflects the regeneration; a list refresh
      // failure must not replace the questions with an empty state.
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (widget.meetings.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          Panel(
            child: EmptyView(
              message: '请先在“组会”中登记一个组会，再导入演示文稿。',
              icon: Icons.event_busy_outlined,
            ),
          ),
        ],
      );
    }
    final presentations = _presentations;
    final detail = _detail;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Panel(
          title: 'PPT 导入与模拟提问',
          subtitle:
              '按页提取标题、正文和讲稿，生成可逐字核对的听众问题；'
              '图片、图表和宏不读取，也不做 OCR。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _MeetingPicker(
                value: _meetingId,
                meetings: widget.meetings,
                enabled: !_busy,
                onChanged: _changeMeeting,
              ),
              const SizedBox(height: 10),
              if (widget.writable)
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    FilledButton.icon(
                      onPressed: _busy ? null : _upload,
                      icon: const Icon(Icons.upload_file_outlined),
                      label: Text(_busy ? '处理中…' : '上传并解析演示文稿'),
                    ),
                    const Text('.pptx / .pdf / .txt / .md · 最大 8 MiB'),
                  ],
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!),
                ),
            ],
          ),
        ),
        if (presentations == null && _error == null)
          const Panel(child: LoadingView(label: '正在加载演示文稿…'))
        else if (presentations != null && presentations.isEmpty)
          const Panel(child: EmptyView(message: '还没有导入演示文稿。'))
        else if (presentations != null)
          Panel(
            title: '演示文稿',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final presentation in presentations)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    selected:
                        moduleText(presentation['id']) == _presentationId,
                    title: Text(moduleText(presentation['filename'], '未命名文件')),
                    subtitle: Text(
                      '${moduleInt(presentation['slide_count'])} 页 · '
                      '问题 ${moduleInt(presentation['question_count'])} · '
                      '${formatTime(moduleDate(presentation['created_at']))}',
                    ),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: () {
                      setState(() {
                        _presentationId = moduleText(presentation['id']);
                        _detail = null;
                        _generationDropped = null;
                      });
                      _loadDetail();
                    },
                  ),
              ],
            ),
          ),
        if (detail != null) _detailPanel(theme, detail),
      ],
    );
  }

  Widget _detailPanel(ThemeData theme, Map<String, dynamic> detail) {
    final presentation = moduleMap(detail['presentation']);
    final slides = moduleListOfMaps(detail['slides']);
    final questions = moduleListOfMaps(detail['questions']);
    final presentationId = moduleText(presentation['id'], _presentationId);
    return Panel(
      title: moduleText(presentation['filename'], '演示文稿'),
      subtitle:
          '${moduleInt(presentation['slide_count'])} 页 · '
          '问题 ${moduleInt(presentation['question_count'])}',
      trailing: widget.canModel
          ? FilledButton.icon(
              onPressed: _busy ? null : _generate,
              icon: const Icon(Icons.psychology_outlined),
              label: Text(_busy ? '生成中…' : '按页生成问题'),
            )
          : null,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_generationDropped != null && _generationDropped! > 0)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: ModuleNotice(
                message: '本次生成丢弃了 $_generationDropped 条无法核对的引用。',
                icon: Icons.warning_amber_outlined,
              ),
            ),
          if (questions.isEmpty)
            const EmptyView(message: '还没有生成问题。'),
          for (final slide in slides)
            _slideSection(
              theme,
              presentationId,
              slide,
              questions
                  .where(
                    (question) =>
                        moduleInt(question['slide_number']) ==
                        moduleInt(slide['slide_number']),
                  )
                  .toList(),
            ),
        ],
      ),
    );
  }

  Widget _slideSection(
    ThemeData theme,
    String presentationId,
    Map<String, dynamic> slide,
    List<Map<String, dynamic>> questions,
  ) {
    final number = moduleInt(slide['slide_number']);
    return Container(
      margin: const EdgeInsets.only(top: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '第 $number 页 · ${moduleText(slide['title'], '（无标题）')}',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (moduleText(slide['body']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(moduleText(slide['body'])),
            ),
          if (moduleText(slide['notes']).isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '讲稿：${moduleText(slide['notes'])}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (questions.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '这一页还没有问题。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            )
          else
            for (final question in questions)
              _PptQuestionCard(
                key: ValueKey(
                  'ppt-question-${moduleText(question['id'])}',
                ),
                projectId: widget.project.id,
                meetingId: _meetingId,
                presentationId: presentationId,
                question: question,
                writable: widget.writable,
                canModel: widget.canModel,
              ),
        ],
      ),
    );
  }
}

class _PptQuestionCard extends StatefulWidget {
  const _PptQuestionCard({
    super.key,
    required this.projectId,
    required this.meetingId,
    required this.presentationId,
    required this.question,
    required this.writable,
    required this.canModel,
  });

  final String projectId;
  final String meetingId;
  final String presentationId;
  final Map<String, dynamic> question;
  final bool writable;
  final bool canModel;

  @override
  State<_PptQuestionCard> createState() => _PptQuestionCardState();
}

class _PptQuestionCardState extends State<_PptQuestionCard> {
  final _controller = TextEditingController();
  List<Map<String, dynamic>> _turns = [];
  Object? _error;
  bool _loading = true;
  bool _busy = false;

  String get _base =>
      '/projects/${widget.projectId}/meetings/${widget.meetingId}'
      '/presentations/${widget.presentationId}/questions'
      '/${moduleText(widget.question['id'])}/turns';

  @override
  void initState() {
    super.initState();
    _loadTurns();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _loadTurns() async {
    final api = AppScope.read(context).api;
    try {
      final data = await api.get(_base);
      if (!mounted) return;
      setState(() {
        _turns = moduleListOfMaps(data);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      // A missing question (404) simply means no turns yet.
      setState(() {
        _loading = false;
        if (error.status != 404) _error = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = error;
      });
    }
  }

  Future<void> _ask() async {
    final question = _controller.text.trim();
    if (!widget.canModel) return;
    if (question.isEmpty) {
      showErrorSnack(context, '请填写追问内容');
      return;
    }
    if (question.length > 2000) {
      showErrorSnack(context, '追问不能超过 2000 字');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = moduleMap(await api.post(_base, body: {'question': question}));
      if (!mounted) return;
      setState(() {
        _turns = [..._turns, ...moduleListOfMaps(data['turns'])];
        _controller.clear();
        _busy = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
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
    final question = widget.question;
    final evidence = moduleListOfMaps(question['evidence']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surface,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: theme.colorScheme.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleText(question['question']),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: moduleText(question['ai_label'], 'AI 模拟提问'),
                tone: BadgeTone.info,
              ),
            ],
          ),
          const SizedBox(height: 2),
          Text(
            '第 ${moduleInt(question['slide_number'])} 页 · '
            '${moduleText(question['rationale'], '模拟听众问题')}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            '“${moduleText(question['quote'])}”',
            style: theme.textTheme.bodySmall,
          ),
          for (final item in evidence)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '${moduleText(item['title'], moduleText(item['source_id']))}'
                '${item['page_no'] == null ? '' : ' · 第 ${moduleInt(item['page_no'])} 页'}'
                ' · “${moduleText(item['quote'])}”',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (moduleInt(question['dropped_citations']) > 0)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text(
                '已丢弃 ${moduleInt(question['dropped_citations'])} 条无法核对的引用。',
                style: theme.textTheme.bodySmall,
              ),
            ),
          if (_loading)
            const Padding(
              padding: EdgeInsets.only(top: 6),
              child: LinearProgressIndicator(),
            ),
          for (final turn in _turns)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Text(
                        moduleText(turn['role']) == 'user' ? '我的追问' : '回答',
                        style: theme.textTheme.bodySmall?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      if (moduleBool(turn['ai_generated'])) ...[
                        const SizedBox(width: 6),
                        StatusBadge(
                          label: moduleText(turn['ai_label'], 'AI 模拟提问'),
                          tone: BadgeTone.info,
                        ),
                      ],
                    ],
                  ),
                  Text(moduleText(turn['body'])),
                  for (final citation in moduleListOfMaps(turn['citations']))
                    Text(
                      '第 ${moduleInt(citation['slide_number'])} 页 · '
                      '“${moduleText(citation['quote'])}”',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  if (moduleInt(turn['dropped_citations']) > 0)
                    Text(
                      '已丢弃 ${moduleInt(turn['dropped_citations'])} 条无法核对的引用。',
                      style: theme.textTheme.bodySmall,
                    ),
                ],
              ),
            ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: ErrorView(error: _error!),
            ),
          if (widget.canModel)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Expanded(
                    child: TextField(
                      controller: _controller,
                      maxLength: 2000,
                      enabled: !_busy,
                      onChanged: (_) => setState(() {}),
                      decoration: const InputDecoration(
                        labelText: '追问',
                        hintText: '只根据已导入幻灯片和项目资料回答',
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    onPressed: _busy || _controller.text.trim().isEmpty
                        ? null
                        : _ask,
                    child: Text(_busy ? '回答中…' : '追问'),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
