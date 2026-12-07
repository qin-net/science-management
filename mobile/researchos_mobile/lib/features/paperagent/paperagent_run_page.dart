import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

const _activeStatuses = {'starting', 'created', 'running'};
const _finishedStatuses = {'completed', 'failed', 'paused', 'unavailable'};

bool _isActive(String status) => _activeStatuses.contains(status);
bool _isFinished(String status) => _finishedStatuses.contains(status);

class PaperAgentRunPage extends StatefulWidget {
  const PaperAgentRunPage({
    super.key,
    required this.project,
    required this.run,
    required this.canWrite,
  });

  final Project project;
  final PaperAgentRun run;
  final bool canWrite;

  @override
  State<PaperAgentRunPage> createState() => _PaperAgentRunPageState();
}

class _PaperAgentRunPageState extends State<PaperAgentRunPage> {
  late PaperAgentRun _run;

  bool _runLoading = true;
  Object? _runError;

  _OutputsData? _outputs;
  bool _outputsLoading = true;
  Object? _outputsError;

  _ExperimentsData? _experiments;
  bool _experimentsLoading = true;
  Object? _experimentsError;

  String? _busyAction;
  Timer? _pollTimer;

  String get _base =>
      '/projects/${widget.project.id}/paperagent/runs/${_run.id}';

