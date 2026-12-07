/// Small typed views over the backend JSON. Unknown fields stay available via [raw].
library;

Map<String, dynamic> jsonMap(dynamic value) {
  if (value is Map<String, dynamic>) return value;
  if (value is Map) return Map<String, dynamic>.from(value);
  return const {};
}

List<dynamic> jsonList(dynamic value) => value is List ? value : const [];

String? optionalText(dynamic value) {
  if (value == null) return null;
  final text = value.toString().trim();
  return text.isEmpty ? null : text;
}

String textOf(dynamic value, [String fallback = '']) => optionalText(value) ?? fallback;

int? optionalInt(dynamic value) {
  if (value is int) return value;
  if (value is num) return value.toInt();
  return int.tryParse(value?.toString() ?? '');
}

bool boolOf(dynamic value, [bool fallback = false]) {
  if (value is bool) return value;
  if (value == 1 || value == '1' || value == 'true') return true;
  if (value == 0 || value == '0' || value == 'false') return false;
  return fallback;
}

DateTime? dateOf(dynamic value) {
  final text = optionalText(value);
  if (text == null) return null;
  return DateTime.tryParse(text)?.toLocal();
}

String? idOf(dynamic value) => optionalText(value);

class User {
  const User({required this.id, required this.email, required this.displayName});

  final String id;
  final String email;
  final String displayName;

  factory User.fromJson(dynamic value) {
    final map = jsonMap(value);
    return User(
      id: textOf(map['id']),
      email: textOf(map['email']),
      displayName: textOf(map['display_name'], textOf(map['email'])),
    );
  }

  Map<String, dynamic> toJson() => {
    'id': id,
    'email': email,
    'display_name': displayName,
  };
}

class Workspace {
  const Workspace({
    required this.id,
    required this.name,
    required this.role,
    required this.researchRole,
    required this.capabilities,
    required this.raw,
  });

  final String id;
  final String name;
  final String role;
  final String researchRole;
  final List<String> capabilities;
  final Map<String, dynamic> raw;

  bool hasCapability(String capability) => capabilities.contains(capability);

  /// The backend authorizes writes by capability. Fall back to the legacy role
  /// only when an old response has no capability list at all.
  bool get canWrite =>
      capabilities.isEmpty ? role != 'viewer' : hasCapability('edit');
  bool get canEdit => canWrite;
  bool get canRun =>
      capabilities.isEmpty ? role != 'viewer' : hasCapability('run');
  bool get canManage => capabilities.isEmpty
      ? role == 'owner' || role == 'admin'
      : hasCapability('manage') &&
            (role == 'owner' || role == 'admin' || researchRole == 'advisor');

  factory Workspace.fromJson(dynamic value) {
    final map = jsonMap(value);
    return Workspace(
      id: textOf(map['id']),
      name: textOf(map['name'], '未命名工作区'),
      role: textOf(map['role'], 'viewer'),
      researchRole: textOf(map['research_role'], 'student'),
      capabilities: jsonList(
        map['capabilities'],
      ).map((item) => item.toString()).toList(),
      raw: map,
    );
  }
}

class Project {
  const Project({
    required this.id,
    required this.workspaceId,
    required this.name,
    required this.goal,
    required this.background,
    required this.status,
    required this.version,
    required this.updatedAt,
    required this.raw,
  });

  final String id;
  final String workspaceId;
  final String name;
  final String goal;
  final String background;
  final String status;
  final int version;
  final DateTime? updatedAt;
  final Map<String, dynamic> raw;

  bool get archived => status == 'archived';
  bool get active => !archived;

  factory Project.fromJson(dynamic value, {String? workspaceId}) {
    final map = jsonMap(value);
    return Project(
      id: textOf(map['id']),
      workspaceId: textOf(map['workspace_id'], workspaceId ?? ''),
      name: textOf(map['name'], '未命名项目'),
      goal: textOf(map['goal']),
      background: textOf(map['background']),
      status: textOf(map['status'], 'active'),
      version: optionalInt(map['version']) ?? 1,
      updatedAt: dateOf(map['updated_at']),
      raw: map,
    );
  }
}

