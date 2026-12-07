import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

const _notesPageSize = 20;

class NotesTab extends StatelessWidget {
  const NotesTab({super.key, required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  Widget build(BuildContext context) {
    return _NotesView(project: project, canWrite: canWrite && project.active);
  }
}

class _NotesView extends StatefulWidget {
  const _NotesView({required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  @override
  State<_NotesView> createState() => _NotesViewState();
}

class _NotesViewState extends State<_NotesView> {
  final _body = TextEditingController();
  final List<NoteItem> _items = [];
  List<Paper> _papers = const [];
  String? _paperFilter;
  String? _createPaperId;
  String _format = 'plain';
  bool _loading = false;
  bool _loadingMore = false;
  bool _papersLoading = false;
  bool _creating = false;
  int _total = 0;
  int _loadToken = 0;
  ApiException? _error;
  ApiException? _papersError;
  ApiException? _createError;

  @override
  void initState() {
    super.initState();
    _loadPapers();
    _load(reset: true);
  }

  @override
  void dispose() {
    _body.dispose();
    super.dispose();
  }

  Future<void> _loadPapers() async {
    final state = AppScope.read(context);
    setState(() {
      _papersLoading = true;
      _papersError = null;
    });
    try {
      final payload = await state.api.get(
        '/projects/${widget.project.id}/papers?limit=200',
      );
      if (!mounted) return;
      setState(() {
        _papers = jsonList(jsonMap(payload)['items'])
            .map((item) => Paper.fromJson(item, projectId: widget.project.id))
            .toList();
        _papersLoading = false;
      });
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (!mounted) return;
      setState(() {
        _papersLoading = false;
        _papersError = error;
      });
    }
  }

  Future<void> _load({required bool reset}) async {
    final token = ++_loadToken;
    setState(() {
      if (reset) {
        _loading = true;
      } else {
        _loadingMore = true;
      }
      _error = null;
    });
    final state = AppScope.read(context);
    final offset = reset ? 0 : _items.length;
    final query = StringBuffer('?limit=$_notesPageSize&offset=$offset');
    if (_paperFilter != null) {
      query.write('&paper_id=${Uri.encodeQueryComponent(_paperFilter!)}');
    }
    try {
      final payload = await state.api.get(
        '/projects/${widget.project.id}/notes$query',
      );
      if (!mounted || token != _loadToken) return;
      final page = jsonMap(payload);
      final parsed = jsonList(page['items']).map(NoteItem.fromJson).toList();
      setState(() {
        if (reset) {
          _items
            ..clear()
            ..addAll(parsed);
        } else {
          final seen = _items.map((note) => note.id).toSet();
          _items.addAll(parsed.where((note) => !seen.contains(note.id)));
        }
        _total = optionalInt(page['total']) ?? _items.length;
        _loading = false;
        _loadingMore = false;
      });
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (!mounted || token != _loadToken) return;
      setState(() {
        _loading = false;
        _loadingMore = false;
        _error = error;
      });
    }
  }

  Future<void> _refresh() async {
    await Future.wait([_load(reset: true), _loadPapers()]);
  }

  void _setPaperFilter(String? value) {
    setState(() {
      _paperFilter = value;
      _createPaperId = value;
      _items.clear();
      _total = 0;
    });
    _load(reset: true);
  }

  Future<void> _create() async {
    final body = _body.text.trim();
    if (body.isEmpty) return;
    final state = AppScope.read(context);
    setState(() {
      _creating = true;
      _createError = null;
    });
    try {
      final payload = <String, dynamic>{'body': body, 'body_format': _format};
      if (_createPaperId != null && _createPaperId!.isNotEmpty) {
        payload['paper_id'] = _createPaperId;
      }
      await state.api.post(
        '/projects/${widget.project.id}/notes',
        body: payload,
      );
      if (!mounted) return;
      _body.clear();
      setState(() {
        _creating = false;
        _format = 'plain';
      });
      await _load(reset: true);
      if (mounted) showSuccessSnack(context, '笔记已添加');
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _creating = false;
          _createError = error;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final filterValue = _paperFilter ?? '';
    final createPaperValue = _createPaperId ?? '';
    final filterIds = _papers.map((paper) => paper.id).toSet();
    final createIds = _papers.map((paper) => paper.id).toSet();
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.all(16),
        children: [
          PageHeader(
            title: '笔记',
            subtitle: _total > 0 ? '共 $_total 条笔记' : '项目笔记与批注',
            actions: [
              IconButton(
                tooltip: '刷新笔记',
                onPressed: () => _load(reset: true),
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          if (widget.project.archived || !widget.canWrite)
            _ReadOnlyBanner(
              archived: widget.project.archived,
              label: widget.project.archived ? '项目已归档，笔记只读。' : '当前角色只能查看笔记。',
            ),
          Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Expanded(
                child: DropdownButtonFormField<String>(
                  isExpanded: true,
                  initialValue: filterValue,
                  decoration: const InputDecoration(
                    labelText: '文献筛选',
                    prefixIcon: Icon(Icons.filter_alt_outlined),
                  ),
                  items: [
                    const DropdownMenuItem(value: '', child: Text('全部笔记')),
                    if (filterValue.isNotEmpty &&
                        !filterIds.contains(filterValue))
                      DropdownMenuItem(
                        value: filterValue,
                        child: const Text('当前筛选文献'),
                      ),
                    for (final paper in _papers)
                      DropdownMenuItem(
                        value: paper.id,
                        child: Text(
                          paper.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: (value) => _setPaperFilter(
                    value == null || value.isEmpty ? null : value,
                  ),
                ),
              ),
              if (_papersLoading) ...[
                const SizedBox(width: 10),
                const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
              ],
            ],
          ),
          if (_papersError != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      '文献筛选不可用：${_papersError!.message}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.error,
                      ),
                    ),
                  ),
                  TextButton(onPressed: _loadPapers, child: const Text('重试')),
                ],
              ),
            ),
          const SizedBox(height: 14),
          if (widget.canWrite)
            Panel(
              title: '添加笔记',
              subtitle: _createPaperId == null ? '项目笔记' : '文献笔记',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  TextField(
                    controller: _body,
                    enabled: !_creating,
                    maxLines: 5,
                    maxLength: 20000,
                    decoration: const InputDecoration(
                      hintText: '写下想法、结论或需要跟进的点…',
                      alignLabelWithHint: true,
                      counterText: '',
                    ),
                  ),
                  const SizedBox(height: 8),
                  DropdownButtonFormField<String>(
                    isExpanded: true,
                    initialValue: createPaperValue,
                    decoration: const InputDecoration(labelText: '关联文献（可选）'),
                    items: [
                      const DropdownMenuItem(value: '', child: Text('不关联文献')),
                      if (createPaperValue.isNotEmpty &&
                          !createIds.contains(createPaperValue))
                        DropdownMenuItem(
                          value: createPaperValue,
                          child: const Text('当前关联文献'),
                        ),
                      for (final paper in _papers)
                        DropdownMenuItem(
                          value: paper.id,
                          child: Text(
                            paper.title,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                    ],
                    onChanged: _creating
                        ? null
                        : (value) => setState(
                            () => _createPaperId =
                                value == null || value.isEmpty ? null : value,
                          ),
                  ),
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Expanded(
                        child: DropdownButtonFormField<String>(
                          isExpanded: true,
                          initialValue: _format,
                          decoration: const InputDecoration(labelText: '格式'),
                          items: const [
                            DropdownMenuItem(
                              value: 'plain',
                              child: Text('纯文本'),
                            ),
                            DropdownMenuItem(
                              value: 'markdown',
                              child: Text('Markdown'),
                            ),
                          ],
                          onChanged: _creating
                              ? null
                              : (value) =>
                                    setState(() => _format = value ?? 'plain'),
                        ),
                      ),
                      const SizedBox(width: 10),
                      FilledButton.icon(
                        onPressed: _creating ? null : _create,
                        icon: _creating
                            ? const SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(Icons.add_comment_outlined),
                        label: const Text('添加'),
                      ),
                    ],
                  ),
                  if (_createError != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 10),
                      child: ErrorView(error: _createError!),
                    ),
                ],
              ),
            ),
          const SizedBox(height: 6),
          if (_loading && _items.isEmpty)
            const LoadingView(label: '加载笔记…')
          else if (_error != null && _items.isEmpty)
            ErrorView(error: _error!, onRetry: () => _load(reset: true))
          else if (_items.isEmpty)
            EmptyView(
              message: _paperFilter == null ? '还没有笔记。' : '这篇文献还没有笔记。',
              icon: Icons.sticky_note_2_outlined,
            )
          else ...[
            for (final note in _items)
              _NoteCard(
                key: ValueKey(note.id),
                note: note,
                canWrite: widget.canWrite,
                projectId: widget.project.id,
                onChanged: () async => _load(reset: true),
              ),
            if (_error != null)
              ErrorView(error: _error!, onRetry: () => _load(reset: true)),
            if (_items.length < _total)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(
                      '已显示 ${_items.length} / $_total 条',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(width: 10),
                    TextButton(
                      onPressed: _loadingMore
                          ? null
                          : () => _load(reset: false),
                      child: Text(_loadingMore ? '加载中…' : '加载更多'),
                    ),
                  ],
                ),
              ),
          ],
        ],
      ),
    );
  }
}

