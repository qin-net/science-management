import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';
import '../literature/literature_search_page.dart';
import '../reader/paper_reader_page.dart';

class _PapersPage {
  const _PapersPage({
    required this.items,
    required this.total,
    required this.workerOnline,
  });

  final List<Paper> items;
  final int total;
  final bool workerOnline;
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

class PapersTab extends StatelessWidget {
  const PapersTab({
    super.key,
    required this.project,
    required this.canWrite,
    required this.canRun,
  });

  final Project project;
  final bool canWrite;
  final bool canRun;

  Future<_PapersPage> _load(BuildContext context) {
    return _withSession(context, () async {
      final api = AppScope.read(context).api;
      final data = jsonMap(
        await api.get('/projects/${project.id}/papers?limit=200'),
      );
      return _PapersPage(
        items: jsonList(
          data['items'],
        ).map((item) => Paper.fromJson(item, projectId: project.id)).toList(),
        total: optionalInt(data['total']) ?? 0,
        workerOnline: boolOf(data['worker_online'], true),
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    return ResourceView<_PapersPage>(
      load: () => _load(context),
      builder: (context, page, reload) => _PapersBody(
        project: project,
        canWrite: canWrite,
        canRun: canRun,
        page: page,
        reload: reload,
      ),
    );
  }
}

class _PapersBody extends StatefulWidget {
  const _PapersBody({
    required this.project,
    required this.canWrite,
    required this.canRun,
    required this.page,
    required this.reload,
  });

  final Project project;
  final bool canWrite;
  final bool canRun;
  final _PapersPage page;
  final Future<void> Function() reload;

  @override
  State<_PapersBody> createState() => _PapersBodyState();
}

class _PapersBodyState extends State<_PapersBody> {
  bool _busy = false;
  String? _busyLabel;

  Future<void> _run(String label, Future<void> Function() action) async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _busyLabel = label;
    });
    try {
      await action();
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
      if (mounted) {
        setState(() {
          _busy = false;
          _busyLabel = null;
        });
      }
    }
  }

  Future<void> _upload() async {
    PlatformFile? picked;
    Uint8List bytes;
    try {
      picked = await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: const ['pdf'],
      );
      if (picked == null) return;
      bytes = await picked.readAsBytes();
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
      return;
    }
    final file = picked;
    await _run('正在上传 ${file.name}…', () async {
      await AppScope.read(context).api.uploadPdf(
        '/projects/${widget.project.id}/papers',
        bytes,
        file.name,
      );
      if (!mounted) return;
      showSuccessSnack(context, '已上传，解析已排队');
      await widget.reload();
    });
  }

