import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../../core/api.dart';
import '../../../core/format.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

// The source catalogue mirrors backend researchos/literature/types.py. Keep every label and
// status key identical to what the server sends; nothing is invented when a source is absent
// from the response.
const Map<String, String> _sourceNames = {
  'arxiv': 'arXiv',
  'openalex': 'OpenAlex',
  'crossref': 'Crossref',
  'pubmed': 'PubMed',
  'dblp': 'DBLP',
  'semantic_scholar': 'Semantic Scholar',
  'ieee': 'IEEE Xplore',
  'acm': 'ACM Digital Library',
  'github': 'GitHub 代码',
  'zenodo': 'Zenodo 数据集',
  'conference': '会议论文',
};

const List<String> _sourceOptions = [
  'arxiv',
  'openalex',
  'crossref',
  'pubmed',
  'dblp',
  'semantic_scholar',
  'ieee',
  'acm',
  'github',
  'zenodo',
  'conference',
];

const Set<String> _defaultSources = {'arxiv', 'openalex', 'crossref'};
const Set<String> _noYearSources = {'dblp', 'github', 'zenodo'};

const Map<String, String> _sourceStatusLabels = {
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

const Map<String, String> _rankingNotes = {
  'semantic': '按语义相关性排序。原始余弦分数范围为 −1 至 1，被引次数分开呈现。',
  'disabled': '语义模型未配置，已按各来源名次融合。',
  'busy': '语义排序正在处理其他请求，已按各来源名次融合。',
  'unavailable': '语义模型暂不可用，已按各来源名次融合。',
  'budget_exceeded': '语义排序超过预算，已按各来源名次融合。',
  'no_text': '结果缺少标题和摘要，已按各来源名次融合。',
};

const Map<String, String> _fieldLabels = {
  'title': '标题',
  'authors': '作者',
  'year': '年份',
  'venue': '期刊/会议',
  'doi': 'DOI',
  'arxiv_id': 'arXiv ID',
  'abstract': '摘要',
};

const Map<String, String> _multiRoundModeLabels = {
  'model': '模型展开子查询',
  'keyword_fallback': '关键词回退',
};

const Map<String, String> _multiRoundStopLabels = {
  'max_rounds': '已达到最大轮数',
  'no_new_results': '最后一轮没有新增文献',
  'model_fallback': '模型不可用，已使用关键词回退',
};

const Map<String, String> _doiStatusLabels = {
  'missing': 'DOI 未提供',
  'unverified': 'DOI 未核验',
  'invalid_format': 'DOI 格式无效',
};

const Map<String, String> _confidenceLabels = {
  'high': '高',
  'medium': '中',
  'low': '低',
};

const Map<String, String> _unmatchedReasonLabels = {
  'no_matching_reference': '没有对应的参考文献条目',
  'partial_numbers': '部分编号没有对应的条目',
  'ambiguous': '同年同姓的条目不止一个，无法唯一匹配',
};

const Map<String, String> _unavailableReasonLabels = {
  'no_file': '没有 PDF',
  'not_parsed': '尚未解析',
  'no_text': '没有解析出文本',
  'context_budget': '超出上下文预算',
};

const Map<String, String> _surveyEmptyReasons = {
  'no_papers': '还没有选择文献。请至少选择一篇已解析的文献。',
  'no_parsed_papers': '所选文献都还没有解析文本，暂时不能生成综述。',
  'no_text': '所选文献没有解析出可用文本，暂时不能生成综述。',
};

const List<String> _citationSources = ['openalex', 'crossref', 'semantic_scholar'];

String _sourceLabel(dynamic name) {
  final key = '$name';
  return _sourceNames[key] ?? key;
}

bool _hasIdentifier(Map<String, dynamic> result) =>
    optionalText(result['doi']) != null || optionalText(result['arxiv_id']) != null;

bool _isReadablePaper(Paper paper) =>
    paper.currentVersion?.raw['current_parse_job_id'] != null;

String? _safeHttpUrl(dynamic value) {
  final text = optionalText(value);
  if (text == null) return null;
  final uri = Uri.tryParse(text);
  if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) return null;
  return uri.toString();
}

String _authorsText(List<dynamic> value, {String fallback = '作者未知'}) {
  final authors = value.map((item) => item.toString().trim()).where((item) => item.isNotEmpty);
  final text = authors.join('，');
  return text.isEmpty ? fallback : text;
}

int _citationCeiling() => DateTime.now().year + 1;

Future<String> _importPaperByIdentifier(
  BuildContext context,
  String projectId,
  Map<String, dynamic> result,
) async {
  final doi = optionalText(result['doi']);
  final arxivId = optionalText(result['arxiv_id']);
  if (doi == null && arxivId == null) {
    throw const ApiException(0, 'missing_identifier', '没有 DOI 或 arXiv ID，无法按标识导入');
  }
  final api = AppScope.read(context).api;
  try {
    final data = jsonMap(
      await api.post(
        '/projects/$projectId/papers/import',
        body: doi != null ? {'doi': doi} : {'arxiv_id': arxivId},
      ),
    );
    return moduleText(data['id']);
  } on ApiException catch (error) {
    if (error.code == 'duplicate_paper') {
      final known = optionalText(error.details['paper_id']);
      if (known != null) return known;
    }
    rethrow;
  }
}

class _PapersData {
  const _PapersData({required this.items, required this.total});

  final List<Paper> items;
  final int total;
}

class LiteratureSearchModulesPage extends StatefulWidget {
  const LiteratureSearchModulesPage({
    super.key,
    required this.project,
    required this.workspace,
    required this.canWrite,
  });

  final Project project;
  final Workspace workspace;
  final bool canWrite;

  @override
  State<LiteratureSearchModulesPage> createState() =>
      _LiteratureSearchModulesPageState();
}