  @override
  void initState() {
    super.initState();
    _run = widget.run;
    _loadRun(silent: true);
    _loadOutputs(silent: true);
    _loadExperiments(silent: true);
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  Future<void> _loadRun({bool silent = false}) async {
    if (!silent && mounted) {
      setState(() {
        _runLoading = true;
        _runError = null;
      });
    }
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get(_base));
      if (!mounted) return;
      setState(() {
        _run = PaperAgentRun.fromJson(data);
        _runError = null;
        _runLoading = false;
      });
      _schedulePoll();
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _runError = error;
        _runLoading = false;
      });
    }
  }

  Future<void> _loadOutputs({bool silent = false}) async {
    if (!silent && mounted) {
      setState(() {
        _outputsLoading = true;
        _outputsError = null;
      });
    }
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get('$_base/outputs'));
      if (!mounted) return;
      setState(() {
        _outputs = _OutputsData.fromJson(data);
        _outputsError = null;
        _outputsLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _outputsError = error;
        _outputsLoading = false;
      });
    }
  }

  Future<void> _loadExperiments({bool silent = false}) async {
    if (!silent && mounted) {
      setState(() {
        _experimentsLoading = true;
        _experimentsError = null;
      });
    }
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(await api.get('$_base/experiments'));
      if (!mounted) return;
      setState(() {
        _experiments = _ExperimentsData.fromJson(data);
        _experimentsError = null;
        _experimentsLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _experimentsError = error;
        _experimentsLoading = false;
      });
    }
  }

  Future<void> _reloadAll() async {
    await Future.wait([_loadRun(), _loadOutputs(), _loadExperiments()]);
  }

  void _schedulePoll() {
    _pollTimer?.cancel();
    _pollTimer = null;
    if (!mounted || !_isActive(_run.status)) return;
    _pollTimer = Timer.periodic(const Duration(seconds: 12), (_) {
      if (!mounted) return;
      _loadRun(silent: true);
      _loadOutputs(silent: true);
    });
  }

  Future<void> _pauseRun() async {
    final confirmed = await confirmAction(
      context,
      title: '暂停运行',
      message: '将请求 PaperAgent 暂停当前外部任务，最终状态以服务端返回为准。',
      confirmLabel: '暂停',
    );
    if (!confirmed || !mounted) return;
    setState(() => _busyAction = 'pause');
    final api = AppScope.read(context).api;
    try {
      await api.post('$_base/pause');
      if (!mounted) return;
      showSuccessSnack(context, '已请求暂停；状态以 PaperAgent 返回为准。');
      await _loadRun();
      await _loadOutputs(silent: true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _busyAction = null);
    }
  }

  Future<void> _importOutputs() async {
    setState(() => _busyAction = 'import');
    final api = AppScope.read(context).api;
    try {
      final data = jsonMap(
        await api.post('$_base/import', body: const {'include_paper': true}),
      );
      if (!mounted) return;
      final imported = jsonList(data['imported']).length;
      final skipped = optionalInt(data['skipped_existing']) ?? 0;
      showSuccessSnack(
        context,
        '已导入 $imported 个真实结果${skipped > 0 ? '，跳过 $skipped 个已存在文件' : ''}。',
      );
      await _loadOutputs(silent: true);
      await _loadRun(silent: true);
    } catch (error) {
      if (!mounted) return;
      if (error is ApiException && error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _busyAction = null);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Text(_run.title, maxLines: 1, overflow: TextOverflow.ellipsis),
        actions: [
          IconButton(
            onPressed: _reloadAll,
            icon: const Icon(Icons.refresh),
            tooltip: '刷新',
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _reloadAll,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(16),
          children: [
            if (_runLoading)
              const LoadingView(label: '读取运行状态…')
            else if (_runError != null)
              ErrorView(error: _runError!, onRetry: _loadRun)
            else
              _buildRunPanel(theme),
            const SizedBox(height: 12),
            _buildActionsPanel(theme),
            const SizedBox(height: 12),
            _buildOutputsPanel(theme),
            const SizedBox(height: 12),
            _buildExperimentsPanel(theme),
          ],
        ),
      ),
    );
  }

  Widget _buildRunPanel(ThemeData theme) {
    final reachable = _run.raw['reachable'];
    final reachableText = reachable == true
        ? '是'
        : reachable == false
        ? '否（上游暂不可达）'
        : '本次未探测';
    final attachments = jsonList(_run.raw['attachments']);
    return Panel(
      title: '运行状态',
      trailing: StatusBadge(
        label: runStatusLabel(_run.status),
        tone: statusTone(_run.status),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(_run.question, style: theme.textTheme.bodyMedium),
          const SizedBox(height: 10),
          InfoRow(
            '外部工作',
            _run.externalWorkId ?? '未创建',
            icon: Icons.cloud_outlined,
          ),
          InfoRow('创建时间', formatTime(_run.createdAt), icon: Icons.schedule),
          InfoRow(
            '更新时间',
            displayTime(_run.raw['updated_at']),
            icon: Icons.update,
          ),
          InfoRow('上游可达', reachableText, icon: Icons.wifi_tethering_outlined),
          InfoRow(
            '最后同步',
            displayTime(_run.raw['last_seen_at']),
            icon: Icons.sync,
          ),
          if (attachments.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              '附件：${attachments.map((item) {
                final map = jsonMap(item);
                return '${textOf(map['filename'], '附件')}'
                    '（${formatBytes(optionalInt(map['size_bytes']) ?? 0)}）';
              }).join('、')}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          if (_run.errorCode != null)
            _InlineError(
              text:
                  '错误 ${_run.errorCode}'
                  '${_run.errorMessage == null ? '' : ' · ${_run.errorMessage}'}',
            ),
          if (_isFinished(_run.status))
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Text(
                '运行已结束，状态以服务端返回为准；只能查看和导入真实结果。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (!widget.canWrite)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Text(
                '只读成员或已归档项目不能执行写操作。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildActionsPanel(ThemeData theme) {
    final hasWork = _run.externalWorkId != null;
    final canPause =
        widget.canWrite &&
        hasWork &&
        _isActive(_run.status) &&
        _busyAction == null;
    final canImport = widget.canWrite && hasWork && _busyAction == null;
    return Panel(
      title: '操作',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton.icon(
                onPressed: canPause ? _pauseRun : null,
                icon: _busyAction == 'pause'
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.pause_circle_outline),
                label: const Text('暂停运行'),
              ),
              OutlinedButton.icon(
                onPressed: canImport ? _importOutputs : null,
                icon: _busyAction == 'import'
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.download_outlined),
                label: const Text('导入全部结果'),
              ),
              TextButton.icon(
                onPressed: _reloadAll,
                icon: const Icon(Icons.refresh),
                label: const Text('刷新'),
              ),
            ],
          ),
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              '暂停仅对进行中的运行可用；导入会读取外部工作区的真实文件'
              '${_run.status == 'completed' ? '（完成后即可导入最终结果）' : ''}。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
          if (!hasWork)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                '这次运行没有创建外部工作，因此没有可导入的结果。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildOutputsPanel(ThemeData theme) {
    final data = _outputs;
    return Panel(
      title: '工作区输出',
      child: Builder(
        builder: (context) {
          if (_outputsLoading) {
            return const LoadingView(label: '加载输出…');
          }
          if (_outputsError != null) {
            return ErrorView(error: _outputsError!, onRetry: _loadOutputs);
          }
          if (data == null) {
            return const EmptyView(message: '暂无可用的输出数据。');
          }
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!data.upstreamAvailable)
                _InlineError(
                  text:
                      '上游暂不可用'
                      '${data.errorCode == null ? '' : '（${data.errorCode}）'}'
                      '${data.errorMessage == null ? '' : '：${data.errorMessage}'}'
                      '，只显示已导入结果。',
                ),
              const SizedBox(height: 10),
              Text(
                'PaperAgent 工作区文件',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (data.files.isEmpty)
                const EmptyView(
                  message: '尚无工作区文件。',
                  icon: Icons.folder_open_outlined,
                )
              else
                ...data.files.map((file) => _OutputFileRow(file: file)),
              const SizedBox(height: 12),
              Text(
                '已导入结果',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (data.imported.isEmpty)
                const EmptyView(
                  message: '尚未导入任何结果。',
                  icon: Icons.download_outlined,
                )
              else
                ...data.imported.map((item) => _ImportedOutputRow(map: item)),
            ],
          );
        },
      ),
    );
  }

  Widget _buildExperimentsPanel(ThemeData theme) {
    final data = _experiments;
    return Panel(
      title: '实验策略与对比',
      subtitle: '以下内容按服务端返回原样展示，不做改写。',
      child: Builder(
        builder: (context) {
          if (_experimentsLoading) {
            return const LoadingView(label: '加载实验数据…');
          }
          if (_experimentsError != null) {
            return ErrorView(
              error: _experimentsError!,
              onRetry: _loadExperiments,
            );
          }
          if (data == null) {
            return const EmptyView(message: '暂无实验数据。');
          }
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (!data.upstreamAvailable)
                _InlineError(
                  text:
                      '上游暂不可用'
                      '${data.errorCode == null ? '' : '（${data.errorCode}）'}'
                      '${data.errorMessage == null ? '' : '：${data.errorMessage}'}',
                ),
              const SizedBox(height: 10),
              Text(
                '策略（policy）',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (data.policy.isEmpty)
                const EmptyView(message: '服务端未返回实验策略。')
              else
                _JsonBlock(label: 'policy', value: data.policy),
              const SizedBox(height: 12),
              Text(
                '实验文件',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (data.files.isEmpty)
                const EmptyView(message: '服务端未返回实验文件。')
              else
                ...data.files.asMap().entries.map(
                  (entry) => _JsonBlock(
                    label: 'file ${entry.key + 1}',
                    value: entry.value,
                  ),
                ),
              const SizedBox(height: 12),
              Text(
                '对比历史',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              if (data.comparisons.isEmpty)
                const EmptyView(message: '服务端未返回对比记录。')
              else
                ...data.comparisons.asMap().entries.map(
                  (entry) => _JsonBlock(
                    label: 'comparison ${entry.key + 1}',
                    value: entry.value,
                  ),
                ),
            ],
          );
        },
      ),
    );
  }
}

