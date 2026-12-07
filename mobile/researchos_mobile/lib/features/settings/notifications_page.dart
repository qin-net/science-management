import 'package:flutter/material.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../ui/widgets.dart';

const Map<String, String> _eventLabels = {
  'meeting_reminder': '组会提醒',
  'task_assignment': '任务分配',
  'task_deadline': '任务到期',
  'task_overdue': '任务逾期',
  'experiment_completed': '实验完成',
  'experiment_failed': '实验失败',
  'advisor_feedback': '导师反馈',
  'daily_report': '科研日报',
};

const List<String> _eventOrder = [
  'meeting_reminder',
  'task_assignment',
  'task_deadline',
  'task_overdue',
  'experiment_completed',
  'experiment_failed',
  'advisor_feedback',
  'daily_report',
];

const List<String> _commonTimezones = [
  'UTC',
  'Asia/Shanghai',
  'Asia/Tokyo',
  'Europe/London',
  'America/New_York',
];

String _eventLabel(String type) =>
    _eventLabels[type] ?? (type.isEmpty ? '未知事件' : type.replaceAll('_', ' '));

String _notificationStatusLabel(String status) => switch (status) {
  'pending' => '待发送',
  'sent' => '已发送',
  'failed' => '发送失败',
  'suppressed' => '已抑制',
  'read' => '已读',
  _ => status.isEmpty ? '未知状态' : status,
};

BadgeTone _notificationStatusTone(String status) => switch (status) {
  'sent' => BadgeTone.info,
  'read' => BadgeTone.success,
  'failed' => BadgeTone.danger,
  'suppressed' => BadgeTone.warning,
  _ => BadgeTone.neutral,
};

String _minuteLabel(int minutes) {
  final hour = (minutes ~/ 60).toString().padLeft(2, '0');
  final minute = (minutes % 60).toString().padLeft(2, '0');
  return '$hour:$minute';
}

class NotificationsPage extends StatefulWidget {
  const NotificationsPage({super.key});

  @override
  State<NotificationsPage> createState() => _NotificationsPageState();
}

class _NotificationsPageState extends State<NotificationsPage> {
  int _limit = 30;

  bool _loading = true;
  Object? _loadError;
  List<Map<String, dynamic>> _items = const [];
  int _unreadCount = 0;
  bool _hasMore = false;

  bool _preferencesLoading = true;
  Object? _preferencesError;
  Map<String, dynamic>? _preferences;

  bool _actionBusy = false;

  @override
  void initState() {
    super.initState();
    _loadInbox();
    _loadPreferences();
  }

