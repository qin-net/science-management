import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';
import '../modules/reader/pdf_canvas_page.dart';
import '../modules/reader/reader_deep_modules_page.dart';

const _unavailableReasons = <String, String>{
  'no_file': '没有 PDF',
  'not_parsed': '尚未解析',
  'no_text': '没有解析出文本',
};

const _noteKindLabels = <String, String>{
  'project': '项目笔记',
  'paper': '文献笔记',
  'annotation': '批注',
};

String _reasonLabel(String reason) => _unavailableReasons[reason] ?? reason;

class PaperReaderPage extends StatefulWidget {
  const PaperReaderPage({
    super.key,
    required this.project,
    required this.paper,
  });

  final Project project;
  final Paper paper;

  @override
  State<PaperReaderPage> createState() => _PaperReaderPageState();
}

class _PaperReaderPageState extends State<PaperReaderPage> {
  Paper? _paper;
  Object? _loadError;
  bool _loading = true;

  final List<PaperBlock> _blocks = [];
  int _loadedPage = 0;
  bool _blocksLoading = false;
  Object? _blocksError;
  bool _blocksParsed = true;
  bool _blocksExhausted = false;
  int? _pageCount;

  final _questionController = TextEditingController();
  Map<String, dynamic>? _answer;
  bool _asking = false;
  String? _askError;

  final _noteController = TextEditingController();
  List<NoteItem> _notes = const [];
  int _notesTotal = 0;
  bool _notesLoading = false;
  String? _notesError;
  bool _savingNote = false;

  Map<String, dynamic>? _summary;
  bool _summarizing = false;
  String? _summaryError;
  String _summaryLanguage = 'zh';
  String? _summaryLanguageShown;
  bool _summarySaved = false;

  @override
  void initState() {
    super.initState();
    _loadPaper();
  }

  @override
  void dispose() {
    _questionController.dispose();
    _noteController.dispose();
    super.dispose();
  }