class PaperVersion {
  const PaperVersion({
    required this.id,
    required this.versionNo,
    required this.filename,
    required this.sizeBytes,
    required this.pageCount,
    required this.raw,
  });

  final String id;
  final int versionNo;
  final String filename;
  final int sizeBytes;
  final int? pageCount;
  final Map<String, dynamic> raw;

  factory PaperVersion.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperVersion(
      id: textOf(map['id']),
      versionNo: optionalInt(map['version_no']) ?? 1,
      filename: textOf(map['original_filename'], textOf(map['filename'], 'PDF')),
      sizeBytes: optionalInt(map['size_bytes']) ?? 0,
      pageCount: optionalInt(map['page_count']),
      raw: map,
    );
  }
}

class ParseJob {
  const ParseJob({
    required this.id,
    required this.status,
    required this.stage,
    required this.errorCode,
    required this.errorMessage,
    required this.raw,
  });

  final String id;
  final String status;
  final String? stage;
  final String? errorCode;
  final String? errorMessage;
  final Map<String, dynamic> raw;

  bool get running => status == 'queued' || status == 'running';
  bool get failed => status == 'failed';

  factory ParseJob.fromJson(dynamic value) {
    final map = jsonMap(value);
    return ParseJob(
      id: textOf(map['id']),
      status: textOf(map['status'], 'unknown'),
      stage: optionalText(map['stage']),
      errorCode: optionalText(map['error_code']),
      errorMessage: optionalText(map['error_message']),
      raw: map,
    );
  }
}

class Paper {
  const Paper({
    required this.id,
    required this.projectId,
    required this.title,
    required this.authors,
    required this.year,
    required this.doi,
    required this.arxivId,
    required this.abstractText,
    required this.venue,
    required this.currentVersion,
    required this.parseJob,
    required this.createdAt,
    required this.raw,
  });

  final String id;
  final String projectId;
  final String title;
  final List<String> authors;
  final int? year;
  final String? doi;
  final String? arxivId;
  final String abstractText;
  final String venue;
  final PaperVersion? currentVersion;
  final ParseJob? parseJob;
  final DateTime? createdAt;
  final Map<String, dynamic> raw;

  bool get hasPdf => currentVersion != null;

  factory Paper.fromJson(dynamic value, {String? projectId}) {
    final map = jsonMap(value);
    return Paper(
      id: textOf(map['id']),
      projectId: textOf(map['project_id'], projectId ?? ''),
      title: textOf(map['title'], '（标题未知）'),
      authors: jsonList(map['authors']).map((item) => item.toString()).toList(),
      year: optionalInt(map['year']),
      doi: optionalText(map['doi']),
      arxivId: optionalText(map['arxiv_id']),
      abstractText: textOf(map['abstract']),
      venue: textOf(map['venue']),
      currentVersion: map['current_version'] == null
          ? null
          : PaperVersion.fromJson(map['current_version']),
      parseJob: map['parse_job'] == null ? null : ParseJob.fromJson(map['parse_job']),
      createdAt: dateOf(map['created_at']),
      raw: map,
    );
  }
}

class PaperBlock {
  const PaperBlock({
    required this.id,
    required this.seq,
    required this.pageNo,
    required this.kind,
    required this.text,
    required this.raw,
  });

  final String id;
  final int seq;
  final int pageNo;
  final String kind;
  final String text;
  final Map<String, dynamic> raw;

  factory PaperBlock.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperBlock(
      id: textOf(map['id']),
      seq: optionalInt(map['seq']) ?? 0,
      pageNo: optionalInt(map['page_no']) ?? 0,
      kind: textOf(map['kind'], 'text'),
      text: textOf(map['text']),
      raw: map,
    );
  }
}

