import 'package:flutter/material.dart';

import '../../../core/api.dart';
import '../../../core/models.dart';
import '../../../state/app_scope.dart';
import '../../../state/app_state.dart';
import '../../../ui/module_widgets.dart';
import '../../../ui/widgets.dart';
import '../module_utils.dart';

/// App-level account surfaces: password recovery and the read-only research
/// time machine (AUDIT-11 and EXTRA-02).
///
/// Every value shown here comes from the real API. A missing session or a
/// server that has not configured password reset is surfaced as an honest
/// notice instead of a fake success state.
class AccountModulesPage extends StatelessWidget {
  const AccountModulesPage({super.key, this.initialToken});

  /// Reset token from an emailed link. It is never rendered back to the page.
  final String? initialToken;

  @override
  Widget build(BuildContext context) {
    return ModuleGroupScaffold(
      title: '账号与时间机器',
      subtitle: '账号恢复与研究工作区历史回放（只读）',
      tabs: [
        ModuleTab(
          label: '账号恢复',
          child: _PasswordResetTab(initialToken: initialToken),
        ),
        const ModuleTab(label: '研究时间机器', child: _TimeMachineTab()),
      ],
    );
  }
}

// ---------------------------------------------------------------------------
// Password reset
// ---------------------------------------------------------------------------

class _PasswordResetTab extends StatefulWidget {
  const _PasswordResetTab({this.initialToken});

  final String? initialToken;

  @override
  State<_PasswordResetTab> createState() => _PasswordResetTabState();
}

class _PasswordResetTabState extends State<_PasswordResetTab> {
  static final _emailPattern = RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$');

  final _email = TextEditingController();
  final _password = TextEditingController();

  late String? _token;
  bool _busy = false;
  bool _requested = false;
  bool _done = false;
  Object? _error;

  @override
  void initState() {
    super.initState();
    _token = _cleanToken(widget.initialToken);
  }

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  String? _cleanToken(String? value) {
    final trimmed = value?.trim() ?? '';
    return trimmed.isEmpty ? null : trimmed;
  }

  Future<void> _submitRequest() async {
    final email = _email.text.trim();
    if (email.isEmpty) {
      setState(() => _error = '请输入登录邮箱');
      return;
    }
    if (email.length > 320 || !_emailPattern.hasMatch(email)) {
      setState(() => _error = '请输入有效的邮箱地址');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _error = null;
      _requested = false;
    });
    try {
      await api.post('/auth/password-reset/request', body: {'email': email});
      if (!mounted) return;
      setState(() => _requested = true);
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
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submitConfirm() async {
    final token = _token;
    if (token == null) return;
    if (token.length > 4096) {
      setState(() => _error = '重置令牌超出服务器允许的长度');
      return;
    }
    final password = _password.text;
    if (password.isEmpty) {
      setState(() => _error = '请输入新密码');
      return;
    }
    if (password.length < 10 || password.length > 200) {
      setState(() => _error = '新密码长度必须在 10 到 200 位之间');
      return;
    }
    final api = AppScope.read(context).api;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await api.post(
        '/auth/password-reset/confirm',
        body: {'token': token, 'new_password': password},
      );
      if (!mounted) return;
      _password.clear();
      setState(() {
        _done = true;
        _token = null;
      });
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
      if (mounted) setState(() => _busy = false);
    }
  }