class _LiteratureSearchModulesPageState extends State<LiteratureSearchModulesPage> {
  List<Paper> _papers = const [];
  int _total = 0;
  bool _loading = true;
  ApiException? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _initialLoad();
    });
  }

  Future<_PapersData> _fetchPapers() async {
    final api = AppScope.read(context).api;
    final data = jsonMap(
      await api.get('/projects/${widget.project.id}/papers?limit=200'),
    );
    return _PapersData(
      items: jsonList(data['items']).map((item) => Paper.fromJson(item)).toList(),
      total: optionalInt(data['total']) ?? 0,
    );
  }

  Future<void> _initialLoad() async {
    if (mounted) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final data = await _fetchPapers();
      if (!mounted) return;
      setState(() {
        _papers = data.items;
        _total = data.total;
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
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
        _error = ApiException(0, 'backend_unreachable', error.toString());
      });
    }
  }

  /// Refreshes the paper list without replacing the tab tree, so an import does not reset
  /// the open tab or discard search results.
  Future<void> _refresh() async {
    try {
      final data = await _fetchPapers();
      if (!mounted) return;
      setState(() {
        _papers = data.items;
        _total = data.total;
        _error = null;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (mounted) showErrorSnack(context, error);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading && _papers.isEmpty) {
      return Scaffold(
        appBar: AppBar(title: const Text('检索 · 综述 · 引用')),
        body: const LoadingView(label: '正在加载项目文献…'),
      );
    }
    if (_error != null && _papers.isEmpty) {
      return Scaffold(
        appBar: AppBar(title: const Text('检索 · 综述 · 引用')),
        body: Padding(
          padding: const EdgeInsets.all(16),
          child: ErrorView(error: _error!, onRetry: _initialLoad),
        ),
      );
    }
    final active = widget.project.active;
    final canWrite = widget.canWrite && active;
    final canRun = widget.workspace.canRun && active;
    final archived = !active;
    final subtitle = _papers.length < _total
        ? '${widget.project.name} · 显示 ${_papers.length} / $_total 篇文献'
        : '${widget.project.name} · ${_papers.length} 篇文献';
    return ModuleGroupScaffold(
      title: '检索 · 综述 · 引用',
      subtitle: subtitle,
      actions: [
        IconButton(
          tooltip: '刷新',
          onPressed: _refresh,
          icon: const Icon(Icons.refresh),
        ),
      ],
      tabs: [
        ModuleTab(
          label: '检索',
          child: _SearchTab(
            projectId: widget.project.id,
            canWrite: canWrite,
            canRun: canRun,
            archived: archived,
            onPapersChanged: _refresh,
          ),
        ),
        ModuleTab(
          label: '多轮检索',
          child: _MultiRoundTab(
            projectId: widget.project.id,
            canWrite: canWrite,
            canRun: canRun,
            archived: archived,
            onPapersChanged: _refresh,
          ),
        ),
        ModuleTab(
          label: '自动综述',
          child: _SurveyTab(
            projectId: widget.project.id,
            papers: _papers,
            canRun: canRun,
            archived: archived,
          ),
        ),
        ModuleTab(
          label: '批量总结',
          child: _MultiSummaryTab(
            projectId: widget.project.id,
            papers: _papers,
            canWrite: canWrite,
            canRun: canRun,
            archived: archived,
          ),
        ),
        ModuleTab(
          label: '引用导出',
          child: _ExportTab(projectId: widget.project.id, papers: _papers),
        ),
        ModuleTab(
          label: '参考文献',
          child: _ReferencesTab(projectId: widget.project.id, papers: _papers),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Search (LiteratureSearch + embedded SearchPlans)
// ---------------------------------------------------------------------------------------------

class _SearchTab extends StatefulWidget {
  const _SearchTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
    required this.archived,
    required this.onPapersChanged,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;
  final bool archived;
  final Future<void> Function() onPapersChanged;

  @override
  State<_SearchTab> createState() => _SearchTabState();
}

class _SearchTabState extends State<_SearchTab> with AutomaticKeepAliveClientMixin {
  final _queryController = TextEditingController();
  final _yearFromController = TextEditingController();
  final _yearToController = TextEditingController();
  final _minCitationsController = TextEditingController();

  final Set<String> _sources = {..._defaultSources};
  bool _searching = false;
  bool _remoteSemantic = false;
  Map<String, dynamic>? _response;
  ApiException? _error;
  final Map<int, String> _imported = {};
  final Map<int, String> _importErrors = {};
  final Set<int> _importing = {};
  int _generation = 0;

  bool _filterAbstract = false;
  bool _filterDoi = false;
  String _citationSource = '';

  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    _queryController.dispose();
    _yearFromController.dispose();
    _yearToController.dispose();
    _minCitationsController.dispose();
    super.dispose();
  }

  bool get _usesSemanticScholar => _sources.contains('semantic_scholar');

  void _toggleSource(String source, bool selected) {
    setState(() {
      if (selected) {
        _sources.add(source);
      } else {
        _sources.remove(source);
      }
    });
  }

  bool _noYearWithYears(int? from, int? to) =>
      _sources.any(_noYearSources.contains) && (from != null || to != null);

  Future<void> _submit() async {
    final query = _queryController.text.trim();
    int? from;
    int? to;
    final fromText = _yearFromController.text.trim();
    final toText = _yearToController.text.trim();
    if (fromText.isNotEmpty) {
      from = int.tryParse(fromText);
      if (from == null) {
        showErrorSnack(context, '起始年份必须是整数');
        return;
      }
    }
    if (toText.isNotEmpty) {
      to = int.tryParse(toText);
      if (to == null) {
        showErrorSnack(context, '截止年份必须是整数');
        return;
      }
    }
    await _runSearch(
      query,
      from,
      to,
      useRemote: _remoteSemantic && !_usesSemanticScholar,
    );
  }

  Future<void> _searchFor(String words, int? from, int? to) async {
    _queryController.text = words;
    _yearFromController.text = from?.toString() ?? '';
    _yearToController.text = to?.toString() ?? '';
    setState(() {});
    await _runSearch(words, from, to);
  }

  Future<void> _runSearch(
    String rawQuery,
    int? from,
    int? to, {
    bool useRemote = false,
  }) async {
    final query = rawQuery.trim();
    if (query.isEmpty) {
      showErrorSnack(context, '请输入检索关键词');
      return;
    }
    if (query.length > 300) {
      showErrorSnack(context, '检索关键词不能超过 300 个字符');
      return;
    }
    if (_sources.isEmpty) {
      showErrorSnack(context, '请至少选择一个检索来源');
      return;
    }
    final ceiling = _citationCeiling();
    if (from != null && (from < 1500 || from > ceiling)) {
      showErrorSnack(context, '起始年份必须在 1500 – $ceiling 之间');
      return;
    }
    if (to != null && (to < 1500 || to > ceiling)) {
      showErrorSnack(context, '截止年份必须在 1500 – $ceiling 之间');
      return;
    }
    if (from != null && to != null && from > to) {
      showErrorSnack(context, '起始年份不能晚于截止年份');
      return;
    }
    if (_noYearWithYears(from, to)) {
      showErrorSnack(context, 'DBLP、GitHub 和 Zenodo 不支持年份范围，请清除年份或取消选择这些来源');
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
      _filterAbstract = false;
      _filterDoi = false;
      _citationSource = '';
      _minCitationsController.clear();
      _remoteSemantic = false;
    });
    try {
      final body = <String, dynamic>{
        'query': query,
        'sources': _sources.toList(),
      };
      if (from != null) body['year_from'] = from;
      if (to != null) body['year_to'] = to;
      if (useRemote) body['remote_semantic'] = true;
      final data = await AppScope.read(context).api.post(
        '/projects/${widget.projectId}/papers/search',
        body: body,
        timeout: const Duration(seconds: 120),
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
    if (!widget.canWrite || _importing.contains(index)) return;
    final generation = _generation;
    setState(() {
      _importing.add(index);
      _importErrors.remove(index);
    });
    try {
      final id = await _importPaperByIdentifier(context, widget.projectId, result);
      if (!mounted || generation != _generation) return;
      setState(() => _imported[index] = id);
      showSuccessSnack(context, '已导入文献');
      await widget.onPapersChanged();
    } on ApiException catch (error) {
      if (!mounted || generation != _generation) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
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

  Future<void> _importById(int index, Map<String, dynamic> result) =>
      _importResult(index, result);

  List<MapEntry<int, Map<String, dynamic>>> _matchingResults(
    List<Map<String, dynamic>> results,
  ) {
    final matching = <MapEntry<int, Map<String, dynamic>>>[];
    final minText = _minCitationsController.text.trim();
    final min = minText.isEmpty ? 0 : (int.tryParse(minText) ?? 0);
    for (var index = 0; index < results.length; index++) {
      final result = results[index];
      if (_filterAbstract && optionalText(result['abstract']) == null) continue;
      if (_filterDoi && optionalText(result['doi']) == null) continue;
      if (_citationSource.isNotEmpty) {
        final count = optionalInt(jsonMap(result['citations'])[_citationSource]);
        if (count == null || count < (min < 0 ? 0 : min)) continue;
      }
      matching.add(MapEntry(index, result));
    }
    return matching;
  }

  void _clearFilters() {
    setState(() {
      _filterAbstract = false;
      _filterDoi = false;
      _citationSource = '';
      _minCitationsController.clear();
    });
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final fromValue = int.tryParse(_yearFromController.text.trim());
    final toValue = int.tryParse(_yearToController.text.trim());
    final noYearHasYears = _noYearWithYears(fromValue, toValue);

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        if (widget.archived)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '项目已归档：检索记录只读，检索与导入已禁用。'),
          )
        else if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色没有运行外部检索的权限，无法发起检索。'),
          ),
        Panel(
          title: '检索文献',
          subtitle: '向所选来源发起实时检索，所有来源答复后一并显示。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _queryController,
                enabled: !_searching,
                maxLength: 300,
                textInputAction: TextInputAction.search,
                onSubmitted: (_) => _submit(),
                decoration: const InputDecoration(
                  labelText: '关键词',
                  hintText: '例如 graph neural network retrieval',
                ),
              ),
              const SizedBox(height: 4),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _yearFromController,
                      enabled: !_searching,
                      keyboardType: TextInputType.number,
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      onChanged: (_) => setState(() {}),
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
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      onChanged: (_) => setState(() {}),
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
                  for (final source in _sourceOptions)
                    FilterChip(
                      label: Text(_sourceNames[source] ?? source),
                      selected: _sources.contains(source),
                      onSelected: _searching
                          ? null
                          : (selected) => _toggleSource(source, selected),
                    ),
                ],
              ),
              if (_sources.any(_noYearSources.contains))
                _HintText(
                  'DBLP、GitHub 和 Zenodo 不支持年份范围。检索前请清除年份或取消选择这些来源。',
                ),
              if (_sources.contains('github'))
                _HintText('GitHub 只检索公开仓库元数据，不抓取代码页面；默认不携带令牌。'),
              if (_sources.contains('zenodo'))
                _HintText('Zenodo 数据集来自其 REST API，只返回题录与链接，不下载数据文件。'),
              if (_sources.contains('acm'))
                _HintText('ACM 记录来自 Crossref 的 10.1145 元数据，不抓取 ACM 页面。'),
              const SizedBox(height: 8),
              Row(
                children: [
                  Checkbox(
                    value: _remoteSemantic && !_usesSemanticScholar,
                    onChanged: _searching || _usesSemanticScholar
                        ? null
                        : (value) =>
                              setState(() => _remoteSemantic = value ?? false),
                  ),
                  Expanded(
                    child: Text(
                      _usesSemanticScholar
                          ? '选用 Semantic Scholar 时，在本服务内完成排序。'
                          : '使用远端 BGE-M3 重排本次结果（发送检索词和公开文献的题名、摘要）。',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _searching ||
                          !widget.canRun ||
                          _sources.isEmpty ||
                          noYearHasYears
                      ? null
                      : _submit,
                  icon: const Icon(Icons.search),
                  label: Text(_searching ? '检索中…' : '检索'),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        _SearchPlansSection(
          projectId: widget.projectId,
          canWrite: widget.canWrite,
          canRun: widget.canRun,
          archived: widget.archived,
          searchBusy: _searching,
          onSearch: _searchFor,
        ),
        if (_searching) ...[
          const SizedBox(height: 12),
          const LinearProgressIndicator(minHeight: 3),
          const SizedBox(height: 6),
          Text(
            '正在向 ${_sources.map(_sourceLabel).join('、')} 发起检索，所有来源答复后一并显示。',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _error!, onRetry: _submit),
        ],
        if (_response != null) ...[
          const SizedBox(height: 12),
          ..._buildResponse(context, _response!),
        ],
      ],
    );
  }

  List<Widget> _buildResponse(
    BuildContext context,
    Map<String, dynamic> response,
  ) {
    final theme = Theme.of(context);
    final results = jsonList(response['results']).map(jsonMap).toList();
    final sources = jsonMap(response['sources']);
    final outcome = moduleText(response['outcome']);
    final rankingStatus = moduleText(response['ranking_status']);
    final ranking = moduleText(response['ranking']);
    final matching = _matchingResults(results);
    final fetched = <DateTime>[];
    for (final report in sources.values) {
      final time = dateOf(jsonMap(report)['fetched_at']);
      if (time != null) fetched.add(time);
    }
    fetched.sort();

    return [
      Panel(
        title: '来源状态',
        child: sources.isEmpty
            ? const EmptyView(message: '服务端没有返回来源状态。')
            : Column(
                children: [
                  for (final entry in sources.entries)
                    _SourceStatusRow(name: entry.key, report: jsonMap(entry.value)),
                ],
              ),
      ),
      const SizedBox(height: 12),
      if (outcome == 'all_failed')
        const _NoticeCard(
          title: '所有来源都没有返回结果',
          detail: '这不代表没有相关文献。原因见上方各来源状态。',
          icon: Icons.cloud_off_outlined,
          error: true,
        )
      else if (outcome == 'no_match')
        const EmptyView(message: '没有找到匹配的文献。', icon: Icons.search_off_outlined)
      else if (outcome == 'partial' && results.isEmpty)
        const _NoticeCard(
          title: '正常的来源没有命中，其余来源失败',
          detail: '可能漏掉失败来源里的文献。',
          icon: Icons.warning_amber_outlined,
        ),
      if (results.isNotEmpty) ...[
        const SizedBox(height: 12),
        Text(
          '共 ${results.length} 条结果',
          style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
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
        Panel(
          title: '筛选本次结果',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Wrap(
                spacing: 12,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Checkbox(
                        value: _filterAbstract,
                        onChanged: (value) =>
                            setState(() => _filterAbstract = value ?? false),
                      ),
                      const Text('有摘要'),
                    ],
                  ),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Checkbox(
                        value: _filterDoi,
                        onChanged: (value) =>
                            setState(() => _filterDoi = value ?? false),
                      ),
                      const Text('有 DOI'),
                    ],
                  ),
                  SizedBox(
                    width: 190,
                    child: InputDecorator(
                      decoration: const InputDecoration(
                        labelText: '被引计数来源',
                        border: OutlineInputBorder(),
                      ),
                      child: DropdownButtonHideUnderline(
                        child: DropdownButton<String>(
                          isExpanded: true,
                          value: _citationSource,
                          onChanged: (value) =>
                              setState(() => _citationSource = value ?? ''),
                          items: [
                            const DropdownMenuItem(value: '', child: Text('不限')),
                            for (final source in _citationSources)
                              DropdownMenuItem(
                                value: source,
                                child: Text(_sourceLabel(source)),
                              ),
                          ],
                        ),
                      ),
                    ),
                  ),
                  if (_citationSource.isNotEmpty)
                    SizedBox(
                      width: 130,
                      child: TextField(
                        controller: _minCitationsController,
                        keyboardType: TextInputType.number,
                        inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                        onChanged: (_) => setState(() {}),
                        decoration: const InputDecoration(
                          labelText: '最低被引',
                          border: OutlineInputBorder(),
                        ),
                      ),
                    ),
                  TextButton(
                    onPressed: _clearFilters,
                    child: const Text('清除筛选'),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                '显示 ${matching.length} / ${results.length} 条',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 8),
        if (matching.isEmpty)
          const EmptyView(message: '本次结果中没有同时符合这些条件的文献。')
        else
          for (final entry in matching)
            _ResultCard(
              key: ValueKey('search-result-${entry.key}'),
              result: entry.value,
              canWrite: widget.canWrite,
              importing: _importing.contains(entry.key),
              importedId: _imported[entry.key],
              error: _importErrors[entry.key],
              onImport: () => _importById(entry.key, entry.value),
            ),
      ],
      if (fetched.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Text(
            '最早的取数时间：${formatTime(fetched.first)}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ),
    ];
  }
}

class _SearchPlansSection extends StatefulWidget {
  const _SearchPlansSection({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
    required this.archived,
    required this.searchBusy,
    required this.onSearch,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;
  final bool archived;
  final bool searchBusy;
  final Future<void> Function(String words, int? from, int? to) onSearch;

  @override
  State<_SearchPlansSection> createState() => _SearchPlansSectionState();
}

class _SearchPlansSectionState extends State<_SearchPlansSection>
    with AutomaticKeepAliveClientMixin {
  final _controller = TextEditingController();
  bool _planning = false;
  Object? _error;
  Map<String, dynamic>? _shown;
  int _droppedKeywords = 0;
  int _droppedFields = 0;
  List<Map<String, dynamic>> _items = const [];
  bool _historyLoading = true;
  Object? _historyError;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    _loadHistory();
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  Future<void> _loadHistory() async {
    if (mounted) setState(() => _historyLoading = true);
    try {
      final data = jsonMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.projectId}/search-plans',
        ),
      );
      if (!mounted) return;
      setState(() {
        _items = jsonList(data['items']).map(jsonMap).toList();
        _historyError = null;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _historyError = error);
    } catch (error) {
      if (!mounted) return;
      setState(() => _historyError = error);
    } finally {
      if (mounted) setState(() => _historyLoading = false);
    }
  }

  Future<void> _createPlan() async {
    final query = _controller.text.trim();
    if (query.isEmpty) {
      setState(() => _error = '请输入检索描述');
      return;
    }
    if (query.length > 500) {
      setState(() => _error = '检索描述不能超过 500 个字符');
      return;
    }
    setState(() {
      _planning = true;
      _error = null;
      _shown = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.projectId}/search-plans',
          body: {'query': query},
          timeout: const Duration(seconds: 120),
        ),
      );
      if (!mounted) return;
      setState(() {
        _shown = jsonMap(data['plan']);
        _droppedKeywords = moduleInt(data['dropped_keywords']);
        _droppedFields = moduleInt(data['dropped_fields']);
      });
      await _loadHistory();
      if (mounted) showSuccessSnack(context, '已解析检索计划');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _planning = false);
    }
  }

  Future<void> _deletePlan(Map<String, dynamic> item) async {
    if (!widget.canWrite || widget.archived) return;
    final confirmed = await confirmAction(
      context,
      title: '删除检索计划',
      message: '删除这条检索计划？',
      confirmLabel: '删除',
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    try {
      await AppScope.read(context).api.delete(
        '/projects/${widget.projectId}/search-plans/${moduleText(item['id'])}',
      );
      if (!mounted) return;
      if (_shown != null && moduleText(_shown!['id']) == moduleText(item['id'])) {
        setState(() => _shown = null);
      }
      await _loadHistory();
      if (mounted) showSuccessSnack(context, '已删除检索计划');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) setState(() => _error = error);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      childrenPadding: const EdgeInsets.only(top: 4),
      expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
      title: const Text('用一句话描述要找的文献（AI 解析）'),
      subtitle: const Text('模型把描述解析成主题、领域、年份和中英文关键词。'),
      children: [
        const _HintText(
          '描述会发给配置的模型服务，由模型解析；描述与解析结果保存在本项目的检索记录里，项目成员都能看到。',
        ),
        if (widget.canWrite && widget.canRun && !widget.archived)
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _controller,
                enabled: !_planning,
                maxLength: 500,
                maxLines: 2,
                decoration: const InputDecoration(
                  labelText: '检索描述',
                  hintText: '如：近五年用在手机上的轻量级叶片病害识别',
                ),
              ),
              const SizedBox(height: 4),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.tonal(
                  onPressed: _planning ? null : _createPlan,
                  child: Text(_planning ? '解析中…' : '解析'),
                ),
              ),
            ],
          )
        else if (widget.archived)
          const _HintText('项目已归档：不能新建或删除检索计划。')
        else if (!widget.canWrite)
          const _HintText('当前角色没有编辑权限，不能新建检索计划。')
        else
          const _HintText('当前角色没有运行模型的权限，不能解析检索描述。'),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: ErrorView(error: _error!),
          ),
        if (_historyError != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                ErrorView(error: _historyError!),
                const _HintText('检索记录加载失败；新解析仍可使用。'),
              ],
            ),
          ),
        if (_historyLoading)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(
              '正在加载检索记录…',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
        if (_shown != null) _PlanView(plan: _shown!, canRun: widget.canRun, searchBusy: widget.searchBusy, droppedKeywords: _droppedKeywords, droppedFields: _droppedFields, onSearch: widget.onSearch),
        if (_items.isNotEmpty) ...[
          const SizedBox(height: 10),
          Text(
            '检索记录',
            style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 4),
          for (final item in _items)
            _PlanHistoryRow(
              item: item,
              canDelete: widget.canWrite && !widget.archived,
              onShow: () => setState(() {
                _shown = item;
                _droppedKeywords = 0;
                _droppedFields = 0;
              }),
              onDelete: () => _deletePlan(item),
            ),
        ],
      ],
    );
  }
}

