import 'package:intl/intl.dart';

String formatTime(DateTime? value) {
  if (value == null) return '—';
  return DateFormat('yyyy-MM-dd HH:mm').format(value);
}

String formatDay(DateTime? value) {
  if (value == null) return '—';
  return DateFormat('yyyy-MM-dd').format(value);
}

String formatRelative(DateTime? value) {
  if (value == null) return '—';
  final difference = DateTime.now().difference(value);
  if (difference.isNegative) {
    final ahead = value.difference(DateTime.now());
    if (ahead.inMinutes < 60) return '${ahead.inMinutes} 分钟后';
    if (ahead.inHours < 24) return '${ahead.inHours} 小时后';
    return '${ahead.inDays} 天后';
  }
  if (difference.inMinutes < 1) return '刚刚';
  if (difference.inMinutes < 60) return '${difference.inMinutes} 分钟前';
  if (difference.inHours < 24) return '${difference.inHours} 小时前';
  if (difference.inDays < 30) return '${difference.inDays} 天前';
  return formatDay(value);
}

String formatBytes(int bytes) {
  if (bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  var value = bytes.toDouble();
  var unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  return '${value.toStringAsFixed(unit == 0 ? 0 : 1)} ${units[unit]}';
}

String taskStatusLabel(String status) => switch (status) {
  'todo' => '待办',
  'doing' => '进行中',
  'blocked' => '阻塞',
  'done' => '已完成',
  'cancelled' => '已取消',
  _ => status,
};

String priorityLabel(String priority) => switch (priority) {
  'low' => '低',
  'normal' => '普通',
  'high' => '高',
  _ => priority,
};

String roleLabel(String role) => switch (role) {
  'owner' => '所有者',
  'admin' => '管理员',
  'member' => '成员',
  'viewer' => '只读',
  _ => role,
};

String runStatusLabel(String status) => switch (status) {
  'starting' => '启动中',
  'running' => '运行中',
  'completed' => '已完成',
  'failed' => '失败',
  'paused' => '已暂停',
  'unavailable' => '不可用',
  _ => status,
};

String jobStatusLabel(String status) => switch (status) {
  'queued' => '排队中',
  'running' => '解析中',
  'succeeded' => '已解析',
  'failed' => '解析失败',
  'cancelled' => '已取消',
  _ => status,
};

String eventLabel(String type) => switch (type) {
  'project_created' => '创建项目',
  'paper_imported' => '导入文献',
  'paper_parsed' => '解析文献',
  'note_created' => '新增笔记',
  'task_created' => '新增任务',
  'task_updated' => '更新任务',
  'task_completed' => '完成任务',
  'meeting_created' => '登记组会',
  'manuscript_updated' => '更新稿件',
  _ => type.replaceAll('_', ' '),
};

String truncate(String value, int maxLength) {
  final text = value.trim();
  if (text.length <= maxLength) return text;
  return '${text.substring(0, maxLength)}…';
}