  void _leaveTokenMode() {
    if (_busy) return;
    setState(() {
      _token = null;
      _password.clear();
      _error = null;
      _requested = false;
      _done = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Panel(
          title: '账号恢复',
          subtitle: _done
              ? null
              : (_token != null
                    ? '重置链接在 30 分钟内有效，且只能使用一次。'
                    : '输入账号邮箱。若该邮箱存在，我们会发送一个 30 分钟内有效的重置链接。'),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (_done)
                const ModuleNotice(
                  message: '密码已更新，所有旧的登录会话已失效。请使用新密码登录。',
                  icon: Icons.check_circle_outline,
                )
              else if (_token != null)
                ..._confirmFields(theme)
              else
                ..._requestFields(theme),
              if (_error != null) ...[
                const SizedBox(height: 12),
                ErrorView(error: _error!),
              ],
            ],
          ),
        ),
      ],
    );
  }

  List<Widget> _requestFields(ThemeData theme) {
    return [
      TextField(
        controller: _email,
        enabled: !_busy,
        keyboardType: TextInputType.emailAddress,
        autofillHints: const [AutofillHints.email],
        maxLength: 320,
        decoration: InputDecoration(
          labelText: '登录账号',
          hintText: 'name@example.com',
          border: const OutlineInputBorder(),
          counterText: '',
          helperText: '邮箱最长 320 个字符',
          helperStyle: theme.textTheme.bodySmall,
        ),
      ),
      const SizedBox(height: 10),
      if (_requested)
        const Padding(
          padding: EdgeInsets.only(bottom: 10),
          child: ModuleNotice(
            message: '如果该邮箱存在，我们已发送重置链接。请检查邮箱'
                '（服务器未配置邮件时会静默跳过）。',
            icon: Icons.mark_email_read_outlined,
          ),
        ),
      FilledButton(
        onPressed: _busy ? null : _submitRequest,
        child: _busy
            ? const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Text('发送重置链接'),
      ),
    ];
  }

  List<Widget> _confirmFields(ThemeData theme) {
    return [
      TextField(
        controller: _password,
        enabled: !_busy,
        obscureText: true,
        autofillHints: const [AutofillHints.newPassword],
        maxLength: 200,
        decoration: InputDecoration(
          labelText: '新密码（至少 10 位）',
          border: const OutlineInputBorder(),
          counterText: '',
          helperText: '长度 10–200 位',
          helperStyle: theme.textTheme.bodySmall,
        ),
      ),
      const SizedBox(height: 10),
      FilledButton(
        onPressed: _busy ? null : _submitConfirm,
        child: _busy
            ? const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Text('设置新密码'),
      ),
      Align(
        alignment: Alignment.centerLeft,
        child: TextButton(
          onPressed: _busy ? null : _leaveTokenMode,
          child: const Text('改用其他邮箱重新申请'),
        ),
      ),
    ];
  }
}

// ---------------------------------------------------------------------------
// Research time machine
// ---------------------------------------------------------------------------

const int _maxRangeDays = 366;
const int _pageLimit = 100;

const Map<String, String> _snapshotStateLabels = {
  'planned': '计划中',
  'accepted': '已验收',
  'archived': '已归档',
};

const Map<String, String> _snapshotReasonLabels = {
  'version_history_not_recorded': '该对象没有按版本保存的历史',
  'snapshot_not_recorded': '该事件没有记录对象状态快照',
  'no_recorded_version': '当时还没有版本记录',
  'not_recorded_yet': '该版本在所选时刻尚未记录',
  'object_deleted': '对象已删除或不可见',
};

const List<(String, String)> _eventKinds = [
  ('paper', '文献'),
  ('note', '笔记'),
  ('task', '任务'),
  ('milestone', '里程碑'),
  ('meeting', '组会'),
  ('submission', '投稿'),
  ('glossary', '术语'),
  ('project', '项目'),
  ('reader', '阅读'),
];

String _two(int value) => value.toString().padLeft(2, '0');

DateTime _utcDay(DateTime value) {
  final utc = value.toUtc();
  return DateTime.utc(utc.year, utc.month, utc.day);
}

DateTime _startOfDay(DateTime day) =>
    DateTime.utc(day.year, day.month, day.day);

DateTime _endOfDay(DateTime day) =>
    DateTime.utc(day.year, day.month, day.day, 23, 59, 59, 999);

int _daySpan(DateTime since, DateTime until) {
  final start = _startOfDay(since);
  final end = _startOfDay(until);
  if (end.isBefore(start)) return 0;
  return end.difference(start).inDays + 1;
}

String _ymd(DateTime value) =>
    '${value.year.toString().padLeft(4, '0')}-'
    '${_two(value.month)}-${_two(value.day)}';