class _PlanView extends StatelessWidget {
  const _PlanView({
    required this.plan,
    required this.canRun,
    required this.searchBusy,
    required this.droppedKeywords,
    required this.droppedFields,
    required this.onSearch,
  });

  final Map<String, dynamic> plan;
  final bool canRun;
  final bool searchBusy;
  final int droppedKeywords;
  final int droppedFields;
  final Future<void> Function(String words, int? from, int? to) onSearch;

  String _years() {
    final from = optionalInt(plan['year_from']);
    final to = optionalInt(plan['year_to']);
    if (from == null && to == null) return '不限';
    return '${from ?? '不限'} – ${to ?? '不限'}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final keywords = jsonList(plan['keywords']).map(jsonMap).toList();
    final from = optionalInt(plan['year_from']);
    final to = optionalInt(plan['year_to']);
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          InfoRow('主题', moduleText(plan['topic'], '（未解析出）')),
          InfoRow('领域', moduleText(plan['field'], '（未解析出）')),
          InfoRow('年份', _years()),
          if (keywords.isEmpty)
            const _HintText('没有解析出关键词，可以直接用原描述在下方检索。')
          else
            for (final keyword in keywords)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Row(
                  children: [
                    StatusBadge(
                      label: moduleText(keyword['language']) == 'en' ? '英文' : '中文',
                      tone: BadgeTone.neutral,
                    ),
                    const SizedBox(width: 8),
                    Expanded(child: Text(moduleText(keyword['text']))),
                    TextButton(
                      onPressed: canRun && !searchBusy
                          ? () {
                              unawaitedOnSearch(
                                onSearch,
                                moduleText(keyword['text']),
                                from,
                                to,
                              );
                            }
                          : null,
                      child: const Text('用它检索'),
                    ),
                  ],
                ),
              ),
          if (droppedKeywords + droppedFields > 0)
            _HintText(
              '舍弃了 $droppedKeywords 个不可用的关键词、$droppedFields 项不可用的主题/领域/年份。',
            ),
        ],
      ),
    );
  }
}

/// Invokes the parent search callback without making the button await it.
void unawaitedOnSearch(
  Future<void> Function(String words, int? from, int? to) onSearch,
  String words,
  int? from,
  int? to,
) {
  onSearch(words, from, to);
}

class _PlanHistoryRow extends StatelessWidget {
  const _PlanHistoryRow({
    required this.item,
    required this.canDelete,
    required this.onShow,
    required this.onDelete,
  });

