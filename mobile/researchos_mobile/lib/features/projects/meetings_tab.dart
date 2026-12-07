import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api.dart';
import '../../core/format.dart';
import '../../core/models.dart';
import '../../state/app_scope.dart';
import '../../state/app_state.dart';
import '../../ui/widgets.dart';

/// Group meetings of a project. Data comes straight from the meetings API; the
/// screen never fabricates a meeting or a successful save.
class MeetingsTab extends StatelessWidget {
  const MeetingsTab({super.key, required this.project, required this.canWrite});

  final Project project;
  final bool canWrite;

  static const _timezoneHints = <String>[
    'Asia/Shanghai',
    'Asia/Tokyo',
    'Europe/London',
    'Europe/Berlin',
    'America/New_York',
    'America/Los_Angeles',
    'Australia/Sydney',
    'UTC',
  ];

  DateTime _sortKey(Map<String, dynamic> meeting) {
    for (final occurrence in jsonList(meeting['occurrences']).map(jsonMap)) {
      final starts = dateOf(occurrence['starts_at']);
      if (starts != null) return starts;
    }
    return dateOf(meeting['starts_at']) ??
        DateTime.fromMillisecondsSinceEpoch(0);
  }

  @override
  Widget build(BuildContext context) {
    final state = AppScope.of(context);
    return ResourceView<Map<String, dynamic>>(
      loadingLabel: '正在加载组会…',
      load: () async {
        try {
          final payload = await state.api.get(
            '/projects/${project.id}/meetings?limit=20&offset=0',
          );
          return jsonMap(payload);
        } on ApiException catch (error) {
          if (error.status == 401) await state.expireSession();
          rethrow;
        }
      },
      builder: (context, data, reload) {
        final items = jsonList(data['items']).map(jsonMap).toList();
        final total = optionalInt(data['total']) ?? items.length;
        final upcoming =
            items
                .where(
                  (meeting) =>
                      !boolOf(meeting['past']) &&
                      meeting['cancelled_at'] == null,
                )
                .toList()
              ..sort((a, b) => _sortKey(a).compareTo(_sortKey(b)));
        final finished =
            items
                .where(
                  (meeting) =>
                      boolOf(meeting['past']) ||
                      meeting['cancelled_at'] != null,
                )
                .toList()
              ..sort((a, b) => _sortKey(b).compareTo(_sortKey(a)));

        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            PageHeader(
              title: '组会',
              subtitle:
                  '共 $total 场${items.length < total ? '，当前显示 ${items.length} 场' : ''}',
              actions: [
                if (canWrite)
                  FilledButton.icon(
                    onPressed: () => _openEditor(context, state, reload, null),
                    icon: const Icon(Icons.event_available_outlined),
                    label: const Text('登记组会'),
                  ),
                IconButton(
                  tooltip: '刷新',
                  onPressed: reload,
                  icon: const Icon(Icons.refresh),
                ),
              ],
            ),
            if (!project.active)
              const Panel(title: '只读', child: Text('项目已归档，组会信息只读。'))
            else if (!canWrite)
              const Panel(title: '只读', child: Text('你的角色无权登记或修改组会。')),
            if (items.isEmpty)
              const Panel(
                child: EmptyView(
                  message: '还没有登记组会。',
                  icon: Icons.event_busy_outlined,
                ),
              ),
            if (upcoming.isNotEmpty)
              _section(context, state, '即将开始', upcoming, reload),
            if (finished.isNotEmpty)
              _section(context, state, '已结束 / 已取消', finished, reload),
            if (items.length < total)
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text(
                  '为保持移动端轻量，这里只显示前 20 场组会。',
                  textAlign: TextAlign.center,
                ),
              ),
          ],
        );
      },
    );
  }

  Widget _section(
    BuildContext context,
    AppState state,
    String title,
    List<Map<String, dynamic>> rows,
    Future<void> Function() reload,
  ) {
    return Panel(
      title: title,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (var index = 0; index < rows.length; index++) ...[
            if (index > 0) const Divider(height: 1),
            _meetingRow(context, state, rows[index], reload),
          ],
        ],
      ),
    );
  }

  Widget _meetingRow(
    BuildContext context,
    AppState state,
    Map<String, dynamic> meeting,
    Future<void> Function() reload,
  ) {
    final cancelled = meeting['cancelled_at'] != null;
    final past = boolOf(meeting['past']);
    final repeatWeeks = optionalInt(meeting['repeat_weeks']);
    final editable =
        canWrite && boolOf(meeting['editable'], true) && !cancelled;
    final duration = optionalInt(meeting['duration_minutes']);
    final timezone = textOf(meeting['timezone']);
    final location = textOf(meeting['location']);
    final createdBy = textOf(meeting['created_by_name']);
    final startsAt = dateOf(meeting['starts_at']);
    DateTime? firstOccurrence;
    for (final occurrence in jsonList(meeting['occurrences']).map(jsonMap)) {
      final starts = dateOf(occurrence['starts_at']);
      if (starts != null) {
        firstOccurrence = starts;
        break;
      }
    }
    final displayStart = firstOccurrence ?? startsAt;
    final badge = cancelled
        ? const StatusBadge(label: '已取消', tone: BadgeTone.warning)
        : past
        ? const StatusBadge(label: '已结束', tone: BadgeTone.neutral)
        : const StatusBadge(label: '即将开始', tone: BadgeTone.info);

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
                  textOf(meeting['title'], '未命名组会'),
                  style: Theme.of(context).textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              badge,
            ],
          ),
          const SizedBox(height: 4),
          InfoRow('时间', formatTime(displayStart), icon: Icons.schedule),
          if (timezone.isNotEmpty) InfoRow('时区', timezone, icon: Icons.public),
          if (repeatWeeks != null)
            InfoRow(
              '重复',
              '${repeatWeeks == 1 ? '每周' : '每两周'} · 至 ${textOf(meeting['repeat_until'], '—')}',
              icon: Icons.repeat,
            ),
          if (duration != null)
            InfoRow('时长', '$duration 分钟', icon: Icons.timer_outlined),
          if (location.isNotEmpty)
            InfoRow('地点', location, icon: Icons.place_outlined),
          if (createdBy.isNotEmpty)
            InfoRow('登记人', createdBy, icon: Icons.person_outline),
          if (editable) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              children: [
                OutlinedButton.icon(
                  onPressed: () => _openEditor(context, state, reload, meeting),
                  icon: const Icon(Icons.edit_outlined, size: 18),
                  label: const Text('编辑 / 改期'),
                ),
                if (!past)
                  TextButton.icon(
                    onPressed: () =>
                        _cancelMeeting(context, state, meeting, reload),
                    icon: const Icon(Icons.event_busy_outlined, size: 18),
                    label: Text(repeatWeeks != null ? '取消系列' : '取消组会'),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Future<void> _openEditor(
    BuildContext context,
    AppState state,
    Future<void> Function() reload,
    Map<String, dynamic>? meeting,
  ) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (dialogContext) => _MeetingEditorDialog(
        api: state.api,
        projectId: project.id,
        meeting: meeting,
        timezoneHints: _timezoneHints,
      ),
    );
    if (saved == true && context.mounted) {
      await reload();
      if (context.mounted) {
        showSuccessSnack(context, meeting == null ? '已登记组会' : '组会已更新');
      }
    }
  }

  Future<void> _cancelMeeting(
    BuildContext context,
    AppState state,
    Map<String, dynamic> meeting,
    Future<void> Function() reload,
  ) async {
    final repeatWeeks = optionalInt(meeting['repeat_weeks']);
    final confirmed = await confirmAction(
      context,
      title: '取消组会',
      message: repeatWeeks != null ? '取消这个组会系列的所有未来场次？' : '取消这个组会？',
      confirmLabel: '取消组会',
      destructive: true,
    );
    if (!confirmed) return;
    try {
      await state.api.post(
        '/projects/${project.id}/meetings/${textOf(meeting['id'])}/cancel',
        body: {'expected_version': optionalInt(meeting['version']) ?? 1},
      );
      await reload();
      if (context.mounted) showSuccessSnack(context, '组会已取消');
    } on ApiException catch (error) {
      if (!context.mounted) return;
      if (error.status == 401) {
        await state.expireSession();
        return;
      }
      showErrorSnack(context, error);
    } catch (error) {
      if (context.mounted) showErrorSnack(context, error);
    }
  }
}

