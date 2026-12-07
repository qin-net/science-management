import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

const _zh = 'zh';
const _en = 'en';

List<DropdownMenuItem<String>> _languageItems() => const [
  DropdownMenuItem(value: _zh, child: Text('中文')),
  DropdownMenuItem(value: _en, child: Text('English')),
];

Widget _languagePicker(
  String value,
  ValueChanged<String> onChanged, {
  List<Widget> trailing = const [],
}) {
  return Wrap(
    spacing: 10,
    runSpacing: 8,
    crossAxisAlignment: WrapCrossAlignment.center,
    children: [
      DropdownButton<String>(
        value: value,
        items: _languageItems(),
        onChanged: (next) {
          if (next != null) onChanged(next);
        },
      ),
      ...trailing,
    ],
  );
}

String _usageSuffix(dynamic raw) {
  final usage = moduleMap(raw);
  final parts = <String>[];
  final input = usage['input_tokens'];
  final output = usage['output_tokens'];
  if (input != null) parts.add('输入 $input token');
  if (output != null) parts.add('输出 $output token');
  return parts.isEmpty ? '' : ' · ${parts.join(' · ')}';
}

String _timeText(dynamic value) {
  final date = moduleDate(value);
  return date == null ? '—' : formatTime(date);
}

String _fingerprintLabel(dynamic value) {
  final text = moduleText(value);
  if (text.isEmpty) return '—';
  return text.length <= 12 ? text : text.substring(0, 12);
}

List<Widget> _projectNotices(Project project, bool canModify) {
  return [
    if (!project.active)
      const Padding(
        padding: EdgeInsets.only(bottom: 12),
        child: ModuleNotice(message: '项目已归档：以下内容只读，写操作已禁用。'),
      )
    else if (!canModify)
      const Padding(
        padding: EdgeInsets.only(bottom: 12),
        child: ModuleNotice(message: '你的角色没有编辑权限，写操作已隐藏。'),
      ),
  ];
}

Future<void> _surfaceActionError(BuildContext context, Object error) async {
  if (error is ApiException && error.status == 401) {
    if (context.mounted) await AppScope.read(context).expireSession();
    return;
  }
  if (context.mounted) showErrorSnack(context, error);
}

String _summaryToNote(Map<String, dynamic> answer) {
  final lines = <String>['核心贡献总结（模型生成，请核对原文）'];
  final versions = <String>{};
  final segments = moduleListOfMaps(answer['segments']);
  for (final segment in segments) {
    for (final evidence in moduleListOfMaps(segment['evidence'])) {
      final version = moduleText(evidence['version_id']);
      if (version.isNotEmpty) versions.add(version);
    }
  }
  if (versions.isNotEmpty) lines.add('原文 PDF 版本 ID：${versions.join('、')}');
  for (final segment in segments) {
    final text = moduleText(segment['text']);
    if (!moduleBool(segment['supported'])) {
      lines.add('【无出处】$text');
      continue;
    }
    final pages = <int>{};
    for (final evidence in moduleListOfMaps(segment['evidence'])) {
      pages.add(moduleInt(evidence['page_no']));
    }
    final ordered = pages.toList()..sort();
    lines.add('$text（第 ${ordered.join('、')} 页）');
  }
  return lines.join('\n');
}

String _motivationToNote(Map<String, dynamic> motivation) {
  final lines = <String>['研究动机分析（模型生成，请核对原文）'];
  String pagesOf(Map<String, dynamic> segment) {
    final pages = <int>{};
    for (final evidence in moduleListOfMaps(segment['evidence'])) {
      pages.add(moduleInt(evidence['page_no']));
    }
    return (pages.toList()..sort()).join('、');
  }

  for (final segment in moduleListOfMaps(motivation['author_statements'])) {
    lines.add('【作者陈述】${moduleText(segment['text'])}（第 ${pagesOf(segment)} 页）');
  }
  for (final segment in moduleListOfMaps(motivation['interpretations'])) {
    if (moduleBool(segment['supported'])) {
      lines.add('【模型解释】${moduleText(segment['text'])}（第 ${pagesOf(segment)} 页）');
    } else {
      lines.add('【模型解释·无出处】${moduleText(segment['text'])}');
    }
  }
  return lines.join('\n');
}

Future<void> _savePaperNote(
  BuildContext context, {
  required String projectId,
  required String paperId,
  required String body,
}) async {
  if (body.length > 20000) {
    throw const ApiException(
      422,
      'validation_error',
      '笔记内容超过 20000 字符，无法保存。',
    );
  }
  final api = AppScope.read(context).api;
  await api.post(
    '/projects/$projectId/notes',
    body: {'body': body, 'paper_id': paperId},
  );
}

/// Read-only display of evidence entries returned by the API.
class _EvidenceList extends StatelessWidget {
  const _EvidenceList({required this.evidence});

  final List<Map<String, dynamic>> evidence;

  @override
  Widget build(BuildContext context) {
    if (evidence.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final item in evidence)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(8),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '第 ${moduleInt(item['page_no'])} 页',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                  const SizedBox(height: 4),
                  SelectableText(
                    moduleText(item['text']),
                    style: theme.textTheme.bodySmall,
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

class _SegmentCard extends StatelessWidget {
  const _SegmentCard({required this.segment, this.unsupportedLabel});

  final Map<String, dynamic> segment;
  final String? unsupportedLabel;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final supported = moduleBool(segment['supported']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: theme.colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!supported)
            Align(
              alignment: Alignment.centerLeft,
              child: Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: StatusBadge(
                  label: unsupportedLabel ?? '无出处',
                  tone: BadgeTone.warning,
                ),
              ),
            ),
          SelectableText(moduleText(segment['text'])),
          _EvidenceList(evidence: moduleListOfMaps(segment['evidence'])),
        ],
      ),
    );
  }
}

class _AnswerView extends StatelessWidget {
  const _AnswerView({required this.answer});

  final Map<String, dynamic> answer;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final segments = moduleListOfMaps(answer['segments']);
    final unavailable = moduleListOfMaps(answer['unavailable']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (unavailable.isNotEmpty)
          const Padding(
            padding: EdgeInsets.only(bottom: 8),
            child: ModuleNotice(message: '部分文献没有可读取的解析文本，未参与总结。'),
          ),
        if (segments.isEmpty)
          const EmptyView(
            message: '模型没有返回可核对的内容。',
            icon: Icons.notes_outlined,
          ),
        for (final segment in segments)
          _SegmentCard(segment: segment, unsupportedLabel: '无出处'),
        if (moduleInt(answer['dropped_citations']) > 0)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              '模型给出了 ${moduleInt(answer['dropped_citations'])} 个无效的出处编号，已丢弃。',
              style: theme.textTheme.bodySmall,
            ),
          ),
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(
            '模型：${moduleText(answer['model'], '未知')}${_usageSuffix(answer['usage'])}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ),
      ],
    );
  }
}