  Future<void> _loadPaper() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final previousVersionId = _paper?.currentVersion?.id;
      final data = await AppScope.read(
        context,
      ).api.get('/projects/${widget.project.id}/papers/${widget.paper.id}');
      if (!mounted) return;
      final paper = Paper.fromJson(data, projectId: widget.project.id);
      final versionChanged = previousVersionId != paper.currentVersion?.id;
      setState(() {
        _paper = paper;
        _loading = false;
        _pageCount = paper.currentVersion?.pageCount;
        _blocks.clear();
        _loadedPage = 0;
        _blocksParsed = true;
        _blocksExhausted = false;
        _blocksError = null;
        if (versionChanged) {
          _answer = null;
          _askError = null;
          _summary = null;
          _summaryLanguageShown = null;
          _summarySaved = false;
          _summaryError = null;
        }
      });
      await _loadNotes();
      if (paper.currentVersion != null) {
        await _loadNextBlocks();
      }
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _loading = false;
        _loadError = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _loadError = error;
      });
    }
  }

  Future<void> _loadNotes() async {
    setState(() {
      _notesLoading = true;
      _notesError = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.project.id}/notes'
          '?paper_id=${widget.paper.id}&limit=50',
        ),
      );
      if (!mounted) return;
      setState(() {
        _notes = jsonList(data['items']).map(NoteItem.fromJson).toList();
        _notesTotal = optionalInt(data['total']) ?? _notes.length;
        _notesLoading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _notesLoading = false;
        _notesError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _notesLoading = false;
        _notesError = error.toString();
      });
    }
  }

  Future<void> _loadNextBlocks() async {
    final version = _paper?.currentVersion;
    final paper = _paper;
    if (version == null || paper == null || _blocksLoading) return;
    final pageNo = _loadedPage + 1;
    setState(() {
      _blocksLoading = true;
      _blocksError = null;
    });
    try {
      final api = AppScope.read(context).api;
      final collected = <PaperBlock>[];
      var offset = 0;
      var parsed = true;
      while (true) {
        final data = jsonMap(
          await api.get(
            '/projects/${widget.project.id}/papers/${paper.id}'
            '/versions/${version.id}/blocks'
            '?page=$pageNo&offset=$offset&limit=50',
          ),
        );
        parsed = boolOf(data['parsed'], true);
        final total = optionalInt(data['total']) ?? 0;
        final items = jsonList(data['items']).map(PaperBlock.fromJson).toList();
        collected.addAll(items);
        offset += items.length;
        if (items.isEmpty || offset >= total) break;
      }
      if (!mounted) return;
      setState(() {
        _blocks.addAll(collected);
        _blocksParsed = parsed;
        _loadedPage = pageNo;
        _blocksLoading = false;
        _blocksExhausted =
            !parsed ||
            (_pageCount != null ? pageNo >= _pageCount! : collected.isEmpty);
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _blocksLoading = false;
        _blocksError = error;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _blocksLoading = false;
        _blocksError = error;
      });
    }
  }

  Future<void> _ask() async {
    final paper = _paper;
    final version = paper?.currentVersion;
    if (paper == null || version == null) return;
    final question = _questionController.text.trim();
    if (question.isEmpty) {
      showErrorSnack(context, '请输入问题');
      return;
    }
    setState(() {
      _asking = true;
      _askError = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/papers/${paper.id}'
          '/versions/${version.id}/ask',
          body: {'question': question},
          timeout: const Duration(seconds: 120),
        ),
      );
      if (!mounted) return;
      setState(() {
        _answer = data;
        _asking = false;
        _questionController.clear();
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _asking = false;
        _askError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _asking = false;
        _askError = error.toString();
      });
    }
  }

  Future<void> _summarize({bool refresh = false}) async {
    final paper = _paper;
    if (paper == null) return;
    setState(() {
      _summarizing = true;
      _summaryError = null;
      if (!refresh) {
        _summary = null;
        _summarySaved = false;
      }
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/papers/${paper.id}/summary',
          body: {'language': _summaryLanguage, 'refresh': refresh},
          timeout: const Duration(seconds: 180),
        ),
      );
      if (!mounted) return;
      setState(() {
        _summary = data;
        _summaryLanguageShown = _summaryLanguage;
        _summarySaved = false;
        _summarizing = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _summarizing = false;
        _summaryError = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _summarizing = false;
        _summaryError = error.toString();
      });
    }
  }

  String _summaryToNote(Map<String, dynamic> answer) {
    final lines = <String>['核心贡献总结（模型生成，请核对原文）'];
    final versionIds = <String>{};
    final segments = jsonList(answer['segments']).map(jsonMap).toList();
    for (final segment in segments) {
      for (final evidence in jsonList(segment['evidence']).map(jsonMap)) {
        final id = optionalText(evidence['version_id']);
        if (id != null) versionIds.add(id);
      }
    }
    if (versionIds.isNotEmpty) {
      lines.add('原文 PDF 版本 ID：${versionIds.join('、')}');
    }
    for (final segment in segments) {
      final text = textOf(segment['text']);
      if (!boolOf(segment['supported'])) {
        lines.add('【无出处】$text');
        continue;
      }
      final pages = <int>{};
      for (final evidence in jsonList(segment['evidence']).map(jsonMap)) {
        final page = optionalInt(evidence['page_no']);
        if (page != null) pages.add(page);
      }
      final sorted = pages.toList()..sort();
      lines.add(sorted.isEmpty ? text : '$text（第 ${sorted.join('、')} 页）');
    }
    return lines.join('\n');
  }

  Future<void> _saveSummaryNote() async {
    final answer = _summary;
    final paper = _paper;
    if (answer == null || paper == null || _summarySaved) return;
    setState(() {
      _summarySaved = true;
    });
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/notes',
        body: {'body': _summaryToNote(answer), 'paper_id': paper.id},
      );
      if (!mounted) return;
      showSuccessSnack(context, '已存为笔记');
      await _loadNotes();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _summarySaved = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _summarySaved = false);
      showErrorSnack(context, error);
    }
  }

  Future<void> _addNote() async {
    final body = _noteController.text.trim();
    if (body.isEmpty) {
      showErrorSnack(context, '笔记内容不能为空');
      return;
    }
    setState(() => _savingNote = true);
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/notes',
        body: {'body': body, 'paper_id': widget.paper.id},
      );
      if (!mounted) return;
      _noteController.clear();
      showSuccessSnack(context, '已添加笔记');
      await _loadNotes();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _savingNote = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('阅读器'),
        actions: [
          if (_paper != null && AppScope.of(context).selectedWorkspace != null)
            IconButton(
              tooltip: '深度分析',
              icon: const Icon(Icons.auto_awesome_outlined),
              onPressed: () {
                final paper = _paper!;
                final workspace = AppScope.read(context).selectedWorkspace!;
                final canWrite =
                    workspace.canWrite &&
                    widget.project.active &&
                    (widget.project.workspaceId.isEmpty ||
                        workspace.id == widget.project.workspaceId);
                Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => ReaderDeepModulesPage(
                      project: widget.project,
                      paper: paper,
                      workspace: workspace,
                      canWrite: canWrite,
                    ),
                  ),
                );
              },
            ),
          if (_paper?.currentVersion != null)
            IconButton(
              tooltip: 'PDF 画布',
              icon: const Icon(Icons.picture_as_pdf_outlined),
              onPressed: () {
                final paper = _paper!;
                Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => PdfCanvasPage(
                      project: widget.project,
                      paper: paper,
                      version: paper.currentVersion!,
                    ),
                  ),
                );
              },
            ),
          IconButton(
            tooltip: '刷新',
            onPressed: _loading ? null : _loadPaper,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _loading
          ? const LoadingView()
          : _loadError != null
          ? ListView(
              padding: const EdgeInsets.all(16),
              children: [ErrorView(error: _loadError!, onRetry: _loadPaper)],
            )
          : _buildContent(context),
    );
  }

  Widget _buildContent(BuildContext context) {
    final paper = _paper!;
    final theme = Theme.of(context);
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace;
    final inWorkspace =
        workspace != null &&
        (widget.project.workspaceId.isEmpty ||
            workspace.id == widget.project.workspaceId);
    final canWrite =
        workspace != null &&
        inWorkspace &&
        workspace.canWrite &&
        widget.project.active;
    // Asking and summarizing a parsed version is safe on archived projects;
    // the backend gates these on the run capability, not the archive status.
    final canRun = workspace != null && inWorkspace && workspace.canRun;
    final version = paper.currentVersion;
    final job = paper.parseJob;

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        if (widget.project.archived)
          Container(
            margin: const EdgeInsets.only(bottom: 12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.tertiaryContainer,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Text(
              '项目已归档，只读。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onTertiaryContainer,
              ),
            ),
          ),
        Panel(
          title: paper.title,
          subtitle: paper.authors.isEmpty ? '作者未知' : paper.authors.join('，'),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              InfoRow('年份', paper.year?.toString() ?? '未知'),
              InfoRow('期刊/会议', paper.venue.isEmpty ? '未知' : paper.venue),
              if (paper.doi != null) InfoRow('DOI', paper.doi!),
              if (paper.arxivId != null) InfoRow('arXiv', paper.arxivId!),
              InfoRow('创建时间', formatTime(paper.createdAt)),
              const Divider(height: 20),
              if (version == null)
                const EmptyView(
                  message: '这个文献还没有 PDF 版本。',
                  icon: Icons.description_outlined,
                )
              else ...[
                InfoRow('当前版本', 'v${version.versionNo}'),
                InfoRow(
                  '文件',
                  '${version.filename} · ${formatBytes(version.sizeBytes)}',
                ),
                InfoRow('页数', version.pageCount?.toString() ?? '未知'),
                const SizedBox(height: 6),
                Row(
                  children: [
                    StatusBadge(
                      label: job == null ? '未解析' : jobStatusLabel(job.status),
                      tone: job == null
                          ? BadgeTone.neutral
                          : statusTone(job.status),
                    ),
                    if (job?.running == true) ...[
                      const SizedBox(width: 8),
                      const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      ),
                      const SizedBox(width: 6),
                      Text('解析进行中…', style: theme.textTheme.bodySmall),
                    ],
                  ],
                ),
                if (job?.failed == true)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      '解析失败：${job?.errorMessage ?? job?.errorCode ?? '未知错误'}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                  ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        _buildBlocksPanel(context, paper, version, job),
        const SizedBox(height: 12),
        if (canRun)
          _buildAskPanel(context, version)
        else
          const Panel(
            title: '阅读助手',
            child: EmptyView(
              message: '当前角色没有运行模型功能的权限。',
              icon: Icons.lock_outline,
            ),
          ),
        const SizedBox(height: 12),
        if (canRun)
          version == null
              ? const Panel(
                  title: '核心贡献总结',
                  child: EmptyView(
                    message: '有可解析的 PDF 版本后才能生成总结。',
                    icon: Icons.summarize_outlined,
                  ),
                )
              : _buildSummaryPanel(context, paper, canWrite)
        else
          const Panel(
            title: '核心贡献总结',
            child: EmptyView(
              message: '当前角色没有运行模型功能的权限。',
              icon: Icons.lock_outline,
            ),
          ),
        const SizedBox(height: 12),
        _buildNotesPanel(context, paper, canWrite),
      ],
    );
  }

  Widget _buildBlocksPanel(
    BuildContext context,
    Paper paper,
    PaperVersion? version,
    ParseJob? job,
  ) {
    final theme = Theme.of(context);
    final jobRunning = job?.running == true;
    final groups = <int, List<PaperBlock>>{};
    for (final block in _blocks) {
      groups.putIfAbsent(block.pageNo, () => []).add(block);
    }
    final pages = groups.keys.toList()..sort();

    return Panel(
      title: '解析文本',
      subtitle: version == null
          ? '这个文献还没有 PDF。'
          : _blocksParsed
          ? '按页显示 v${version.versionNo} 的解析结果'
          : '解析完成后，文本块会显示在这里。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_blocksLoading)
            const Padding(
              padding: EdgeInsets.only(bottom: 8),
              child: LinearProgressIndicator(minHeight: 3),
            ),
          if (_blocksError != null)
            ErrorView(error: _blocksError!, onRetry: _loadNextBlocks)
          else if (version == null)
            const EmptyView(
              message: '没有可阅读的版本。',
              icon: Icons.description_outlined,
            )
          else if (!_blocksParsed && !_blocksLoading)
            EmptyView(
              message: jobRunning ? '解析进行中，完成后即可阅读文本。' : '这个版本没有可用的解析文本。',
              icon: Icons.hourglass_empty,
            )
          else ...[
            for (final page in pages) ...[
              Padding(
                padding: const EdgeInsets.only(top: 8, bottom: 4),
                child: Text(
                  '第 $page 页',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (!groups[page]!.any((block) => block.text.trim().isNotEmpty))
                Text(
                  '这一页没有可提取的文本（可能是扫描页）。',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                )
              else
                for (final block in groups[page]!)
                  if (block.text.trim().isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: SelectableText(
                        block.text,
                        style: block.kind.contains('header')
                            ? theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.w700,
                              )
                            : theme.textTheme.bodyMedium,
                      ),
                    ),
            ],
            if (_blocksParsed &&
                !_blocksExhausted &&
                !_blocksLoading &&
                _blocksError == null)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: OutlinedButton.icon(
                    onPressed: _loadNextBlocks,
                    icon: const Icon(Icons.expand_more),
                    label: Text(
                      _loadedPage == 0
                          ? '加载文本'
                          : '加载下一页（第 ${_loadedPage + 1} 页）',
                    ),
                  ),
                ),
              ),
            if (_blocksParsed &&
                _blocks.isEmpty &&
                !_blocksLoading &&
                _blocksError == null)
              const EmptyView(
                message: '还没有加载到文本块。',
                icon: Icons.text_snippet_outlined,
              ),
            if (_blocksParsed && _loadedPage > 0)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '已加载到第 $_loadedPage 页'
                  '${_pageCount != null ? ' / 共 $_pageCount 页' : ''}',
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

  Widget _buildAskPanel(BuildContext context, PaperVersion? version) {
    final theme = Theme.of(context);
    return Panel(
      title: version == null ? '阅读助手' : '阅读助手 · v${version.versionNo}',
      subtitle: '提问时，你的问题和这个版本的解析文本会发送给配置的模型服务，请核对回答所附的原文。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (version == null)
            const EmptyView(
              message: '有可解析的 PDF 版本后才能提问。',
              icon: Icons.question_answer_outlined,
            )
          else ...[
            if (_askError != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Text(
                  _askError!,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                  ),
                ),
              ),
            TextField(
              controller: _questionController,
              enabled: !_asking,
              minLines: 2,
              maxLines: 5,
              maxLength: 2000,
              decoration: const InputDecoration(
                labelText: '问题',
                hintText: '例如：这篇论文的核心方法是什么？',
              ),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                FilledButton.icon(
                  onPressed: _asking ? null : _ask,
                  icon: const Icon(Icons.send_outlined),
                  label: Text(_asking ? '等待回答…' : '提问'),
                ),
                if (_answer != null)
                  TextButton(
                    onPressed: _asking
                        ? null
                        : () => setState(() {
                            _answer = null;
                            _askError = null;
                          }),
                    child: const Text('清除回答'),
                  ),
              ],
            ),
            if (_asking)
              const Padding(
                padding: EdgeInsets.only(top: 10),
                child: LinearProgressIndicator(minHeight: 3),
              ),
            if (_answer != null) ...[
              const SizedBox(height: 10),
              _AnswerView(
                answer: _answer!,
                paperTitle: _paper?.title ?? widget.paper.title,
              ),
            ],
          ],
        ],
      ),
    );
  }

  Widget _buildSummaryPanel(BuildContext context, Paper paper, bool canWrite) {
    final theme = Theme.of(context);
    final answer = _summary;
    final canRefresh =
        answer != null && _summaryLanguageShown == _summaryLanguage;
    return Panel(
      title: '核心贡献总结',
      subtitle: '生成新总结会把所选解析文本发送给模型服务并使用模型额度，请对照原文核对。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              DropdownButton<String>(
                value: _summaryLanguage,
                onChanged: _summarizing
                    ? null
                    : (value) {
                        if (value != null) {
                          setState(() => _summaryLanguage = value);
                        }
                      },
                items: const [
                  DropdownMenuItem(value: 'zh', child: Text('中文')),
                  DropdownMenuItem(value: 'en', child: Text('English')),
                ],
              ),
              FilledButton.icon(
                onPressed: _summarizing ? null : () => _summarize(),
                icon: const Icon(Icons.auto_awesome_outlined),
                label: Text(_summarizing ? '生成中…' : '生成总结'),
              ),
              if (canRefresh)
                OutlinedButton(
                  onPressed: _summarizing
                      ? null
                      : () => _summarize(refresh: true),
                  child: const Text('重新生成'),
                ),
            ],
          ),
          if (_summarizing)
            const Padding(
              padding: EdgeInsets.only(top: 10),
              child: LinearProgressIndicator(minHeight: 3),
            ),
          if (_summaryError != null)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                _summaryError!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
            ),
          if (answer != null) ...[
            const SizedBox(height: 10),
            _AnswerView(answer: answer, paperTitle: paper.title),
            if (canWrite && jsonList(answer['segments']).isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Align(
                  alignment: Alignment.centerRight,
                  child: TextButton.icon(
                    onPressed: _summarySaved ? null : _saveSummaryNote,
                    icon: const Icon(Icons.note_add_outlined),
                    label: Text(_summarySaved ? '已存为笔记' : '存为笔记'),
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildNotesPanel(BuildContext context, Paper paper, bool canWrite) {
    final theme = Theme.of(context);
    return Panel(
      title: '文献笔记${_notesTotal > 0 ? '（$_notesTotal）' : ''}',
      subtitle: '笔记会关联到这篇文献。',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (canWrite) ...[
            TextField(
              controller: _noteController,
              enabled: !_savingNote,
              minLines: 3,
              maxLines: 8,
              maxLength: 20000,
              decoration: const InputDecoration(
                labelText: '笔记内容',
                hintText: '记录这篇文献的要点…',
              ),
            ),
            const SizedBox(height: 6),
            Align(
              alignment: Alignment.centerRight,
              child: FilledButton.icon(
                onPressed: _savingNote ? null : _addNote,
                icon: const Icon(Icons.add),
                label: Text(_savingNote ? '保存中…' : '添加笔记'),
              ),
            ),
            const Divider(height: 24),
          ] else
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Text(
                '只读：当前角色不能添加笔记。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          if (_notesLoading) const LinearProgressIndicator(minHeight: 3),
          if (_notesError != null)
            ErrorView(error: _notesError!, onRetry: _loadNotes)
          else if (!_notesLoading && _notes.isEmpty)
            const EmptyView(
              message: '还没有这篇文献的笔记。',
              icon: Icons.sticky_note_2_outlined,
            )
          else
            for (final note in _notes)
              _NoteCard(
                key: ValueKey(note.id),
                note: note,
                paperTitle: paper.title,
              ),
          if (_notesTotal > _notes.length)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(
                '已显示 ${_notes.length} / $_notesTotal 条。',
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

class _AnswerView extends StatelessWidget {
  const _AnswerView({required this.answer, required this.paperTitle});

  final Map<String, dynamic> answer;
  final String paperTitle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final segments = jsonList(answer['segments']).map(jsonMap).toList();
    final unavailable = jsonList(answer['unavailable']).map(jsonMap).toList();
    final usage = jsonMap(answer['usage']);
    final model = textOf(answer['model']);
    final answerable = boolOf(answer['answerable'], true);
    final dropped = optionalInt(answer['dropped_citations']) ?? 0;
    final inputTokens = optionalInt(usage['input_tokens']);
    final outputTokens = optionalInt(usage['output_tokens']);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (boolOf(answer['retrieved']))
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              '从全文索引选取相关段落',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        if (!answerable && segments.isEmpty)
          const EmptyView(
            message: '所选文献里没有找到依据。',
            icon: Icons.search_off_outlined,
          ),
        for (final segment in segments)
          _AnswerSegment(segment: segment, paperTitle: paperTitle),
        if (dropped > 0)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '模型给出了 $dropped 个无效的出处编号，已丢弃。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        if (unavailable.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '未用于回答：${unavailable.map((item) {
                return '${textOf(item['paper_title'], '（标题未知）')}'
                    '（${_reasonLabel(textOf(item['reason']))}）';
              }).join('，')}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        if (model.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '模型：$model'
              '${inputTokens != null ? ' · 输入 $inputTokens token' : ''}'
              '${outputTokens != null ? ' · 输出 $outputTokens token' : ''}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
      ],
    );
  }
}

class _AnswerSegment extends StatelessWidget {
  const _AnswerSegment({required this.segment, required this.paperTitle});

  final Map<String, dynamic> segment;
  final String paperTitle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final supported = boolOf(segment['supported']);
    final evidence = jsonList(
      segment['evidence'],
    ).map(jsonMap).toList(growable: false);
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
          SelectableText(textOf(segment['text'])),
          const SizedBox(height: 6),
          if (supported)
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              childrenPadding: EdgeInsets.zero,
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              title: Text(
                '有依据（${evidence.length} 处原文）',
                style: theme.textTheme.bodySmall,
              ),
              children: [
                for (final item in evidence)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${textOf(item['paper_title'], paperTitle)} · '
                          '第 ${optionalInt(item['page_no']) ?? '?'} 页',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                        SelectableText(
                          textOf(item['text']),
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
      ),
    );
  }
}

class _NoteCard extends StatelessWidget {
  const _NoteCard({super.key, required this.note, required this.paperTitle});

  final NoteItem note;
  final String paperTitle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final author = note.authorName.isEmpty ? '未知用户' : note.authorName;
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        border: Border.all(color: theme.colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label: _noteKindLabels[note.kind] ?? note.kind,
                tone: BadgeTone.info,
              ),
              const Spacer(),
              Flexible(
                child: Text(
                  '$author · ${formatTime(note.updatedAt ?? note.createdAt)}'
                  '${note.version > 1 ? '（已编辑）' : ''}',
                  textAlign: TextAlign.right,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            ],
          ),
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              '关联文献：${note.paperTitle ?? paperTitle}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
          ),
          if (note.body.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: SelectableText(
                note.body,
                style: theme.textTheme.bodyMedium,
              ),
            ),
        ],
      ),
    );
  }
}
