import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:pdfx/pdfx.dart';

import '../../../core/api.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// Mobile counterpart of the Web `PdfView` / `PdfOutline` / `PdfSelection`
/// reader surface.
///
/// The PDF is fetched from the real version-file endpoint and rendered by
/// pdfx. There is no fabricated outline: pdfx exposes no PDF outline API, so
/// this page offers real page navigation instead. Text selection is backed by
/// the parsed blocks endpoint (tap-to-select and copy), not by fake coordinate
/// overlays.
class PdfCanvasPage extends StatefulWidget {
  const PdfCanvasPage({
    super.key,
    required this.project,
    required this.paper,
    required this.version,
  });

  final Project project;
  final Paper paper;
  final PaperVersion version;

  @override
  State<PdfCanvasPage> createState() => _PdfCanvasPageState();
}

class _PdfCanvasPageState extends State<PdfCanvasPage> {
  final ValueNotifier<int> _page = ValueNotifier<int>(1);
  final ValueNotifier<int?> _pageCount = ValueNotifier<int?>(null);

  @override
  void initState() {
    super.initState();
    _pageCount.value = widget.version.pageCount;
  }

  @override
  void dispose() {
    _page.dispose();
    _pageCount.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final version = widget.version;
    return ModuleGroupScaffold(
      title: widget.paper.title,
      subtitle: 'v${version.versionNo} · ${version.filename}',
      tabs: [
        ModuleTab(
          label: '阅读',
          child: _ReaderTab(
            key: ValueKey<String>('pdf-reader-${version.id}'),
            project: widget.project,
            paper: widget.paper,
            version: version,
            page: _page,
            pageCount: _pageCount,
          ),
        ),
        ModuleTab(
          label: '文本块',
          child: _BlocksTab(
            key: ValueKey<String>('pdf-blocks-${version.id}'),
            project: widget.project,
            paper: widget.paper,
            version: version,
            page: _page,
            pageCount: _pageCount,
          ),
        ),
      ],
    );
  }
}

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

// ---------------------------------------------------------------------------
// Reading tab
// ---------------------------------------------------------------------------

class _ReaderTab extends StatelessWidget {
  const _ReaderTab({
    super.key,
    required this.project,
    required this.paper,
    required this.version,
    required this.page,
    required this.pageCount,
  });

  final Project project;
  final Paper paper;
  final PaperVersion version;
  final ValueNotifier<int> page;
  final ValueNotifier<int?> pageCount;

  Future<Uint8List> _loadPdf(BuildContext context) {
    return _withSession(context, () async {
      final bytes = await AppScope.read(context).api.fetchBytes(
        '/projects/${project.id}/papers/${paper.id}'
        '/versions/${version.id}/file',
      );
      return bytes.bytes;
    });
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<Uint8List>(
      loadingLabel: '正在下载 PDF…',
      load: () => _loadPdf(context),
      builder: (context, bytes, reload) => _PdfViewer(
        key: ValueKey<String>('pdf-view-${version.id}'),
        project: project,
        paper: paper,
        version: version,
        bytes: bytes,
        page: page,
        pageCount: pageCount,
      ),
    );
  }
}

class _PdfViewer extends StatefulWidget {
  const _PdfViewer({
    super.key,
    required this.project,
    required this.paper,
    required this.version,
    required this.bytes,
    required this.page,
    required this.pageCount,
  });

  final Project project;
  final Paper paper;
  final PaperVersion version;
  final Uint8List bytes;
  final ValueNotifier<int> page;
  final ValueNotifier<int?> pageCount;

  @override
  State<_PdfViewer> createState() => _PdfViewerState();
}

class _PdfViewerState extends State<_PdfViewer> {
  late final PdfController _controller;
  PdfDocument? _document;
  int _page = 1;
  int? _totalPages;
  bool _ready = false;
  bool _openingOcr = false;

  bool get _isCurrentVersion =>
      widget.paper.currentVersion?.id == widget.version.id;

  @override
  void initState() {
    super.initState();
    _page = widget.page.value;
    _controller = PdfController(
      document: PdfDocument.openData(widget.bytes),
      initialPage: _page,
    );
    widget.page.addListener(_onSharedPage);
  }

  @override
  void dispose() {
    widget.page.removeListener(_onSharedPage);
    _controller.dispose();
    final document = _document;
    if (document != null && !document.isClosed) {
      unawaited(document.close());
    }
    super.dispose();
  }