  final Map<String, dynamic> item;
  final bool canDelete;
  final VoidCallback onShow;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(moduleText(item['query'], '（空描述）')),
                Text(
                  formatTime(dateOf(item['created_at'])),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          TextButton(onPressed: onShow, child: const Text('查看')),
          if (canDelete && moduleBool(item['can_delete']))
            TextButton(
              onPressed: onDelete,
              style: TextButton.styleFrom(
                foregroundColor: theme.colorScheme.error,
              ),
              child: const Text('删除'),
            ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Multi-round search
// ---------------------------------------------------------------------------------------------

class _MultiRoundTab extends StatefulWidget {
  const _MultiRoundTab({
    required this.projectId,
    required this.canWrite,
    required this.canRun,
    required this.archived,
    required this.onPapersChanged,
  });

  final String projectId;
  final bool canWrite;
  final bool canRun;
  final bool archived;
  final Future<void> Function() onPapersChanged;

  @override
  State<_MultiRoundTab> createState() => _MultiRoundTabState();
}

class _MultiRoundTabState extends State<_MultiRoundTab>
    with AutomaticKeepAliveClientMixin {
  final _questionController = TextEditingController();
  final _maxRoundsController = TextEditingController(text: '2');
  final _maxResultsController = TextEditingController(text: '20');
  final Set<String> _sources = {..._defaultSources};
  bool _busy = false;
  Map<String, dynamic>? _response;
  ApiException? _error;
  Map<String, dynamic>? _lastBody;
  final Map<int, String> _imported = {};
  final Map<int, String> _importErrors = {};
  final Set<int> _importing = {};

  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    _questionController.dispose();
    _maxRoundsController.dispose();
    _maxResultsController.dispose();
    super.dispose();
  }

  bool get _allowed => widget.canWrite && widget.canRun && !widget.archived;

  Future<void> _run(Map<String, dynamic> body) async {
    setState(() {
      _busy = true;
      _error = null;
      _response = null;
      _imported.clear();
      _importErrors.clear();
      _importing.clear();
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.projectId}/papers/multi-round-search',
          body: body,
          timeout: const Duration(seconds: 180),
        ),
      );
      if (!mounted) return;
      setState(() => _response = data);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = ApiException(0, 'backend_unreachable', error.toString()),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submit() async {
    final question = _questionController.text.trim();
    if (question.isEmpty) {
      showErrorSnack(context, '请输入研究问题');
      return;
    }
    if (question.length > 500) {
      showErrorSnack(context, '研究问题不能超过 500 个字符');
      return;
    }
    if (_sources.isEmpty) {
      showErrorSnack(context, '请至少选择一个检索来源');
      return;
    }
    final rounds = int.tryParse(_maxRoundsController.text.trim());
    if (rounds == null || rounds < 1 || rounds > 4) {
      showErrorSnack(context, '最多轮数必须在 1 – 4 之间');
      return;
    }
    final results = int.tryParse(_maxResultsController.text.trim());
    if (results == null || results < 1 || results > 50) {
      showErrorSnack(context, '结果上限必须在 1 – 50 之间');
      return;
    }
    final body = <String, dynamic>{
      'question': question,
      'sources': _sources.toList(),
      'language': 'zh',
      'max_rounds': rounds,
      'max_results': results,
    };
    _lastBody = body;
    await _run(body);
  }

  Future<void> _importResult(int index, Map<String, dynamic> result) async {
    if (!widget.canWrite || _importing.contains(index)) return;
    setState(() {
      _importing.add(index);
      _importErrors.remove(index);
    });
    try {
      final id = await _importPaperByIdentifier(context, widget.projectId, result);
      if (!mounted) return;
      setState(() => _imported[index] = id);
      showSuccessSnack(context, '已导入文献');
      await widget.onPapersChanged();
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _importErrors[index] = error.message);
    } catch (error) {
      if (mounted) setState(() => _importErrors[index] = error.toString());
    } finally {
      if (mounted) setState(() => _importing.remove(index));
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        if (widget.archived)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '项目已归档：多轮检索已禁用。'),
          )
        else if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色没有运行多轮检索的权限。'),
          )
        else if (!widget.canWrite)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色没有编辑权限，无法运行多轮检索。'),
          ),
        Panel(
          title: '研究问题多轮检索',
          subtitle: '服务端按研究问题分轮提出子查询，跨轮按 DOI / 外部标识去重，并保留每篇文献的查询出处。最多 4 轮、每轮最多 3 个子查询。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _questionController,
                enabled: !_busy,
                maxLength: 500,
                maxLines: 3,
                decoration: const InputDecoration(labelText: '研究问题'),
              ),
              const SizedBox(height: 4),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _maxRoundsController,
                      enabled: !_busy,
                      keyboardType: TextInputType.number,
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      decoration: const InputDecoration(labelText: '最多轮数（1–4）'),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: TextField(
                      controller: _maxResultsController,
                      enabled: !_busy,
                      keyboardType: TextInputType.number,
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      decoration: const InputDecoration(labelText: '结果上限（1–50）'),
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
                  for (final source in _sourceOptions)
                    FilterChip(
                      label: Text(_sourceNames[source] ?? source),
                      selected: _sources.contains(source),
                      onSelected: _busy
                          ? null
                          : (selected) => setState(() {
                              if (selected) {
                                _sources.add(source);
                              } else {
                                _sources.remove(source);
                              }
                            }),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton.icon(
                  onPressed: _busy || !_allowed || _sources.isEmpty
                      ? null
                      : _submit,
                  icon: const Icon(Icons.travel_explore),
                  label: Text(_busy ? '检索中…' : '多轮检索'),
                ),
              ),
            ],
          ),
        ),
        if (_busy) ...[
          const SizedBox(height: 12),
          const LinearProgressIndicator(minHeight: 3),
          const SizedBox(height: 6),
          Text(
            '正在按研究问题分轮检索…',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(
            error: _error!,
            onRetry: _lastBody == null ? null : () => _run(_lastBody!),
          ),
        ],
        if (_response != null) ...[
          const SizedBox(height: 12),
          ..._buildResponse(context, _response!),
        ],
      ],
    );
  }

  List<Widget> _buildResponse(
    BuildContext context,
    Map<String, dynamic> response,
  ) {
    final theme = Theme.of(context);
    final mode = moduleText(response['mode']);
    final stop = moduleText(response['stop_reason']);
    final fallback = optionalText(response['fallback_reason']);
    final rounds = jsonList(response['rounds']).map(jsonMap).toList();
    final sourceErrors = jsonList(response['source_errors']).map(jsonMap).toList();
    final results = jsonList(response['results']).map(jsonMap).toList();
    final totalQueries = moduleInt(response['total_queries']);
    final truncated = moduleBool(response['truncated']);

    return [
      Panel(
        title: '检索概况',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 8,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                StatusBadge(
                  label: _multiRoundModeLabels[mode] ?? mode,
                  tone: mode == 'model' ? BadgeTone.success : BadgeTone.warning,
                ),
                Text(
                  '停止原因：${_multiRoundStopLabels[stop] ?? stop}',
                  style: theme.textTheme.bodySmall,
                ),
                Text(
                  '$totalQueries 个子查询${truncated ? ' · 结果已截断' : ''}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
            if (fallback != null)
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Text(
                  '回退原因：$fallback',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
          ],
        ),
      ),
      if (sourceErrors.isNotEmpty) ...[
        const SizedBox(height: 12),
        _NoticeCard(
          title: '部分来源没有返回结果',
          detail: '已显示成功的来源结果，失败原因不会被隐藏。',
          icon: Icons.warning_amber_outlined,
        ),
        const SizedBox(height: 6),
        Panel(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final entry in sourceErrors)
                Padding(
                  padding: const EdgeInsets.only(bottom: 6),
                  child: Text(
                    '第 ${moduleInt(entry['round'])} 轮「${moduleText(entry['query'])}」'
                    '${_sourceLabel(entry['source'])}：'
                    '${_sourceStatusLabels[moduleText(entry['status'])] ?? moduleText(entry['status'])}'
                    '${optionalText(entry['message']) != null ? '（${optionalText(entry['message'])}）' : ''}',
                    style: theme.textTheme.bodySmall,
                  ),
                ),
            ],
          ),
        ),
      ],
      if (results.isEmpty) ...[
        const SizedBox(height: 12),
        const EmptyView(
          message: '没有找到文献。上方轮次和来源状态说明了实际发生了什么。',
          icon: Icons.search_off_outlined,
        ),
      ],
      for (final round in rounds) ...[
        const SizedBox(height: 12),
        Panel(
          title: '第 ${moduleInt(round['round'])} 轮（新增 ${moduleInt(round['new_count'])} 篇）',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final query in jsonList(round['queries']).map(jsonMap))
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        moduleText(query['query']),
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      if (optionalText(query['rationale']) != null)
                        Text(
                          optionalText(query['rationale'])!,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      Text(
                        '本轮返回 ${moduleInt(query['result_count'])} 条，新增 ${moduleInt(query['new_count'])} 条',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      for (final sourceEntry in jsonMap(query['sources']).entries)
                        _SourceStatusRow(
                          name: sourceEntry.key,
                          report: jsonMap(sourceEntry.value),
                        ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ],
      if (results.isNotEmpty) ...[
        const SizedBox(height: 12),
        for (var index = 0; index < results.length; index++)
          _ResultCard(
            key: ValueKey('multi-result-$index'),
            result: results[index],
            canWrite: widget.canWrite,
            importing: _importing.contains(index),
            importedId: _imported[index],
            error: _importErrors[index],
            onImport: () => _importResult(index, results[index]),
          ),
      ],
    ];
  }
}

// ---------------------------------------------------------------------------------------------
// Survey
// ---------------------------------------------------------------------------------------------

class _SurveyTab extends StatefulWidget {
  const _SurveyTab({
    required this.projectId,
    required this.papers,
    required this.canRun,
    required this.archived,
  });

  final String projectId;
  final List<Paper> papers;
  final bool canRun;
  final bool archived;

  @override
  State<_SurveyTab> createState() => _SurveyTabState();
}