class _OutputFileRow extends StatelessWidget {
  const _OutputFileRow({required this.file});

  final PaperAgentOutputFile file;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final sha = file.sha256;
    final shaLabel = sha == null
        ? ''
        : ' · SHA-256 ${sha.length < 12 ? sha : '${sha.substring(0, 12)}…'}';
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  file.path,
                  style: theme.textTheme.bodySmall?.copyWith(
                    fontFamily: 'monospace',
                  ),
                ),
              ),
              const SizedBox(width: 8),
              StatusBadge(
                label: file.imported ? '已导入' : '未导入',
                tone: file.imported ? BadgeTone.success : BadgeTone.neutral,
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '${formatBytes(file.sizeBytes)} · ${file.category}$shaLabel',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

class _ImportedOutputRow extends StatelessWidget {
  const _ImportedOutputRow({required this.map});

  final Map<String, dynamic> map;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final kind = textOf(map['kind'], 'file');
    final filename = textOf(map['filename'], '文件');
    final path = textOf(map['path']);
    final sha = textOf(map['sha256']);
    final shaLabel = sha.isEmpty
        ? ''
        : ' · SHA-256 ${sha.length < 12 ? sha : '${sha.substring(0, 12)}…'}';
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                kind == 'paper'
                    ? Icons.article_outlined
                    : Icons.insert_drive_file_outlined,
                size: 16,
                color: theme.colorScheme.primary,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  kind == 'paper' ? '生成的论文 · $filename' : filename,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          ),
          if (path.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                path,
                style: theme.textTheme.bodySmall?.copyWith(
                  fontFamily: 'monospace',
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              '${formatBytes(optionalInt(map['size_bytes']) ?? 0)}$shaLabel'
              ' · 导入于 ${displayTime(map['created_at'])}',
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

class _JsonBlock extends StatelessWidget {
  const _JsonBlock({required this.label, required this.value});

  final String label;
  final Object? value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            label,
            style: theme.textTheme.labelMedium?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          SelectableText(
            _prettyJson(value),
            style: const TextStyle(
              fontFamily: 'monospace',
              fontSize: 12,
              height: 1.4,
            ),
          ),
        ],
      ),
    );
  }
}