class TaskItem {
  const TaskItem({
    required this.id,
    required this.title,
    required this.description,
    required this.status,
    required this.priority,
    required this.assigneeId,
    required this.assigneeName,
    required this.dueDate,
    required this.overdue,
    required this.version,
    required this.editable,
    required this.deletable,
    required this.raw,
  });

  final String id;
  final String title;
  final String description;
  final String status;
  final String priority;
  final String? assigneeId;
  final String? assigneeName;
  final String? dueDate;
  final bool overdue;
  final int version;
  final bool editable;
  final bool deletable;
  final Map<String, dynamic> raw;

  factory TaskItem.fromJson(dynamic value) {
    final map = jsonMap(value);
    return TaskItem(
      id: textOf(map['id']),
      title: textOf(map['title'], '未命名任务'),
      description: textOf(map['description']),
      status: textOf(map['status'], 'todo'),
      priority: textOf(map['priority'], 'normal'),
      assigneeId: optionalText(map['assignee_id']),
      assigneeName: optionalText(map['assignee_name']),
      dueDate: optionalText(map['due_date']),
      overdue: boolOf(map['overdue']),
      version: optionalInt(map['version']) ?? 1,
      editable: boolOf(map['editable'], true),
      deletable: boolOf(map['deletable'], true),
      raw: map,
    );
  }
}

class NoteItem {
  const NoteItem({
    required this.id,
    required this.kind,
    required this.paperId,
    required this.paperTitle,
    required this.authorName,
    required this.body,
    required this.bodyFormat,
    required this.version,
    required this.editable,
    required this.deletable,
    required this.createdAt,
    required this.updatedAt,
    required this.raw,
  });

  final String id;
  final String kind;
  final String? paperId;
  final String? paperTitle;
  final String authorName;
  final String body;
  final String bodyFormat;
  final int version;
  final bool editable;
  final bool deletable;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final Map<String, dynamic> raw;

  factory NoteItem.fromJson(dynamic value) {
    final map = jsonMap(value);
    return NoteItem(
      id: textOf(map['id']),
      kind: textOf(map['kind'], 'project'),
      paperId: optionalText(map['paper_id']),
      paperTitle: optionalText(map['paper_title']),
      authorName: textOf(map['author_name']),
      body: textOf(map['body']),
      bodyFormat: textOf(map['body_format'], 'plain'),
      version: optionalInt(map['version']) ?? 1,
      editable: boolOf(map['editable'], true),
      deletable: boolOf(map['deletable'], true),
      createdAt: dateOf(map['created_at']),
      updatedAt: dateOf(map['updated_at']),
      raw: map,
    );
  }
}

class MeetingItem {
  const MeetingItem({
    required this.id,
    required this.title,
    required this.startsAt,
    required this.location,
    required this.timezone,
    required this.repeatWeeks,
    required this.durationMinutes,
    required this.cancelledAt,
    required this.past,
    required this.version,
    required this.raw,
  });

  final String id;
  final String title;
  final DateTime? startsAt;
  final String? location;
  final String? timezone;
  final int? repeatWeeks;
  final int? durationMinutes;
  final DateTime? cancelledAt;
  final bool past;
  final int version;
  final Map<String, dynamic> raw;

  factory MeetingItem.fromJson(dynamic value) {
    final map = jsonMap(value);
    return MeetingItem(
      id: textOf(map['id']),
      title: textOf(map['title'], '未命名组会'),
      startsAt: dateOf(map['starts_at']),
      location: optionalText(map['location']),
      timezone: optionalText(map['timezone']),
      repeatWeeks: optionalInt(map['repeat_weeks']),
      durationMinutes: optionalInt(map['duration_minutes']),
      cancelledAt: dateOf(map['cancelled_at']),
      past: boolOf(map['past']),
      version: optionalInt(map['version']) ?? 1,
      raw: map,
    );
  }
}