  Future<void> _loadInbox() async {
    final state = AppScope.read(context);
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final payload = await state.api.get('/notifications?limit=$_limit');
      final map = jsonMap(payload);
      final items = jsonList(map['items']).map(jsonMap).toList();
      if (!mounted) return;
      setState(() {
        _items = items;
        _unreadCount = optionalInt(map['unread_count']) ?? 0;
        _hasMore = boolOf(map['has_more']);
        _loading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      setState(() {
        _loadError = error;
        _loading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _loadError = error;
        _loading = false;
      });
    }
  }

  Future<void> _loadPreferences() async {
    final state = AppScope.read(context);
    setState(() {
      _preferencesLoading = true;
      _preferencesError = null;
    });
    try {
      final payload = await state.api.get('/notifications/preferences');
      if (!mounted) return;
      setState(() {
        _preferences = jsonMap(payload);
        _preferencesLoading = false;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      setState(() {
        _preferencesError = error;
        _preferencesLoading = false;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _preferencesError = error;
        _preferencesLoading = false;
      });
    }
  }

  Future<void> _refreshAll() async {
    await _loadInbox();
    await _loadPreferences();
  }

  Future<void> _markRead(String id) async {
    if (_actionBusy) return;
    final state = AppScope.read(context);
    setState(() => _actionBusy = true);
    try {
      await state.api.post('/notifications/$id/read');
      if (!mounted) return;
      await _loadInbox();
      if (!mounted) return;
      showSuccessSnack(context, '已标记为已读。');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _markAllRead() async {
    if (_actionBusy) return;
    final state = AppScope.read(context);
    setState(() => _actionBusy = true);
    try {
      final payload = await state.api.post('/notifications/read-all');
      if (!mounted) return;
      await _loadInbox();
      if (!mounted) return;
      final updated = optionalInt(jsonMap(payload)['updated']) ?? 0;
      showSuccessSnack(context, '已全部标为已读（$updated 条）。');
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (!mounted) return;
      showErrorSnack(context, error);
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _loadMore() async {
    if (_loading || _limit >= 100) return;
    _limit = (_limit + 30) > 100 ? 100 : _limit + 30;
    await _loadInbox();
  }

  Widget _buildInbox() {
    if (_loading && _items.isEmpty) {
      return const LoadingView(label: '加载通知…');
    }
    if (_loadError != null) {
      return ErrorView(error: _loadError!, onRetry: _loadInbox);
    }
    if (_items.isEmpty) {
      return const EmptyView(
        message: '暂时没有通知。',
        icon: Icons.notifications_none_outlined,
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_loading)
          const Padding(
            padding: EdgeInsets.only(bottom: 8),
            child: LinearProgressIndicator(),
          ),
        for (var index = 0; index < _items.length; index++) ...[
          if (index > 0) const Divider(height: 1),
          _notificationItem(_items[index]),
        ],
        if (_hasMore)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: _actionBusy || _limit >= 100 ? null : _loadMore,
                icon: const Icon(Icons.expand_more),
                label: Text(
                  _limit >= 100 ? '仅显示最近 100 条通知' : '加载更多',
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _notificationItem(Map<String, dynamic> item) {
    final id = textOf(item['id']);
    final status = textOf(item['status'], 'sent');
    final unread = item['read_at'] == null && status != 'read';
    final available = boolOf(item['content_available'], true);
    final eventType = textOf(item['event_type']);
    final title = textOf(item['title'], '通知');
    final body = textOf(item['body']);
    final createdAt = dateOf(item['created_at']);
    final theme = Theme.of(context);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusBadge(
                label: _eventLabel(eventType),
                tone: unread ? BadgeTone.info : BadgeTone.neutral,
              ),
              if (unread) ...[
                const SizedBox(width: 6),
                const StatusBadge(label: '未读', tone: BadgeTone.danger),
              ],
              if (!available) ...[
                const SizedBox(width: 6),
                const StatusBadge(label: '内容不可用', tone: BadgeTone.warning),
              ],
              const Spacer(),
              Text(
                formatRelative(createdAt),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            title,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (body.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                body,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          const SizedBox(height: 6),
          Row(
            children: [
              StatusBadge(
                label: _notificationStatusLabel(status),
                tone: _notificationStatusTone(status),
              ),
              const Spacer(),
              Text(
                formatTime(createdAt),
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              if (unread) ...[
                const SizedBox(width: 4),
                TextButton(
                  onPressed: _actionBusy || id.isEmpty
                      ? null
                      : () => _markRead(id),
                  child: const Text('标记已读'),
                ),
              ],
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildPreferences() {
    if (_preferencesLoading) {
      return const LoadingView(label: '加载通知偏好…');
    }
    if (_preferencesError != null) {
      return ErrorView(
        error: _preferencesError!,
        onRetry: _loadPreferences,
      );
    }
    final preferences = _preferences;
    if (preferences == null) {
      return const EmptyView(message: '没有可用的通知偏好。');
    }
    return _PreferencesForm(
      key: ValueKey(preferences),
      initial: preferences,
      onSaved: (saved) {
        setState(() => _preferences = saved);
        _loadInbox();
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('通知'),
        actions: [
          IconButton(
            tooltip: '刷新',
            onPressed: _refreshAll,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _refreshAll,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          children: [
            PageHeader(
              title: '通知中心',
              subtitle: _unreadCount > 0
                  ? '$_unreadCount 条未读通知'
                  : '没有未读通知',
            ),
            Panel(
              title: '收件箱',
              trailing: TextButton.icon(
                onPressed: _actionBusy || _unreadCount == 0
                    ? null
                    : _markAllRead,
                icon: const Icon(Icons.done_all, size: 18),
                label: const Text('全部已读'),
              ),
              child: _buildInbox(),
            ),
            const SizedBox(height: 14),
            Panel(
              title: '通知偏好',
              subtitle: '邮件通知需要服务端配置 SMTP 后才会投递。',
              child: _buildPreferences(),
            ),
          ],
        ),
      ),
    );
  }
}

class _PreferencesForm extends StatefulWidget {
  const _PreferencesForm({
    super.key,
    required this.initial,
    required this.onSaved,
  });

  final Map<String, dynamic> initial;
  final ValueChanged<Map<String, dynamic>> onSaved;

  @override
  State<_PreferencesForm> createState() => _PreferencesFormState();
}

class _PreferencesFormState extends State<_PreferencesForm> {
  late bool _inappEnabled;
  late bool _emailEnabled;
  late bool _unsubscribed;
  late int? _quietStartMinute;
  late int? _quietEndMinute;
  late Set<String> _optOuts;
  late final TextEditingController _timezoneController;

  bool _busy = false;
  bool _saved = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final initial = widget.initial;
    _inappEnabled = boolOf(initial['inapp_enabled'], true);
    _emailEnabled = boolOf(initial['email_enabled']);
    _unsubscribed = boolOf(initial['unsubscribed']);
    _quietStartMinute = optionalInt(initial['quiet_start_minute']);
    _quietEndMinute = optionalInt(initial['quiet_end_minute']);
    _optOuts = jsonList(initial['event_opt_outs'])
        .map((item) => item.toString())
        .toSet();
    _timezoneController = TextEditingController(
      text: textOf(initial['timezone'], 'UTC'),
    );
  }

  @override
  void dispose() {
    _timezoneController.dispose();
    super.dispose();
  }

  Future<void> _pickQuietTime({required bool start}) async {
    final current = start ? _quietStartMinute : _quietEndMinute;
    final initialTime = current == null
        ? TimeOfDay(hour: start ? 22 : 8, minute: 0)
        : TimeOfDay(hour: current ~/ 60, minute: current % 60);
    final picked = await showTimePicker(
      context: context,
      initialTime: initialTime,
      helpText: start ? '选择免打扰开始时间' : '选择免打扰结束时间',
    );
    if (picked == null || !mounted) return;
    setState(() {
      final value = picked.hour * 60 + picked.minute;
      if (start) {
        _quietStartMinute = value;
      } else {
        _quietEndMinute = value;
      }
      _saved = false;
      _error = null;
    });
  }

  Future<void> _save() async {
    if (_busy) return;
    final start = _quietStartMinute;
    final end = _quietEndMinute;
    if ((start == null) != (end == null)) {
      setState(() {
        _error = '免打扰的开始和结束时间必须同时填写，或同时留空。';
        _saved = false;
      });
      return;
    }
    if (start != null && start == end) {
      setState(() {
        _error = '免打扰的开始和结束时间不能相同。';
        _saved = false;
      });
      return;
    }
    final timezone = _timezoneController.text.trim().isEmpty
        ? 'UTC'
        : _timezoneController.text.trim();
    final state = AppScope.read(context);
    setState(() {
      _busy = true;
      _error = null;
      _saved = false;
    });
    try {
      final payload = await state.api.put('/notifications/preferences', {
        'inapp_enabled': _inappEnabled,
        'email_enabled': _emailEnabled,
        'quiet_start_minute': start,
        'quiet_end_minute': end,
        'timezone': timezone,
        'event_opt_outs': _optOuts.toList(),
        'unsubscribed': _unsubscribed,
      });
      if (!mounted) return;
      setState(() => _saved = true);
      showSuccessSnack(context, '通知偏好已保存。');
      widget.onSaved(jsonMap(payload));
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      setState(() => _error = error.message);
    } catch (error) {
      if (!mounted) return;
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final restricted = _unsubscribed;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('站内通知'),
          subtitle: const Text('在应用内接收提醒'),
          value: _inappEnabled,
          onChanged: restricted
              ? null
              : (value) => setState(() {
                  _inappEnabled = value;
                  _saved = false;
                }),
        ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('邮件通知'),
          subtitle: const Text('服务器配置 SMTP 后才投递'),
          value: _emailEnabled,
          onChanged: restricted
              ? null
              : (value) => setState(() {
                  _emailEnabled = value;
                  _saved = false;
                }),
        ),
        const SizedBox(height: 8),
        Text(
          '免打扰时段',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        ListTile(
          contentPadding: EdgeInsets.zero,
          enabled: !restricted,
          leading: const Icon(Icons.bedtime_outlined),
          title: const Text('免打扰开始'),
          subtitle: Text(
            _quietStartMinute == null ? '未设置' : _minuteLabel(_quietStartMinute!),
          ),
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_quietStartMinute != null)
                IconButton(
                  tooltip: '清除',
                  onPressed: restricted
                      ? null
                      : () => setState(() {
                          _quietStartMinute = null;
                          _saved = false;
                        }),
                  icon: const Icon(Icons.close, size: 18),
                ),
              const Icon(Icons.schedule),
            ],
          ),
          onTap: restricted ? null : () => _pickQuietTime(start: true),
        ),
        ListTile(
          contentPadding: EdgeInsets.zero,
          enabled: !restricted,
          leading: const Icon(Icons.wb_sunny_outlined),
          title: const Text('免打扰结束'),
          subtitle: Text(
            _quietEndMinute == null ? '未设置' : _minuteLabel(_quietEndMinute!),
          ),
          trailing: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_quietEndMinute != null)
                IconButton(
                  tooltip: '清除',
                  onPressed: restricted
                      ? null
                      : () => setState(() {
                          _quietEndMinute = null;
                          _saved = false;
                        }),
                  icon: const Icon(Icons.close, size: 18),
                ),
              const Icon(Icons.schedule),
            ],
          ),
          onTap: restricted ? null : () => _pickQuietTime(start: false),
        ),
        const SizedBox(height: 8),
        TextField(
          controller: _timezoneController,
          enabled: !restricted,
          maxLength: 128,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: '时区',
            hintText: '例如 Asia/Shanghai',
            border: OutlineInputBorder(),
            counterText: '',
          ),
          onChanged: (_) => setState(() {
            _saved = false;
          }),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 4,
          children: [
            for (final zone in _commonTimezones)
              ActionChip(
                label: Text(zone),
                onPressed: restricted
                    ? null
                    : () => setState(() {
                        _timezoneController.text = zone;
                        _saved = false;
                      }),
              ),
          ],
        ),
        const SizedBox(height: 12),
        Text(
          '不接收这些事件',
          style: theme.textTheme.titleSmall?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
        for (final eventType in _eventOrder)
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            controlAffinity: ListTileControlAffinity.leading,
            title: Text(_eventLabel(eventType)),
            value: _optOuts.contains(eventType),
            onChanged: restricted
                ? null
                : (checked) => setState(() {
                    if (checked == true) {
                      _optOuts.add(eventType);
                    } else {
                      _optOuts.remove(eventType);
                    }
                    _saved = false;
                  }),
          ),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('退订所有通知'),
          subtitle: const Text('开启后将停止站内与邮件投递'),
          value: _unsubscribed,
          onChanged: (value) => setState(() {
            _unsubscribed = value;
            _saved = false;
          }),
        ),
        if (_error != null)
          Container(
            margin: const EdgeInsets.only(top: 8),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.errorContainer.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(
                  Icons.error_outline,
                  size: 18,
                  color: theme.colorScheme.onErrorContainer,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _error!,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onErrorContainer,
                    ),
                  ),
                ),
              ],
            ),
          ),
        if (_saved)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(
              '通知偏好已保存。',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.primary,
              ),
            ),
          ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton.icon(
            onPressed: _busy ? null : _save,
            icon: _busy
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(_busy ? '保存中…' : '保存通知偏好'),
          ),
        ),
      ],
    );
  }
}
