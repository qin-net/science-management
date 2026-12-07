import 'package:flutter_test/flutter_test.dart';
import 'package:researchos_mobile/core/models.dart';

void main() {
  group('Workspace', () {
    test('viewer cannot write or manage', () {
      final workspace = Workspace.fromJson({
        'id': 'w1',
        'name': 'Lab',
        'role': 'viewer',
        'capabilities': ['read'],
      });
      expect(workspace.canWrite, isFalse);
      expect(workspace.canManage, isFalse);
    });

    test('owner can write and manage', () {
      final workspace = Workspace.fromJson({
        'id': 'w1',
        'name': 'Lab',
        'role': 'owner',
        'capabilities': <String>[],
      });
      expect(workspace.canWrite, isTrue);
      expect(workspace.canManage, isTrue);
    });

    test('missing name falls back and raw map is kept', () {
      final workspace = Workspace.fromJson({'id': 'w2', 'role': 'member'});
      expect(workspace.id, 'w2');
      expect(workspace.name, '未命名工作区');
      expect(workspace.raw['role'], 'member');
    });

    test('capabilities decide edit, run and manage independently of legacy role', () {
      final runOnly = Workspace.fromJson({
        'id': 'w3',
        'role': 'member',
        'research_role': 'student',
        'capabilities': ['view', 'run'],
      });
      expect(runOnly.canWrite, isFalse);
      expect(runOnly.canRun, isTrue);

      final viewOnlyAdmin = Workspace.fromJson({
        'id': 'w4',
        'role': 'admin',
        'research_role': 'admin',
        'capabilities': ['view'],
      });
      expect(viewOnlyAdmin.canManage, isFalse);

      final advisor = Workspace.fromJson({
        'id': 'w5',
        'role': 'member',
        'research_role': 'advisor',
        'capabilities': ['view', 'edit', 'manage'],
      });
      expect(advisor.canManage, isTrue);
    });
  });

  group('Project', () {
    test('archived projects are read-only', () {
      final project = Project.fromJson({
        'id': 'p1',
        'name': 'Paper',
        'status': 'archived',
        'version': 3,
        'updated_at': '2026-01-02T03:04:05Z',
      }, workspaceId: 'w1');
      expect(project.archived, isTrue);
      expect(project.active, isFalse);
      expect(project.workspaceId, 'w1');
      expect(project.version, 3);
      expect(project.updatedAt, isNotNull);
    });

    test('missing status defaults to active and version to 1', () {
      final project = Project.fromJson({'id': 'p2', 'name': 'Draft'});
      expect(project.active, isTrue);
      expect(project.version, 1);
    });
  });

  group('Paper', () {
    test('parses current version and parse job', () {
      final paper = Paper.fromJson({
        'id': 'pp1',
        'title': 'A Study',
        'authors': ['Ada', 'Lin'],
        'year': 2025,
        'current_version': {
          'id': 'v1',
          'version_no': 2,
          'original_filename': 'paper.pdf',
          'size_bytes': 1234,
          'page_count': 9,
        },
        'parse_job': {
          'id': 'j1',
          'status': 'failed',
          'error_code': 'parse_failed',
          'error_message': 'bad pdf',
        },
      }, projectId: 'p1');
      expect(paper.projectId, 'p1');
      expect(paper.authors, ['Ada', 'Lin']);
      expect(paper.year, 2025);
      expect(paper.hasPdf, isTrue);
      expect(paper.currentVersion!.versionNo, 2);
      expect(paper.currentVersion!.pageCount, 9);
      expect(paper.parseJob!.failed, isTrue);
      expect(paper.parseJob!.running, isFalse);
    });

    test('imported metadata-only paper has no PDF', () {
      final paper = Paper.fromJson({'id': 'pp2', 'title': 'No File'});
      expect(paper.hasPdf, isFalse);
      expect(paper.authors, isEmpty);
    });
  });

  group('TaskItem', () {
    test('reads permissions and overdue flags', () {
      final task = TaskItem.fromJson({
        'id': 't1',
        'title': 'Review',
        'status': 'blocked',
        'priority': 'high',
        'overdue': 1,
        'version': 4,
        'editable': false,
        'deletable': true,
      });
      expect(task.status, 'blocked');
      expect(task.priority, 'high');
      expect(task.overdue, isTrue);
      expect(task.version, 4);
      expect(task.editable, isFalse);
      expect(task.deletable, isTrue);
    });
  });

  group('Overview', () {
    test('maps totals, projects and progress', () {
      final overview = Overview.fromJson({
        'today': '2026-12-07',
        'totals': {'active_projects': 2, 'papers': 11},
        'projects': [
          {
            'id': 'p1',
            'name': 'Alpha',
            'paper_count': 5,
            'parsed_paper_count': 3,
            'tasks': {'todo': 2, 'done': 6},
            'progress': {'percent': 42.5},
          },
        ],
      });
      expect(overview.today, '2026-12-07');
      expect(overview.totals['papers'], 11);
      expect(overview.projects, hasLength(1));
      expect(overview.projects.single.parsedPaperCount, 3);
      expect(overview.projects.single.tasks['done'], 6);
      expect(overview.projects.single.progressPercent, 42.5);
    });

    test('missing optional blocks stay empty', () {
      final overview = Overview.fromJson({});
      expect(overview.projects, isEmpty);
      expect(overview.nextMeeting, isNull);
      expect(overview.recentEvents, isEmpty);
    });
  });

  group('PaperAgent', () {
    test('template defaults to markdown', () {
      final template = PaperAgentTemplate.fromJson({'id': 13, 'name': 'Word'});
      expect(template.id, 13);
      expect(template.outputFormat, 'markdown');
      expect(template.isPublic, isFalse);
    });

    test('run keeps upstream error', () {
      final run = PaperAgentRun.fromJson({
        'id': 'r1',
        'status': 'failed',
        'error_code': 'paperagent_unreachable',
        'error_message': 'upstream down',
      });
      expect(run.status, 'failed');
      expect(run.errorCode, 'paperagent_unreachable');
      expect(run.errorMessage, 'upstream down');
    });
  });

  group('helpers', () {
    test('optionalInt accepts numeric strings', () {
      expect(optionalInt('42'), 42);
      expect(optionalInt(3.9), 3);
      expect(optionalInt(null), isNull);
    });

    test('boolOf accepts 1 and "true"', () {
      expect(boolOf(1), isTrue);
      expect(boolOf('true'), isTrue);
      expect(boolOf('no', true), isTrue);
      expect(boolOf(null), isFalse);
    });

    test('jsonList rejects non-list values', () {
      expect(jsonList([1, 2]), [1, 2]);
      expect(jsonList({'a': 1}), isEmpty);
    });
  });
}