class ManuscriptItem {
  const ManuscriptItem({
    required this.id,
    required this.title,
    required this.questionId,
    required this.createdAt,
    required this.updatedAt,
    required this.raw,
  });

  final String id;
  final String title;
  final String? questionId;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final Map<String, dynamic> raw;

  factory ManuscriptItem.fromJson(dynamic value) {
    final map = jsonMap(value);
    return ManuscriptItem(
      id: textOf(map['id']),
      title: textOf(map['title'], '未命名稿件'),
      questionId: optionalText(map['question_id']),
      createdAt: dateOf(map['created_at']),
      updatedAt: dateOf(map['updated_at']),
      raw: map,
    );
  }
}

class Member {
  const Member({
    required this.userId,
    required this.email,
    required this.displayName,
    required this.role,
    required this.researchRole,
    required this.capabilities,
    required this.expiresAt,
    required this.raw,
  });

  final String userId;
  final String email;
  final String displayName;
  final String role;
  final String researchRole;
  final List<String> capabilities;
  final String? expiresAt;
  final Map<String, dynamic> raw;

  factory Member.fromJson(dynamic value) {
    final map = jsonMap(value);
    return Member(
      userId: textOf(map['user_id']),
      email: textOf(map['email']),
      displayName: textOf(map['display_name'], textOf(map['email'])),
      role: textOf(map['role'], 'viewer'),
      researchRole: textOf(map['research_role'], 'student'),
      capabilities: jsonList(
        map['capabilities'],
      ).map((item) => item.toString()).toList(),
      expiresAt: optionalText(map['expires_at']),
      raw: map,
    );
  }
}

class OverviewProject {
  const OverviewProject({
    required this.id,
    required this.name,
    required this.status,
    required this.paperCount,
    required this.parsedPaperCount,
    required this.notedPaperCount,
    required this.tasks,
    required this.progressPercent,
    required this.raw,
  });

  final String id;
  final String name;
  final String status;
  final int paperCount;
  final int parsedPaperCount;
  final int notedPaperCount;
  final Map<String, int> tasks;
  final double? progressPercent;
  final Map<String, dynamic> raw;

  factory OverviewProject.fromJson(dynamic value) {
    final map = jsonMap(value);
    final tasks = <String, int>{};
    for (final entry in jsonMap(map['tasks']).entries) {
      tasks[entry.key] = optionalInt(entry.value) ?? 0;
    }
    return OverviewProject(
      id: textOf(map['id']),
      name: textOf(map['name'], '未命名项目'),
      status: textOf(map['status'], 'active'),
      paperCount: optionalInt(map['paper_count']) ?? 0,
      parsedPaperCount: optionalInt(map['parsed_paper_count']) ?? 0,
      notedPaperCount: optionalInt(map['noted_paper_count']) ?? 0,
      tasks: tasks,
      progressPercent: (jsonMap(map['progress'])['percent'] as num?)?.toDouble(),
      raw: map,
    );
  }
}

class Overview {
  const Overview({required this.raw, required this.today, required this.projects});

  final Map<String, dynamic> raw;
  final String today;
  final List<OverviewProject> projects;

  Map<String, dynamic> get totals => jsonMap(raw['totals']);
  Map<String, dynamic> get myTasks => jsonMap(raw['my_tasks']);
  Map<String, dynamic>? get nextMeeting =>
      raw['next_meeting'] == null ? null : jsonMap(raw['next_meeting']);
  Map<String, dynamic>? get nextSubmission =>
      raw['next_submission'] == null ? null : jsonMap(raw['next_submission']);
  List<dynamic> get recentEvents => jsonList(raw['recent_events']);
  List<dynamic> get activity => jsonList(raw['activity']);

