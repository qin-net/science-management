import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';
import '../paperagent/paperagent_run_page.dart';

const _runActiveStatuses = {'starting', 'created', 'running'};

bool _isRunActive(String status) => _runActiveStatuses.contains(status);

class PaperAgentTab extends StatelessWidget {
  const PaperAgentTab({
    super.key,
    required this.project,
    required this.canWrite,
  });

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) =>
      _PaperAgentTabBody(project: project, canWrite: canWrite);
}

class _PaperAgentTabBody extends StatefulWidget {
  const _PaperAgentTabBody({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_PaperAgentTabBody> createState() => _PaperAgentTabBodyState();
}

class _PaperAgentTabBodyState extends State<_PaperAgentTabBody> {
  PaperAgentStatus? _status;
  Object? _statusError;
  bool _statusLoading = true;

  List<PaperAgentTemplate> _templates = const [];
  bool _templatesUpstream = true;
  String? _templatesNote;
  Object? _templatesError;
  bool _templatesLoading = true;

  List<PaperAgentRun> _runs = const [];
  int _runsTotal = 0;
  Object? _runsError;
  bool _runsLoading = true;

  Timer? _pollTimer;
  bool _polling = false;

  String get _base => '/projects/${widget.project.id}/paperagent';

  @override
  void initState() {
    super.initState();
    _loadStatus();
    _loadTemplates();
    _loadRuns(silent: true);
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  Future<void> _loadStatus() async {
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get('$_base/status'));
      if (!mounted) return;
      setState(() {
        _status = PaperAgentStatus.fromJson(data);
        _statusError = null;
        _statusLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _statusError = error;
        _statusLoading = false;
      });
    }
  }

  Future<void> _loadTemplates() async {
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get('$_base/templates'));
      if (!mounted) return;
      setState(() {
        _templates = jsonList(
          data['items'],
        ).map(PaperAgentTemplate.fromJson).toList();
        _templatesUpstream = boolOf(data['upstream_available'], true);
        _templatesNote =
            optionalText(data['error_message']) ??
            optionalText(data['error_code']);
        _templatesError = null;
        _templatesLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _templatesError = error;
        _templatesLoading = false;
      });
    }
  }

  Future<void> _loadRuns({bool silent = false}) async {
    if (!silent && mounted) {
      setState(() {
        _runsLoading = true;
        _runsError = null;
      });
    }
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get('$_base/runs?limit=20'));
      if (!mounted) return;
      setState(() {
        _runs = jsonList(data['items']).map(PaperAgentRun.fromJson).toList();
        _runsTotal = optionalInt(data['total']) ?? 0;
        _runsError = null;
        _runsLoading = false;
      });
      _schedulePoll();
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _runsError = error;
        _runsLoading = false;
      });
    }
  }

  void _schedulePoll() {
    _pollTimer?.cancel();
    _pollTimer = null;
    if (!mounted) return;
    final active = _runs.any((run) => _isRunActive(run.status));
    if (!active) return;
    _pollTimer = Timer.periodic(const Duration(seconds: 10), (_) {
      if (!mounted || _polling) return;
      _polling = true;
      _loadRuns(silent: true).whenComplete(() => _polling = false);
    });
  }

  Future<void> _refreshAll() async {
    if (mounted) {
      setState(() {
        _statusLoading = true;
        _statusError = null;
        _templatesLoading = true;
        _templatesError = null;
        _runsLoading = true;
        _runsError = null;
      });
    }
    await Future.wait([
      _loadStatus(),
      _loadTemplates(),
      _loadRuns(silent: true),
    ]);
  }

  Future<void> _openStartDialog() async {
    final created = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (context) => _StartRunDialog(
        project: widget.project,
        templates: _templates,
        templatesNote: _templatesLoading
            ? '模板仍在加载，可先不选模板启动。'
            : (!_templatesUpstream || _templatesError != null)
            ? '模板服务暂不可用：${_templatesNote ?? '未知原因'}；可先不选模板启动。'
            : null,
      ),
    );
    if (created == true && mounted) {
      showSuccessSnack(context, '已提交到 PaperAgent；状态以服务端返回为准。');
      await _loadRuns();
    }
  }

  Future<void> _openRun(PaperAgentRun run) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => PaperAgentRunPage(
          project: widget.project,
          run: run,
          canWrite: widget.canWrite,
        ),
      ),
    );
    if (mounted) await _loadRuns(silent: true);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return RefreshIndicator(
      onRefresh: _refreshAll,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          PageHeader(
            title: 'PaperAgent 自主研究',
            subtitle: '提交真实问题与附件到外部服务；只展示服务端返回的状态、输出与实验数据。',
            actions: [
              IconButton(
                onPressed: _refreshAll,
                icon: const Icon(Icons.refresh),
                tooltip: '刷新',
              ),
            ],
          ),
          _buildStatusPanel(theme),
          const SizedBox(height: 12),
          _buildRunsPanel(theme),
        ],
      ),
    );
  }

  Widget _buildStatusPanel(ThemeData theme) {
    if (_statusLoading) {
      return const Panel(child: LoadingView(label: '读取 PaperAgent 状态…'));
    }
    if (_statusError != null) {
      return Panel(
        title: 'PaperAgent 状态',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            ErrorView(error: _statusError!, onRetry: _loadStatus),
            const SizedBox(height: 6),
            Text(
              '无法读取 PaperAgent 状态；这不代表服务未部署。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
        ),
      );
    }
    final status = _status;
    if (status == null) {
      return const Panel(child: EmptyView(message: '暂无 PaperAgent 状态。'));
    }
    final configured = status.configured && status.enabled;
    final commit = status.upstreamCommit;
    return Panel(
      title: 'PaperAgent 状态',
      trailing: StatusBadge(
        label: configured ? '已配置' : '尚未配置',
        tone: configured ? BadgeTone.success : BadgeTone.warning,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (commit.isNotEmpty)
            InfoRow(
              '上游提交',
              commit.length > 8 ? commit.substring(0, 8) : commit,
              icon: Icons.commit,
            ),
          InfoRow(
            '服务地址',
            status.baseUrlConfigured ? '已配置' : '未配置',
            icon: Icons.link,
          ),
          InfoRow(
            '服务凭据',
            status.credentialsConfigured ? '已配置' : '未配置',
            icon: Icons.key_outlined,
          ),
          if (status.message.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                status.message,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (!configured) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: theme.colorScheme.tertiaryContainer.withValues(
                  alpha: 0.5,
                ),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Text(
                'PaperAgent 尚未配置，当前不能启动新运行。'
                '请管理员在服务端配置 PAPERAGENT_BASE_URL 与服务凭据后重试。',
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: theme.colorScheme.onTertiaryContainer,
                ),
              ),
            ),
          ] else ...[
            const SizedBox(height: 12),
            if (!widget.canWrite)
              Text(
                '只读成员或已归档项目不能启动新运行。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              )
            else
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _openStartDialog,
                  icon: const Icon(Icons.play_arrow),
                  label: const Text('开始自主研究'),
                ),
              ),
            if (_templatesLoading)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '模板加载中…',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              )
            else if (_templatesError != null || !_templatesUpstream)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '模板暂不可用'
                  '${_templatesNote == null ? '' : '：$_templatesNote'}'
                  '；仍可不选模板启动。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              )
            else if (_templates.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '可用模板 ${_templates.length} 个。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildRunsPanel(ThemeData theme) {
    return Panel(
      title: '运行记录',
      subtitle: _runsTotal > 0 ? '共 $_runsTotal 条' : null,
      trailing: IconButton(
        onPressed: () => _loadRuns(),
        icon: const Icon(Icons.refresh),
        tooltip: '刷新运行记录',
      ),
      child: Builder(
        builder: (context) {
          if (_runsLoading) {
            return const LoadingView(label: '加载运行记录…');
          }
          if (_runsError != null) {
            return ErrorView(error: _runsError!, onRetry: () => _loadRuns());
          }
          if (_runs.isEmpty) {
            return const EmptyView(
              message: '还没有 PaperAgent 运行。',
              icon: Icons.science_outlined,
            );
          }
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              ..._runs.map(
                (run) => _RunCard(run: run, onTap: () => _openRun(run)),
              ),
              if (_runs.any((run) => _isRunActive(run.status)))
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    '检测到进行中的运行，列表每 10 秒自动刷新。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
            ],
          );
        },
      ),
    );
  }
}