  void _onSharedPage() {
    final target = widget.page.value;
    if (!_ready || target == _page) return;
    final total = _totalPages;
    if (target < 1 || (total != null && target > total)) return;
    _controller.jumpToPage(target);
    if (mounted) setState(() => _page = target);
  }

  void _selectPage(int target) {
    if (!_ready) return;
    final total = _totalPages;
    if (target < 1 || (total != null && target > total) || target == _page) {
      return;
    }
    if (mounted) setState(() => _page = target);
    if (widget.page.value != target) widget.page.value = target;
    _controller.jumpToPage(target);
  }

  void _onPageChanged(int page) {
    if (!mounted) return;
    setState(() => _page = page);
    if (widget.page.value != page) widget.page.value = page;
  }

  void _onDocumentLoaded(PdfDocument document) {
    _document = document;
    if (!mounted) return;
    setState(() {
      _ready = true;
      _totalPages = document.pagesCount;
    });
    widget.pageCount.value = document.pagesCount;
    final target = widget.page.value;
    if (target >= 1 &&
        target <= document.pagesCount &&
        target != _page) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !_ready) return;
        _controller.jumpToPage(target);
        setState(() => _page = target);
      });
    }
  }

  void _onDocumentError(Object error) {
    if (!mounted) return;
    if (error is ApiException && error.status == 401) {
      unawaited(AppScope.read(context).expireSession());
    }
  }

  Future<void> _openJumpDialog() async {
    final controller = TextEditingController(
      text: '$_page',
    );
    final formKey = GlobalKey<FormState>();
    final total = _totalPages ?? widget.version.pageCount;
    final target = await showDialog<int>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('跳转页码'),
        content: Form(
          key: formKey,
          child: TextFormField(
            controller: controller,
            autofocus: true,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: InputDecoration(
              labelText: '页码',
              helperText: total == null ? null : '1 - $total',
            ),
            validator: (value) {
              final parsed = int.tryParse(value?.trim() ?? '');
              if (parsed == null || parsed < 1) return '请输入有效页码';
              if (total != null && parsed > total) return '不能超过 $total 页';
              return null;
            },
            onFieldSubmitted: (_) {
              if (formKey.currentState?.validate() ?? false) {
                Navigator.pop(dialogContext, int.parse(controller.text));
              }
            },
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () {
              if (formKey.currentState?.validate() ?? false) {
                Navigator.pop(dialogContext, int.parse(controller.text));
              }
            },
            child: const Text('跳转'),
          ),
        ],
      ),
    );
    controller.dispose();
    if (target == null || !mounted) return;
    _selectPage(target);
  }

  Future<void> _openOcr() async {
    if (_openingOcr) return;
    setState(() => _openingOcr = true);
    try {
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        showDragHandle: true,
        builder: (_) => _OcrSheet(
          project: widget.project,
          paper: widget.paper,
          page: _page,
        ),
      );
    } finally {
      if (mounted) setState(() => _openingOcr = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final total = _totalPages ?? widget.version.pageCount;
    final canPrev = _ready && _page > 1;
    final canNext = _ready && (total == null || _page < total);
    return Column(
      children: [
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          child: Row(
            children: [
              IconButton(
                tooltip: '上一页',
                onPressed: canPrev ? () => _selectPage(_page - 1) : null,
                icon: const Icon(Icons.chevron_left),
              ),
              Text(
                '第 $_page / ${total ?? '…'} 页',
                style: theme.textTheme.bodyMedium,
              ),
              IconButton(
                tooltip: '下一页',
                onPressed: canNext ? () => _selectPage(_page + 1) : null,
                icon: const Icon(Icons.chevron_right),
              ),
              const SizedBox(width: 8),
              OutlinedButton.icon(
                onPressed: _ready ? _openJumpDialog : null,
                icon: const Icon(Icons.pin_outlined, size: 18),
                label: const Text('跳转'),
              ),
              const SizedBox(width: 8),
              IconButton(
                tooltip: _isCurrentVersion
                    ? 'OCR 文字框'
                    : 'OCR 只识别当前版本的 PDF',
                onPressed: _isCurrentVersion && !_openingOcr ? _openOcr : null,
                icon: _openingOcr
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.text_fields),
              ),
            ],
          ),
        ),
        if (!_isCurrentVersion)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: Text(
              'OCR 只识别当前版本的 PDF；正在查看的是历史版本 v${widget.version.versionNo}。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        Expanded(
          child: PdfView(
            controller: _controller,
            scrollDirection: Axis.vertical,
            onDocumentLoaded: _onDocumentLoaded,
            onPageChanged: _onPageChanged,
            onDocumentError: _onDocumentError,
            backgroundDecoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerHighest,
            ),
            builders: PdfViewBuilders<DefaultBuilderOptions>(
              options: const DefaultBuilderOptions(),
              documentLoaderBuilder: (_) =>
                  const LoadingView(label: '正在打开 PDF…'),
              pageLoaderBuilder: (_) =>
                  const Center(child: CircularProgressIndicator()),
              errorBuilder: (context, error) => _PdfOpenError(error: error),
            ),
          ),
        ),
      ],
    );
  }
}

