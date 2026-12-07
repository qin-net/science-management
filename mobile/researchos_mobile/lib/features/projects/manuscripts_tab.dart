import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';
import '../writing/manuscript_detail_page.dart';

const _questionPageSize = 20;

/// Manuscripts are organized by research question. Each row shows the latest
/// saved manuscript for that question, or an explicit "none" state.
class ManuscriptsTab extends StatelessWidget {
  const ManuscriptsTab({
    super.key,
    required this.project,
    required this.canWrite,
  });

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) =>
      _ManuscriptsBody(project: project, canWrite: canWrite);
}

class _QuestionEntry {
  const _QuestionEntry({required this.question, required this.latest});

  final Map<String, dynamic> question;
  final Map<String, dynamic>? latest;
}

class _ManuscriptsBody extends StatefulWidget {
  const _ManuscriptsBody({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_ManuscriptsBody> createState() => _ManuscriptsBodyState();
}

class _ManuscriptsBodyState extends State<_ManuscriptsBody> {
  final List<_QuestionEntry> _entries = [];
  bool _loading = true;
  bool _loadingMore = false;
  bool _hasMore = false;
  int _offset = 0;
  Object? _error;
  bool _started = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    // setState cannot run during didChangeDependencies; start after the frame.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _loadFirst();
    });
  }

  Future<({List<_QuestionEntry> entries, bool hasMore})> _fetch(
    ApiClient api,
    int offset,
  ) async {
    final payload = jsonMap(
      await api.get(
        '/projects/${widget.project.id}/research-questions'
        '?limit=$_questionPageSize&offset=$offset',
      ),
    );
    final items = jsonList(payload['items']).map(jsonMap).toList();
    final entries = await Future.wait(
      items.map((question) async {
        final questionId = textOf(question['id']);
        Map<String, dynamic>? latest;
        if (questionId.isNotEmpty) {
          final listing = jsonMap(
            await api.get(
              '/projects/${widget.project.id}/research-questions/'
              '$questionId/manuscript?offset=0&limit=1',
            ),
          );
          if (listing['latest'] != null) {
            latest = jsonMap(listing['latest']);
          }
        }
        return _QuestionEntry(question: question, latest: latest);
      }),
    );
    return (entries: entries, hasMore: boolOf(payload['has_more']));
  }

  Future<void> _loadFirst() async {
    final api = AppScope.of(context).api;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final result = await _fetch(api, 0);
      if (!mounted) return;
      setState(() {
        _entries
          ..clear()
          ..addAll(result.entries);
        _offset = result.entries.length;
        _hasMore = result.hasMore;
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.of(context).expireSession();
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

  Future<void> _loadMore() async {
    final api = AppScope.of(context).api;
    setState(() => _loadingMore = true);
    try {
      final result = await _fetch(api, _offset);
      if (!mounted) return;
      setState(() {
        _entries.addAll(result.entries);
        _offset += result.entries.length;
        _hasMore = result.hasMore;
        _loadingMore = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.of(context).expireSession();
        return;
      }
      setState(() => _loadingMore = false);
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _loadingMore = false);
      showErrorSnack(context, error);
    }
  }

  Future<void> _openDetail(
    BuildContext context,
    Map<String, dynamic> question,
  ) async {
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) =>
            ManuscriptDetailPage(project: widget.project, question: question),
      ),
    );
    if (mounted) await _loadFirst();
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const LoadingView(label: '正在加载稿件…');
    if (_error != null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: [ErrorView(error: _error!, onRetry: _loadFirst)],
      );
    }
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        PageHeader(
          title: '稿件',
          subtitle: _entries.isEmpty
              ? '按研究问题组织'
              : '共 ${_entries.length} 个研究问题${_hasMore ? '（还有更多）' : ''}',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _loadFirst,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        if (!widget.project.active)
          const Panel(title: '只读', child: Text('项目已归档，稿件内容只读。'))
        else if (!widget.canWrite)
          const Panel(title: '只读', child: Text('你的角色无权修改稿件。')),
        if (_entries.isEmpty)
          const Panel(
            child: EmptyView(
              message: '还没有研究问题。稿件按研究问题组织。',
              icon: Icons.article_outlined,
            ),
          )
        else
          for (final entry in _entries) _questionCard(context, entry),
        if (_hasMore)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Center(
              child: FilledButton.tonal(
                onPressed: _loadingMore ? null : _loadMore,
                child: _loadingMore
                    ? const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Text('加载更多研究问题'),
              ),
            ),
          ),
      ],
    );
  }

  Widget _questionCard(BuildContext context, _QuestionEntry entry) {
    final theme = Theme.of(context);
    final question = entry.question;
    final latest = entry.latest;
    final status = textOf(question['status'], 'open');
    final scope = textOf(question['scope']);
    final versionNo = latest == null ? null : optionalInt(latest['version_no']);
    final createdAt = latest == null ? null : dateOf(latest['created_at']);
    final manuscriptTitle = latest == null
        ? '尚无稿件'
        : textOf(latest['title'], '未命名稿件');

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 16,
          vertical: 10,
        ),
        leading: const CircleAvatar(child: Icon(Icons.article_outlined)),
        title: Text(
          textOf(question['question'], '未命名研究问题'),
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const SizedBox(height: 4),
            Text(
              manuscriptTitle,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 2),
            Text(
              latest == null
                  ? (widget.canWrite ? '打开后可新建稿件' : '暂无稿件')
                  : '第 ${versionNo ?? 1} 版 · ${formatTime(createdAt)}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (scope.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(
                  '范围：${truncate(scope, 80)}',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
          ],
        ),
        trailing: StatusBadge(
          label: status == 'closed' ? '已关闭' : '开放',
          tone: status == 'closed' ? BadgeTone.warning : BadgeTone.success,
        ),
        onTap: () => _openDetail(context, question),
      ),
    );
  }
}