class _SurveyTabState extends State<_SurveyTab>
    with AutomaticKeepAliveClientMixin {
  final _topicController = TextEditingController();
  final Set<String> _selected = {};
  String _language = 'zh';
  int _sections = 4;
  bool _busy = false;
  Map<String, dynamic>? _result;
  ApiException? _error;

  @override
  bool get wantKeepAlive => true;

  @override
  void dispose() {
    _topicController.dispose();
    super.dispose();
  }

  List<Paper> get _readable => widget.papers.where(_isReadablePaper).toList();

  bool get _allowed => widget.canRun && !widget.archived;

  void _toggle(String id) {
    setState(() {
      _result = null;
      _error = null;
      if (_selected.contains(id)) {
        _selected.remove(id);
      } else if (_selected.length < 12) {
        _selected.add(id);
      }
    });
  }

  Future<void> _generate() async {
    final topic = _topicController.text.trim();
    if (_selected.isEmpty) {
      showErrorSnack(context, '请至少选择一篇已解析的文献');
      return;
    }
    if (topic.isEmpty) {
      showErrorSnack(context, '请输入综述主题或问题');
      return;
    }
    if (topic.length > 500) {
      showErrorSnack(context, '综述主题不能超过 500 个字符');
      return;
    }
    final readable = _readable;
    final chosen = <Map<String, dynamic>>[];
    for (final paper in readable) {
      if (!_selected.contains(paper.id)) continue;
      final versionId = optionalText(paper.currentVersion?.id);
      chosen.add({'paper_id': paper.id, 'version_id': ?versionId});
    }
    if (chosen.isEmpty) {
      showErrorSnack(context, '所选文献已不可用，请重新选择已解析的文献');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.projectId}/papers/survey',
          body: {
            'papers': chosen,
            'topic': topic,
            'language': _language,
            'sections': _sections,
          },
          timeout: const Duration(seconds: 240),
        ),
      );
      if (!mounted) return;
      setState(() => _result = data);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = ApiException(0, 'backend_unreachable', error.toString()),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final readable = _readable;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        if (widget.archived)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '项目已归档：自动综述已禁用。'),
          )
        else if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色没有运行模型综述的权限。'),
          ),
        Panel(
          title: '自动综述',
          subtitle: '只选择本项目已解析的文献。服务端从所选版本的解析文本生成结构化综述，并逐条核对引用和原文。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (readable.isEmpty)
                const EmptyView(
                  message: '还没有已解析的文献，无法生成综述。请先上传 PDF 并等待解析完成。',
                  icon: Icons.menu_book_outlined,
                )
              else ...[
                Text(
                  '选择文献（已选 ${_selected.length} / 最多 12 篇）',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 4),
                for (final paper in readable)
                  CheckboxListTile(
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    value: _selected.contains(paper.id),
                    onChanged: _busy ||
                            (!_selected.contains(paper.id) &&
                                _selected.length >= 12)
                        ? null
                        : (_) => _toggle(paper.id),
                    title: Text(paper.title),
                    subtitle: Text(
                      'v${paper.currentVersion?.versionNo ?? '?'}',
                      style: theme.textTheme.bodySmall,
                    ),
                  ),
                const SizedBox(height: 8),
                TextField(
                  controller: _topicController,
                  enabled: !_busy,
                  maxLength: 500,
                  onChanged: (_) => setState(() => _result = null),
                  decoration: const InputDecoration(labelText: '综述主题或问题'),
                ),
                Row(
                  children: [
                    Expanded(
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '语言',
                          border: OutlineInputBorder(),
                        ),
                        child: DropdownButtonHideUnderline(
                          child: DropdownButton<String>(
                            isExpanded: true,
                            value: _language,
                            onChanged: _busy
                                ? null
                                : (value) => setState(() {
                                    _language = value ?? 'zh';
                                    _result = null;
                                  }),
                            items: const [
                              DropdownMenuItem(value: 'zh', child: Text('中文')),
                              DropdownMenuItem(value: 'en', child: Text('English')),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '主题章节数',
                          border: OutlineInputBorder(),
                        ),
                        child: DropdownButtonHideUnderline(
                          child: DropdownButton<int>(
                            isExpanded: true,
                            value: _sections,
                            onChanged: _busy
                                ? null
                                : (value) => setState(() {
                                    _sections = value ?? 4;
                                    _result = null;
                                  }),
                            items: [
                              for (var count = 1; count <= 6; count++)
                                DropdownMenuItem(
                                  value: count,
                                  child: Text('$count'),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    onPressed: _busy ||
                            !_allowed ||
                            _selected.isEmpty ||
                            _topicController.text.trim().isEmpty
                        ? null
                        : _generate,
                    icon: const Icon(Icons.auto_stories_outlined),
                    label: Text(_busy ? '正在生成综述…' : '生成综述'),
                  ),
                ),
              ],
            ],
          ),
        ),
        if (_busy) ...[
          const SizedBox(height: 12),
          const LinearProgressIndicator(minHeight: 3),
          const SizedBox(height: 6),
          Text(
            '正在生成综述，请稍候…',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(
            error: _error!,
            onRetry: _selected.isNotEmpty && _topicController.text.trim().isNotEmpty
                ? _generate
                : null,
          ),
        ],
        if (_result != null) ...[
          const SizedBox(height: 12),
          ..._buildResult(context, _result!),
        ],
      ],
    );
  }

  List<Widget> _buildResult(
    BuildContext context,
    Map<String, dynamic> result,
  ) {
    final theme = Theme.of(context);
    final status = moduleText(result['status']);
    final unavailable = jsonList(result['unavailable']).map(jsonMap).toList();
    final survey = result['survey'] == null ? null : jsonMap(result['survey']);

    if (status == 'empty') {
      final reason = moduleText(result['empty_reason']);
      return [
        Panel(
          title: '没有生成综述',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              EmptyView(
                message: _surveyEmptyReasons[reason] ?? '所选文献暂时不能生成综述。',
                icon: Icons.info_outline,
              ),
              if (unavailable.isNotEmpty) _UnavailableList(items: unavailable),
            ],
          ),
        ),
      ];
    }

    if (survey == null) {
      return [const EmptyView(message: '服务端没有返回综述内容。')];
    }

    final generatedAt = dateOf(result['generated_at']);
    final model = optionalText(result['model']);
    final droppedReferences = moduleInt(result['dropped_references']);
    final droppedCitations = moduleInt(result['dropped_citations']);
    final truncated = moduleBool(result['truncated']);
    final usage = jsonMap(result['usage']);
    final corpus = jsonMap(result['corpus']);
    final references = jsonList(survey['references']).map(jsonMap).toList();

    return [
      Panel(
        title: moduleText(survey['title'], '综述'),
        subtitle: '生成于 ${formatTime(generatedAt)}${model != null ? ' · 模型：$model' : ''}',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _SurveySectionView(section: jsonMap(survey['introduction']), label: '引言'),
            for (var index = 0;
                index < jsonList(survey['sections']).length;
                index++)
              _SurveySectionView(
                section: jsonMap(jsonList(survey['sections'])[index]),
                label: '主题章节 ${index + 1}',
              ),
            _SurveySectionView(
              section: jsonMap(survey['future_directions']),
              label: '空白与未来方向',
            ),
          ],
        ),
      ),
      if (references.isNotEmpty) ...[
        const SizedBox(height: 12),
        Panel(
          title: '参考文献',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (var index = 0; index < references.length; index++)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '${index + 1}. ${moduleText(references[index]['paper_title'], '（标题未知）')}',
                        style: theme.textTheme.bodyMedium?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      Text(
                        '${_authorsText(jsonList(references[index]['authors']), fallback: '作者未知')}'
                        '${optionalInt(references[index]['year']) != null ? ' · ${optionalInt(references[index]['year'])}' : ''}'
                        '${optionalText(references[index]['doi']) != null ? ' · DOI ${optionalText(references[index]['doi'])}' : ''}'
                        '${optionalText(references[index]['arxiv_id']) != null ? ' · arXiv ${optionalText(references[index]['arxiv_id'])}' : ''}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ],
      const SizedBox(height: 12),
      Panel(
        title: '生成状态',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (droppedReferences > 0)
              _HintText('模型给出了 $droppedReferences 个不存在的参考文献编号，已丢弃。'),
            if (droppedCitations > 0)
              _HintText('模型给出了 $droppedCitations 个无法对应所选文献的引用，已移除。'),
            if (truncated)
              _HintText('文献超过模型上下文预算，部分文本块未发送。'),
            if (unavailable.isNotEmpty) _UnavailableList(items: unavailable),
            if (corpus.isNotEmpty)
              ModuleFacts(
                values: {
                  '选择文献': corpus['selected_papers'],
                  '可用文献': corpus['available_papers'],
                  '使用文献': corpus['used_papers'],
                  '使用文本块': corpus['used_blocks'],
                  '省略文本块': corpus['omitted_blocks'],
                  '上下文字符上限': corpus['character_limit'],
                },
              ),
            if (optionalInt(usage['input_tokens']) != null)
              _HintText('输入 ${optionalInt(usage['input_tokens'])} token'),
            if (optionalInt(usage['output_tokens']) != null)
              _HintText('输出 ${optionalInt(usage['output_tokens'])} token'),
          ],
        ),
      ),
    ];
  }
}

class _SurveySectionView extends StatelessWidget {
  const _SurveySectionView({required this.section, required this.label});

  final Map<String, dynamic> section;
  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final heading = moduleText(section['heading'], label);
    final text = moduleText(section['text']);
    final evidence = jsonList(section['evidence']).map(jsonMap).toList();
    if (heading.isEmpty && text.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            heading.isEmpty ? label : heading,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 4),
          SelectableText(text, style: theme.textTheme.bodyMedium),
          if (evidence.isNotEmpty)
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
                    padding: const EdgeInsets.only(bottom: 8),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${moduleText(item['paper_title'], '（标题未知）')} · 第 ${moduleInt(item['page_no'])} 页',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                        Container(
                          width: double.infinity,
                          margin: const EdgeInsets.only(top: 2),
                          padding: const EdgeInsets.all(8),
                          decoration: BoxDecoration(
                            color: theme.colorScheme.surfaceContainerLow,
                            borderRadius: BorderRadius.circular(8),
                          ),
                          child: SelectableText(
                            moduleText(item['quote']),
                            style: theme.textTheme.bodySmall,
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
        ],
      ),
    );
  }
}

class _UnavailableList extends StatelessWidget {
  const _UnavailableList({required this.items});