class _ReadOnlyBanner extends StatelessWidget {
  const _ReadOnlyBanner({required this.archived, required this.label});

  final bool archived;
  final String label;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: scheme.tertiaryContainer,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        children: [
          Icon(
            archived ? Icons.archive_outlined : Icons.lock_outline,
            size: 18,
            color: scheme.onTertiaryContainer,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              label,
              style: TextStyle(color: scheme.onTertiaryContainer),
            ),
          ),
        ],
      ),
    );
  }
}

class _NoteCard extends StatefulWidget {
  const _NoteCard({
    super.key,
    required this.note,
    required this.canWrite,
    required this.projectId,
    required this.onChanged,
  });

  final NoteItem note;
  final bool canWrite;
  final String projectId;
  final Future<void> Function() onChanged;

  @override
  State<_NoteCard> createState() => _NoteCardState();
}

class _NoteCardState extends State<_NoteCard> {
  late final TextEditingController _draft;
  bool _editing = false;
  bool _busy = false;
  String _format = 'plain';
  ApiException? _error;

  String get _url => '/projects/${widget.projectId}/notes/${widget.note.id}';

  @override
  void initState() {
    super.initState();
    _draft = TextEditingController();
  }

  @override
  void dispose() {
    _draft.dispose();
    super.dispose();
  }