  Future<void> _import({required bool doi}) async {
    final controller = TextEditingController();
    final value = await showDialog<String>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: Text(doi ? '按 DOI 导入' : '按 arXiv ID 导入'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: InputDecoration(
            labelText: doi ? 'DOI' : 'arXiv ID',
            hintText: doi ? '10.1234/abcd.5678' : '1706.03762',
          ),
          textInputAction: TextInputAction.done,
          onSubmitted: (text) => Navigator.pop(dialogContext, text),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialogContext),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialogContext, controller.text),
            child: const Text('导入'),
          ),
        ],
      ),
    );
    controller.dispose();
    final identifier = value?.trim() ?? '';
    if (identifier.isEmpty) return;
    await _run('正在导入文献…', () async {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/papers/import',
        body: doi ? {'doi': identifier} : {'arxiv_id': identifier},
      );
      if (!mounted) return;
      showSuccessSnack(context, '已导入文献');
      await widget.reload();
    });
  }

  Future<void> _retryParse(Paper paper) async {
    final version = paper.currentVersion;
    if (version == null) return;
    await _run('正在重新排队解析…', () async {
      await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/papers/${paper.id}/versions/${version.id}/parse',
      );
      if (!mounted) return;
      showSuccessSnack(context, '已重新排队解析');
      await widget.reload();
    });
  }

  Future<void> _openSearch() async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => LiteratureSearchPage(
          project: widget.project,
          canEdit: widget.canWrite,
          canRun: widget.canRun,
        ),
      ),
    );
    if (mounted) await widget.reload();
  }

  Future<void> _openReader(Paper paper) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => PaperReaderPage(project: widget.project, paper: paper),
      ),
    );
    if (mounted) await widget.reload();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final page = widget.page;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        PageHeader(
          title: '文献',
          subtitle: '${page.total} 篇 · 当前显示 ${page.items.length} 篇',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _busy ? null : () => widget.reload(),
              icon: const Icon(Icons.refresh),
            ),
            if (widget.canRun)
              FilledButton.icon(
                onPressed: _busy ? null : _openSearch,
                icon: const Icon(Icons.travel_explore),
                label: const Text('检索文献'),
              ),
          ],
        ),
        if (!page.workerOnline)
          Container(
            margin: const EdgeInsets.only(bottom: 12),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.tertiaryContainer,
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              children: [
                Icon(
                  Icons.schedule_outlined,
                  size: 18,
                  color: theme.colorScheme.onTertiaryContainer,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    '解析工作线程当前离线，上传的 PDF 会排队等待。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onTertiaryContainer,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (_busy) ...[
          LinearProgressIndicator(
            minHeight: 3,
            borderRadius: BorderRadius.circular(999),
          ),
          if (_busyLabel != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                _busyLabel!,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          const SizedBox(height: 12),
        ],
        if (widget.canWrite)
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: _busy ? null : _upload,
                icon: const Icon(Icons.upload_file),
                label: const Text('上传 PDF'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _import(doi: true),
                icon: const Icon(Icons.tag),
                label: const Text('DOI 导入'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _import(doi: false),
                icon: const Icon(Icons.functions),
                label: const Text('arXiv 导入'),
              ),
            ],
          ),
        const SizedBox(height: 16),
        if (page.items.isEmpty)
          EmptyView(
            message: widget.canWrite
                ? '还没有文献。上传 PDF，或检索后按 DOI / arXiv ID 导入。'
                : '这个项目还没有文献。',
            icon: Icons.menu_book_outlined,
          )
        else
          for (final paper in page.items)
            _PaperCard(
              key: ValueKey(paper.id),
              paper: paper,
              canRun: widget.canRun,
              busy: _busy,
              onOpen: () => _openReader(paper),
              onRetryParse: () => _retryParse(paper),
            ),
        if (page.items.length < page.total)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(
              '一次最多显示 200 篇，当前 ${page.items.length} / ${page.total} 篇。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
      ],
    );
  }
}

class _PaperCard extends StatelessWidget {
  const _PaperCard({
    super.key,
    required this.paper,
    required this.canRun,
    required this.busy,
    required this.onOpen,
    required this.onRetryParse,
  });

  final Paper paper;
  final bool canRun;
  final bool busy;
  final VoidCallback onOpen;
  final VoidCallback onRetryParse;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final version = paper.currentVersion;
    final job = paper.parseJob;
    final authors = paper.authors.isEmpty ? '作者未知' : paper.authors.join('，');
    final year = paper.year?.toString() ?? '年份未知';
    final venue = paper.venue.isEmpty ? '期刊/会议未知' : paper.venue;
    final statusLabel = job == null
        ? (version == null ? '无 PDF' : '未解析')
        : jobStatusLabel(job.status);
    final tone = job == null ? BadgeTone.neutral : statusTone(job.status);
    final error = job?.errorMessage ?? job?.errorCode;

    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Card(
        child: InkWell(
          borderRadius: BorderRadius.circular(16),
          onTap: onOpen,
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  paper.title,
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  '$authors · $year · $venue',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                if (paper.doi != null || paper.arxivId != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    [
                      if (paper.doi != null) 'DOI ${paper.doi}',
                      if (paper.arxivId != null) 'arXiv ${paper.arxivId}',
                    ].join(' · '),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
                if (version != null) ...[
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Icon(
                        Icons.description_outlined,
                        size: 16,
                        color: theme.colorScheme.outline,
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text(
                          'v${version.versionNo} · ${version.filename} · '
                          '${formatBytes(version.sizeBytes)}'
                          '${version.pageCount != null ? ' · ${version.pageCount} 页' : ''}',
                          style: theme.textTheme.bodySmall,
                        ),
                      ),
                    ],
                  ),
                ],
                const SizedBox(height: 8),
                Row(
                  children: [
                    StatusBadge(label: statusLabel, tone: tone),
                    if (job?.running == true) ...[
                      const SizedBox(width: 8),
                      const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      ),
                    ],
                    const Spacer(),
                    if (canRun && job?.failed == true && version != null)
                      TextButton.icon(
                        onPressed: busy ? null : onRetryParse,
                        icon: const Icon(Icons.refresh, size: 18),
                        label: const Text('重试解析'),
                      ),
                  ],
                ),
                if (job?.failed == true && error != null) ...[
                  const SizedBox(height: 6),
                  Text(
                    '解析失败：$error',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}