class _MeetingEditorDialog extends StatefulWidget {
  const _MeetingEditorDialog({
    required this.api,
    required this.projectId,
    required this.meeting,
    required this.timezoneHints,
  });

  final ApiClient api;
  final String projectId;
  final Map<String, dynamic>? meeting;
  final List<String> timezoneHints;

  @override
  State<_MeetingEditorDialog> createState() => _MeetingEditorDialogState();
}

class _MeetingEditorDialogState extends State<_MeetingEditorDialog> {
  late final TextEditingController _title;
  late final TextEditingController _location;
  late final TextEditingController _timezone;
  late final TextEditingController _duration;
  late final String _initialTimezone;
  DateTime? _startsAt;
  DateTime? _initialStartsAt;
  DateTime? _repeatUntil;
  int? _repeatWeeks;
  bool _saving = false;
  String? _error;

  bool get _isEditing => widget.meeting != null;

  @override
  void initState() {
    super.initState();
    final meeting = widget.meeting;
    _startsAt = meeting == null ? null : dateOf(meeting['starts_at']);
    _initialStartsAt = _startsAt;
    _initialTimezone = meeting == null
        ? 'Asia/Shanghai'
        : textOf(meeting['timezone'], 'Asia/Shanghai');
    _repeatWeeks = meeting == null
        ? null
        : optionalInt(meeting['repeat_weeks']);
    _repeatUntil = meeting == null ? null : dateOf(meeting['repeat_until']);
    _title = TextEditingController(
      text: meeting == null ? '' : textOf(meeting['title']),
    );
    _location = TextEditingController(
      text: meeting == null ? '' : textOf(meeting['location']),
    );
    _timezone = TextEditingController(text: _initialTimezone);
    _duration = TextEditingController(
      text: meeting == null
          ? ''
          : (optionalInt(meeting['duration_minutes'])?.toString() ?? ''),
    );
  }

