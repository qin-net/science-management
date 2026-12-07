import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

const _sourceNames = <String, String>{
  'arxiv': 'arXiv',
  'openalex': 'OpenAlex',
  'crossref': 'Crossref',
};

const _sourceStatusLabels = <String, String>{
  'ok': '正常',
  'timeout': '超时',
  'unavailable': '不可用',
  'rate_limited': '被限流',
  'quota_exhausted': '额度用完',
  'cooling_down': '冷却中',
  'throttled': '本地限速',
  'bad_request': '请求被拒',
  'bad_response': '响应不可用',
  'unauthorized': '未授权',
};

const _rankingNotes = <String, String>{
  'semantic': '按语义相关性排序。原始余弦分数范围为 −1 至 1，被引次数分开呈现。',
  'disabled': '语义模型未配置，已按各来源名次融合。',
  'busy': '语义排序正在处理其他请求，已按各来源名次融合。',
  'unavailable': '语义模型暂不可用，已按各来源名次融合。',
  'budget_exceeded': '语义排序超过预算，已按各来源名次融合。',
  'no_text': '结果缺少标题和摘要，已按各来源名次融合。',
};

const _fieldLabels = <String, String>{
  'title': '标题',
  'authors': '作者',
  'year': '年份',
  'venue': '期刊/会议',
  'doi': 'DOI',
  'arxiv_id': 'arXiv ID',
  'abstract': '摘要',
};

class LiteratureSearchPage extends StatefulWidget {
  const LiteratureSearchPage({
    super.key,
    required this.project,
    required this.canEdit,
    required this.canRun,
  });

  final Project project;
  final bool canEdit;
  final bool canRun;

  @override
  State<LiteratureSearchPage> createState() => _LiteratureSearchPageState();
}

class _LiteratureSearchPageState extends State<LiteratureSearchPage> {
  final _queryController = TextEditingController();
  final _yearFromController = TextEditingController();
  final _yearToController = TextEditingController();
  final Set<String> _sources = {'arxiv', 'openalex', 'crossref'};

  bool _searching = false;
  Map<String, dynamic>? _response;
  ApiException? _error;
  final Map<int, String> _imported = {};
  final Map<int, String> _importErrors = {};
  final Set<int> _importing = {};
  int _generation = 0;

  @override
  void dispose() {
    _queryController.dispose();
    _yearFromController.dispose();
    _yearToController.dispose();
    super.dispose();
  }

  Future<void> _search() async {
    final query = _queryController.text.trim();
    if (query.isEmpty) {
      showErrorSnack(context, '请输入检索关键词');
      return;
    }
    if (_sources.isEmpty) {
      showErrorSnack(context, '请至少选择一个检索来源');
      return;
    }
    final fromText = _yearFromController.text.trim();
    final toText = _yearToController.text.trim();
    final from = fromText.isEmpty ? null : int.tryParse(fromText);
    final to = toText.isEmpty ? null : int.tryParse(toText);
    if ((fromText.isNotEmpty && from == null) ||
        (toText.isNotEmpty && to == null)) {
      showErrorSnack(context, '年份必须是整数');
      return;
    }
    if ((from != null && from < 1500) || (to != null && to < 1500)) {
      showErrorSnack(context, '年份不得早于 1500');
      return;
    }
    if (from != null && to != null && from > to) {
      showErrorSnack(context, '起始年份不能晚于截止年份');
      return;
    }

    final generation = ++_generation;
    setState(() {
      _searching = true;
      _error = null;
      _response = null;
      _imported.clear();
      _importErrors.clear();
      _importing.clear();
    });
    try {
      final body = <String, dynamic>{
        'query': query,
        'sources': _sources.toList(),
      };
      if (from != null) body['year_from'] = from;
      if (to != null) body['year_to'] = to;
      final data = await AppScope.read(context).api.post(
        '/projects/${widget.project.id}/papers/search',
        body: body,
        timeout: const Duration(seconds: 90),
      );
      if (!mounted || generation != _generation) return;
      setState(() => _response = jsonMap(data));
    } on ApiException catch (error) {
      if (!mounted || generation != _generation) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (!mounted || generation != _generation) return;
      setState(
        () => _error = ApiException(0, 'backend_unreachable', error.toString()),
      );
    } finally {
      if (mounted && generation == _generation) {
        setState(() => _searching = false);
      }
    }
  }