String _utcClock(String? iso) {
  final at = DateTime.tryParse(iso ?? '');
  if (at == null) return '时间未知';
  final utc = at.toUtc();
  return '${_two(utc.hour)}:${_two(utc.minute)}:${_two(utc.second)} UTC';
}

String _utcDayKey(String? iso) {
  final at = DateTime.tryParse(iso ?? '');
  if (at == null) return '时间未知';
  final utc = at.toUtc();
  return _ymd(utc);
}

class _SnapshotEntry {
  const _SnapshotEntry({this.loading = false, this.error, this.data});

  final bool loading;
  final Object? error;
  final Map<String, dynamic>? data;
}

class _TimeMachineTab extends StatefulWidget {
  const _TimeMachineTab();

  @override
  State<_TimeMachineTab> createState() => _TimeMachineTabState();
}

class _TimeMachineTabState extends State<_TimeMachineTab> {
  String? _workspaceId;

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    if (state.status != AuthStatus.signedIn || state.user == null) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          ModuleNotice(
            message: '当前没有已登录账号。请先登录后再使用研究时间机器。',
            icon: Icons.lock_outline,
          ),
        ],
      );
    }
    final workspaces = state.workspaces;
    if (workspaces.isEmpty) {
      return ListView(
        padding: const EdgeInsets.all(16),
        children: const [
          EmptyView(message: '你还没有工作区。', icon: Icons.workspaces_outline),
        ],
      );
    }

    var selected = workspaces.first;
    for (final workspace in workspaces) {
      if (workspace.id == _workspaceId) {
        selected = workspace;
        break;
      }
    }

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
          child: workspaces.length > 1
              ? InputDecorator(
                  decoration: const InputDecoration(
                    labelText: '工作区',
                    border: OutlineInputBorder(),
                    isDense: true,
                  ),
                  child: DropdownButtonHideUnderline(
                    child: DropdownButton<String>(
                      isExpanded: true,
                      value: selected.id,
                      items: [
                        for (final workspace in workspaces)
                          DropdownMenuItem(
                            value: workspace.id,
                            child: Text(workspace.name),
                          ),
                      ],
                      onChanged: (value) {
                        if (value == null) return;
                        setState(() => _workspaceId = value);
                      },
                    ),
                  ),
                )
              : Row(
                  children: [
                    Icon(
                      Icons.workspaces_outline,
                      size: 16,
                      color: Theme.of(context).colorScheme.outline,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        '工作区：${selected.name}',
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ),
                  ],
                ),
        ),
        Expanded(
          child: _MachinePanel(
            key: ValueKey(selected.id),
            workspace: selected,
            api: state.api,
          ),
        ),
      ],
    );
  }
}

class _MachinePanel extends StatefulWidget {
  const _MachinePanel({
    super.key,
    required this.workspace,
    required this.api,
  });

  final Workspace workspace;
  final ApiClient api;

  @override
  State<_MachinePanel> createState() => _MachinePanelState();
}

class _MachinePanelState extends State<_MachinePanel> {
  late DateTime _since;
  late DateTime _until;
  String? _projectId;
  String? _kind;
  String? _actorId;

  List<Map<String, dynamic>> _projects = const [];
  List<Map<String, dynamic>> _members = const [];
  bool _filtersLoading = true;
  Object? _filtersError;

  List<Map<String, dynamic>> _items = const [];
  bool _eventsLoading = true;
  Object? _eventsError;
  String? _cursor;
  bool _hasMore = false;
  bool _loadingMore = false;
  Object? _moreError;
  String? _rangeError;

  final Map<String, _SnapshotEntry> _snapshots = {};
  final Map<String, int> _snapshotRequestSeq = {};

  int _filterSeq = 0;
  int _eventSeq = 0;

  @override
  void initState() {
    super.initState();
    final today = _utcDay(DateTime.now());
    _since = today.subtract(const Duration(days: 13));
    _until = today;
    _loadFilters();
    _loadEvents();
  }

  String get _workspaceId => widget.workspace.id;

  int get _days => _daySpan(_since, _until);