  final List<Map<String, dynamic>> items;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 6),
      child: Text(
        '未使用的文献：${items.map((item) => '${moduleText(item['paper_title'], '（标题未知）')}（${_unavailableReasonLabels[moduleText(item['reason'])] ?? moduleText(item['reason'])}）').join('，')}',
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Batch contribution summaries
// ---------------------------------------------------------------------------------------------

class _MultiSummaryTab extends StatefulWidget {
  const _MultiSummaryTab({
    required this.projectId,
    required this.papers,
    required this.canWrite,
    required this.canRun,
    required this.archived,
  });

  final String projectId;
  final List<Paper> papers;
  final bool canWrite;
  final bool canRun;
  final bool archived;

  @override
  State<_MultiSummaryTab> createState() => _MultiSummaryTabState();
}

class _MultiSummaryTabState extends State<_MultiSummaryTab>
    with AutomaticKeepAliveClientMixin {
  final List<String> _selected = [];
  String _language = 'zh';
  List<Map<String, dynamic>> _items = const [];
  bool _busy = false;
  bool _lastRefresh = false;
  ApiException? _error;
  final Set<String> _savingNotes = {};
  final Set<String> _savedNotes = {};

  @override
  bool get wantKeepAlive => true;

  List<Paper> get _readable => widget.papers.where(_isReadablePaper).toList();

  bool get _allowed => widget.canRun && !widget.archived;
  bool get _canSave => widget.canWrite && !widget.archived;

  Paper? _paperById(String id) {
    for (final paper in widget.papers) {
      if (paper.id == id) return paper;
    }
    return null;
  }

  void _add(String? id) {
    if (id == null || _selected.contains(id) || _selected.length >= 4) return;
    setState(() {
      _selected.add(id);
      _items = const [];
      _error = null;
    });
  }

  void _remove(String id) {
    setState(() {
      _selected.remove(id);
      _items = const [];
      _error = null;
    });
  }

  Future<void> _generate(
    List<String> ids,
    bool refresh, {
    bool onlyFailed = false,
  }) async {
    if (ids.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.post(
          '/projects/${widget.projectId}/papers/summary',
          body: {
            'paper_ids': ids,
            'language': _language,
            'refresh': refresh,
          },
          timeout: const Duration(seconds: 240),
        ),
      );
      if (!mounted) return;
      final incoming = jsonList(data['items']).map(jsonMap).toList();
      setState(() {
        _lastRefresh = refresh;
        if (onlyFailed) {
          final updated = {
            for (final item in incoming) moduleText(item['paper_id']): item,
          };
          _items = _items
              .map((old) => updated[moduleText(old['paper_id'])] ?? old)
              .toList();
        } else {
          _items = incoming;
        }
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      if (error.status == 401 || error.status == 403 || error.status == 404) {
        setState(() => _items = const []);
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = ApiException(0, 'backend_unreachable', error.toString()),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _saveNote(Map<String, dynamic> item) async {
    if (!_canSave) return;
    final paperId = moduleText(item['paper_id']);
    if (paperId.isEmpty || _savingNotes.contains(paperId)) return;
    final text = _summaryToNote(jsonMap(item['answer']));
    if (text.length > 20000) {
      showErrorSnack(context, '总结内容超过笔记长度上限（20000 字符）');
      return;
    }
    setState(() => _savingNotes.add(paperId));
    try {
      await AppScope.read(context).api.post(
        '/projects/${widget.projectId}/notes',
        body: {'body': text, 'paper_id': paperId},
      );
      if (!mounted) return;
      setState(() => _savedNotes.add(paperId));
      showSuccessSnack(context, '已存为笔记');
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
      if (mounted) setState(() => _savingNotes.remove(paperId));
    }
  }

  String _summaryToNote(Map<String, dynamic> answer) {
    final lines = <String>['核心贡献总结（模型生成，请核对原文）'];
    final segments = jsonList(answer['segments']).map(jsonMap).toList();
    final versions = <String>{};
    for (final segment in segments) {
      for (final evidence in jsonList(segment['evidence']).map(jsonMap)) {
        final version = optionalText(evidence['version_id']);
        if (version != null) versions.add(version);
      }
    }
    if (versions.isNotEmpty) {
      lines.add('原文 PDF 版本 ID：${versions.join('、')}');
    }
    for (final segment in segments) {
      final text = moduleText(segment['text']);
      if (!moduleBool(segment['supported'])) {
        lines.add('【无出处】$text');
        continue;
      }
      final pages = <int>{};
      for (final evidence in jsonList(segment['evidence']).map(jsonMap)) {
        final page = optionalInt(evidence['page_no']);
        if (page != null) pages.add(page);
      }
      final sorted = pages.toList()..sort();
      lines.add('$text（第 ${sorted.join('、')} 页）');
    }
    return lines.join('\n');
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final readable = _readable;
    final available = readable.where((paper) => !_selected.contains(paper.id));
    final failed = _items
        .where((item) => moduleText(item['status']) == 'failed')
        .toList();

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        if (widget.archived)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '项目已归档：批量总结与存为笔记已禁用。'),
          )
        else if (!widget.canRun)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: ModuleNotice(message: '当前角色没有运行模型总结的权限。'),
          ),
        Panel(
          title: '多篇贡献总结',
          subtitle: '每次最多选 4 篇已解析文献。新生成会向配置的模型服务发送相关原文，并计入模型额度。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (readable.isEmpty)
                const EmptyView(
                  message: '还没有已解析的文献，无法生成贡献总结。请先上传 PDF 并等待解析完成。',
                  icon: Icons.menu_book_outlined,
                )
              else ...[
                Row(
                  children: [
                    Expanded(
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '添加文献',
                          border: OutlineInputBorder(),
                        ),
                        child: DropdownButtonHideUnderline(
                          child: DropdownButton<String>(
                            isExpanded: true,
                            value: null,
                            hint: const Text('选择已解析文献'),
                            onChanged: _busy ||
                                    _selected.length >= 4 ||
                                    available.isEmpty
                                ? null
                                : _add,
                            items: [
                              for (final paper in available)
                                DropdownMenuItem(
                                  value: paper.id,
                                  child: Text(
                                    paper.title,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    SizedBox(
                      width: 120,
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '总结语言',
                          border: OutlineInputBorder(),
                        ),
                        child: DropdownButtonHideUnderline(
                          child: DropdownButton<String>(
                            isExpanded: true,
                            value: _language,
                            onChanged: _busy
                                ? null
                                : (value) => setState(() {
                                    _language = value ?? 'zh';
                                    _items = const [];
                                    _error = null;
                                  }),
                            items: const [
                              DropdownMenuItem(value: 'zh', child: Text('中文')),
                              DropdownMenuItem(value: 'en', child: Text('English')),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
                if (_selected.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  for (var index = 0; index < _selected.length; index++)
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            '${index + 1}. ${_paperById(_selected[index])?.title ?? '（文献已移除）'}',
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        TextButton(
                          onPressed: _busy ? null : () => _remove(_selected[index]),
                          child: const Text('移除'),
                        ),
                      ],
                    ),
                ],
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    FilledButton.icon(
                      onPressed: _busy || !_allowed || _selected.isEmpty
                          ? null
                          : () => _generate(_selected, false),
                      icon: const Icon(Icons.summarize_outlined),
                      label: Text(_busy ? '正在总结…' : '生成贡献总结'),
                    ),
                    if (_items.isNotEmpty)
                      OutlinedButton(
                        onPressed: _busy || !_allowed
                            ? null
                            : () => _generate(_selected, true),
                        child: const Text('重新生成全部'),
                      ),
                    if (failed.isNotEmpty)
                      OutlinedButton(
                        onPressed: _busy || !_allowed
                            ? null
                            : () => _generate(
                                failed
                                    .map((item) => moduleText(item['paper_id']))
                                    .toList(),
                                _lastRefresh,
                                onlyFailed: true,
                              ),
                        child: Text('只重试失败项（${failed.length}）'),
                      ),
                  ],
                ),
              ],
            ],
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _error!),
        ],
        if (_items.isNotEmpty) ...[
          const SizedBox(height: 12),
          for (final item in _items) _buildItem(context, item),
        ],
      ],
    );
  }

  Widget _buildItem(BuildContext context, Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final paperId = moduleText(item['paper_id']);
    final title = moduleText(item['paper_title'], '（标题未知）');
    final status = moduleText(item['status']);
    if (status == 'failed') {
      final errorMap = jsonMap(item['error']);
      return Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: Panel(
          title: title,
          child: ErrorView(
            error: ApiException(
              moduleInt(errorMap['status']),
              moduleText(errorMap['code'], 'error'),
              moduleText(errorMap['message']),
              details: jsonMap(errorMap['details']),
            ),
          ),
        ),
      );
    }
    final answer = jsonMap(item['answer']);
    final segments = jsonList(answer['segments']).map(jsonMap).toList();
    final generatedAt = dateOf(item['generated_at']);
    final cached = moduleBool(item['cached']);
    final saved = _savedNotes.contains(paperId);
    final saving = _savingNotes.contains(paperId);
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Panel(
        title: title,
        subtitle:
            '${cached ? '已读取缓存 · ' : ''}生成于 ${formatTime(generatedAt)}',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (segments.isEmpty)
              const EmptyView(message: '服务端没有返回可用的总结段落。')
            else
              _AnswerSegments(answer: answer),
            if (_canSave && segments.isNotEmpty)
              Align(
                alignment: Alignment.centerLeft,
                child: Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: FilledButton.tonal(
                    onPressed: saved || saving ? null : () => _saveNote(item),
                    child: Text(
                      saved
                          ? '已存为笔记'
                          : saving
                          ? '保存中…'
                          : '存为笔记',
                    ),
                  ),
                ),
              ),
            if (moduleInt(answer['dropped_citations']) > 0)
              _HintText('已移除 ${moduleInt(answer['dropped_citations'])} 个无法对应原文的引用。'),
            if (moduleInt(answer['truncated_evidence']) > 0)
              _HintText('部分证据因长度被截断。'),
            if (!moduleBool(answer['answerable'], true))
              Text(
                '模型认为无法从这篇文献的文本中可靠回答。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.error,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _AnswerSegments extends StatelessWidget {
  const _AnswerSegments({required this.answer});

  final Map<String, dynamic> answer;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final segments = jsonList(answer['segments']).map(jsonMap).toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final segment in segments)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SelectableText(
                  moduleText(segment['text']),
                  style: theme.textTheme.bodyMedium,
                ),
                const SizedBox(height: 3),
                StatusBadge(
                  label: moduleBool(segment['supported']) ? '有出处' : '无出处',
                  tone: moduleBool(segment['supported'])
                      ? BadgeTone.success
                      : BadgeTone.warning,
                ),
                if (optionalText(segment['quote']) != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: SelectableText(
                      '“${optionalText(segment['quote'])}”',
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontStyle: FontStyle.italic,
                      ),
                    ),
                  ),
                _EvidencePages(evidence: jsonList(segment['evidence']).map(jsonMap).toList()),
              ],
            ),
          ),
      ],
    );
  }
}

class _EvidencePages extends StatelessWidget {
  const _EvidencePages({required this.evidence});

  final List<Map<String, dynamic>> evidence;