class _InlineError extends StatelessWidget {
  const _InlineError({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: scheme.errorContainer.withValues(alpha: 0.55),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(text, style: TextStyle(color: scheme.onErrorContainer)),
    );
  }
}

String _prettyJson(Object? value) {
  const encoder = JsonEncoder.withIndent('  ');
  try {
    return encoder.convert(value);
  } catch (_) {
    return value?.toString() ?? '';
  }
}

class _OutputsData {
  const _OutputsData({
    required this.upstreamAvailable,
    required this.errorCode,
    required this.errorMessage,
    required this.files,
    required this.imported,
  });

  final bool upstreamAvailable;
  final String? errorCode;
  final String? errorMessage;
  final List<PaperAgentOutputFile> files;
  final List<Map<String, dynamic>> imported;

  factory _OutputsData.fromJson(Map<String, dynamic> map) {
    return _OutputsData(
      upstreamAvailable: boolOf(map['upstream_available']),
      errorCode: optionalText(map['error_code']),
      errorMessage: optionalText(map['error_message']),
      files: jsonList(map['files']).map(PaperAgentOutputFile.fromJson).toList(),
      imported: jsonList(map['imported']).map(jsonMap).toList(),
    );
  }
}

class _ExperimentsData {
  const _ExperimentsData({
    required this.upstreamAvailable,
    required this.errorCode,
    required this.errorMessage,
    required this.policy,
    required this.files,
    required this.comparisons,
  });

  final bool upstreamAvailable;
  final String? errorCode;
  final String? errorMessage;
  final Map<String, dynamic> policy;
  final List<Map<String, dynamic>> files;
  final List<Map<String, dynamic>> comparisons;

  factory _ExperimentsData.fromJson(Map<String, dynamic> map) {
    final experiment = PaperAgentExperiment.fromJson(map);
    return _ExperimentsData(
      upstreamAvailable: boolOf(map['upstream_available']),
      errorCode: optionalText(map['error_code']),
      errorMessage: optionalText(map['error_message']),
      policy: experiment.policy,
      files: experiment.files.map(jsonMap).toList(),
      comparisons: experiment.comparisons.map(jsonMap).toList(),
    );
  }
}