  bool get _rangeValid => _days >= 1 && _days <= _maxRangeDays;

  Future<void> _refresh() async {
    await Future.wait([_loadFilters(), _loadEvents()]);
  }

  Future<void> _loadFilters() async {
    final seq = ++_filterSeq;
    if (mounted) {
      setState(() {
        _filtersLoading = true;
        _filtersError = null;
      });
    }
    try {
      final results = await Future.wait<dynamic>([
        widget.api.get('/workspaces/$_workspaceId/projects'),
        widget.api.get('/workspaces/$_workspaceId/members'),
      ]);
      if (!mounted || seq != _filterSeq) return;
      final projects = moduleListOfMaps(results[0]);
      final members = moduleListOfMaps(results[1]);
      final projectIds = projects.map((p) => moduleText(p['id'])).toSet();
      final memberIds = members.map((m) => moduleText(m['user_id'])).toSet();
      setState(() {
        _projects = projects;
        _members = members;
        if (_projectId != null && !projectIds.contains(_projectId)) {
          _projectId = null;
        }
        if (_actorId != null && !memberIds.contains(_actorId)) {
          _actorId = null;
        }
      });
    } on ApiException catch (error) {
      if (!mounted || seq != _filterSeq) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() => _filtersError = error);
    } catch (error) {
      if (!mounted || seq != _filterSeq) return;
      setState(() => _filtersError = error);
    } finally {
      if (mounted && seq == _filterSeq) {
        setState(() => _filtersLoading = false);
      }
    }
  }

  String _buildQuery({String? cursor}) {
    final params = <String, String>{
      'since': _startOfDay(_since).toIso8601String(),
      'until': _endOfDay(_until).toIso8601String(),
      'limit': '$_pageLimit',
    };
    if (_projectId != null) params['project_id'] = _projectId!;
    if (_kind != null) params['kind'] = _kind!;
    if (_actorId != null) params['actor_id'] = _actorId!;
    if (cursor != null && cursor.isNotEmpty) params['cursor'] = cursor;
    return params.entries
        .map(
          (entry) =>
              '${Uri.encodeQueryComponent(entry.key)}='
              '${Uri.encodeQueryComponent(entry.value)}',
        )
        .join('&');
  }

  Future<void> _loadEvents({bool append = false}) async {
    if (append && _cursor == null) return;
    if (!_rangeValid) {
      // Invalidate any request still in flight so it cannot repopulate a
      // range that the user has just made invalid.
      _eventSeq++;
      setState(() {
        _rangeError = '请选择 1 至 $_maxRangeDays 天的有效范围，且结束日期不早于开始日期。';
        _eventsError = null;
        _items = const [];
        _hasMore = false;
        _cursor = null;
        _eventsLoading = false;
        _loadingMore = false;
      });
      return;
    }

    final seq = ++_eventSeq;
    final cursor = append ? _cursor : null;
    final query = _buildQuery(cursor: cursor);
    setState(() {
      _rangeError = null;
      _eventsError = null;
      if (append) {
        _loadingMore = true;
        _moreError = null;
      } else {
        _eventsLoading = true;
        _loadingMore = false;
        _moreError = null;
        // A new query starts a new result set; never show rows that belong to
        // the previous filters while the replacement request is in flight.
        _items = const [];
        _hasMore = false;
        _cursor = null;
      }
    });
    try {
      final payload = await widget.api.get(
        '/workspaces/$_workspaceId/time-machine?$query',
      );
      if (!mounted || seq != _eventSeq) return;
      final page = moduleMap(payload);
      final items = moduleItems(payload);
      setState(() {
        _items = append ? [..._items, ...items] : items;
        _hasMore = moduleBool(page['has_more']);
        _cursor = optionalText(page['next_cursor']);
      });
    } on ApiException catch (error) {
      if (!mounted || seq != _eventSeq) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        if (append) {
          _moreError = error;
        } else {
          _eventsError = error;
        }
      });
    } catch (error) {
      if (!mounted || seq != _eventSeq) return;
      setState(() {
        if (append) {
          _moreError = error;
        } else {
          _eventsError = error;
        }
      });
    } finally {
      if (mounted && seq == _eventSeq) {
        setState(() {
          if (append) {
            _loadingMore = false;
          } else {
            _eventsLoading = false;
          }
        });
      }
    }
  }

  Future<void> _pickDate({required bool isSince}) async {
    final initial = isSince ? _since : _until;
    final picked = await showDatePicker(
      context: context,
      initialDate: DateTime(initial.year, initial.month, initial.day),
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (picked == null || !mounted) return;
    setState(() {
      final date = DateTime.utc(picked.year, picked.month, picked.day);
      if (isSince) {
        _since = date;
      } else {
        _until = date;
      }
    });
    await _loadEvents();
  }

  void _clearFilters() {
    setState(() {
      _projectId = null;
      _kind = null;
      _actorId = null;
    });
    _loadEvents();
  }

  Future<void> _loadSnapshot(String eventId) async {
    final seq = (_snapshotRequestSeq[eventId] ?? 0) + 1;
    _snapshotRequestSeq[eventId] = seq;
    setState(() {
      _snapshots[eventId] = const _SnapshotEntry(loading: true);
    });
    try {
      final payload = await widget.api.get(
        '/workspaces/$_workspaceId/time-machine/snapshot'
        '?event_id=${Uri.encodeQueryComponent(eventId)}',
      );
      if (!mounted || _snapshotRequestSeq[eventId] != seq) return;
      setState(() {
        _snapshots[eventId] = _SnapshotEntry(data: moduleMap(payload));
      });
    } on ApiException catch (error) {
      if (!mounted || _snapshotRequestSeq[eventId] != seq) return;
      if (error.status == 401) {
        await AppScope.read(context).expireSession();
        return;
      }
      setState(() {
        _snapshots[eventId] = _SnapshotEntry(error: error);
      });
    } catch (error) {
      if (!mounted || _snapshotRequestSeq[eventId] != seq) return;
      setState(() {
        _snapshots[eventId] = _SnapshotEntry(error: error);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 28),
      children: [
        PageHeader(
          title: '研究时间机器',
          subtitle: _eventsLoading
              ? '正在加载事件…'
              : '已加载 ${_items.length} 条事件（UTC）',
          actions: [
            IconButton(
              tooltip: '刷新',
              onPressed: _eventsLoading ? null : _refresh,
              icon: const Icon(Icons.refresh),
            ),
          ],
        ),
        _filtersPanel(context),
        const SizedBox(height: 12),
        if (_eventsLoading && _items.isNotEmpty)
          const Padding(
            padding: EdgeInsets.only(bottom: 8),
            child: LinearProgressIndicator(minHeight: 2),
          ),
        if (_rangeError != null) ErrorView(error: _rangeError!),
        if (_eventsError != null)
          ErrorView(error: _eventsError!, onRetry: () => _loadEvents()),
        if (_eventsLoading && _items.isEmpty)
          const LoadingView(label: '加载事件…'),
        if (!_eventsLoading &&
            _eventsError == null &&
            _rangeError == null &&
            _items.isEmpty)
          const Panel(
            child: EmptyView(
              message: '这个时间范围内没有记录的事件。可以换一个范围或清除筛选。',
              icon: Icons.history_toggle_off,
            ),
          ),
        ..._dayGroups(context),
        if (_moreError != null) ...[
          const SizedBox(height: 8),
          ErrorView(
            error: _moreError!,
            onRetry: () => _loadEvents(append: true),
          ),
        ],
        if (_hasMore)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Center(
              child: OutlinedButton(
                onPressed: _loadingMore || _cursor == null
                    ? null
                    : () => _loadEvents(append: true),
                child: Text(_loadingMore ? '加载中…' : '加载更多事件'),
              ),
            ),
          ),
      ],
    );
  }

  Widget _filtersPanel(BuildContext context) {
    final theme = Theme.of(context);
    final range = _rangeValid
        ? '当前范围 $_days 天（UTC）'
        : '范围无效，请重新选择日期';
    return Panel(
      title: '筛选',
      subtitle: range,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              _dateField(
                label: '开始日期（UTC）',
                value: _since,
                onTap: () => _pickDate(isSince: true),
              ),
              _dateField(
                label: '结束日期（UTC）',
                value: _until,
                onTap: () => _pickDate(isSince: false),
              ),
            ],
          ),
          const SizedBox(height: 12),
          _filterDropdown(
            label: '按项目筛选',
            value: _projectId ?? '',
            items: [
              const DropdownMenuItem(value: '', child: Text('全部项目')),
              for (final project in _projects)
                DropdownMenuItem(
                  value: moduleText(project['id']),
                  child: Text(
                    '${moduleText(project['name'], '未命名项目')}'
                    '${moduleText(project['status']) == 'archived' ? '（已归档）' : ''}',
                  ),
                ),
            ],
            onChanged: (value) {
              setState(() => _projectId = _emptyToNull(value));
              _loadEvents();
            },
          ),
          const SizedBox(height: 12),
          _filterDropdown(
            label: '按类型筛选',
            value: _kind ?? '',
            items: [
              const DropdownMenuItem(value: '', child: Text('全部类型')),
              for (final kind in _eventKinds)
                DropdownMenuItem(value: kind.$1, child: Text(kind.$2)),
            ],
            onChanged: (value) {
              setState(() => _kind = _emptyToNull(value));
              _loadEvents();
            },
          ),
          const SizedBox(height: 12),
          _filterDropdown(
            label: '按成员筛选',
            value: _actorId ?? '',
            items: [
              const DropdownMenuItem(value: '', child: Text('全部成员')),
              for (final member in _members)
                DropdownMenuItem(
                  value: moduleText(member['user_id']),
                  child: Text(
                    moduleText(
                      member['display_name'],
                      moduleText(member['email'], '未命名成员'),
                    ),
                  ),
                ),
            ],
            onChanged: (value) {
              setState(() => _actorId = _emptyToNull(value));
              _loadEvents();
            },
          ),
          if (_filtersLoading) ...[
            const SizedBox(height: 10),
            const LinearProgressIndicator(minHeight: 2),
          ],
          if (_filtersError != null) ...[
            const SizedBox(height: 10),
            ErrorView(error: _filtersError!, onRetry: _loadFilters),
          ],
          const SizedBox(height: 6),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton(
              onPressed:
                  _projectId == null && _kind == null && _actorId == null
                  ? null
                  : _clearFilters,
              child: Text(
                '清除筛选',
                style: theme.textTheme.bodySmall,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _dateField({
    required String label,
    required DateTime value,
    required VoidCallback onTap,
  }) {
    return SizedBox(
      width: 170,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(4),
        child: InputDecorator(
          decoration: InputDecoration(
            labelText: label,
            border: const OutlineInputBorder(),
            isDense: true,
            suffixIcon: const Icon(Icons.event_outlined),
          ),
          child: Text(_ymd(value)),
        ),
      ),
    );
  }

  Widget _filterDropdown({
    required String label,
    required String value,
    required List<DropdownMenuItem<String>> items,
    required ValueChanged<String?> onChanged,
  }) {
    return InputDecorator(
      decoration: InputDecoration(
        labelText: label,
        border: const OutlineInputBorder(),
        isDense: true,
      ),
      child: DropdownButtonHideUnderline(
        child: DropdownButton<String>(
          isExpanded: true,
          value: value,
          items: items,
          onChanged: onChanged,
        ),
      ),
    );
  }

  String? _emptyToNull(String? value) {
    final text = value?.trim() ?? '';
    return text.isEmpty ? null : text;
  }

  List<Widget> _dayGroups(BuildContext context) {
    final grouped = <String, List<Map<String, dynamic>>>{};
    for (final item in _items) {
      final day = _utcDayKey(optionalText(item['created_at']));
      grouped.putIfAbsent(day, () => []).add(item);
    }
    final days = grouped.keys.toList()..sort();
    return [
      for (final day in days)
        Panel(
          title: '$day（UTC）',
          subtitle: '${grouped[day]!.length} 条',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (var index = 0; index < grouped[day]!.length; index++) ...[
                if (index > 0) const Divider(height: 1),
                _eventRow(context, grouped[day]![index]),
              ],
            ],
          ),
        ),
    ];
  }

  Widget _eventRow(BuildContext context, Map<String, dynamic> event) {
    final theme = Theme.of(context);
    final eventId = moduleText(event['id']);
    final archived = moduleBool(event['project_archived']);
    final snapshot = _snapshots[eventId];
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleText(event['label'], moduleText(event['event_type'], '事件')),
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (archived) ...[
                const SizedBox(width: 8),
                const StatusBadge(
                  label: '已归档（历史）',
                  tone: BadgeTone.warning,
                ),
              ],
            ],
          ),
          const SizedBox(height: 4),
          InfoRow(
            '项目',
            moduleText(event['project_name'], '未知项目'),
            icon: Icons.folder_outlined,
          ),
          InfoRow(
            '时间',
            _utcClock(optionalText(event['created_at'])),
            icon: Icons.schedule,
          ),
          InfoRow(
            '操作者',
            moduleText(event['actor_name'], '系统'),
            icon: Icons.person_outline,
          ),
          InfoRow(
            '类型',
            moduleText(event['event_type'], '未知'),
            icon: Icons.label_outline,
          ),
          const SizedBox(height: 4),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton.icon(
              onPressed: eventId.isEmpty ? null : () => _loadSnapshot(eventId),
              icon: const Icon(Icons.manage_history, size: 18),
              label: Text(
                snapshot?.loading == true ? '读取中…' : '查看当时版本',
              ),
            ),
          ),
          if (snapshot?.error != null) ...[
            const SizedBox(height: 6),
            ErrorView(error: snapshot!.error!),
          ],
          if (snapshot?.data != null) ...[
            const SizedBox(height: 6),
            _snapshotView(context, snapshot!.data!),
          ],
        ],
      ),
    );
  }

  Widget _snapshotView(BuildContext context, Map<String, dynamic> data) {
    final theme = Theme.of(context);
    final items = moduleItems(data);
    final unavailable = moduleListOfMaps(data['unavailable']);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerLow,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            '事件时刻 ${_utcClock(optionalText(data['as_of']))} 已记录的版本'
            '（不根据今天的数据反推）',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          for (final item in items) _snapshotItem(context, item),
          for (final item in unavailable) _snapshotUnavailable(item),
          if (items.isEmpty && unavailable.isEmpty)
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: EmptyView(
                message: '服务器没有返回该事件的可重建版本。',
                icon: Icons.history_toggle_off,
              ),
            ),
        ],
      ),
    );
  }

  Widget _snapshotItem(BuildContext context, Map<String, dynamic> item) {
    final theme = Theme.of(context);
    final state = optionalText(item['state']);
    final details = moduleMap(item['details']);
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  moduleText(item['label'], '当时版本'),
                  style: theme.textTheme.bodyMedium?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (state != null) ...[
                const SizedBox(width: 8),
                StatusBadge(
                  label: _snapshotStateLabels[state] ?? state,
                  tone: BadgeTone.info,
                ),
              ],
            ],
          ),
          const SizedBox(height: 2),
          Text(
            '版本 ${moduleInt(item['version'], 1)} · '
            '记录于 ${_utcClock(optionalText(item['recorded_at']))}',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (details.isNotEmpty) ...[
            const SizedBox(height: 6),
            ModuleJsonView(data: details, maxHeight: 200),
          ],
        ],
      ),
    );
  }

  Widget _snapshotUnavailable(Map<String, dynamic> item) {
    final reason = moduleText(item['reason']);
    final reasonText = _snapshotReasonLabels[reason] ?? moduleText(reason, '原因未知');
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: ModuleNotice(
        message: '${moduleText(item['label'], '不可用的对象')}：$reasonText',
        icon: Icons.report_outlined,
      ),
    );
  }
}