class _PdfOpenError extends StatelessWidget {
  const _PdfOpenError({required this.error});

  final Exception error;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.error_outline,
              size: 32,
              color: theme.colorScheme.error,
            ),
            const SizedBox(height: 10),
            Text(
              'PDF 无法在阅读器中打开',
              style: theme.textTheme.titleMedium,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 8),
            SelectableText(
              error.toString(),
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
              textAlign: TextAlign.center,
            ),
          ],
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// Parsed text blocks tab (PdfSelection equivalent, without fake coordinates)
// ---------------------------------------------------------------------------

class _BlocksData {
  const _BlocksData({
    required this.items,
    required this.total,
    required this.parsed,
  });

  final List<PaperBlock> items;
  final int total;
  final bool parsed;

  factory _BlocksData.from(dynamic payload) {
    final map = moduleMap(payload);
    return _BlocksData(
      items: [
        for (final item in moduleItems(payload, key: 'items'))
          PaperBlock.fromJson(item),
      ],
      total: moduleTotal(payload) ?? 0,
      parsed: moduleBool(map['parsed']),
    );
  }
}

class _BlocksTab extends StatelessWidget {
  const _BlocksTab({
    super.key,
    required this.project,
    required this.paper,
    required this.version,
    required this.page,
    required this.pageCount,
  });

  final Project project;
  final Paper paper;
  final PaperVersion version;
  final ValueNotifier<int> page;
  final ValueNotifier<int?> pageCount;

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<int?>(
      valueListenable: pageCount,
      builder: (context, total, _) => ValueListenableBuilder<int>(
        valueListenable: page,
        builder: (context, current, _) => _BlocksPage(
          key: ValueKey<String>('blocks-page-$current'),
          project: project,
          paper: paper,
          version: version,
          currentPage: current,
          totalPages: total ?? version.pageCount,
          onPageChanged: (next) => page.value = next,
        ),
      ),
    );
  }
}

class _BlocksPage extends StatefulWidget {
  const _BlocksPage({
    super.key,
    required this.project,
    required this.paper,
    required this.version,
    required this.currentPage,
    required this.totalPages,
    required this.onPageChanged,
  });

  final Project project;
  final Paper paper;
  final PaperVersion version;
  final int currentPage;
  final int? totalPages;
  final ValueChanged<int> onPageChanged;

  @override
  State<_BlocksPage> createState() => _BlocksPageState();
}

class _BlocksPageState extends State<_BlocksPage> {
  final Set<String> _selected = <String>{};

  Future<_BlocksData> _load(BuildContext context) {
    return _withSession(context, () async {
      final payload = await AppScope.read(context).api.get(
        '/projects/${widget.project.id}/papers/${widget.paper.id}'
        '/versions/${widget.version.id}/blocks'
        '?page=${widget.currentPage}&limit=2000&offset=0',
      );
      return _BlocksData.from(payload);
    });
  }

  void _toggle(PaperBlock block) {
    setState(() {
      if (!_selected.remove(block.id)) _selected.add(block.id);
    });
  }

  Future<void> _copy(List<String> texts) async {
    final content = texts
        .map((text) => text.trim())
        .where((text) => text.isNotEmpty)
        .join('\n\n');
    if (content.isEmpty) {
      if (mounted) showErrorSnack(context, '所选文本块没有可复制的文本');
      return;
    }
    await Clipboard.setData(ClipboardData(text: content));
    if (!mounted) return;
    showSuccessSnack(context, '已复制 ${texts.length} 个文本块');
  }