class _RunCard extends StatelessWidget {
  const _RunCard({required this.run, required this.onTap});

  final PaperAgentRun run;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final attachments = jsonList(run.raw['attachments']);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Material(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(12),
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Expanded(
                      child: Text(
                        run.title,
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    StatusBadge(
                      label: runStatusLabel(run.status),
                      tone: statusTone(run.status),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  run.question,
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 6),
                Text(
                  '外部工作 ${run.externalWorkId ?? '未创建'}'
                  ' · 更新 ${displayTime(run.raw['updated_at'])}'
                  '${run.raw['reachable'] == false ? ' · 上游暂不可达' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                if (attachments.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      '附件：${attachments.map((item) {
                        final map = jsonMap(item);
                        return '${textOf(map['filename'], '附件')}'
                            '（${formatBytes(optionalInt(map['size_bytes']) ?? 0)}）';
                      }).join('、')}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                if (run.errorCode != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      '错误 ${run.errorCode}'
                      '${run.errorMessage == null ? '' : ' · ${run.errorMessage}'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                  ),
                const SizedBox(height: 6),
                Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    Text(
                      '查看结果',
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: theme.colorScheme.primary,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(width: 2),
                    Icon(
                      Icons.chevron_right,
                      size: 18,
                      color: theme.colorScheme.primary,
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _StartRunDialog extends StatefulWidget {
  const _StartRunDialog({
    required this.project,
    required this.templates,
    this.templatesNote,
  });

  final Project project;
  final List<PaperAgentTemplate> templates;
  final String? templatesNote;

  @override
  State<_StartRunDialog> createState() => _StartRunDialogState();
}

class _StartRunDialogState extends State<_StartRunDialog> {
  final _questionCtrl = TextEditingController();
  final _titleCtrl = TextEditingController();
  final _literatureQueryCtrl = TextEditingController();
  final _requestLimitCtrl = TextEditingController();
  final _timeoutCtrl = TextEditingController();
  final _costCtrl = TextEditingController();

  int _templateId = 0;
  String _outputMode = 'markdown';
  String _literatureMode = 'on_request';
  bool _compactPaper = true;
  bool _reuseExperience = true;
  PlatformFile? _attachment;
  Uint8List? _attachmentBytes;
  int _attachmentSize = 0;
  bool _busy = false;
  Object? _error;

  @override
  void dispose() {
    _questionCtrl.dispose();
    _titleCtrl.dispose();
    _literatureQueryCtrl.dispose();
    _requestLimitCtrl.dispose();
    _timeoutCtrl.dispose();
    _costCtrl.dispose();
    super.dispose();
  }

  Future<void> _pickAttachment() async {
    try {
      final file = await FilePicker.pickFile();
      if (file == null) return;
      final bytes = await file.readAsBytes();
      if (!mounted) return;
      setState(() {
        _attachment = file;
        _attachmentBytes = bytes;
        _attachmentSize = bytes.length;
        _error = null;
      });
    } catch (error) {
      if (mounted) setState(() => _error = error);
    }
  }

  void _clearAttachment() {
    setState(() {
      _attachment = null;
      _attachmentBytes = null;
      _attachmentSize = 0;
    });
  }

  Future<void> _submit() async {
    final question = _questionCtrl.text.trim();
    if (question.isEmpty) {
      setState(() => _error = '研究问题不能为空。');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final api = AppScope.read(context).api;
    try {
      final setup = <String, dynamic>{
        'literature_mode': _literatureMode,
        'literature_query': _literatureQueryCtrl.text.trim(),
        'compact_paper': _compactPaper,
        'reuse_experience': _reuseExperience,
      };
      final requestLimit = int.tryParse(_requestLimitCtrl.text.trim());
      if (requestLimit != null && (requestLimit < 1 || requestLimit > 100000)) {
        throw const ApiException(
          422,
          'validation_error',
          '请求次数上限必须在 1–100000 之间。',
        );
      }
      if (requestLimit != null) setup['request_limit'] = requestLimit;
      final timeout = double.tryParse(_timeoutCtrl.text.trim());
      if (timeout != null && (timeout <= 0 || timeout > 86400)) {
        throw const ApiException(
          422,
          'validation_error',
          '单次超时必须在 0–86400 秒之间。',
        );
      }
      if (timeout != null) setup['timeout_seconds'] = timeout;
      final cost = double.tryParse(_costCtrl.text.trim());
      if (cost != null && (cost <= 0 || cost > 1000000)) {
        throw const ApiException(
          422,
          'validation_error',
          '费用上限必须在 0–1000000 美元之间。',
        );
      }
      if (cost != null) setup['cost_limit_usd'] = cost;

      final payload = <String, dynamic>{
        'question': question,
        'output_mode': _outputMode,
        'setup': setup,
      };
      final title = _titleCtrl.text.trim();
      if (title.isNotEmpty) payload['title'] = title;
      if (_templateId > 0) payload['template_id'] = _templateId;
      if (_attachment != null && _attachmentBytes != null) {
        payload['attachments'] = [
          {
            'filename': _attachment!.name,
            'content_base64': base64Encode(_attachmentBytes!),
          },
        ];
      }

      await api.post(
        '/projects/${widget.project.id}/paperagent/runs',
        body: payload,
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _error = error;
        _busy = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: const Text('开始 PaperAgent 研究'),
      content: SizedBox(
        width: double.maxFinite,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _questionCtrl,
                enabled: !_busy,
                maxLines: 4,
                maxLength: 20000,
                decoration: const InputDecoration(
                  labelText: '研究问题 *',
                  hintText: '例如：分析温度与产率的关系，建立模型并写出论文',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _titleCtrl,
                enabled: !_busy,
                maxLength: 200,
                decoration: const InputDecoration(
                  labelText: '标题（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<int>(
                initialValue: _templateId,
                decoration: const InputDecoration(
                  labelText: '模板（可选）',
                  border: OutlineInputBorder(),
                ),
                items: [
                  const DropdownMenuItem<int>(value: 0, child: Text('不使用模板')),
                  ...widget.templates.map(
                    (template) => DropdownMenuItem<int>(
                      value: template.id,
                      child: Text(
                        template.name,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ),
                ],
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _templateId = value ?? 0),
              ),
              if (widget.templatesNote != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    widget.templatesNote!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                initialValue: _outputMode,
                decoration: const InputDecoration(
                  labelText: '输出格式',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'markdown', child: Text('Markdown')),
                  DropdownMenuItem(value: 'word', child: Text('Word')),
                  DropdownMenuItem(value: 'latex', child: Text('LaTeX')),
                ],
                onChanged: _busy
                    ? null
                    : (value) =>
                          setState(() => _outputMode = value ?? 'markdown'),
              ),
              const SizedBox(height: 16),
              Text(
                '入口配置（setup）',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 8),
              DropdownButtonFormField<String>(
                initialValue: _literatureMode,
                decoration: const InputDecoration(
                  labelText: '文献模式',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 'off', child: Text('关闭')),
                  DropdownMenuItem(value: 'on_request', child: Text('按需')),
                  DropdownMenuItem(value: 'auto', child: Text('自动')),
                ],
                onChanged: _busy
                    ? null
                    : (value) => setState(
                        () => _literatureMode = value ?? 'on_request',
                      ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _literatureQueryCtrl,
                enabled: !_busy,
                maxLength: 300,
                decoration: const InputDecoration(
                  labelText: '文献检索词（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('精简论文'),
                subtitle: const Text('compact_paper'),
                value: _compactPaper,
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _compactPaper = value),
              ),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('复用经验'),
                subtitle: const Text('reuse_experience'),
                value: _reuseExperience,
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _reuseExperience = value),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _requestLimitCtrl,
                enabled: !_busy,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: '请求次数上限（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _timeoutCtrl,
                enabled: !_busy,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                decoration: const InputDecoration(
                  labelText: '超时秒数（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _costCtrl,
                enabled: !_busy,
                keyboardType: const TextInputType.numberWithOptions(
                  decimal: true,
                ),
                decoration: const InputDecoration(
                  labelText: '费用上限 USD（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 16),
              Text(
                '附件（可选，仅一个）',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  OutlinedButton.icon(
                    onPressed: _busy ? null : _pickAttachment,
                    icon: const Icon(Icons.attach_file),
                    label: Text(_attachment == null ? '选择附件' : '重新选择'),
                  ),
                  if (_attachment != null) ...[
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        '${_attachment!.name}'
                        '（${formatBytes(_attachmentSize)}）',
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall,
                      ),
                    ),
                    IconButton(
                      onPressed: _busy ? null : _clearAttachment,
                      icon: const Icon(Icons.close),
                      tooltip: '移除附件',
                    ),
                  ],
                ],
              ),
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '附件内容以 base64 提交到后端，实际大小与格式限制以服务端为准。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: ErrorView(error: _error!),
                ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.of(context).pop(false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _busy ? null : _submit,
          child: _busy
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('开始研究'),
        ),
      ],
    );
  }
}