  @override
  Widget build(BuildContext context) {
    if (evidence.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    final pages = <int>{};
    for (final item in evidence) {
      final page = optionalInt(item['page_no']);
      if (page != null) pages.add(page);
    }
    final sorted = pages.toList()..sort();
    return ExpansionTile(
      tilePadding: EdgeInsets.zero,
      childrenPadding: EdgeInsets.zero,
      expandedCrossAxisAlignment: CrossAxisAlignment.start,
      dense: true,
      title: Text(
        sorted.isEmpty ? '查看依据（${evidence.length} 处）' : '依据：第 ${sorted.join('、')} 页',
        style: theme.textTheme.bodySmall,
      ),
      children: [
        for (final item in evidence)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Container(
              width: double.infinity,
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

// ---------------------------------------------------------------------------------------------
// Citation export
// ---------------------------------------------------------------------------------------------

class _ExportTab extends StatefulWidget {
  const _ExportTab({required this.projectId, required this.papers});

  final String projectId;
  final List<Paper> papers;

  @override
  State<_ExportTab> createState() => _ExportTabState();
}

class _ExportTabState extends State<_ExportTab>
    with AutomaticKeepAliveClientMixin {
  // `null` means every paper is selected, so the export path omits paper_id.
  Set<String>? _selection;
  String _style = 'apa';
  bool _busy = false;
  ApiException? _error;
  int _skipped = 0;

  @override
  bool get wantKeepAlive => true;

  List<String> get _allIds => widget.papers.map((paper) => paper.id).toList();

  List<String> get _selectedIds =>
      _allIds.where((id) => _selection == null || _selection!.contains(id)).toList();

  bool get _canExport => _allIds.isNotEmpty && _selectedIds.isNotEmpty;

  void _toggle(String id, bool checked) {
    setState(() {
      final next = Set<String>.from(_selection ?? _allIds);
      if (checked) {
        next.add(id);
      } else {
        next.remove(id);
      }
      _selection = next;
    });
  }

  String _exportPath(String format) {
    final allIds = _allIds;
    final selected = Set<String>.from(_selectedIds);
    final chosen = allIds.where(selected.contains).toList();
    final parts = ['format=${Uri.encodeQueryComponent(format)}'];
    if (chosen.length != allIds.length) {
      for (final id in chosen) {
        parts.add('paper_id=${Uri.encodeQueryComponent(id)}');
      }
    }
    return '/projects/${widget.projectId}/papers/export?${parts.join('&')}';
  }

  Future<void> _export(String format, String fileLabel) async {
    if (_busy || !_canExport) return;
    setState(() {
      _busy = true;
      _error = null;
      _skipped = 0;
    });
    try {
      final result = await AppScope.read(
        context,
      ).api.fetchBytes(_exportPath(format));
      final text = utf8.decode(result.bytes, allowMalformed: true);
      final skipped = int.tryParse(result.headers['x-export-skipped'] ?? '') ?? 0;
      if (!mounted) return;
      setState(() => _skipped = skipped);
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => AlertDialog(
          title: Text('导出 $fileLabel'),
          content: SizedBox(
            width: double.maxFinite,
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 420),
              child: SingleChildScrollView(
                child: SelectableText(
                  text,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                ),
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(dialogContext),
              child: const Text('关闭'),
            ),
            FilledButton(
              onPressed: () {
                Clipboard.setData(ClipboardData(text: text));
                Navigator.pop(dialogContext);
                showSuccessSnack(context, '已复制导出内容');
              },
              child: const Text('复制'),
            ),
          ],
        ),
      );
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _error = error);
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = ApiException(0, 'backend_unreachable', error.toString()),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final allIds = _allIds;
    final selectedCount = _selectedIds.length;
    final allSelected = allIds.isNotEmpty && selectedCount == allIds.length;
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        Panel(
          title: '引用导出',
          subtitle: '导出服务器生成的 BibTeX、RIS 或按指定样式排版的参考文献。移动端展示内容，可复制到剪贴板。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  OutlinedButton(
                    onPressed: _busy || !_canExport
                        ? null
                        : () => _export('bibtex', 'BibTeX'),
                    child: const Text('导出 BibTeX'),
                  ),
                  OutlinedButton(
                    onPressed: _busy || !_canExport
                        ? null
                        : () => _export('ris', 'RIS'),
                    child: const Text('导出 RIS'),
                  ),
                  if (allIds.isEmpty)
                    const Text(
                      '没有可导出的内容',
                      style: TextStyle(fontSize: 12),
                    ),
                  if (allIds.isNotEmpty && selectedCount == 0)
                    const Text('请至少选择一篇文献', style: TextStyle(fontSize: 12)),
                ],
              ),
              if (allIds.length > 1) ...[
                const SizedBox(height: 10),
                Text(
                  '选择要导出的文献',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                Wrap(
                  spacing: 8,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    TextButton(
                      onPressed: _busy || allSelected
                          ? null
                          : () => setState(() => _selection = null),
                      child: const Text('全选'),
                    ),
                    TextButton(
                      onPressed: _busy || selectedCount == 0
                          ? null
                          : () => setState(() => _selection = <String>{}),
                      child: const Text('全不选'),
                    ),
                    Text(
                      '已选择 $selectedCount / ${allIds.length} 篇',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
                for (final paper in widget.papers)
                  CheckboxListTile(
                    contentPadding: EdgeInsets.zero,
                    dense: true,
                    value: _selection == null || _selection!.contains(paper.id),
                    onChanged: _busy
                        ? null
                        : (checked) => _toggle(paper.id, checked ?? false),
                    title: Text(
                      paper.title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
                    subtitle: paper.year == null
                        ? null
                        : Text('${paper.year}', style: theme.textTheme.bodySmall),
                  ),
              ],
              if (allIds.isNotEmpty) ...[
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: InputDecorator(
                        decoration: const InputDecoration(
                          labelText: '参考文献样式',
                          border: OutlineInputBorder(),
                        ),
                        child: DropdownButtonHideUnderline(
                          child: DropdownButton<String>(
                            isExpanded: true,
                            value: _style,
                            onChanged: _busy
                                ? null
                                : (value) =>
                                      setState(() => _style = value ?? 'apa'),
                            items: const [
                              DropdownMenuItem(
                                value: 'apa',
                                child: Text('APA 7'),
                              ),
                              DropdownMenuItem(
                                value: 'gbt7714-2025',
                                child: Text('GB/T 7714—2025（顺序编码）'),
                              ),
                              DropdownMenuItem(
                                value: 'gbt7714-2015',
                                child: Text('GB/T 7714—2015（顺序编码）'),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 12),
                    FilledButton(
                      onPressed: _busy || !_canExport
                          ? null
                          : () => _export(_style, '参考文献'),
                      child: const Text('导出参考文献'),
                    ),
                  ],
                ),
              ],
              if (_busy)
                const Padding(
                  padding: EdgeInsets.only(top: 10),
                  child: LinearProgressIndicator(minHeight: 3),
                ),
              if (_skipped > 0)
                _HintText('有 $_skipped 篇文献没有标题，未导出'),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: ErrorView(error: _error!),
                ),
            ],
          ),
        ),
      ],
    );
  }
}

// ---------------------------------------------------------------------------------------------
// References (per parsed version)
// ---------------------------------------------------------------------------------------------

class _ReferencesTab extends StatefulWidget {
  const _ReferencesTab({required this.projectId, required this.papers});

  final String projectId;
  final List<Paper> papers;

  @override
  State<_ReferencesTab> createState() => _ReferencesTabState();
}

class _ReferencesTabState extends State<_ReferencesTab>
    with AutomaticKeepAliveClientMixin {
  String? _paperId;
  String? _versionId;
  Map<String, dynamic>? _data;
  bool _loading = false;
  ApiException? _error;
  int _generation = 0;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    // Prefer a version that already has parsed text so opening the tab does not start with a
    // guaranteed 422; fall back to any version and let the real server error show.
    Paper? first;
    for (final paper in widget.papers) {
      if (_isReadablePaper(paper) && paper.currentVersion != null) {
        first = paper;
        break;
      }
    }
    if (first == null) {
      for (final paper in widget.papers) {
        if (paper.currentVersion != null) {
          first = paper;
          break;
        }
      }
    }
    if (first != null) {
      _paperId = first.id;
      _versionId = first.currentVersion!.id;
    }
    if (_paperId != null && _versionId != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _load();
      });
    }
  }

  Future<void> _load() async {
    final paperId = _paperId;
    final versionId = _versionId;
    if (paperId == null || versionId == null) return;
    final generation = ++_generation;
    setState(() {
      _loading = true;
      _error = null;
      _data = null;
    });
    try {
      final data = jsonMap(
        await AppScope.read(context).api.get(
          '/projects/${widget.projectId}/papers/$paperId/versions/$versionId/references',
        ),
      );
      if (!mounted || generation != _generation) return;
      setState(() => _data = data);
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
        setState(() => _loading = false);
      }
    }
  }

  void _select(String? paperId) {
    if (paperId == null) return;
    Paper? chosen;
    for (final paper in widget.papers) {
      if (paper.id == paperId) {
        chosen = paper;
        break;
      }
    }
    final versionId = chosen?.currentVersion?.id;
    setState(() {
      _paperId = paperId;
      _versionId = versionId;
      _data = null;
      _error = null;
    });
    if (versionId != null) _load();
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final candidates = widget.papers
        .where((paper) => paper.currentVersion != null)
        .toList();
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
      children: [
        Panel(
          title: '参考文献与正文引文',
          subtitle: '只读取当前 PDF 版本的解析文本；DOI 只按原文标注格式，不会向外部服务核验。',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (candidates.isEmpty)
                const EmptyView(
                  message: '还没有带 PDF 版本的文献，无法识别参考文献。',
                  icon: Icons.library_books_outlined,
                )
              else ...[
                InputDecorator(
                  decoration: const InputDecoration(
                    labelText: '选择文献',
                    border: OutlineInputBorder(),
                  ),
                  child: DropdownButtonHideUnderline(
                    child: DropdownButton<String>(
                      isExpanded: true,
                      value: candidates.any((paper) => paper.id == _paperId)
                          ? _paperId
                          : null,
                      hint: const Text('选择一篇文献'),
                      onChanged: _loading ? null : _select,
                      items: [
                        for (final paper in candidates)
                          DropdownMenuItem(
                            value: paper.id,
                            child: Text(
                              '${paper.title} · v${paper.currentVersion?.versionNo ?? '?'}'
                              '${_isReadablePaper(paper) ? '' : '（未解析）'}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    OutlinedButton.icon(
                      onPressed: _loading || _paperId == null ? null : _load,
                      icon: const Icon(Icons.refresh, size: 18),
                      label: const Text('重新识别'),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
        if (_loading) ...[
          const SizedBox(height: 12),
          const LinearProgressIndicator(minHeight: 3),
          const SizedBox(height: 6),
          Text(
            '正在识别参考文献与引文…',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          ErrorView(error: _error!, onRetry: _paperId == null ? null : _load),
        ],
        if (_data != null) ...[
          const SizedBox(height: 12),
          ..._buildData(context, _data!),
        ],
      ],
    );
  }

  List<Widget> _buildData(
    BuildContext context,
    Map<String, dynamic> data,
  ) {
    final theme = Theme.of(context);
    final references = jsonList(data['references']).map(jsonMap).toList();
    final citations = jsonList(data['citations']).map(jsonMap).toList();
    final unmatched = jsonList(data['unmatched_markers']).map(jsonMap).toList();
    final uncited = jsonList(data['uncited_references']).map(optionalInt).whereType<int>().toList();
    final counts = jsonMap(data['counts']);
    final grobid = jsonMap(data['grobid']);
    final warnings = jsonList(data['warnings']);
    final mode = moduleText(data['mode']);
    final grobidStatus = moduleText(grobid['status']);
    final grobidDetail = optionalText(grobid['detail']);
    final truncated = moduleBool(data['truncated']);
    final emptyReason = optionalText(data['empty_reason']);

    final grobidNote = grobidStatus == 'not_configured'
        ? '（GROBID 未配置）'
        : (grobidStatus != 'used' ? '（${grobidDetail ?? grobidStatus}）' : '');

    final uncitedLabels = <String>[];
    for (final index in uncited) {
      String? label;
      for (final reference in references) {
        if (moduleInt(reference['index']) == index) {
          label = optionalText(reference['label']) ?? '#$index';
          break;
        }
      }
      uncitedLabels.add(label ?? '#$index');
    }

    return [
      Panel(
        title: '识别概况',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              '版本 v${moduleInt(data['version_no'])} · '
              '${mode == 'grobid' ? 'GROBID TEI' : '解析文本启发式'}$grobidNote',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 8),
            ModuleFacts(
              values: {
                '参考文献': counts['references'],
                '正文引文': counts['citations'],
                '已匹配': counts['matched_citations'],
                '未匹配': counts['unmatched_citations'],
                '未被引用': counts['uncited_references'],
              },
            ),
            if (truncated)
              const _HintText('条目过多，只展示了限定数量的结果。'),
            if (references.isEmpty)
              EmptyView(
                message: emptyReason == 'no_text'
                    ? '当前解析没有任何文本块。'
                    : '未识别到参考文献列表。当前解析文本里没有参考文献标题或可切分的条目，不会虚构任何文献。'
                          '${moduleInt(counts['citations']) > 0 ? '正文中识别到 ${moduleInt(counts['citations'])} 处引用标记，但没有可匹配的条目。' : ''}',
                icon: Icons.library_books_outlined,
              ),
          ],
        ),
      ),
      if (references.isNotEmpty) ...[
        const SizedBox(height: 12),
        Panel(
          title: '参考文献条目',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final entry in references) _ReferenceEntryView(entry: entry),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '正文引用',
          child: citations.isEmpty
              ? const EmptyView(message: '正文中没有识别到 [1]、(Author, 2020) 这类引用标记。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final citation in citations)
                      _CitationView(citation: citation),
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '未匹配的引用标记',
          child: unmatched.isEmpty
              ? const EmptyView(message: '所有识别到的正文引用都能对应到参考文献条目。')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (final marker in unmatched)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: Text(
                          '${moduleText(marker['raw_marker'])} · 第 ${moduleInt(marker['page_no'])} 页 · '
                          '${_unmatchedReasonLabels[moduleText(marker['reason'])] ?? moduleText(marker['reason'])}',
                          style: theme.textTheme.bodySmall,
                        ),
                      ),
                  ],
                ),
        ),
        const SizedBox(height: 12),
        Panel(
          title: '未被正文引用的条目',
          child: uncitedLabels.isEmpty
              ? const EmptyView(message: '每条参考文献都在正文中被引用。')
              : Text(
                  uncitedLabels.join('、'),
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
        ),
      ],
      if (warnings.isNotEmpty) ...[
        const SizedBox(height: 12),
        Panel(
          title: '提示',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final warning in warnings)
                _HintText('$warning'),
            ],
          ),
        ),
      ],
    ];
  }
}