  factory Overview.fromJson(dynamic value) {
    final map = jsonMap(value);
    return Overview(
      raw: map,
      today: textOf(map['today']),
      projects: jsonList(map['projects']).map(OverviewProject.fromJson).toList(),
    );
  }
}

class PaperAgentStatus {
  const PaperAgentStatus({
    required this.configured,
    required this.enabled,
    required this.credentialsConfigured,
    required this.baseUrlConfigured,
    required this.upstreamCommit,
    required this.message,
    required this.raw,
  });

  final bool configured;
  final bool enabled;
  final bool credentialsConfigured;
  final bool baseUrlConfigured;
  final String upstreamCommit;
  final String message;
  final Map<String, dynamic> raw;

  factory PaperAgentStatus.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperAgentStatus(
      configured: boolOf(map['configured']),
      enabled: boolOf(map['enabled']),
      credentialsConfigured: boolOf(map['credentials_configured']),
      baseUrlConfigured: boolOf(map['base_url_configured']),
      upstreamCommit: textOf(map['upstream_commit']),
      message: textOf(map['message']),
      raw: map,
    );
  }
}

class PaperAgentRun {
  const PaperAgentRun({
    required this.id,
    required this.externalWorkId,
    required this.title,
    required this.question,
    required this.status,
    required this.errorCode,
    required this.errorMessage,
    required this.createdAt,
    required this.raw,
  });

  final String id;
  final String? externalWorkId;
  final String title;
  final String question;
  final String status;
  final String? errorCode;
  final String? errorMessage;
  final DateTime? createdAt;
  final Map<String, dynamic> raw;

  factory PaperAgentRun.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperAgentRun(
      id: textOf(map['id']),
      externalWorkId: optionalText(map['external_work_id']),
      title: textOf(map['title'], '未命名运行'),
      question: textOf(map['question']),
      status: textOf(map['status'], 'starting'),
      errorCode: optionalText(map['error_code']),
      errorMessage: optionalText(map['error_message']),
      createdAt: dateOf(map['created_at']),
      raw: map,
    );
  }
}

class PaperAgentTemplate {
  const PaperAgentTemplate({
    required this.id,
    required this.name,
    required this.description,
    required this.category,
    required this.outputFormat,
    required this.isPublic,
  });

  final int id;
  final String name;
  final String? description;
  final String? category;
  final String outputFormat;
  final bool isPublic;

  factory PaperAgentTemplate.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperAgentTemplate(
      id: optionalInt(map['id']) ?? 0,
      name: textOf(map['name'], '模板 ${map['id']}'),
      description: optionalText(map['description']),
      category: optionalText(map['category']),
      outputFormat: textOf(map['output_format'], 'markdown'),
      isPublic: boolOf(map['is_public']),
    );
  }
}

class PaperAgentOutputFile {
  const PaperAgentOutputFile({
    required this.path,
    required this.name,
    required this.sizeBytes,
    required this.category,
    required this.imported,
    required this.sha256,
  });

  final String path;
  final String name;
  final int sizeBytes;
  final String category;
  final bool imported;
  final String? sha256;

  factory PaperAgentOutputFile.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperAgentOutputFile(
      path: textOf(map['path']),
      name: textOf(map['name'], textOf(map['path'])),
      sizeBytes: optionalInt(map['size_bytes']) ?? 0,
      category: textOf(map['category'], 'outputs'),
      imported: boolOf(map['imported']),
      sha256: optionalText(map['sha256']),
    );
  }
}

class PaperAgentExperiment {
  const PaperAgentExperiment({required this.policy, required this.files, required this.comparisons});

  final Map<String, dynamic> policy;
  final List<dynamic> files;
  final List<dynamic> comparisons;

  factory PaperAgentExperiment.fromJson(dynamic value) {
    final map = jsonMap(value);
    return PaperAgentExperiment(
      policy: jsonMap(map['policy']),
      files: jsonList(map['files']),
      comparisons: jsonList(map['comparisons']),
    );
  }
}