  Future<void> _importResult(int index, Map<String, dynamic> result) async {
    if (!widget.canEdit || _importing.contains(index)) return;
    final generation = _generation;
    final doi = optionalText(result['doi']);
    final arxivId = optionalText(result['arxiv_id']);
    if (doi == null && arxivId == null) return;
    setState(() {
      _importing.add(index);
      _importErrors.remove(index);
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.project.id}/papers/import',
          body: doi != null ? {'doi': doi} : {'arxiv_id': arxivId},
        ),
      );
      if (!mounted || generation != _generation) return;
      setState(() => _imported[index] = textOf(data['id']));
      showSuccessSnack(context, '已导入文献');
    } on ApiException catch (error) {
      if (!mounted || generation != _generation) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      if (error.code == 'duplicate_paper') {
        final known = optionalText(error.details['paper_id']);
        if (known != null) {
          setState(() => _imported[index] = known);
          showSuccessSnack(context, '这篇文献已在项目中');
          return;
        }
      }
      setState(() => _importErrors[index] = error.message);
    } catch (error) {
      if (mounted && generation == _generation) {
        setState(() => _importErrors[index] = error.toString());
      }
    } finally {
      if (mounted && generation == _generation) {
        setState(() => _importing.remove(index));
      }
    }
  }

  void _toggleSource(String source, bool selected) {
    setState(() {
      if (selected) {
        _sources.add(source);
      } else {
        _sources.remove(source);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('检索文献')),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
        children: [
          if (!widget.canRun || !widget.canEdit)
            Container(
              margin: const EdgeInsets.only(bottom: 12),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: theme.colorScheme.secondaryContainer,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Text(
                !widget.canRun
                    ? '当前角色没有运行外部检索的权限。'
                    : '当前角色可以检索，但没有导入文献的权限。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSecondaryContainer,
                ),
              ),
            ),
          Panel(
            title: '检索条件',
            subtitle: '向所选来源发起实时检索，所有来源答复后一并显示。',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                TextField(
                  controller: _queryController,
                  enabled: !_searching,
                  maxLength: 300,
                  textInputAction: TextInputAction.search,
                  onSubmitted: (_) => _search(),
                  decoration: const InputDecoration(
                    labelText: '关键词',
                    hintText: '例如 graph neural network retrieval',
                  ),
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _yearFromController,
                        enabled: !_searching,
                        keyboardType: TextInputType.number,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        decoration: const InputDecoration(
                          labelText: '起始年份',
                          hintText: '可选',
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: TextField(
                        controller: _yearToController,
                        enabled: !_searching,
                        keyboardType: TextInputType.number,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        decoration: const InputDecoration(
                          labelText: '截止年份',
                          hintText: '可选',
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Text(
                  '检索来源',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 6),
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  children: [
                    for (final source in _sourceNames.keys)
                      FilterChip(
                        label: Text(_sourceNames[source]!),
                        selected: _sources.contains(source),
                        onSelected: _searching
                            ? null
                            : (selected) => _toggleSource(source, selected),
                      ),
                  ],
                ),
                const SizedBox(height: 14),
                FilledButton.icon(
                  onPressed: _searching || !widget.canRun ? null : _search,
                  icon: const Icon(Icons.search),
                  label: Text(_searching ? '检索中…' : '检索'),
                ),
              ],
            ),
          ),
          if (_searching) ...[
            const SizedBox(height: 12),
            const LinearProgressIndicator(minHeight: 3),
            const SizedBox(height: 6),
            Text(
              '正在向 ${_sources.map((name) => _sourceNames[name] ?? name).join('、')} 发起检索…',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 12),
            ErrorView(error: _error!, onRetry: _search),
          ],
          if (_response != null) ...[
            const SizedBox(height: 12),
            ..._buildResponse(context, _response!),
          ],
        ],
      ),
    );
  }

  List<Widget> _buildResponse(
    BuildContext context,
    Map<String, dynamic> response,
  ) {
    final theme = Theme.of(context);
    final results = jsonList(response['results']);
    final sources = jsonMap(response['sources']);
    final outcome = textOf(response['outcome']);
    final rankingStatus = textOf(response['ranking_status']);
    final ranking = textOf(response['ranking']);

    return [
      Panel(
        title: '来源状态',
        child: sources.isEmpty
            ? const EmptyView(message: '服务端没有返回来源状态。')
            : Column(
                children: [
                  for (final entry in sources.entries)
                    _SourceStatusRow(
                      name: entry.key,
                      report: jsonMap(entry.value),
                    ),
                ],
              ),
      ),
      const SizedBox(height: 12),
      if (outcome == 'all_failed')
        _Banner(
          title: '所有来源都没有返回结果',
          detail: '这不代表没有相关文献。原因见上方各来源状态。',
          icon: Icons.cloud_off_outlined,
        )
      else if (outcome == 'no_match')
        const EmptyView(message: '没有找到匹配的文献。', icon: Icons.search_off_outlined)
      else if (outcome == 'partial' && results.isEmpty)
        const _Banner(
          title: '正常的来源没有命中，其余来源失败',
          detail: '可能漏掉失败来源里的文献。',
          icon: Icons.warning_amber_outlined,
        ),
      if (results.isNotEmpty) ...[
        const SizedBox(height: 12),
        Text(
          '共 ${results.length} 条结果',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        if (_rankingNotes[rankingStatus] != null)
          Padding(
            padding: const EdgeInsets.only(top: 4, bottom: 8),
            child: Text(
              '${ranking == 'bge_m3_cosine' ? 'BGE-M3 · ' : ''}'
              '${_rankingNotes[rankingStatus]}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        for (var index = 0; index < results.length; index++)
          _SearchResultCard(
            key: ValueKey('result-$index'),
            result: jsonMap(results[index]),
            canEdit: widget.canEdit,
            importedId: _imported[index],
            importing: _importing.contains(index),
            error: _importErrors[index],
            onImport: () => _importResult(index, jsonMap(results[index])),
          ),
      ],
    ];
  }
}

class _SourceStatusRow extends StatelessWidget {
  const _SourceStatusRow({required this.name, required this.report});

  final String name;
  final Map<String, dynamic> report;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = textOf(report['status'], 'unavailable');
    final ok = status == 'ok';
    final count = optionalInt(report['count']) ?? 0;
    final total = optionalInt(report['total']);
    final cached = boolOf(report['cached']);
    final duration = optionalInt(report['duration_ms']);
    final message = optionalText(report['message']);
    final quota = jsonMap(report['quota']);
    final hint = ok
        ? '返回 $count 条${total != null ? '，来源共报告 $total 条' : ''}'
              '${cached ? '（缓存）' : ''}'
        : (message ?? _sourceStatusLabels[status] ?? status);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label:
                    '${_sourceNames[name] ?? name}：${_sourceStatusLabels[status] ?? status}',
                tone: ok ? BadgeTone.success : BadgeTone.danger,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  hint,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
              if (duration != null)
                Text(
                  '$duration ms',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
            ],
          ),
          if (name == 'openalex' && boolOf(quota['shared']))
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(
                '未配置 OpenAlex key，与同一出口 IP 的所有请求共用每日额度。',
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

class _SearchResultCard extends StatelessWidget {
  const _SearchResultCard({
    super.key,
    required this.result,
    required this.canEdit,
    required this.importedId,
    required this.importing,
    required this.error,
    required this.onImport,
  });

  final Map<String, dynamic> result;
  final bool canEdit;
  final String? importedId;
  final bool importing;
  final String? error;
  final VoidCallback onImport;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final title = textOf(result['title'], '（标题未知）');
    final authors = jsonList(
      result['authors'],
    ).map((item) => item.toString()).toList();
    final year = optionalInt(result['year']);
    final venue = optionalText(result['venue']);
    final doi = optionalText(result['doi']);
    final arxivId = optionalText(result['arxiv_id']);
    final abstract = optionalText(result['abstract']);
    final inProject = importedId ?? optionalText(result['in_project']);
    final sourceNames = jsonList(
      result['sources'],
    ).map((item) => _sourceNames[item.toString()] ?? item.toString()).join('、');
    final relevance = result['relevance'] is num
        ? (result['relevance'] as num).toDouble()
        : null;
    final citations = jsonMap(result['citations']);
    final missing = jsonList(result['missing']);
    final identifiable = doi != null || arxivId != null;

    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                '${authors.isEmpty ? '作者未知' : authors.join('，')} · '
                '${year ?? '年份未知'} · ${venue ?? '期刊/会议未知'}',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              if (sourceNames.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '来源：$sourceNames'
                    '${doi != null ? ' · DOI $doi' : ''}'
                    '${arxivId != null ? ' · arXiv $arxivId' : ''}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (relevance != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '语义相关性 ${relevance.toStringAsFixed(3)}',
                    style: theme.textTheme.bodySmall,
                  ),
                ),
              if (citations.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '被引（各来源口径不同，不相加）：'
                    '${citations.entries.map((entry) => '${_sourceNames[entry.key] ?? entry.key} ${entry.value}').join('，')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (missing.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '未知：${missing.map((field) => _fieldLabels[field.toString()] ?? field.toString()).join('、')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (abstract != null) ...[
                const SizedBox(height: 6),
                ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  childrenPadding: EdgeInsets.zero,
                  expandedCrossAxisAlignment: CrossAxisAlignment.start,
                  title: Text('摘要', style: theme.textTheme.bodySmall),
                  children: [
                    SelectableText(abstract, style: theme.textTheme.bodySmall),
                    const SizedBox(height: 6),
                  ],
                ),
              ],
              const SizedBox(height: 8),
              Row(
                children: [
                  if (inProject != null)
                    const StatusBadge(label: '已在项目中', tone: BadgeTone.success)
                  else if (canEdit)
                    FilledButton.tonal(
                      onPressed: identifiable && !importing ? onImport : null,
                      child: Text(
                        importing
                            ? '导入中…'
                            : (identifiable ? '导入' : '缺少 DOI / arXiv ID'),
                      ),
                    )
                  else
                    const StatusBadge(label: '只读', tone: BadgeTone.neutral),
                ],
              ),
              if (error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text(
                    error!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.error,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Banner extends StatelessWidget {
  const _Banner({
    required this.title,
    required this.detail,
    required this.icon,
  });

  final String title;
  final String detail;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer.withValues(alpha: 0.55),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: theme.colorScheme.onErrorContainer),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                    color: theme.colorScheme.onErrorContainer,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  detail,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onErrorContainer,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