class _ReferenceEntryView extends StatelessWidget {
  const _ReferenceEntryView({required this.entry});

  final Map<String, dynamic> entry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final label = optionalText(entry['label']) ?? '#${moduleInt(entry['index'])}';
    final authors = jsonList(entry['authors']);
    final doiStatus = moduleText(entry['doi_status']);
    final evidence = jsonList(entry['evidence']).map(jsonMap).toList();
    final pageNo = optionalInt(entry['page_no']);
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              StatusBadge(label: label, tone: BadgeTone.neutral),
              StatusBadge(
                label: moduleBool(entry['cited']) ? '正文已引用' : '正文未引用',
                tone: moduleBool(entry['cited'])
                    ? BadgeTone.success
                    : BadgeTone.neutral,
              ),
              StatusBadge(
                label: _doiStatusLabels[doiStatus] ?? doiStatus,
                tone: doiStatus == 'invalid_format'
                    ? BadgeTone.danger
                    : BadgeTone.neutral,
              ),
              if (pageNo != null)
                Text('第 $pageNo 页', style: theme.textTheme.bodySmall),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            moduleText(entry['title'], '标题未识别'),
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          Text(
            '${_authorsText(authors, fallback: '作者未识别')}'
            '${optionalText(entry['venue']) != null ? ' · ${optionalText(entry['venue'])}' : ''}'
            '${optionalInt(entry['year']) != null ? ' · ${optionalInt(entry['year'])}' : ''}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          Text(
            optionalText(entry['doi']) != null
                ? 'DOI：${optionalText(entry['doi'])}'
                : 'DOI：未提供',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          Container(
            width: double.infinity,
            margin: const EdgeInsets.only(top: 4),
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerLow,
              borderRadius: BorderRadius.circular(8),
            ),
            child: SelectableText(
              moduleText(entry['raw_text']),
              style: theme.textTheme.bodySmall,
            ),
          ),
          if (evidence.isNotEmpty)
            Text(
              '依据：第 ${evidence.map((item) => moduleInt(item['page_no'])).toSet().join('、')} 页',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      ),
    );
  }
}

class _CitationView extends StatelessWidget {
  const _CitationView({required this.citation});

  final Map<String, dynamic> citation;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final labels = jsonList(citation['reference_labels']).map((item) => '$item').toList();
    final unresolved = jsonList(citation['unresolved_numbers']).map((item) => '$item').toList();
    final confidence = optionalText(citation['confidence']);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                moduleText(citation['raw_marker']),
                style: theme.textTheme.bodyMedium?.copyWith(
                  fontFamily: 'monospace',
                ),
              ),
              Text(
                moduleText(citation['style']) == 'numeric' ? '编号引用' : '作者-年份引用',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              StatusBadge(
                label: moduleBool(citation['matched']) ? '已匹配' : '未匹配',
                tone: moduleBool(citation['matched'])
                    ? BadgeTone.success
                    : BadgeTone.danger,
              ),
              if (confidence != null)
                Text(
                  '置信度 ${_confidenceLabels[confidence] ?? confidence}',
                  style: theme.textTheme.bodySmall,
                ),
              Text(
                '第 ${moduleInt(citation['page_no'])} 页',
                style: theme.textTheme.bodySmall,
              ),
            ],
          ),
          Text(
            '${labels.isNotEmpty ? '对应 ${labels.join('、')}' : '没有对应的参考文献条目'}'
            '${unresolved.isNotEmpty ? ' · 未匹配编号 ${unresolved.join('、')}' : ''}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------------
// Shared small widgets
// ---------------------------------------------------------------------------------------------

class _SourceStatusRow extends StatelessWidget {
  const _SourceStatusRow({required this.name, required this.report});

  final String name;
  final Map<String, dynamic> report;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final status = moduleText(report['status'], 'unavailable');
    final ok = status == 'ok';
    final count = moduleInt(report['count']);
    final total = optionalInt(report['total']);
    final cached = moduleBool(report['cached']);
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
          if (name == 'openalex' && moduleBool(quota['shared']))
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

class _ResultCard extends StatelessWidget {
  const _ResultCard({
    super.key,
    required this.result,
    required this.canWrite,
    required this.importing,
    required this.importedId,
    required this.error,
    required this.onImport,
  });

  final Map<String, dynamic> result;
  final bool canWrite;
  final bool importing;
  final String? importedId;
  final String? error;
  final VoidCallback onImport;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final title = optionalText(result['title']) ?? '（标题未知）';
    final authors = jsonList(result['authors']);
    final year = optionalInt(result['year']);
    final venue = optionalText(result['venue']);
    final doi = optionalText(result['doi']);
    final arxivId = optionalText(result['arxiv_id']);
    final ieeeId = optionalText(result['ieee_id']);
    final pmid = optionalText(result['pmid']);
    final pmcid = optionalText(result['pmcid']);
    final abstract = optionalText(result['abstract']);
    final inProject = importedId ?? optionalText(result['in_project']);
    final sourceNames = jsonList(
      result['sources'],
    ).map(_sourceLabel).where((item) => item.isNotEmpty).join('、');
    final relevance = result['relevance'] is num
        ? (result['relevance'] as num).toDouble()
        : null;
    final citations = jsonMap(result['citations']);
    final conflicts = jsonMap(result['conflicts']);
    final missing = jsonList(result['missing']);
    final similarTo = jsonList(result['similar_to']);
    final similarPapers = jsonList(result['similar_papers']);
    final provenance = jsonList(result['provenance_queries']).map(jsonMap).toList();
    final why = optionalText(result['why']);
    final openAccess = _safeHttpUrl(result['open_access_url']);
    final landing = _safeHttpUrl(result['landing_url']);
    final identifiable = _hasIdentifier(result);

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
                '${_authorsText(authors)} · ${year ?? '年份未知'} · ${venue ?? '期刊/会议未知'}',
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
                    '${arxivId != null ? ' · arXiv $arxivId' : ''}'
                    '${ieeeId != null ? ' · IEEE $ieeeId' : ''}'
                    '${pmid != null ? ' · PMID $pmid' : ''}'
                    '${pmcid != null ? ' · PMCID $pmcid' : ''}',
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
                    '${citations.entries.map((entry) => '${_sourceLabel(entry.key)} ${entry.value}').join('，')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              for (final entry in conflicts.entries)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '${_fieldLabels[entry.key] ?? entry.key}各来源不一致：'
                    '${jsonMap(entry.value).entries.map((item) => '${_sourceLabel(item.key)} ${item.value}').join('，')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (missing.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '未知：${missing.map((field) => _fieldLabels['$field'] ?? '$field').join('、')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (similarTo.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '另有标题相同但标识不同的结果，可能是预印本与正式版。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (similarPapers.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '项目里已有标题相同的文献 ${similarPapers.length} 篇。',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (provenance.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    '出处：${provenance.map((item) => '第 ${moduleInt(item['round'])} 轮「${moduleText(item['query'])}」${jsonList(item['sources']).map(_sourceLabel).join('、')}').join('；')}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              if (why != null && why.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(why, style: theme.textTheme.bodySmall),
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
              if (openAccess != null)
                _UrlLine(label: '开放获取链接', value: openAccess),
              if (landing != null) _UrlLine(label: '来源页面', value: landing),
              if (pmid != null)
                _UrlLine(
                  label: 'PMID $pmid',
                  value: 'https://pubmed.ncbi.nlm.nih.gov/$pmid/',
                ),
              if (pmcid != null)
                _UrlLine(
                  label: 'PMCID $pmcid',
                  value: 'https://pmc.ncbi.nlm.nih.gov/articles/$pmcid/',
                ),
              const SizedBox(height: 8),
              Row(
                children: [
                  if (inProject != null)
                    const StatusBadge(label: '已在项目中', tone: BadgeTone.success)
                  else if (canWrite)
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

class _UrlLine extends StatelessWidget {
  const _UrlLine({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: SelectableText(
        '$label：$value',
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.primary,
        ),
      ),
    );
  }
}

class _HintText extends StatelessWidget {
  const _HintText(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Text(
        text,
        style: theme.textTheme.bodySmall?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
      ),
    );
  }
}

class _NoticeCard extends StatelessWidget {
  const _NoticeCard({
    required this.title,
    this.detail,
    this.icon = Icons.warning_amber_outlined,
    this.error = false,
  });

  final String title;
  final String? detail;
  final IconData icon;
  final bool error;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final scheme = theme.colorScheme;
    final background = error
        ? scheme.errorContainer.withValues(alpha: 0.55)
        : scheme.tertiaryContainer;
    final foreground = error ? scheme.onErrorContainer : scheme.onTertiaryContainer;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: foreground),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                    color: foreground,
                  ),
                ),
                if (detail != null) ...[
                  const SizedBox(height: 2),
                  Text(
                    detail!,
                    style: theme.textTheme.bodySmall?.copyWith(color: foreground),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}