/// The paper reader's long-tail panels, opened from the reader for one paper.
class ReaderDeepModulesPage extends StatelessWidget {
  const ReaderDeepModulesPage({
    super.key,
    required this.project,
    required this.paper,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Paper paper;
  final Workspace workspace;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    final version = paper.currentVersion;
    final base = '/projects/${project.id}/papers/${paper.id}';
    final canModify = canWrite && project.active;
    final canRun = canModify && workspace.canRun;
    final versionLabel = version == null ? '无 PDF 版本' : 'v${version.versionNo}';
    return ModuleGroupScaffold(
      title: '阅读器深度分析',
      subtitle: '${paper.title} · $versionLabel',
      tabs: [
        ModuleTab(
          label: '结构图表',
          child: _StructureTab(
            project: project,
            base: base,
            versionId: version?.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '翻译对照',
          child: _TranslationTab(
            project: project,
            base: base,
            versionId: version?.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '公式推导',
          child: _FormulaTab(
            project: project,
            base: base,
            versionId: version?.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '总结',
          child: _SummaryTab(
            project: project,
            base: base,
            paperId: paper.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '动机',
          child: _MotivationTab(
            project: project,
            base: base,
            paperId: paper.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '局限',
          child: _LimitationsTab(
            project: project,
            base: base,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '论文代码',
          child: _PaperCodeTab(
            project: project,
            base: base,
            versionId: version?.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
        ModuleTab(
          label: '方法动画',
          child: _MethodAnimationTab(
            project: project,
            base: base,
            versionId: version?.id,
            canModify: canModify,
            canRun: canRun,
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Structure, figures and reading mark
// ---------------------------------------------------------------------------

class _StructureTab extends StatefulWidget {
  const _StructureTab({
    required this.project,
    required this.base,
    required this.versionId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String? versionId;
  final bool canModify;
  final bool canRun;

  @override
  State<_StructureTab> createState() => _StructureTabState();
}

class _StructureTabState extends State<_StructureTab> {
  bool _loading = true;
  Object? _error;
  bool _busy = false;
  Map<String, dynamic>? _structure;
  Map<String, dynamic>? _figures;
  Map<String, dynamic>? _reading;

  String get _versionBase => '${widget.base}/versions/${widget.versionId}';

  @override
  void initState() {
    super.initState();
    if (widget.versionId == null) {
      _loading = false;
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  Future<void> _load() async {
    if (widget.versionId == null) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final results = await Future.wait<dynamic>([
        api.get('$_versionBase/structure'),
        api.get('$_versionBase/figures'),
        api.get('$_versionBase/reading'),
      ]);
      if (!mounted) return;
      setState(() {
        _structure = moduleMap(results[0]);
        _figures = moduleMap(results[1]);
        _reading = moduleMap(results[2]);
        _loading = false;
      });
    } catch (error) {
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      if (mounted) {
        setState(() {
          _error = error;
          _loading = false;
        });
      }
    }
  }

  Future<void> _toggleRead() async {
    final reading = _reading;
    if (_busy || reading == null || widget.versionId == null) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final next = jsonMap(
        await api.put('$_versionBase/reading', {'read': !moduleBool(reading['read'])}),
      );
      if (!mounted) return;
      setState(() => _reading = next);
      showSuccessSnack(context, '已更新个人阅读标记');
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reparse(String? parser) async {
    if (_busy || widget.versionId == null) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      var path = '$_versionBase/parse';
      if (parser != null && parser.isNotEmpty) {
        path = '$path?parser=${Uri.encodeQueryComponent(parser)}';
      }
      final job = jsonMap(await api.post(path));
      if (!mounted) return;
      showSuccessSnack(
        context,
        '已提交解析任务（${moduleText(job['status'], 'queued')}）',
      );
      await _load();
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (widget.versionId == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          ..._projectNotices(widget.project, widget.canModify),
          const EmptyView(
            message: '这份文献还没有当前 PDF 版本，无法读取结构、图表或阅读标记。',
            icon: Icons.picture_as_pdf_outlined,
          ),
        ],
      );
    }
    if (_loading) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [LoadingView(label: '正在读取结构与图表…')],
      );
    }
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    final structure = _structure ?? const <String, dynamic>{};
    final figures = _figures ?? const <String, dynamic>{};
    final reading = _reading ?? const <String, dynamic>{};
    final parser = moduleText(structure['parser']);
    final doclingAvailable = moduleBool(structure['docling_available']);
    final structureItems = moduleListOfMaps(structure['items']);
    final figureItems = moduleListOfMaps(figures['items']);
    final showPdfium = parser == 'docling' && structureItems.isEmpty;

    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        if (_busy)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: LinearProgressIndicator(),
          ),
        Panel(
          title: '解析章节与表格',
          subtitle: parser.isEmpty ? null : '解析器：$parser',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (structureItems.isEmpty)
                EmptyView(
                  message: _structureEmptyMessage(parser, doclingAvailable),
                  icon: Icons.format_list_bulleted_outlined,
                )
              else ...[
                Text(
                  '共 ${structureItems.length} 个可定位章节或表格',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 6),
                for (final item in structureItems)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    leading: Icon(
                      moduleText(item['kind']) == 'table'
                          ? Icons.table_chart_outlined
                          : Icons.title,
                      size: 18,
                    ),
                    title: Text(
                      moduleText(item['title'], '表格'),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                    subtitle: Text(
                      '第 ${moduleInt(item['page_no'])} 页'
                      '${item['bbox'] == null ? ' · 仅页级定位' : ''}',
                    ),
                  ),
                if (moduleBool(structure['truncated']))
                  Text(
                    '仅显示前 300 个结构项。',
                    style: theme.textTheme.bodySmall,
                  ),
              ],
              if (widget.canRun) ...[
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (doclingAvailable)
                      FilledButton.tonal(
                        onPressed: _busy ? null : () => _reparse('docling'),
                        child: Text(
                          parser == 'docling' ? '重新识别章节与表格' : '使用 Docling 识别',
                        ),
                      ),
                    if (showPdfium)
                      FilledButton.tonal(
                        onPressed: _busy ? null : () => _reparse('pdfium'),
                        child: const Text('改用 PDFium 解析文本'),
                      ),
                    OutlinedButton(
                      onPressed: _busy ? null : () => _reparse(null),
                      child: const Text('重新解析 PDF'),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '原文图表',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (figureItems.isEmpty)
                EmptyView(
                  message: !moduleBool(figures['parsed'])
                      ? '等待文献解析。'
                      : moduleBool(figures['extracted'])
                      ? '这次解析没有检出图表。'
                      : '这次解析没有提取图表。',
                  icon: Icons.image_outlined,
                )
              else
                for (final item in figureItems)
                  _FigureTile(
                    key: ValueKey(moduleText(item['id'])),
                    api: AppScope.read(context).api,
                    figure: item,
                    imagePath:
                        '$_versionBase/figures/${moduleText(item['id'])}/image',
                  ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '个人阅读',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                reading['read_at'] == null
                    ? '未标记读过'
                    : '读过 · ${_timeText(reading['read_at'])}',
                style: theme.textTheme.bodyMedium,
              ),
              if (widget.canModify) ...[
                const SizedBox(height: 8),
                Align(
                  alignment: Alignment.centerLeft,
                  child: OutlinedButton.icon(
                    onPressed: _busy ? null : _toggleRead,
                    icon: Icon(
                      moduleBool(reading['read']) ? Icons.undo : Icons.check,
                    ),
                    label: Text(
                      moduleBool(reading['read']) ? '取消已读标记' : '标记读过',
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  String _structureEmptyMessage(String parser, bool doclingAvailable) {
    if (parser == 'docling') {
      var text = '此次 Docling 解析没有识别到可定位的章节或表格。';
      if (!doclingAvailable) text += ' 此服务器未启用 Docling 结构识别。';
      return text;
    }
    if (parser == 'pdfium') {
      return '当前解析使用 PDFium，未从字号变化中识别到章节标题；原文和文本块照常可读。';
    }
    return '此版本暂无已发布的结构解析。原 PDF 仍可按页浏览。';
  }
}

class _FigureTile extends StatefulWidget {
  const _FigureTile({
    super.key,
    required this.api,
    required this.figure,
    required this.imagePath,
  });

  final ApiClient api;
  final Map<String, dynamic> figure;
  final String imagePath;

  @override
  State<_FigureTile> createState() => _FigureTileState();
}

class _FigureTileState extends State<_FigureTile> {
  late Future<ApiBytes> _future;

  @override
  void initState() {
    super.initState();
    _future = _loadImage();
  }

  Future<ApiBytes> _loadImage() async {
    try {
      return await widget.api.fetchBytes(widget.imagePath);
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      rethrow;
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final hasImage = moduleBool(widget.figure['has_image']);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (hasImage)
            FutureBuilder<ApiBytes>(
              future: _future,
              builder: (context, snapshot) {
                if (snapshot.connectionState != ConnectionState.done) {
                  return const SizedBox(
                    height: 120,
                    child: Center(child: CircularProgressIndicator()),
                  );
                }
                if (snapshot.hasError || snapshot.data == null) {
                  return Text(
                    '裁图无法读取，请打开原页。',
                    style: theme.textTheme.bodySmall,
                  );
                }
                return ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  child: Image.memory(
                    snapshot.data!.bytes,
                    fit: BoxFit.contain,
                  ),
                );
              },
            )
          else
            Text(
              '仅识别到图表说明，未生成裁图。',
              style: theme.textTheme.bodySmall,
            ),
          const SizedBox(height: 6),
          Text(
            '${moduleText(widget.figure['label'], '图表')} · 第 ${moduleInt(widget.figure['page_no'])} 页',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 4),
          SelectableText(moduleText(widget.figure['caption'])),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Translation and bilingual reading
// ---------------------------------------------------------------------------

class _TranslationTab extends StatefulWidget {
  const _TranslationTab({
    required this.project,
    required this.base,
    required this.versionId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String? versionId;
  final bool canModify;
  final bool canRun;

  @override
  State<_TranslationTab> createState() => _TranslationTabState();
}

class _TranslationTabState extends State<_TranslationTab> {
  static const _pageSize = 500;

  bool _loading = true;
  Object? _error;
  bool _busy = false;
  Map<String, dynamic>? _data;
  String _language = _zh;
  int? _page;
  String? _notice;
  bool _noticeWarning = false;
  int _loadToken = 0;

  String get _versionBase => '${widget.base}/versions/${widget.versionId}';

  @override
  void initState() {
    super.initState();
    if (widget.versionId == null) {
      _loading = false;
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  Future<Map<String, dynamic>> _loadAll(ApiClient api, String language) async {
    final first = moduleMap(
      await api.get(
        '$_versionBase/bilingual?language=$language&offset=0&limit=$_pageSize',
      ),
    );
    final items = moduleListOfMaps(first['items']);
    final total = moduleInt(first['total'], items.length);
    while (items.length < total) {
      final next = moduleMap(
        await api.get(
          '$_versionBase/bilingual?language=$language&offset=${items.length}&limit=$_pageSize',
        ),
      );
      final batch = moduleListOfMaps(next['items']);
      if (batch.isEmpty) break;
      items.addAll(batch);
    }
    return {...first, 'items': items};
  }

  Future<void> _load() async {
    if (widget.versionId == null) return;
    final token = ++_loadToken;
    final language = _language;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = await _loadAll(api, language);
      if (!mounted || token != _loadToken) return;
      final pages = <int>{};
      for (final item in moduleListOfMaps(data['items'])) {
        pages.add(moduleInt(item['page_no']));
      }
      final ordered = pages.toList()..sort();
      setState(() {
        _data = data;
        _loading = false;
        if (_page == null || !pages.contains(_page)) {
          _page = ordered.isEmpty ? null : ordered.first;
        }
      });
    } catch (error) {
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      if (mounted && token == _loadToken) {
        setState(() {
          _error = error;
          _loading = false;
        });
      }
    }
  }

  Future<void> _generateMissing() async {
    final data = _data;
    if (_busy || data == null || widget.versionId == null) return;
    final progress = moduleMap(data['progress']);
    final pending = moduleInt(progress['untranslated']) + moduleInt(progress['stale']);
    if (pending == 0) {
      setState(() {
        _notice = '译文已齐全，没有需要生成的块。';
        _noticeWarning = false;
      });
      return;
    }
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final out = moduleMap(
        await api.post(
          '$_versionBase/bilingual',
          body: {'language': _language},
        ),
      );
      final missing = jsonList(out['missing']).length;
      if (!mounted) return;
      setState(() {
        _notice = missing > 0
            ? '这一批有 $missing 块模型没有给出可用译文，可以再点一次重试。'
            : '已生成一批译文。';
        _noticeWarning = missing > 0;
      });
      await _load();
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _translatePage() async {
    final data = _data;
    final page = _page;
    if (_busy || data == null || page == null || widget.versionId == null) return;
    final pending = moduleListOfMaps(data['items']).where((item) {
      final state = moduleText(item['state']);
      return moduleInt(item['page_no']) == page &&
          state != 'current' &&
          state != 'no_text' &&
          moduleText(item['source']).trim().isNotEmpty;
    }).toList();
    if (pending.isEmpty) {
      setState(() {
        _notice = '这一页没有需要翻译的文本。';
        _noticeWarning = false;
      });
      return;
    }
    final batch = pending.take(200).toList();
    final ids = [
      for (final item in batch) moduleText(item['block_id']),
    ].where((id) => id.isNotEmpty).toList();
    if (ids.isEmpty) return;
    setState(() => _busy = true);
    try {
      final api = AppScope.read(context).api;
      final out = moduleMap(
        await api.post(
          '$_versionBase/translations',
          body: {'block_ids': ids, 'language': _language},
        ),
      );
      final remaining = jsonList(out['remaining']).length;
      final missing = jsonList(out['missing']).length;
      if (!mounted) return;
      final parts = <String>[];
      if (remaining > 0) parts.add('本页还有 $remaining 段未翻译，再点一次继续。');
      if (missing > 0) parts.add('有 $missing 段模型没有给出译文，可以再点一次重试。');
      if (pending.length > batch.length) {
        parts.add('本次最多发送 200 块，其余可再点一次。');
      }
      setState(() {
        _notice = parts.isEmpty ? '本页翻译已更新。' : parts.join(' ');
        _noticeWarning = missing > 0;
      });
      await _load();
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _changeLanguage(String next) {
    setState(() {
      _language = next;
      _notice = null;
      _page = null;
    });
    _load();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.versionId == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          ..._projectNotices(widget.project, widget.canModify),
          const EmptyView(
            message: '这份文献还没有当前 PDF 版本，无法生成双语对照。',
            icon: Icons.translate_outlined,
          ),
        ],
      );
    }
    if (_loading) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [LoadingView(label: '正在读取双语对照…')],
      );
    }
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _load)],
      );
    }
    final theme = Theme.of(context);
    final data = _data ?? const <String, dynamic>{};
    final items = moduleListOfMaps(data['items']);
    final progress = moduleMap(data['progress']);
    final parsed = moduleBool(data['parsed']);
    final pages = <int>{};
    for (final item in items) {
      pages.add(moduleInt(item['page_no']));
    }
    final orderedPages = pages.toList()..sort();
    final pendingPage = _page == null
        ? 0
        : items.where((item) {
            final state = moduleText(item['state']);
            return moduleInt(item['page_no']) == _page &&
                state != 'current' &&
                state != 'no_text' &&
                moduleText(item['source']).trim().isNotEmpty;
          }).length;
    final pendingTotal =
        moduleInt(progress['untranslated']) + moduleInt(progress['stale']);

    return ListView.builder(
      padding: const EdgeInsets.all(16),
      itemCount: 1 + items.length,
      itemBuilder: (context, index) {
        if (index == 0) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              ..._projectNotices(widget.project, widget.canModify),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(bottom: 12),
                  child: LinearProgressIndicator(),
                ),
              Panel(
                title: '全文双语对照',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _languagePicker(_language, _changeLanguage),
                    const SizedBox(height: 8),
                    Text(
                      '共 ${moduleInt(progress['blocks'])} 块，可翻译 ${moduleInt(progress['translatable'])} 块；'
                      '已译 ${moduleInt(progress['current'])} 块'
                      '${moduleInt(progress['stale']) > 0 ? '，术语过时 ${moduleInt(progress['stale'])} 块' : ''}'
                      '${moduleInt(progress['untranslated']) > 0 ? '，未译 ${moduleInt(progress['untranslated'])} 块' : ''}'
                      '${moduleInt(progress['no_text']) > 0 ? '，无文本 ${moduleInt(progress['no_text'])} 块' : ''}',
                      style: theme.textTheme.bodySmall,
                    ),
                    if (widget.canRun) ...[
                      const SizedBox(height: 6),
                      Text(
                        '生成译文时，这些文本块的原文会发送给 Anthropic 的模型服务。译文由模型生成，请对照原文核对。',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Align(
                        alignment: Alignment.centerLeft,
                        child: FilledButton(
                          onPressed: _busy || !parsed || pendingTotal == 0
                              ? null
                              : _generateMissing,
                          child: Text(
                            pendingTotal > 0 ? '生成缺失译文（$pendingTotal 块）' : '译文已齐全',
                          ),
                        ),
                      ),
                    ],
                    if (parsed && orderedPages.isNotEmpty) ...[
                      const SizedBox(height: 12),
                      Wrap(
                        spacing: 10,
                        runSpacing: 8,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          DropdownButton<int>(
                            value: _page,
                            hint: const Text('选择页码'),
                            items: [
                              for (final page in orderedPages)
                                DropdownMenuItem(
                                  value: page,
                                  child: Text('第 $page 页'),
                                ),
                            ],
                            onChanged: (next) => setState(() => _page = next),
                          ),
                          if (widget.canRun)
                            OutlinedButton(
                              onPressed: _busy || pendingPage == 0
                                  ? null
                                  : _translatePage,
                              child: Text(
                                pendingPage > 0
                                    ? '翻译第 ${_page ?? ''} 页（$pendingPage 块）'
                                    : '这一页没有需要翻译的文本',
                              ),
                            ),
                        ],
                      ),
                    ],
                    if (_notice != null) ...[
                      const SizedBox(height: 8),
                      Text(
                        _notice!,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: _noticeWarning
                              ? theme.colorScheme.error
                              : theme.colorScheme.primary,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 12),
              if (!parsed)
                const EmptyView(
                  message: '这个版本还没有解析结果，无法按块对照。',
                  icon: Icons.translate_outlined,
                )
              else if (items.isEmpty)
                const EmptyView(
                  message: '这个版本没有可提取的文本（可能是扫描件），无法生成双语对照。',
                  icon: Icons.text_snippet_outlined,
                ),
            ],
          );
        }
        final item = items[index - 1];
        return _BilingualBlock(item: item);
      },
    );
  }
}

class _BilingualBlock extends StatelessWidget {
  const _BilingualBlock({required this.item});

  final Map<String, dynamic> item;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = moduleText(item['state']);
    final translation = moduleText(item['translation']);
    final stale = moduleBool(item['stale']);
    Widget translationBody;
    if (state == 'no_text') {
      translationBody = Text(
        '无可翻译文本',
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      );
    } else if (translation.isNotEmpty) {
      translationBody = Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SelectableText(translation),
          if (stale)
            Text(
              '· 术语表已变，可重新生成',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      );
    } else {
      translationBody = Text(
        '未翻译',
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      );
    }
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: theme.colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '第 ${moduleInt(item['page_no'])} 页 · ${moduleText(item['kind'])}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 6),
          SelectableText(
            moduleText(item['source']).isEmpty ? '（空白块）' : moduleText(item['source']),
          ),
          const Divider(height: 16),
          translationBody,
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Formula detection, analysis and explanation
// ---------------------------------------------------------------------------

String _formulaKindLabel(String kind) => switch (kind) {
  'latex' => 'LaTeX',
  'display' => '独立公式',
  'inline' => '行内公式',
  _ => kind,
};

String _confidenceLabel(String value) => switch (value) {
  'high' => '高置信',
  'medium' => '中置信',
  'low' => '低置信',
  _ => value,
};

class _FormulaTab extends StatefulWidget {
  const _FormulaTab({
    required this.project,
    required this.base,
    required this.versionId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String? versionId;
  final bool canModify;
  final bool canRun;

  @override
  State<_FormulaTab> createState() => _FormulaTabState();
}

class _FormulaTabState extends State<_FormulaTab> {
  final _excerpt = TextEditingController();
  String _language = _zh;
  bool _detecting = true;
  Map<String, dynamic>? _detection;
  Object? _detectError;
  bool _unavailable = false;
  bool _analysing = false;
  Map<String, dynamic>? _analysis;
  Object? _analysisError;
  bool _staleAnalysis = false;
  String? _selectedFormula;
  bool _explaining = false;
  Map<String, dynamic>? _explanation;
  Object? _explainError;
  bool _staleExplanation = false;

  String get _versionBase => '${widget.base}/versions/${widget.versionId}';

  @override
  void initState() {
    super.initState();
    if (widget.versionId == null) {
      _detecting = false;
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _loadDetection();
      });
    }
  }

  @override
  void dispose() {
    _excerpt.dispose();
    super.dispose();
  }

  Future<void> _loadDetection() async {
    if (widget.versionId == null) return;
    setState(() {
      _detecting = true;
      _detectError = null;
      _unavailable = false;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(await api.get('$_versionBase/formulas'));
      if (!mounted) return;
      if (moduleText(data['version_id']) != widget.versionId) {
        setState(() {
          _detecting = false;
          _detectError = const ApiException(
            409,
            'formula_stale',
            '公式识别结果不属于当前 PDF 版本，已丢弃。',
          );
        });
        return;
      }
      setState(() {
        _detection = data;
        _detecting = false;
      });
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      if (!mounted) return;
      if (error.code == 'no_readable_papers') {
        setState(() {
          _detecting = false;
          _unavailable = true;
        });
      } else {
        setState(() {
          _detecting = false;
          _detectError = error;
        });
      }
    } catch (error) {
      if (mounted) {
        setState(() {
          _detecting = false;
          _detectError = error;
        });
      }
    }
  }

  Future<void> _analyse() async {
    if (_analysing || widget.versionId == null) return;
    final excerpt = _excerpt.text.trim();
    if (excerpt.isEmpty) {
      showErrorSnack(context, '请输入公式或与之相关的原文片段。');
      return;
    }
    setState(() {
      _analysing = true;
      _analysisError = null;
      _analysis = null;
      _staleAnalysis = false;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '$_versionBase/formula-analysis',
          body: {'language': _language, 'excerpt': excerpt},
        ),
      );
      if (!mounted) return;
      if (moduleText(data['version_id']) != widget.versionId) {
        setState(() {
          _staleAnalysis = true;
          _analysing = false;
        });
        return;
      }
      setState(() {
        _analysis = data;
        _analysing = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _analysisError = error;
          _analysing = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  Future<void> _explain(Map<String, dynamic> formula) async {
    if (_explaining || widget.versionId == null) return;
    final id = moduleText(formula['formula_id']);
    if (id.isEmpty) return;
    setState(() {
      _selectedFormula = id;
      _explaining = true;
      _explainError = null;
      _explanation = null;
      _staleExplanation = false;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '$_versionBase/formulas/explain',
          body: {'formula_id': id, 'language': _language},
        ),
      );
      if (!mounted) return;
      final returned =
          moduleText(moduleMap(data['formula'])['formula_id']);
      if (moduleText(data['version_id']) != widget.versionId || returned != id) {
        setState(() {
          _staleExplanation = true;
          _explaining = false;
        });
        return;
      }
      setState(() {
        _explanation = data;
        _explaining = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _explainError = error;
          _explaining = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (widget.versionId == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          ..._projectNotices(widget.project, widget.canModify),
          const EmptyView(
            message: '这份文献还没有当前 PDF 版本，无法分析公式。',
            icon: Icons.functions,
          ),
        ],
      );
    }
    final theme = Theme.of(context);
    final detector = _detection ?? const <String, dynamic>{};
    final formulas = moduleListOfMaps(detector['formulas']);
    final analysis = _analysis;
    final explanation = _explanation;
    final steps = analysis == null ? const <Map<String, dynamic>>[] : moduleListOfMaps(analysis['steps']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        if (_unavailable)
          const Panel(
            title: '张量与公式推导',
            child: EmptyView(
              message: '此版本暂无可用于分析的解析文本。',
              icon: Icons.functions,
            ),
          )
        else ...[
          Panel(
            title: '识别到的公式',
            subtitle: '由当前 PDF 版本的解析文本按规则识别，可复现、不调用模型。',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (_detecting)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 16),
                    child: Center(child: CircularProgressIndicator()),
                  )
                else if (_detectError != null)
                  ErrorView(error: _detectError!, onRetry: _loadDetection)
                else if (formulas.isEmpty)
                  const EmptyView(
                    message: '未识别到公式。可能是纯文字论文、扫描件，或公式只以图片形式存在。',
                    icon: Icons.functions,
                  )
                else ...[
                  for (final formula in formulas)
                    _DetectedFormulaRow(
                      formula: formula,
                      explaining: _explaining,
                      selected: moduleText(formula['formula_id']) == _selectedFormula,
                      canRun: widget.canRun,
                      onExplain: () => _explain(formula),
                    ),
                  if (moduleBool(detector['truncated']))
                    Text(
                      '公式较多，只列出前 ${formulas.length} 条。',
                      style: theme.textTheme.bodySmall,
                    ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 12),
          Panel(
            title: '张量与公式推导',
            subtitle: '分析时会把这篇文章当前版本中与该片段相邻的解析文本发送给模型。',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (widget.canRun) ...[
                  TextField(
                    controller: _excerpt,
                    maxLength: 2000,
                    maxLines: 3,
                    decoration: const InputDecoration(
                      labelText: '公式或原文片段',
                      hintText: '例如：y = W_q x + b',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 4),
                  _languagePicker(
                    _language,
                    (next) => setState(() {
                      _language = next;
                      _analysis = null;
                      _analysisError = null;
                      _staleAnalysis = false;
                      _explanation = null;
                      _explainError = null;
                      _staleExplanation = false;
                    }),
                    trailing: [
                      FilledButton(
                        onPressed: _analysing ? null : _analyse,
                        child: Text(_analysing ? '分析中…' : '分析张量与公式'),
                      ),
                    ],
                  ),
                  const SizedBox(height: 8),
                ] else
                  const ModuleNotice(message: '你的角色不能发起模型分析。'),
                if (_analysing) const LinearProgressIndicator(),
                if (_analysisError != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: ErrorView(error: _analysisError!, onRetry: _analyse),
                  ),
                if (_staleAnalysis)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: ModuleNotice(
                      message: '分析结果不属于当前 PDF 版本，已丢弃，请重新分析。',
                      icon: Icons.warning_amber_outlined,
                    ),
                  ),
                if (analysis != null) ...[
                  const Divider(height: 24),
                  Text(
                    '基于 PDF 版本 · 聚焦第 ${moduleInt(analysis['focus_page_no'])} 页',
                    style: theme.textTheme.bodySmall,
                  ),
                  if (moduleBool(analysis['not_found']))
                    const Padding(
                      padding: EdgeInsets.only(top: 8),
                      child: ModuleNotice(
                        message: '未在所给片段中找到可推导的公式。可能原文没有公式，也可能是模型这次没有作答，可以再分析一次。',
                      ),
                    ),
                  _formulaAnalysisSection(
                    '符号表',
                    moduleListOfMaps(analysis['symbols']),
                    (symbol) => _symbolRow(symbol),
                  ),
                  _formulaAnalysisSection(
                    '公式陈述',
                    moduleListOfMaps(analysis['formulas']),
                    (statement) => _statementRow(statement),
                  ),
                  _formulaAnalysisSection('推导步骤', steps, _itemRow),
                  _formulaAnalysisSection(
                    '前提假设',
                    moduleListOfMaps(analysis['assumptions']),
                    _itemRow,
                  ),
                  if (moduleInt(analysis['dropped_items']) > 0)
                    Text(
                      '模型另有 ${moduleInt(analysis['dropped_items'])} 条内容找不到原文，已舍弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  if (moduleInt(analysis['dropped_quotes']) > 0)
                    Text(
                      '模型给出的 ${moduleInt(analysis['dropped_quotes'])} 处引文在原文中找不到，已丢弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  if (moduleInt(analysis['dropped_citations']) > 0)
                    Text(
                      '模型给出了 ${moduleInt(analysis['dropped_citations'])} 个无效的出处编号，已丢弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  Text(
                    '模型：${moduleText(analysis['model'], '未知')}${_usageSuffix(analysis['usage'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (_explainError != null) ...[
            const SizedBox(height: 12),
            ErrorView(
              error: _explainError!,
              onRetry: _selectedFormula == null
                  ? null
                  : () {
                      final selected = formulas.firstWhere(
                        (item) => moduleText(item['formula_id']) == _selectedFormula,
                        orElse: () => const <String, dynamic>{},
                      );
                      if (selected.isNotEmpty) _explain(selected);
                    },
            ),
          ],
          if (_staleExplanation)
            const Padding(
              padding: EdgeInsets.only(top: 12),
              child: ModuleNotice(
                message: '解释结果不属于当前公式或 PDF 版本，已丢弃。',
                icon: Icons.warning_amber_outlined,
              ),
            ),
          if (explanation != null) ...[
            const SizedBox(height: 12),
            Panel(
              title: '公式解释',
              subtitle: moduleText(explanation['ai_label'], 'AI 解释'),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    '公式：${moduleText(moduleMap(explanation['formula'])['evidence']['text'])}',
                    style: theme.textTheme.bodySmall,
                  ),
                  if (moduleBool(explanation['not_found']))
                    const EmptyView(
                      message: '模型没有给出可核对的解释。可能原文只给出公式而未作说明，可以再解释一次。',
                      icon: Icons.help_outline,
                    )
                  else
                    for (final segment in moduleListOfMaps(explanation['segments']))
                      _SegmentCard(segment: segment),
                  if (moduleInt(explanation['dropped_items']) > 0)
                    Text(
                      'AI 另有 ${moduleInt(explanation['dropped_items'])} 条解释找不到原文，已舍弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  if (moduleInt(explanation['dropped_quotes']) > 0)
                    Text(
                      'AI 给出的 ${moduleInt(explanation['dropped_quotes'])} 处引文在原文中找不到，已丢弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  if (moduleInt(explanation['dropped_citations']) > 0)
                    Text(
                      'AI 给出了 ${moduleInt(explanation['dropped_citations'])} 个无效的出处编号，已丢弃。',
                      style: theme.textTheme.bodySmall,
                    ),
                  Text(
                    '模型：${moduleText(explanation['model'], '未知')}${_usageSuffix(explanation['usage'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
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

  Widget _formulaAnalysisSection(
    String title,
    List<Map<String, dynamic>> items,
    Widget Function(Map<String, dynamic>) builder,
  ) {
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            title,
            style: Theme.of(
              context,
            ).textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
          ),
          if (items.isEmpty)
            Text(
              '未找到',
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            )
          else
            for (final item in items) builder(item),
        ],
      ),
    );
  }

  Widget _symbolRow(Map<String, dynamic> symbol) {
    final names = jsonList(symbol['dimension_names'])
        .map((item) => moduleText(item))
        .where((item) => item.isNotEmpty)
        .toList();
    final shape = moduleText(symbol['shape'], names.join(' × '));
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '${moduleText(symbol['symbol'])}'
            '${moduleText(symbol['meaning']).isEmpty ? '' : ' · ${moduleText(symbol['meaning'])}'}',
            style: const TextStyle(fontWeight: FontWeight.w600),
          ),
          Text(
            '张量维度：${shape.isEmpty ? '原文未写出' : shape}'
            '${names.isEmpty ? '' : '（${names.join('、')}）'}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          if (moduleBool(symbol['inferred']))
            Align(
              alignment: Alignment.centerLeft,
              child: const StatusBadge(
                label: '模型推断（非原文）',
                tone: BadgeTone.warning,
              ),
            )
          else
            _EvidenceList(evidence: moduleListOfMaps(symbol['evidence'])),
        ],
      ),
    );
  }

  Widget _statementRow(Map<String, dynamic> statement) {
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SelectableText(moduleText(statement['statement'])),
          _EvidenceList(evidence: moduleListOfMaps(statement['evidence'])),
        ],
      ),
    );
  }

  Widget _itemRow(Map<String, dynamic> item) {
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: Theme.of(context).colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SelectableText(moduleText(item['text'])),
          if (moduleBool(item['inferred']))
            Align(
              alignment: Alignment.centerLeft,
              child: const StatusBadge(
                label: '模型推断（非原文）',
                tone: BadgeTone.warning,
              ),
            )
          else
            _EvidenceList(evidence: moduleListOfMaps(item['evidence'])),
        ],
      ),
    );
  }
}

class _DetectedFormulaRow extends StatelessWidget {
  const _DetectedFormulaRow({
    required this.formula,
    required this.selected,
    required this.explaining,
    required this.canRun,
    required this.onExplain,
  });

  final Map<String, dynamic> formula;
  final bool selected;
  final bool explaining;
  final bool canRun;
  final VoidCallback onExplain;

  @override
  Widget build(BuildContext context) {
    final evidence = moduleMap(formula['evidence']);
    final theme = Theme.of(context);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(
          color: selected
              ? theme.colorScheme.primary
              : theme.colorScheme.outlineVariant,
        ),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SelectableText(moduleText(evidence['text'])),
          const SizedBox(height: 4),
          Text(
            '第 ${moduleInt(evidence['page_no'])} 页 · '
            '${_formulaKindLabel(moduleText(formula['kind']))} · '
            '${_confidenceLabel(moduleText(formula['confidence']))}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 6),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton(
              onPressed: canRun && !explaining ? onExplain : null,
              child: Text(selected && explaining ? '解释中…' : 'AI 解释这个公式'),
            ),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Summary and motivation
// ---------------------------------------------------------------------------

class _SummaryTab extends StatefulWidget {
  const _SummaryTab({
    required this.project,
    required this.base,
    required this.paperId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String paperId;
  final bool canModify;
  final bool canRun;

  @override
  State<_SummaryTab> createState() => _SummaryTabState();
}

class _SummaryTabState extends State<_SummaryTab> {
  String _language = _zh;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic>? _answer;
  bool _saved = false;

  Future<void> _generate({bool refresh = false}) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      if (!refresh) {
        _answer = null;
        _saved = false;
      }
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '${widget.base}/summary',
          body: {'language': _language, 'refresh': refresh},
        ),
      );
      if (!mounted) return;
      setState(() {
        _answer = data;
        _saved = false;
        _busy = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _error = error;
          _busy = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  Future<void> _save() async {
    final answer = _answer;
    if (answer == null || _saved) return;
    try {
      final body = _summaryToNote(answer);
      await _savePaperNote(
        context,
        projectId: widget.project.id,
        paperId: widget.paperId,
        body: body,
      );
      if (!mounted) return;
      setState(() => _saved = true);
      showSuccessSnack(context, '已存为笔记');
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final answer = _answer;
    final segments = answer == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(answer['segments']);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        Panel(
          title: '核心贡献总结',
          subtitle: '生成新总结会把所选解析文本发送给 Anthropic 的模型服务并使用模型额度。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (widget.canRun)
                _languagePicker(
                  _language,
                  (next) => setState(() {
                    _language = next;
                    _answer = null;
                    _saved = false;
                    _error = null;
                  }),
                  trailing: [
                    FilledButton(
                      onPressed: _busy ? null : () => _generate(),
                      child: Text(_busy ? '生成中…' : '生成核心贡献总结'),
                    ),
                    if (answer != null)
                      OutlinedButton(
                        onPressed: _busy ? null : () => _generate(refresh: true),
                        child: const Text('重新生成'),
                      ),
                  ],
                )
              else
                const ModuleNotice(message: '你的角色不能发起模型总结。'),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: LinearProgressIndicator(),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!, onRetry: () => _generate()),
                ),
              if (answer == null && !_busy && _error == null)
                const EmptyView(
                  message: '尚未生成核心贡献总结。',
                  icon: Icons.summarize_outlined,
                ),
              if (answer != null) ...[
                const Divider(height: 24),
                _AnswerView(answer: answer),
                if (segments.isNotEmpty && widget.canModify)
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Padding(
                      padding: const EdgeInsets.only(top: 10),
                      child: OutlinedButton(
                        onPressed: _saved ? null : _save,
                        child: Text(_saved ? '已存为笔记' : '存为笔记'),
                      ),
                    ),
                  ),
              ],
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(
                  '总结由模型生成，请对照原文核对。',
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

class _MotivationTab extends StatefulWidget {
  const _MotivationTab({
    required this.project,
    required this.base,
    required this.paperId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String paperId;
  final bool canModify;
  final bool canRun;

  @override
  State<_MotivationTab> createState() => _MotivationTabState();
}

class _MotivationTabState extends State<_MotivationTab> {
  String _language = _zh;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic>? _result;
  bool _saved = false;

  Future<void> _generate() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
      _saved = false;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '${widget.base}/motivation',
          body: {'language': _language},
        ),
      );
      if (!mounted) return;
      setState(() {
        _result = data;
        _busy = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _error = error;
          _busy = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  Future<void> _save() async {
    final result = _result;
    if (result == null || _saved) return;
    try {
      await _savePaperNote(
        context,
        projectId: widget.project.id,
        paperId: widget.paperId,
        body: _motivationToNote(result),
      );
      if (!mounted) return;
      setState(() => _saved = true);
      showSuccessSnack(context, '已存为笔记');
    } catch (error) {
      if (mounted) {
        await _surfaceActionError(context, error);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result;
    final statements = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['author_statements']);
    final interpretations = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['interpretations']);
    final hasContent = statements.isNotEmpty || interpretations.isNotEmpty;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        Panel(
          title: '研究动机分析',
          subtitle: '生成时这篇文献的全部解析文本会发送给 Anthropic 的模型服务。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (widget.canRun)
                _languagePicker(
                  _language,
                  (next) => setState(() {
                    _language = next;
                    _result = null;
                    _saved = false;
                    _error = null;
                  }),
                  trailing: [
                    FilledButton(
                      onPressed: _busy ? null : () => _generate(),
                      child: Text(_busy ? '分析中…' : '分析研究动机'),
                    ),
                  ],
                )
              else
                const ModuleNotice(message: '你的角色不能发起模型分析。'),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: LinearProgressIndicator(),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!, onRetry: () => _generate()),
                ),
              if (result == null && !_busy && _error == null)
                const EmptyView(
                  message: '尚未分析研究动机。',
                  icon: Icons.lightbulb_outline,
                ),
              if (result != null) ...[
                const Divider(height: 24),
                Text(
                  '作者陈述',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (statements.isEmpty)
                  const EmptyView(
                    message: '模型没有找到作者对动机的明确陈述。',
                    icon: Icons.notes_outlined,
                  )
                else
                  for (final segment in statements) _SegmentCard(segment: segment),
                if (moduleInt(result['dropped_statements']) > 0)
                  Text(
                    '模型另给出 ${moduleInt(result['dropped_statements'])} 条作者陈述，但找不到原文，已舍弃。',
                    style: theme.textTheme.bodySmall,
                  ),
                const SizedBox(height: 14),
                Text(
                  '模型解释（不是作者原话）',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (interpretations.isEmpty)
                  const EmptyView(
                    message: '模型没有给出解释。',
                    icon: Icons.psychology_alt_outlined,
                  )
                else
                  for (final segment in interpretations)
                    _SegmentCard(segment: segment),
                if (!hasContent)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: ModuleNotice(
                      message: '这次什么都没有返回。可能文中确实没写动机，也可能是模型这次没有作答，可以再生成一次。',
                    ),
                  ),
                if (moduleInt(result['dropped_citations']) > 0)
                  Text(
                    '模型给出了 ${moduleInt(result['dropped_citations'])} 个无效的出处编号，已丢弃。',
                    style: theme.textTheme.bodySmall,
                  ),
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    '模型：${moduleText(result['model'], '未知')}${_usageSuffix(result['usage'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
                if (hasContent && widget.canModify)
                  Align(
                    alignment: Alignment.centerLeft,
                    child: Padding(
                      padding: const EdgeInsets.only(top: 10),
                      child: OutlinedButton(
                        onPressed: _saved ? null : _save,
                        child: Text(_saved ? '已存为笔记' : '存为笔记'),
                      ),
                    ),
                  ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Limitations
// ---------------------------------------------------------------------------

class _LimitationsTab extends StatefulWidget {
  const _LimitationsTab({
    required this.project,
    required this.base,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final bool canModify;
  final bool canRun;

  @override
  State<_LimitationsTab> createState() => _LimitationsTabState();
}

class _LimitationsTabState extends State<_LimitationsTab> {
  String _language = _zh;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic>? _result;

  Future<void> _generate({bool refresh = false}) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      if (!refresh) _result = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '${widget.base}/limitations',
          body: {'language': _language, 'refresh': refresh},
        ),
      );
      if (!mounted) return;
      setState(() {
        _result = data;
        _busy = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _error = error;
          _busy = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result;
    final statements = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['author_stated']);
    final inferred = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['model_inferred']);
    final empty = result != null && statements.isEmpty && inferred.isEmpty;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        Panel(
          title: '局限与方向',
          subtitle: '作者陈述附逐字引文；AI 推断不是作者原话。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (widget.canRun)
                _languagePicker(
                  _language,
                  (next) => setState(() {
                    _language = next;
                    _result = null;
                    _error = null;
                  }),
                  trailing: [
                    FilledButton(
                      onPressed: _busy ? null : () => _generate(),
                      child: Text(_busy ? '分析中…' : '分析局限与方向'),
                    ),
                    if (result != null)
                      OutlinedButton(
                        onPressed: _busy ? null : () => _generate(refresh: true),
                        child: const Text('重新生成'),
                      ),
                  ],
                )
              else
                const ModuleNotice(message: '你的角色不能发起模型分析。'),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: LinearProgressIndicator(),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!, onRetry: () => _generate()),
                ),
              if (result == null && !_busy && _error == null)
                const EmptyView(
                  message: '尚未分析局限与方向。',
                  icon: Icons.warning_amber_outlined,
                ),
              if (result != null) ...[
                const Divider(height: 24),
                Text(
                  '${moduleText(result['coverage'])}'
                  '${moduleBool(result['cached']) ? ' · 已读取缓存' : ''}',
                  style: theme.textTheme.bodySmall,
                ),
                Text(
                  '版本 v${moduleInt(result['version_no'])} · '
                  '解析指纹 ${_fingerprintLabel(result['parse_fingerprint'])}… · '
                  '提示 v${moduleInt(result['prompt_version'])} · 模型 ${moduleText(result['model_settings'])}'
                  '${result['generated_at'] == null ? '' : ' · 生成于 ${_timeText(result['generated_at'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 10),
                Text(
                  '作者陈述',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (moduleBool(result['author_stated_not_found']))
                  const EmptyView(
                    message: '未找到：作者没有明确陈述局限或方向。',
                    icon: Icons.notes_outlined,
                  )
                else
                  for (final item in statements)
                    _LimitationItemView(item: item, inferred: false),
                const SizedBox(height: 14),
                Text(
                  'AI 推断（不是作者原话）',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (moduleBool(result['model_inferred_not_found']))
                  const EmptyView(
                    message: '未找到：模型没有给出可推断的方向。',
                    icon: Icons.psychology_alt_outlined,
                  )
                else
                  for (final item in inferred)
                    _LimitationItemView(item: item, inferred: true),
                if (empty)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: ModuleNotice(
                      message: '这次两组都没有内容。可能文中确实没写，也可能是模型这次没有作答，可以再生成一次。',
                    ),
                  ),
                for (final warning in jsonList(result['warnings']))
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      '$warning',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                  ),
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(
                    '模型：${moduleText(result['model'], '未知')}${_usageSuffix(result['usage'])}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

class _LimitationItemView extends StatelessWidget {
  const _LimitationItemView({required this.item, required this.inferred});

  final Map<String, dynamic> item;
  final bool inferred;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final quote = moduleText(item['quote']);
    final evidence = moduleListOfMaps(item['evidence']);
    final pages = <int>{};
    for (final entry in evidence) {
      pages.add(moduleInt(entry['page_no']));
    }
    final ordered = pages.toList()..sort();
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        border: Border.all(color: theme.colorScheme.outlineVariant),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (inferred)
            Align(
              alignment: Alignment.centerLeft,
              child: const StatusBadge(
                label: 'AI 推断，不是作者原话',
                tone: BadgeTone.warning,
              ),
            ),
          const SizedBox(height: 4),
          SelectableText(moduleText(item['text'])),
          if (quote.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerLow,
                borderRadius: BorderRadius.circular(8),
              ),
              child: SelectableText('“$quote”'),
            ),
            Text(
              '第 ${ordered.join('、')} 页 · 引用来自原文',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          _EvidenceList(evidence: evidence),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Paper-to-code
// ---------------------------------------------------------------------------

class _PaperCodeTab extends StatefulWidget {
  const _PaperCodeTab({
    required this.project,
    required this.base,
    required this.versionId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String? versionId;
  final bool canModify;
  final bool canRun;

  @override
  State<_PaperCodeTab> createState() => _PaperCodeTabState();
}

class _PaperCodeTabState extends State<_PaperCodeTab> {
  String _notesLanguage = _zh;
  bool _busy = false;
  Object? _error;
  Map<String, dynamic>? _result;
  String? _copyNote;

  Future<void> _generate({bool refresh = false}) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
      _copyNote = null;
      if (!refresh) _result = null;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '${widget.base}/code',
          body: {
            'code_language': 'python',
            'notes_language': _notesLanguage,
            'refresh': refresh,
          },
        ),
      );
      if (!mounted) return;
      setState(() {
        _result = data;
        _busy = false;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _error = error;
          _busy = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  Future<void> _copy(String code) async {
    try {
      await Clipboard.setData(ClipboardData(text: code));
      if (!mounted) return;
      setState(() => _copyNote = '已复制代码');
    } catch (_) {
      if (!mounted) return;
      setState(() => _copyNote = '复制失败，请手动选择代码');
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final result = _result;
    final code = result == null ? '' : moduleText(result['code']);
    final versionChanged =
        result != null &&
        widget.versionId != null &&
        moduleText(result['version_id']) != widget.versionId;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        Panel(
          title: '论文转代码',
          subtitle: 'AI 生成代码，需人工核验；服务器不会执行它，也不代表论文结果已复现。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '生成时这篇文献的解析文本会发送给 Anthropic 的模型服务并使用额度。每条实现依据都附带可在原文中逐字定位的引文。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 8),
              if (widget.canRun)
                _languagePicker(
                  _notesLanguage,
                  (next) => setState(() => _notesLanguage = next),
                  trailing: [
                    FilledButton(
                      onPressed: _busy ? null : () => _generate(),
                      child: Text(_busy ? '生成中…' : '生成代码草稿'),
                    ),
                    if (result != null)
                      OutlinedButton(
                        onPressed: _busy ? null : () => _generate(refresh: true),
                        child: const Text('重新生成'),
                      ),
                  ],
                )
              else
                const ModuleNotice(message: '你的角色不能生成代码草稿。'),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: LinearProgressIndicator(),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!, onRetry: () => _generate()),
                ),
              if (result == null && !_busy && _error == null)
                const EmptyView(
                  message: '尚未生成代码草稿。',
                  icon: Icons.code,
                ),
              if (result != null) ...[
                const Divider(height: 24),
                Text(
                  '${moduleText(result['coverage'])}'
                  '${moduleBool(result['cached']) ? ' · 已读取缓存' : ''}',
                  style: theme.textTheme.bodySmall,
                ),
                Text(
                  '版本 v${moduleInt(result['version_no'])} · '
                  '解析指纹 ${_fingerprintLabel(result['parse_fingerprint'])}… · '
                  '提示 v${moduleInt(result['prompt_version'])} · 模型 ${moduleText(result['model_settings'])}'
                  '${result['generated_at'] == null ? '' : ' · 生成于 ${_timeText(result['generated_at'])}'}',
                  style: theme.textTheme.bodySmall,
                ),
                if (versionChanged)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: ModuleNotice(
                      message: '这份代码草稿可能属于另一个 PDF 版本，请为当前版本重新生成。',
                      icon: Icons.warning_amber_outlined,
                    ),
                  ),
                if (moduleBool(result['not_found']) || code.isEmpty)
                  const Padding(
                    padding: EdgeInsets.only(top: 10),
                    child: EmptyView(
                      message: '未找到：模型没有给出可运行的代码草稿。可以重试。',
                      icon: Icons.code_off,
                    ),
                  )
                else ...[
                  const SizedBox(height: 10),
                  const StatusBadge(
                    label: 'AI 生成代码，需人工核验',
                    tone: BadgeTone.warning,
                  ),
                  if (moduleText(result['summary']).isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: SelectableText(moduleText(result['summary'])),
                    ),
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Row(
                      children: [
                        Expanded(
                          child: Text(
                            moduleText(result['filename'], 'method.py'),
                            style: const TextStyle(fontWeight: FontWeight.w600),
                          ),
                        ),
                        TextButton.icon(
                          onPressed: () => _copy(code),
                          icon: const Icon(Icons.copy, size: 16),
                          label: const Text('复制代码'),
                        ),
                      ],
                    ),
                  ),
                  if (_copyNote != null)
                    Text(_copyNote!, style: theme.textTheme.bodySmall),
                  Container(
                    margin: const EdgeInsets.only(top: 6),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: theme.colorScheme.surfaceContainerLow,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    constraints: const BoxConstraints(maxHeight: 360),
                    child: SingleChildScrollView(
                      child: SingleChildScrollView(
                        scrollDirection: Axis.horizontal,
                        child: SelectableText(
                          code,
                          style: const TextStyle(
                            fontFamily: 'monospace',
                            fontSize: 12,
                          ),
                        ),
                      ),
                    ),
                  ),
                  if (moduleBool(result['truncated']))
                    const Padding(
                      padding: EdgeInsets.only(top: 6),
                      child: ModuleNotice(
                        message: '代码草稿超过长度上限，已截断；请缩小选中文本块后重试。',
                        icon: Icons.warning_amber_outlined,
                      ),
                    ),
                  if (moduleListOfMaps(result['grounded_details']).isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Text(
                      '原文依据（逐字核验）',
                      style: theme.textTheme.titleSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    for (final detail in moduleListOfMaps(result['grounded_details']))
                      Container(
                        margin: const EdgeInsets.only(top: 8),
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          border: Border.all(
                            color: theme.colorScheme.outlineVariant,
                          ),
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            SelectableText(moduleText(detail['detail'])),
                            _EvidenceList(
                              evidence: moduleListOfMaps(detail['evidence']),
                            ),
                          ],
                        ),
                      ),
                  ],
                  if (jsonList(result['dependencies']).isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Text(
                      '依赖声明（需人工确认）',
                      style: theme.textTheme.titleSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    for (final dependency in jsonList(result['dependencies']))
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Text(
                          '$dependency',
                          style: const TextStyle(fontFamily: 'monospace'),
                        ),
                      ),
                  ],
                  if (jsonList(result['assumptions']).isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Text(
                      '补全假设（不是原文）',
                      style: theme.textTheme.titleSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    for (final assumption in jsonList(result['assumptions']))
                      Padding(
                        padding: const EdgeInsets.only(top: 6),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const StatusBadge(
                              label: '假设',
                              tone: BadgeTone.warning,
                            ),
                            const SizedBox(width: 8),
                            Expanded(child: Text('$assumption')),
                          ],
                        ),
                      ),
                  ],
                  const SizedBox(height: 12),
                  Text(
                    '论文中可核验的结果',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  if (moduleListOfMaps(result['reported_results']).isEmpty)
                    const EmptyView(
                      message: '未找到可核验的实验结果；这份代码草稿不包含已复现的指标。',
                      icon: Icons.science_outlined,
                    )
                  else
                    for (final metric in moduleListOfMaps(result['reported_results']))
                      Container(
                        margin: const EdgeInsets.only(top: 8),
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          border: Border.all(
                            color: theme.colorScheme.outlineVariant,
                          ),
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Text(
                              '${moduleText(metric['name'])}: ${moduleText(metric['value'])}',
                              style: const TextStyle(fontWeight: FontWeight.w600),
                            ),
                            _EvidenceList(
                              evidence: moduleListOfMaps(metric['evidence']),
                            ),
                          ],
                        ),
                      ),
                  if (moduleInt(result['dropped_details']) > 0 ||
                      moduleInt(result['dropped_citations']) > 0 ||
                      moduleInt(result['dropped_results']) > 0)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(
                        '已舍弃 ${moduleInt(result['dropped_details'])} 条无法逐字核对的说明、'
                        '${moduleInt(result['dropped_citations'])} 个无效块号和 '
                        '${moduleInt(result['dropped_results'])} 条无法核验的结果。',
                        style: theme.textTheme.bodySmall,
                      ),
                    ),
                  for (final warning in jsonList(result['warnings']))
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text(
                        '$warning',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.error,
                        ),
                      ),
                    ),
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      '模型：${moduleText(result['model'], '未知')}${_usageSuffix(result['usage'])}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                ],
              ],
            ],
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Method animation
// ---------------------------------------------------------------------------

const _methodTemplates = <String, String>{
  '': '自动选择（由模型判断）',
  'transformer_stack': 'Transformer 块堆叠',
  'cnn_chain': 'CNN 层链',
  'training_loop': '训练循环',
  'sorting_algorithm': '排序算法',
};

class _MethodAnimationTab extends StatefulWidget {
  const _MethodAnimationTab({
    required this.project,
    required this.base,
    required this.versionId,
    required this.canModify,
    required this.canRun,
  });

  final Project project;
  final String base;
  final String? versionId;
  final bool canModify;
  final bool canRun;

  @override
  State<_MethodAnimationTab> createState() => _MethodAnimationTabState();
}

class _MethodAnimationTabState extends State<_MethodAnimationTab> {
  String _language = _zh;
  String _preferred = '';
  bool _loading = true;
  bool _busy = false;
  bool _notGenerated = false;
  Object? _error;
  Map<String, dynamic>? _result;
  int _step = 0;
  bool _playing = false;
  bool _lastActionWasGenerate = false;
  Timer? _timer;

  String get _versionBase => '${widget.base}/versions/${widget.versionId}';

  @override
  void initState() {
    super.initState();
    if (widget.versionId == null) {
      _loading = false;
    } else {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    if (widget.versionId == null) return;
    _timer?.cancel();
    _lastActionWasGenerate = false;
    setState(() {
      _loading = true;
      _error = null;
      _notGenerated = false;
      _result = null;
      _step = 0;
      _playing = false;
    });
    try {
      final api = AppScope.read(context).api;
      var path = '$_versionBase/method-animation?language=$_language';
      if (_preferred.isNotEmpty) {
        path = '$path&template=${Uri.encodeQueryComponent(_preferred)}';
      }
      final data = moduleMap(await api.get(path));
      if (!mounted) return;
      setState(() {
        _result = data;
        _loading = false;
      });
    } on ApiException catch (error) {
      if (error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
      if (!mounted) return;
      if (error.status == 404 || error.code == 'method_not_generated') {
        setState(() {
          _loading = false;
          _notGenerated = true;
        });
      } else {
        setState(() {
          _loading = false;
          _error = error;
        });
      }
    } catch (error) {
      if (mounted) {
        setState(() {
          _loading = false;
          _error = error;
        });
      }
    }
  }

  Future<void> _generate() async {
    if (_busy || widget.versionId == null) return;
    _timer?.cancel();
    _lastActionWasGenerate = true;
    setState(() {
      _busy = true;
      _error = null;
      _step = 0;
      _playing = false;
    });
    try {
      final api = AppScope.read(context).api;
      final data = moduleMap(
        await api.post(
          '$_versionBase/method-animation',
          body: {
            'language': _language,
            if (_preferred.isNotEmpty) 'template': _preferred,
          },
        ),
      );
      if (!mounted) return;
      if (moduleText(data['version_id']) != widget.versionId) {
        setState(() {
          _error = const ApiException(
            409,
            'version_changed',
            '方法动画结果不属于当前 PDF 版本，已隐藏，请重新生成。',
          );
          _busy = false;
        });
        return;
      }
      setState(() {
        _result = data;
        _notGenerated = false;
        _busy = false;
        _step = 0;
      });
    } catch (error) {
      if (mounted) {
        setState(() {
          _error = error;
          _busy = false;
        });
      }
      if (error is ApiException && error.status == 401 && mounted) {
        await AppScope.read(context).expireSession();
      }
    }
  }

  void _play() {
    final steps = _result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(_result!['steps']);
    if (steps.isEmpty) return;
    _timer?.cancel();
    if (_step >= steps.length - 1) {
      setState(() => _step = 0);
    }
    setState(() => _playing = true);
    _timer = Timer.periodic(const Duration(milliseconds: 1500), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      final total = _result == null
          ? 0
          : moduleListOfMaps(_result!['steps']).length;
      if (_step >= total - 1) {
        timer.cancel();
        setState(() => _playing = false);
        return;
      }
      setState(() => _step++);
    });
  }

  void _pause() {
    _timer?.cancel();
    setState(() => _playing = false);
  }

  @override
  Widget build(BuildContext context) {
    if (widget.versionId == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [
          ..._projectNotices(widget.project, widget.canModify),
          const EmptyView(
            message: '这份文献还没有当前 PDF 版本，无法生成方法动画。',
            icon: Icons.animation_outlined,
          ),
        ],
      );
    }
    final theme = Theme.of(context);
    final result = _result;
    final steps = result == null
        ? const <Map<String, dynamic>>[]
        : moduleListOfMaps(result['steps']);
    final step = steps.isEmpty
        ? null
        : steps[_step < 0
              ? 0
              : (_step >= steps.length ? steps.length - 1 : _step)];
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        ..._projectNotices(widget.project, widget.canModify),
        Panel(
          title: '方法动画',
          subtitle: 'AI 提取配置，模板渲染；模型不提供坐标、边或代码。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '生成时这个 PDF 版本的解析文本会发送给 Anthropic 的模型服务。每个字段都需在原文中逐字核对；无法核对或不足以渲染时不会画图。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 10,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  DropdownButton<String>(
                    value: _preferred,
                    items: [
                      for (final entry in _methodTemplates.entries)
                        DropdownMenuItem(
                          value: entry.key,
                          child: Text(entry.value),
                        ),
                    ],
                    onChanged: (next) {
                      if (next == null) return;
                      setState(() => _preferred = next);
                      _load();
                    },
                  ),
                  DropdownButton<String>(
                    value: _language,
                    items: _languageItems(),
                    onChanged: (next) {
                      if (next == null) return;
                      setState(() => _language = next);
                      _load();
                    },
                  ),
                  if (widget.canRun)
                    FilledButton(
                      onPressed: _busy ? null : () => _generate(),
                      child: Text(_busy ? '生成中…' : '生成方法动画'),
                    ),
                ],
              ),
              const SizedBox(height: 4),
              Text(
                '模板选择只是给模型的提示；模型仍可在论文不匹配时返回「不支持」，不会强行套用。',
                style: theme.textTheme.bodySmall,
              ),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 16),
                  child: Center(child: CircularProgressIndicator()),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(
                    error: _error!,
                    onRetry: () {
                      if (_lastActionWasGenerate) {
                        _generate();
                      } else {
                        _load();
                      }
                    },
                  ),
                ),
              if (!_loading && _notGenerated && _error == null)
                EmptyView(
                  message: widget.canRun
                      ? '尚无成员为这个 PDF 版本生成方法动画。点击上方按钮生成。'
                      : '尚无成员为这个 PDF 版本生成方法动画。请让项目成员生成后再查看。',
                  icon: Icons.animation_outlined,
                ),
              if (result != null && !_loading)
                _renderResult(result, steps, step),
            ],
          ),
        ),
      ],
    );
  }

  Widget _renderResult(
    Map<String, dynamic> result,
    List<Map<String, dynamic>> steps,
    Map<String, dynamic>? step,
  ) {
    final theme = Theme.of(context);
    final status = moduleText(result['status']);
    final template = moduleMap(result['template']);
    final diagram = result['diagram'] == null ? null : moduleMap(result['diagram']);
    final fields = moduleListOfMaps(result['fields']);
    final hints = moduleListOfMaps(result['hints']);
    final missingFields = jsonList(result['missing_fields'])
        .map((item) => moduleText(item))
        .where((item) => item.isNotEmpty)
        .toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Divider(height: 24),
        if (template.isNotEmpty) ...[
          Text(
            moduleText(template['title']),
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          Text(moduleText(template['description']), style: theme.textTheme.bodySmall),
          const SizedBox(height: 8),
        ],
        if (status == 'unsupported')
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const ModuleNotice(
                message: '这篇论文的方法不在标准模板范围内，未绘制图形。',
                icon: Icons.warning_amber_outlined,
              ),
              if (moduleText(result['reason']).isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(moduleText(result['reason'])),
                ),
              if (hints.isNotEmpty) ...[
                const SizedBox(height: 8),
                Text(
                  '可尝试的标准模板：',
                  style: theme.textTheme.bodySmall,
                ),
                for (final hint in hints)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text(moduleText(hint['title'])),
                    subtitle: Text(moduleText(hint['description'])),
                  ),
              ],
            ],
          ),
        if (status == 'empty')
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const ModuleNotice(
                message: '没有足够的逐字证据，未绘制图形。',
                icon: Icons.warning_amber_outlined,
              ),
              if (moduleText(result['reason']).isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(moduleText(result['reason'])),
                ),
              if (missingFields.isNotEmpty)
                Text(
                  '缺少字段：${missingFields.join('、')}',
                  style: theme.textTheme.bodySmall,
                ),
            ],
          ),
        if (status == 'ok' && diagram != null) ...[
          if (moduleText(diagram['kind']) == 'flow')
            _FlowDiagram(diagram: diagram, step: step)
          else if (moduleText(diagram['kind']) == 'svg_bars' &&
              diagram['bars'] != null)
            _SortingBars(
              bars: moduleMap(diagram['bars']),
              highlight: jsonList(step?['highlight'])
                  .map((value) => moduleInt(value))
                  .toSet(),
            ),
          const SizedBox(height: 8),
          _stepControls(steps),
          const SizedBox(height: 6),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerLow,
              borderRadius: BorderRadius.circular(10),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  step == null
                      ? '此模板没有步骤'
                      : '${_step + 1} / ${steps.length} · ${moduleText(step['title'])}',
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
                if (step != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(moduleText(step['detail'])),
                  ),
              ],
            ),
          ),
        ],
        if (fields.isNotEmpty) ...[
          const SizedBox(height: 12),
          Text(
            '配置与证据',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          for (final field in fields)
            Container(
              margin: const EdgeInsets.only(top: 8),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                border: Border.all(color: theme.colorScheme.outlineVariant),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: Text(
                          moduleText(field['label']),
                          style: const TextStyle(fontWeight: FontWeight.w600),
                        ),
                      ),
                      Text(
                        moduleText(field['value']),
                        style: const TextStyle(fontFamily: 'monospace'),
                      ),
                    ],
                  ),
                  _EvidenceList(evidence: moduleListOfMaps(field['evidence'])),
                ],
              ),
            ),
        ],
        if (moduleInt(result['dropped_fields']) > 0 ||
            moduleInt(result['dropped_citations']) > 0 ||
            moduleInt(result['dropped_quotes']) > 0)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              '模型给出的 ${moduleInt(result['dropped_fields'])} 个字段无法在原文中逐字核对，已舍弃'
              '${moduleInt(result['dropped_citations']) > 0 ? '（无效块号 ${moduleInt(result['dropped_citations'])} 个）' : ''}'
              '${moduleInt(result['dropped_quotes']) > 0 ? '（非原文引用 ${moduleInt(result['dropped_quotes'])} 个）' : ''}。',
              style: theme.textTheme.bodySmall,
            ),
          ),
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(
            '模型：${moduleText(result['model'], '未知')}${_usageSuffix(result['usage'])}'
            '${moduleBool(result['cached']) ? ' · 来自缓存' : ''}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ),
      ],
    );
  }

  Widget _stepControls(List<Map<String, dynamic>> steps) {
    final empty = steps.isEmpty;
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        OutlinedButton(
          onPressed: empty || _step == 0 ? null : () => setState(() => _step--),
          child: const Text('上一步'),
        ),
        if (_playing)
          FilledButton(
            onPressed: _pause,
            child: const Text('暂停'),
          )
        else
          FilledButton(
            onPressed: empty ? null : _play,
            child: const Text('播放'),
          ),
        OutlinedButton(
          onPressed: empty || _step >= steps.length - 1
              ? null
              : () => setState(() => _step++),
          child: const Text('下一步'),
        ),
        TextButton(
          onPressed: empty
              ? null
              : () {
                  _timer?.cancel();
                  setState(() {
                    _playing = false;
                    _step = 0;
                  });
                },
          child: const Text('重置'),
        ),
      ],
    );
  }
}

class _FlowDiagram extends StatelessWidget {
  const _FlowDiagram({required this.diagram, required this.step});

  final Map<String, dynamic> diagram;
  final Map<String, dynamic>? step;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final nodes = moduleListOfMaps(diagram['nodes']);
    final edges = moduleListOfMaps(diagram['edges']);
    final activeNodes = jsonList(step?['active_nodes'])
        .map((value) => moduleText(value))
        .toSet();
    final activeEdges = jsonList(step?['active_edges'])
        .map((value) => moduleText(value))
        .toSet();
    return Container(
      height: 360,
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(10),
      ),
      clipBehavior: Clip.antiAlias,
      child: LayoutBuilder(
        builder: (context, constraints) => InteractiveViewer(
          minScale: 0.4,
          maxScale: 3,
          child: SizedBox(
            width: constraints.maxWidth,
            height: 360,
            child: CustomPaint(
              painter: _FlowPainter(
                nodes: nodes,
                edges: edges,
                activeNodes: activeNodes,
                activeEdges: activeEdges,
                nodeColor: scheme.surfaceContainerHighest,
                activeNodeColor: scheme.primaryContainer,
                borderColor: scheme.outlineVariant,
                activeBorderColor: scheme.primary,
                edgeColor: scheme.outline,
                activeEdgeColor: scheme.primary,
                textColor: scheme.onSurface,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _FlowPainter extends CustomPainter {
  _FlowPainter({
    required this.nodes,
    required this.edges,
    required this.activeNodes,
    required this.activeEdges,
    required this.nodeColor,
    required this.activeNodeColor,
    required this.borderColor,
    required this.activeBorderColor,
    required this.edgeColor,
    required this.activeEdgeColor,
    required this.textColor,
  });

  final List<Map<String, dynamic>> nodes;
  final List<Map<String, dynamic>> edges;
  final Set<String> activeNodes;
  final Set<String> activeEdges;
  final Color nodeColor;
  final Color activeNodeColor;
  final Color borderColor;
  final Color activeBorderColor;
  final Color edgeColor;
  final Color activeEdgeColor;
  final Color textColor;

  @override
  void paint(Canvas canvas, Size size) {
    if (nodes.isEmpty) return;
    var minX = double.infinity;
    var minY = double.infinity;
    var maxX = -double.infinity;
    var maxY = -double.infinity;
    for (final node in nodes) {
      final x = moduleDouble(node['x']);
      final y = moduleDouble(node['y']);
      final width = moduleDouble(node['width'], 120);
      final height = moduleDouble(node['height'], 40);
      minX = math.min(minX, x);
      minY = math.min(minY, y);
      maxX = math.max(maxX, x + width);
      maxY = math.max(maxY, y + height);
    }
    const padding = 16.0;
    final contentWidth = math.max(1.0, maxX - minX);
    final contentHeight = math.max(1.0, maxY - minY);
    final scale = math.min(
      (size.width - padding * 2) / contentWidth,
      (size.height - padding * 2) / contentHeight,
    );
    final offsetX = (size.width - contentWidth * scale) / 2 - minX * scale;
    final offsetY = (size.height - contentHeight * scale) / 2 - minY * scale;

    Rect rectOf(Map<String, dynamic> node) {
      final x = moduleDouble(node['x']) * scale + offsetX;
      final y = moduleDouble(node['y']) * scale + offsetY;
      final width = math.max(1.0, moduleDouble(node['width'], 120) * scale);
      final height = math.max(1.0, moduleDouble(node['height'], 40) * scale);
      return Rect.fromLTWH(x, y, width, height);
    }

    Offset centerOf(Map<String, dynamic> node) => rectOf(node).center;
    final byId = {
      for (final node in nodes) moduleText(node['id']): node,
    };
    for (final edge in edges) {
      final source = byId[moduleText(edge['source'])];
      final target = byId[moduleText(edge['target'])];
      if (source == null || target == null) continue;
      final active = activeEdges.contains(moduleText(edge['id']));
      final paint = Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = active ? 2.4 : 1.4
        ..color = active ? activeEdgeColor : edgeColor;
      final from = centerOf(source);
      final to = centerOf(target);
      canvas.drawLine(from, to, paint);
      final angle = math.atan2(to.dy - from.dy, to.dx - from.dx);
      const arrow = 7.0;
      final path = Path()
        ..moveTo(to.dx, to.dy)
        ..lineTo(
          to.dx - arrow * math.cos(angle - math.pi / 7),
          to.dy - arrow * math.sin(angle - math.pi / 7),
        )
        ..lineTo(
          to.dx - arrow * math.cos(angle + math.pi / 7),
          to.dy - arrow * math.sin(angle + math.pi / 7),
        )
        ..close();
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.fill
          ..color = paint.color,
      );
      final label = moduleText(edge['label']);
      if (label.isNotEmpty) {
        final labelPainter = TextPainter(
          text: TextSpan(
            text: label,
            style: TextStyle(fontSize: 9, color: textColor.withValues(alpha: 0.8)),
          ),
          textDirection: TextDirection.ltr,
          maxLines: 1,
          ellipsis: '…',
        )..layout(maxWidth: 120);
        labelPainter.paint(
          canvas,
          Offset(
            (from.dx + to.dx) / 2 - labelPainter.width / 2,
            (from.dy + to.dy) / 2 - labelPainter.height - 2,
          ),
        );
      }
    }
    for (final node in nodes) {
      final rect = rectOf(node);
      final active = activeNodes.contains(moduleText(node['id']));
      final body = RRect.fromRectAndRadius(rect, const Radius.circular(8));
      canvas.drawRRect(
        body,
        Paint()..color = active ? activeNodeColor : nodeColor,
      );
      canvas.drawRRect(
        body,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = active ? 2 : 1
          ..color = active ? activeBorderColor : borderColor,
      );
      final label = moduleText(node['label']);
      final detail = moduleText(node['detail']);
      final painter = TextPainter(
        text: TextSpan(
          children: [
            TextSpan(
              text: label,
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: textColor,
              ),
            ),
            if (detail.isNotEmpty)
              TextSpan(
                text: '\n$detail',
                style: TextStyle(
                  fontSize: 9,
                  color: textColor.withValues(alpha: 0.8),
                ),
              ),
          ],
        ),
        maxLines: 3,
        ellipsis: '…',
        textDirection: TextDirection.ltr,
      )..layout(maxWidth: math.max(1.0, rect.width - 8));
      painter.paint(canvas, Offset(rect.left + 4, rect.top + 3));
    }
  }

  @override
  bool shouldRepaint(covariant _FlowPainter oldDelegate) => true;
}

class _SortingBars extends StatelessWidget {
  const _SortingBars({required this.bars, required this.highlight});

  final Map<String, dynamic> bars;
  final Set<int> highlight;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final count = moduleInt(bars['count']);
    if (count <= 0) {
      return const EmptyView(
        message: '此模板没有可绘制的排序数据。',
        icon: Icons.bar_chart_outlined,
      );
    }
    final order = moduleText(bars['order'], 'ascending');
    final values = [for (var index = 0; index < count; index++) ((index * 37) % count) + 1];
    final ordered = order == 'descending'
        ? values.map((value) => count + 1 - value).toList()
        : values;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(
          height: 160,
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              for (var index = 0; index < count; index++)
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 2),
                    child: Align(
                      alignment: Alignment.bottomCenter,
                      child: Container(
                        height: 150 * (ordered[index] / count),
                        decoration: BoxDecoration(
                          color: highlight.contains(index)
                              ? theme.colorScheme.primary
                              : theme.colorScheme.surfaceContainerHighest,
                          borderRadius: const BorderRadius.vertical(
                            top: Radius.circular(3),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
        const SizedBox(height: 4),
        Text(
          '示意数组，仅用于演示算法步骤；不代表论文的实际数据。',
          style: theme.textTheme.bodySmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
      ],
    );
  }
}