  void _startEdit() {
    setState(() {
      _draft.text = widget.note.body;
      _format = widget.note.bodyFormat == 'markdown' ? 'markdown' : 'plain';
      _editing = true;
      _error = null;
    });
  }

  Future<void> _save() async {
    if (widget.note.kind != 'annotation' && _draft.text.trim().isEmpty) {
      setState(() {
        _error = const ApiException(
          422,
          'validation_error',
          'the note is empty',
        );
      });
      return;
    }
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api.patch(_url, {
        'expected_version': widget.note.version,
        'body': _draft.text,
        'body_format': _format,
      });
      if (!mounted) return;
      setState(() {
        _editing = false;
        _busy = false;
      });
      await widget.onChanged();
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _busy = false;
          _error = error;
        });
      }
    }
  }

  Future<void> _delete() async {
    final confirmed = await confirmAction(
      context,
      title: '删除笔记',
      message: '删除这条笔记？此操作不可恢复。',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await state.api.delete(_url);
      if (!mounted) return;
      showSuccessSnack(context, '笔记已删除');
      await widget.onChanged();
    } on ApiException catch (error) {
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      if (mounted) {
        setState(() {
          _busy = false;
          _error = error;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final note = widget.note;
    final kindTone = switch (note.kind) {
      'annotation' => BadgeTone.warning,
      'paper' => BadgeTone.info,
      _ => BadgeTone.neutral,
    };
    final bodyEmpty = note.body.trim().isEmpty;
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                StatusBadge(label: _noteKindLabel(note.kind), tone: kindTone),
                if (note.bodyFormat == 'markdown') ...[
                  const SizedBox(width: 6),
                  const StatusBadge(label: 'Markdown', tone: BadgeTone.info),
                ],
                const Spacer(),
                if (_busy)
                  const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              '${note.authorName.isEmpty ? '未知用户' : note.authorName}'
              '${note.version > 1 ? ' · 已编辑' : ''}',
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w600,
              ),
            ),
            Text(
              '创建 ${formatTime(note.createdAt)} · 更新 ${formatTime(note.updatedAt)}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (note.paperId != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Row(
                  children: [
                    Icon(
                      Icons.article_outlined,
                      size: 15,
                      color: theme.colorScheme.outline,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        note.paperTitle ?? '（标题未知）',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodySmall,
                      ),
                    ),
                  ],
                ),
              ),
            const SizedBox(height: 10),
            if (_editing) ...[
              TextField(
                controller: _draft,
                enabled: !_busy,
                maxLines: 6,
                maxLength: 20000,
                decoration: const InputDecoration(
                  hintText: '笔记内容',
                  alignLabelWithHint: true,
                  counterText: '',
                ),
              ),
              const SizedBox(height: 6),
              DropdownButtonFormField<String>(
                isExpanded: true,
                initialValue: _format,
                decoration: const InputDecoration(labelText: '格式'),
                items: const [
                  DropdownMenuItem(value: 'plain', child: Text('纯文本')),
                  DropdownMenuItem(value: 'markdown', child: Text('Markdown')),
                ],
                onChanged: _busy
                    ? null
                    : (value) => setState(() => _format = value ?? 'plain'),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  FilledButton(
                    onPressed: _busy ? null : _save,
                    child: const Text('保存'),
                  ),
                  const SizedBox(width: 8),
                  TextButton(
                    onPressed: _busy
                        ? null
                        : () => setState(() {
                            _editing = false;
                            _error = null;
                          }),
                    child: const Text('取消'),
                  ),
                ],
              ),
            ] else
              SelectableText(
                bodyEmpty ? '（无正文）' : note.body,
                style: theme.textTheme.bodyMedium,
              ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: ErrorView(error: _error!),
              ),
            if (!_editing &&
                widget.canWrite &&
                (note.editable || note.deletable))
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    if (note.editable)
                      TextButton.icon(
                        onPressed: _busy ? null : _startEdit,
                        icon: const Icon(Icons.edit_outlined, size: 18),
                        label: const Text('编辑'),
                      ),
                    if (note.deletable)
                      TextButton.icon(
                        onPressed: _busy ? null : _delete,
                        icon: Icon(
                          Icons.delete_outline,
                          size: 18,
                          color: theme.colorScheme.error,
                        ),
                        label: Text(
                          '删除',
                          style: TextStyle(color: theme.colorScheme.error),
                        ),
                      ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

String _noteKindLabel(String kind) => switch (kind) {
  'project' => '项目笔记',
  'paper' => '文献笔记',
  'annotation' => '批注',
  _ => kind,
};