  @override
  void dispose() {
    _title.dispose();
    _location.dispose();
    _timezone.dispose();
    _duration.dispose();
    super.dispose();
  }

  bool get _timingChanged =>
      !_isEditing ||
      _startsAt != _initialStartsAt ||
      _timezone.text.trim() != _initialTimezone.trim();

  Future<void> _pickStart() async {
    final base = _startsAt ?? DateTime.now().add(const Duration(hours: 1));
    final date = await showDatePicker(
      context: context,
      initialDate: base,
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      initialTime: TimeOfDay.fromDateTime(base),
    );
    if (time == null || !mounted) return;
    setState(() {
      _startsAt = DateTime(
        date.year,
        date.month,
        date.day,
        time.hour,
        time.minute,
      );
    });
  }

  Future<void> _pickRepeatUntil() async {
    final first = _startsAt ?? DateTime.now();
    final initial = _repeatUntil ?? first;
    final date = await showDatePicker(
      context: context,
      initialDate: initial.isBefore(first) ? first : initial,
      firstDate: first,
      lastDate: DateTime(2100),
    );
    if (date == null || !mounted) return;
    setState(() => _repeatUntil = date);
  }

  Future<void> _submit() async {
    final title = _title.text.trim();
    if (title.isEmpty) {
      setState(() => _error = '请填写组会标题');
      return;
    }
    if (_startsAt == null) {
      setState(() => _error = '请选择开始时间');
      return;
    }
    if (_repeatWeeks != null && _repeatUntil == null) {
      setState(() => _error = '重复组会需要选择周期结束日期');
      return;
    }
    int? duration;
    final durationText = _duration.text.trim();
    if (durationText.isNotEmpty) {
      duration = int.tryParse(durationText);
      if (duration == null || duration < 1 || duration > 1440) {
        setState(() => _error = '时长必须在 1–1440 分钟之间');
        return;
      }
    }
    final timezone = _timezone.text.trim().isEmpty
        ? 'Asia/Shanghai'
        : _timezone.text.trim();
    final body = <String, dynamic>{
      'title': title,
      'location': _location.text.trim().isEmpty ? null : _location.text.trim(),
      'repeat_weeks': _repeatWeeks,
      'repeat_until': _repeatWeeks == null || _repeatUntil == null
          ? null
          : DateFormat('yyyy-MM-dd').format(_repeatUntil!),
      'duration_minutes': duration,
    };
    if (_timingChanged) {
      // Send the absolute instant. The picker shows device-local wall time, so
      // sending starts_local together with another IANA zone would shift it.
      body['starts_at'] = _startsAt!.toUtc().toIso8601String();
    }
    if (_timingChanged || _repeatWeeks != null) {
      body['timezone'] = timezone;
    }
    if (_isEditing) {
      body['expected_version'] = optionalInt(widget.meeting!['version']) ?? 1;
    }

    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (_isEditing) {
        await widget.api.patch(
          '/projects/${widget.projectId}/meetings/${textOf(widget.meeting!['id'])}',
          body,
        );
      } else {
        await widget.api.post(
          '/projects/${widget.projectId}/meetings',
          body: body,
        );
      }
      if (!mounted) return;
      Navigator.pop(context, true);
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.status == 401) {
        await AppScope.of(context).expireSession();
        if (mounted) Navigator.pop(context, false);
        return;
      }
      setState(() {
        _saving = false;
        _error = error.message;
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = error.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: Text(_isEditing ? '编辑组会' : '登记组会'),
      content: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              TextField(
                controller: _title,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '标题',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              InkWell(
                onTap: _saving ? null : _pickStart,
                borderRadius: BorderRadius.circular(4),
                child: InputDecorator(
                  decoration: const InputDecoration(
                    labelText: '开始时间（组会时区）',
                    border: OutlineInputBorder(),
                    suffixIcon: Icon(Icons.event_outlined),
                  ),
                  child: Text(
                    _startsAt == null
                        ? '选择日期与时间'
                        : DateFormat('yyyy-MM-dd HH:mm').format(_startsAt!),
                  ),
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: _timezone,
                maxLength: 128,
                enabled: !_saving,
                decoration: InputDecoration(
                  labelText: '组会时区（IANA）',
                  hintText: 'Asia/Shanghai',
                  helperText: '例如 ${widget.timezoneHints.take(3).join('、')}',
                  border: const OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _location,
                maxLength: 200,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '地点（可选）',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 4),
              InputDecorator(
                decoration: const InputDecoration(
                  labelText: '重复频率',
                  border: OutlineInputBorder(),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<int>(
                    isExpanded: true,
                    value: _repeatWeeks ?? 0,
                    onChanged: _saving
                        ? null
                        : (value) => setState(
                            () => _repeatWeeks = value == 0 ? null : value,
                          ),
                    items: const [
                      DropdownMenuItem(value: 0, child: Text('仅一次')),
                      DropdownMenuItem(value: 1, child: Text('每周')),
                      DropdownMenuItem(value: 2, child: Text('每两周')),
                    ],
                  ),
                ),
              ),
              if (_repeatWeeks != null) ...[
                const SizedBox(height: 12),
                InkWell(
                  onTap: _saving ? null : _pickRepeatUntil,
                  borderRadius: BorderRadius.circular(4),
                  child: InputDecorator(
                    decoration: const InputDecoration(
                      labelText: '周期结束日期',
                      border: OutlineInputBorder(),
                      suffixIcon: Icon(Icons.date_range_outlined),
                    ),
                    child: Text(
                      _repeatUntil == null
                          ? '选择日期'
                          : DateFormat('yyyy-MM-dd').format(_repeatUntil!),
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 12),
              TextField(
                controller: _duration,
                keyboardType: TextInputType.number,
                enabled: !_saving,
                decoration: const InputDecoration(
                  labelText: '时长（分钟，可选）',
                  hintText: '1–1440',
                  border: OutlineInputBorder(),
                ),
              ),
              if (_error != null) ...[
                const SizedBox(height: 12),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.errorContainer,
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    _error!,
                    style: TextStyle(color: theme.colorScheme.onErrorContainer),
                  ),
                ),
              ],
              const SizedBox(height: 8),
              Text(
                '时间按组会时区登记。移动端没有独立的时区换算，'
                '修改时间时会以本机时区的墙上时间提交。',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, false),
          child: const Text('取消'),
        ),
        FilledButton(
          onPressed: _saving ? null : _submit,
          child: _saving
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Text('保存'),
        ),
      ],
    );
  }
}