  @override
  Widget build(BuildContext context) {
    final total = widget.totalPages;
    final canPrev = widget.currentPage > 1;
    final canNext = total != null && widget.currentPage < total;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(8, 4, 8, 0),
          child: Row(
            children: [
              IconButton(
                tooltip: '上一页',
                onPressed: canPrev
                    ? () => widget.onPageChanged(widget.currentPage - 1)
                    : null,
                icon: const Icon(Icons.chevron_left),
              ),
              Text(
                '第 ${widget.currentPage} 页'
                '${total != null ? ' / $total' : ''}',
              ),
              IconButton(
                tooltip: '下一页',
                onPressed: canNext
                    ? () => widget.onPageChanged(widget.currentPage + 1)
                    : null,
                icon: const Icon(Icons.chevron_right),
              ),
              if (total == null)
                const Expanded(
                  child: Text(
                    '页数未知，打开阅读标签后更新',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
            ],
          ),
        ),
        Expanded(
          child: ResourceView<_BlocksData>(
            loadingLabel: '正在加载第 ${widget.currentPage} 页文本块…',
            load: () => _load(context),
            builder: (context, data, reload) =>
                _buildBlocks(context, data, reload),
          ),
        ),
      ],
    );
  }

  Widget _buildBlocks(
    BuildContext context,
    _BlocksData data,
    Future<void> Function() reload,
  ) {
    final theme = Theme.of(context);
    final allSelected =
        data.items.isNotEmpty && _selected.length == data.items.length;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 28),
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                data.parsed
                    ? '共 ${data.total} 个文本块'
                        '${data.items.length < data.total ? '，当前显示 ${data.items.length} 个' : ''}'
                    : '此版本尚未生成解析文本',
                style: theme.textTheme.titleSmall,
              ),
            ),
            IconButton(
              tooltip: '刷新',
              onPressed: reload,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        const SizedBox(height: 8),
        if (!data.parsed)
          const Panel(
            child: EmptyView(
              message: '这个 PDF 版本还没有成功的解析结果，暂时没有文本块。',
              icon: Icons.hourglass_empty,
            ),
          )
        else if (data.items.isEmpty)
          EmptyView(
            message: '第 ${widget.currentPage} 页没有解析出的文本块。',
            icon: Icons.text_snippet_outlined,
          )
        else ...[
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: () => setState(() {
                  if (allSelected) {
                    _selected.clear();
                  } else {
                    _selected
                      ..clear()
                      ..addAll(data.items.map((block) => block.id));
                  }
                }),
                icon: Icon(
                  allSelected ? Icons.deselect : Icons.select_all,
                  size: 18,
                ),
                label: Text(allSelected ? '取消全选' : '全选本页'),
              ),
              OutlinedButton.icon(
                onPressed: () =>
                    _copy(data.items.map((block) => block.text).toList()),
                icon: const Icon(Icons.copy_all, size: 18),
                label: const Text('复制整页'),
              ),
            ],
          ),
          const SizedBox(height: 10),
          for (final block in data.items)
            _BlockTile(
              key: ValueKey<String>(block.id),
              block: block,
              selected: _selected.contains(block.id),
              onTap: () => _toggle(block),
              onCopy: () => _copy([block.text]),
            ),
          const SizedBox(height: 8),
          FilledButton.icon(
            onPressed: _selected.isEmpty
                ? null
                : () => _copy([
                    for (final block in data.items)
                      if (_selected.contains(block.id)) block.text,
                  ]),
            icon: const Icon(Icons.copy),
            label: Text('复制所选（${_selected.length}）'),
          ),
          const SizedBox(height: 6),
          Text(
            '依次点按文本块可多选；PDF 内的坐标高亮未在移动端复现。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ],
    );
  }
}

class _BlockTile extends StatelessWidget {
  const _BlockTile({
    super.key,
    required this.block,
    required this.selected,
    required this.onTap,
    required this.onCopy,
  });

  final PaperBlock block;
  final bool selected;
  final VoidCallback onTap;
  final VoidCallback onCopy;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(12, 10, 4, 10),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(
                selected
                    ? Icons.check_box
                    : Icons.check_box_outline_blank,
                size: 20,
                color: selected
                    ? theme.colorScheme.primary
                    : theme.colorScheme.outline,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        StatusBadge(
                          label: block.kind,
                          tone: BadgeTone.neutral,
                        ),
                        const SizedBox(width: 8),
                        Text(
                          'seq ${block.seq}',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      block.text.isEmpty ? '（空文本块）' : block.text,
                      style: theme.textTheme.bodyMedium,
                    ),
                  ],
                ),
              ),
              IconButton(
                tooltip: '复制此块',
                onPressed: onCopy,
                icon: const Icon(Icons.copy, size: 18),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------
// OCR sheet (PdfView fallback for scanned pages)
// ---------------------------------------------------------------------------

class _OcrBox {
  const _OcrBox({required this.text, required this.confidence});

  final String text;
  final double confidence;

  factory _OcrBox.fromJson(dynamic value) {
    final map = moduleMap(value);
    return _OcrBox(
      text: moduleText(map['text']),
      confidence: moduleDouble(map['confidence']),
    );
  }
}

class _OcrPage {
  const _OcrPage({required this.page, required this.boxes});

  final int page;
  final List<_OcrBox> boxes;

  factory _OcrPage.fromJson(dynamic value) {
    final map = moduleMap(value);
    return _OcrPage(
      page: moduleInt(map['page']),
      boxes: [
        for (final item in moduleItems(map, key: 'boxes'))
          _OcrBox.fromJson(item),
      ],
    );
  }
}

class _OcrSheet extends StatefulWidget {
  const _OcrSheet({
    required this.project,
    required this.paper,
    required this.page,
  });

  final Project project;
  final Paper paper;
  final int page;

  @override
  State<_OcrSheet> createState() => _OcrSheetState();
}

class _OcrSheetState extends State<_OcrSheet> {
  Future<_OcrPage>? _future;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _future ??= _load();
  }

  Future<_OcrPage> _load() {
    return _withSession(context, () async {
      final payload = await AppScope.read(context).api.get(
        '/projects/${widget.project.id}/papers/${widget.paper.id}'
        '/ocr?page=${widget.page}',
      );
      return _OcrPage.fromJson(payload);
    });
  }

  void _retry() {
    setState(() => _future = _load());
  }

  Future<void> _copyAll(List<_OcrBox> boxes) async {
    final content = boxes
        .map((box) => box.text.trim())
        .where((text) => text.isNotEmpty)
        .join(' ');
    if (content.isEmpty) {
      if (mounted) showErrorSnack(context, '本页没有识别出可复制的文字');
      return;
    }
    await Clipboard.setData(ClipboardData(text: content));
    if (!mounted) return;
    showSuccessSnack(context, '已复制 OCR 文字');
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SafeArea(
      child: SizedBox(
        height: MediaQuery.sizeOf(context).height * 0.72,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 8, 8),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'OCR 文字框',
                          style: theme.textTheme.titleMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 2),
                        Text(
                          '第 ${widget.page} 页',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: '关闭',
                    onPressed: () => Navigator.pop(context),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
            ),
            const Divider(height: 1),
            Expanded(
              child: FutureBuilder<_OcrPage>(
                future: _future,
                builder: (context, snapshot) {
                  if (snapshot.connectionState != ConnectionState.done) {
                    return const LoadingView(label: '正在识别文字…');
                  }
                  if (snapshot.hasError) {
                    return _ocrError(snapshot.error!);
                  }
                  final data = snapshot.data!;
                  if (data.boxes.isEmpty) {
                    return EmptyView(
                      message: '第 ${widget.page} 页没有识别出文字。',
                      icon: Icons.text_fields,
                    );
                  }
                  return Column(
                    children: [
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 8, 8, 4),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                '${data.boxes.length} 个文本框',
                                style: theme.textTheme.titleSmall,
                              ),
                            ),
                            TextButton.icon(
                              onPressed: () => _copyAll(data.boxes),
                              icon: const Icon(Icons.copy_all, size: 18),
                              label: const Text('复制全部'),
                            ),
                          ],
                        ),
                      ),
                      Expanded(
                        child: ListView.separated(
                          padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
                          itemCount: data.boxes.length,
                          separatorBuilder: (_, _) =>
                              const Divider(height: 1),
                          itemBuilder: (context, index) {
                            final box = data.boxes[index];
                            return ListTile(
                              contentPadding: EdgeInsets.zero,
                              title: Text(
                                box.text.isEmpty ? '（空文本）' : box.text,
                              ),
                              subtitle: Text(
                                '置信度 ${(box.confidence * 100).round()}%',
                              ),
                              dense: true,
                            );
                          },
                        ),
                      ),
                    ],
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _ocrError(Object error) {
    final theme = Theme.of(context);
    if (error is ApiException && error.status == 503) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(
                Icons.cloud_off_outlined,
                size: 30,
                color: theme.colorScheme.error,
              ),
              const SizedBox(height: 10),
              const Text(
                '本机没有安装 tesseract 或缺少所需语言数据，OCR 不可用。',
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                onPressed: _retry,
                icon: const Icon(Icons.refresh),
                label: const Text('重试'),
              ),
            ],
          ),
        ),
      );
    }
    return ErrorView(error: error, onRetry: _retry);
  }
}
