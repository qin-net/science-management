export type User = { id: string; email: string; display_name: string };

export type Role = "owner" | "admin" | "member" | "viewer";

export type ResearchRole = "student" | "advisor" | "admin" | "owner" | "external";

export type Capability = "view" | "edit" | "run" | "share" | "manage";

export type Workspace = {
  id: string;
  name: string;
  role: Role;
  research_role?: ResearchRole;
  capabilities?: Capability[];
  expires_at?: string | null;
};

export type Member = {
  user_id: string;
  email: string;
  display_name: string;
  role: Role;
  research_role: ResearchRole;
  capabilities: Capability[];
  expires_at: string | null;
};

export type SharedLiteratureList = {
  id: string;
  name: string;
  description: string;
  version: number;
  item_count: number;
  created_at: string;
  updated_at: string;
};

export type SharedLiteratureItem = {
  paper_id: string;
  project_id: string;
  title: string | null;
  authors: string[];
  year: number | null;
  doi: string | null;
  arxiv_id: string | null;
  venue: string | null;
  citation_key: string | null;
  added_by: string;
  added_at: string;
};

export type SharedLiteraturePage = {
  items: SharedLiteratureItem[];
  total: number;
  offset: number;
  limit: number;
};

export type Project = {
  id: string;
  workspace_id: string;
  name: string;
  goal: string;
  background: string;
  status: "active" | "archived";
  version: number;
  created_at: string;
  updated_at: string;
};

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export type Job = {
  id: string;
  subject_id: string;
  status: JobStatus;
  stage: string | null;
  attempts: number;
  max_attempts: number;
  parser: string;
  cancel_requested: boolean;
  error_code: string | null;
  error_message: string | null;
  result: {
    parser?: string;
    parser_version?: string;
    block_count?: number;
    warnings?: string[];
  };
  created_at: string;
  finished_at: string | null;
};

export type Version = {
  id: string;
  version_no: number;
  sha256: string;
  size_bytes: number;
  original_filename: string;
  page_count: number | null;
  current_parse_job_id: string | null;
  created_at: string;
};

export type Paper = {
  citation_key: string | null;
  id: string;
  project_id: string;
  workspace_id: string;
  title: string | null;
  authors: string[];
  year: number | null;
  doi: string | null;
  arxiv_id: string | null;
  abstract: string | null;
  venue: string | null;
  source_links: {
    open_access_url?: string;
    landing_url?: string;
    openalex_id?: string;
  } | null;
  metadata_provenance: Record<string, string>;
  current_version: Version | null;
  parse_job: Job | null;
  created_at: string;
};

export type PapersPage = {
  items: Paper[];
  total: number;
  offset: number;
  limit: number;
  worker_online: boolean;
};

export type Block = {
  id: string;
  seq: number;
  page_no: number;
  kind: string;
  text: string;
  bbox: [number, number, number, number] | null;
  granularity: "block" | "page";
  content_hash: string;
};

export type PdfBox = [number, number, number, number];

export type PaperStructureItem = {
  id: string;
  seq: number;
  kind: "section_header" | "table";
  title: string | null;
  page_no: number;
  bbox: PdfBox | null;
};

export type PaperStructure = {
  version_id: string;
  parse_job_id: string | null;
  parser: string | null;
  docling_available: boolean;
  truncated: boolean;
  items: PaperStructureItem[];
};

export type VersionReadingState = {
  version_id: string;
  read: boolean;
  read_at: string | null;
};

export type GlyphGeometry = {
  block_id: string;
  boxes: (PdfBox | null)[];
};

export type SelectionGeometry = {
  version_id: string;
  parse_job_id: string | null;
  page_no: number;
  items: GlyphGeometry[];
};

export type BlocksPage = {
  items: Block[];
  total: number;
  offset: number;
  limit: number;
  parsed: boolean;
};

export type ResearchEvent = {
  id: string;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
};

export type SourceName =
  | "arxiv"
  | "openalex"
  | "crossref"
  | "pubmed"
  | "dblp"
  | "semantic_scholar"
  | "ieee"
  | "acm";
/** EXTRA-02: one event in the read-only research time machine. */
export type TimeMachineEvent = {
  id: string;
  event_type: string;
  kind: string;
  label: string;
  object_type: string;
  object_id: string;
  project_id: string;
  project_name: string | null;
  project_archived: boolean;
  actor_id: string | null;
  actor_name: string | null;
  object_route: string | null;
  payload: Record<string, unknown>;
  created_at: string;
};

export type TimeMachinePage = {
  items: TimeMachineEvent[];
  since: string;
  until: string;
  limit: number;
  has_more: boolean;
  next_cursor: string | null;
};

export type SnapshotVersion = {
  object_type: string;
  object_id: string;
  label: string;
  project_id: string | null;
  project_name: string | null;
  version: number;
  version_key: string | null;
  recorded_at: string;
  state: string | null;
  details: Record<string, unknown>;
  object_route: string | null;
};

export type SnapshotUnavailable = {
  object_type: string;
  object_id: string;
  reason: string;
  label: string;
};

export type TimeMachineSnapshot = {
  event_id: string | null;
  as_of: string;
  items: SnapshotVersion[];
  unavailable: SnapshotUnavailable[];
};


export type SourceStatus =
  | "ok"
  | "timeout"
  | "unavailable"
  | "rate_limited"
  | "quota_exhausted"
  | "cooling_down"
  | "throttled"
  | "bad_request"
  | "bad_response"
  | "unauthorized";

export type SourceReport = {
  status: SourceStatus;
  count: number;
  total: number | null;
  cached: boolean;
  fetched_at: string | null;
  duration_ms: number | null;
  message: string | null;
  reason?: string;
  retry_after?: number;
  reset_at?: string;
  until?: string;
  quota?: { remaining_usd: number | null; reset_at: string | null; shared: boolean };
};

export type SearchResult = {
  relevance: number | null;
  title: string | null;
  authors: string[];
  year: number | null;
  venue: string | null;
  doi: string | null;
  arxiv_id: string | null;
  pmid?: string;
  pmcid?: string;
  ieee_id?: string;
  abstract: string | null;
  sources: SourceName[];
  provenance: Record<string, string>;
  conflicts: Record<string, Record<string, number>>;
  missing: string[];
  citations: Record<string, number>;
  open_access_url: string | null;
  landing_url: string | null;
  in_project: string | null;
  similar_to: string[];
  similar_papers: string[];
};

export type SearchResponse = {
  outcome: "results" | "no_match" | "partial" | "all_failed";
  ranking: "reciprocal_rank_fusion" | "multilingual_e5_cosine" | "bge_m3_cosine";
  ranking_status: "semantic" | "disabled" | "busy" | "unavailable" | "budget_exceeded" | "no_text";
  sources: Partial<Record<SourceName, SourceReport>>;
  results: SearchResult[];
};

/** LIT-09: research-question-driven multi-round retrieval. */
export type MultiRoundStopReason = "max_rounds" | "no_new_results" | "model_fallback";

export type MultiRoundQuery = {
  query: string;
  rationale: string;
  status: "results" | "no_match" | "partial" | "all_failed";
  result_count: number;
  new_count: number;
  sources: Partial<Record<SourceName, SourceReport>>;
};

export type MultiRoundRound = {
  round: number;
  new_count: number;
  queries: MultiRoundQuery[];
};

export type MultiRoundProvenance = {
  round: number;
  query: string;
  sources: SourceName[];
};

export type MultiRoundResult = Omit<SearchResult, "relevance"> & {
  provenance_queries: MultiRoundProvenance[];
  why: string;
};

export type MultiRoundSourceError = {
  round: number;
  query: string;
  source: SourceName;
  status: SourceStatus;
  message: string | null;
  reason?: string;
};

export type MultiRoundResponse = {
  mode: "model" | "keyword_fallback";
  fallback_reason: string | null;
  stop_reason: MultiRoundStopReason;
  question: string;
  language: "zh" | "en";
  max_rounds: number;
  max_results: number;
  truncated: boolean;
  total_queries: number;
  rounds: MultiRoundRound[];
  source_errors: MultiRoundSourceError[];
  results: MultiRoundResult[];
};

export type NoteKind = "project" | "paper" | "annotation";
export type NoteBodyFormat = "plain" | "markdown";

export type NoteAnchorSegment = {
  page_no: number;
  text: string;
  block_id: string | null;
  bbox: [number, number, number, number] | null;
  granularity: "block" | "page";
  /** Character offsets into `text`, when the note marks part of the block (specs/011). */
  range: [number, number] | null;
  /** The text of that range, cut by the server; null for a whole-block note. */
  quote: string | null;
  range_bbox: PdfBox | null;
};

export type NoteAnchor = NoteAnchorSegment & {
  version_id: string;
  version_no: number;
  status: "located" | "stale" | "unparsed";
  parse_job_id: string | null;
  segments: NoteAnchorSegment[] | null;
};

export type Note = {
  id: string;
  kind: NoteKind;
  paper_id: string | null;
  paper_title: string | null;
  author_id: string;
  author_name: string;
  body: string;
  body_format: NoteBodyFormat;
  version: number;
  editable: boolean;
  deletable: boolean;
  anchor: NoteAnchor | null;
  created_at: string;
  updated_at: string;
};

export type NotesPage = { items: Note[]; total: number; offset: number; limit: number };

export type TaskStatus = "todo" | "doing" | "blocked" | "done" | "cancelled";
export type TaskPriority = "low" | "normal" | "high";

export type TaskReference = { id: string; title: string; status: TaskStatus };

export type Task = {
  id: string;
  title: string;
  description: string;
  status: TaskStatus;
  priority: TaskPriority;
  blocked_reason: string | null;
  assignee_id: string | null;
  assignee_name: string | null;
  assignee_active: boolean | null;
  start_date: string | null;
  due_date: string | null;
  overdue: boolean;
  paper_id: string | null;
  paper_title: string | null;
  origin: "user" | "ai_draft";
  created_by: string;
  created_by_name: string;
  completed_at: string | null;
  version: number;
  editable: boolean;
  deletable: boolean;
  dependencies: TaskReference[];
  created_at: string;
  updated_at: string;
};

export type TasksPage = {
  items: Task[];
  total: number;
  offset: number;
  limit: number;
  counts: Record<TaskStatus | "overdue", number>;
};

export type ReadingCoverage = {
  current_versions: number;
  read_versions: number;
};

export type OverviewTopicCoverage = {
  term: string;
  papers: number;
  read_papers: number;
};

export type OverviewProject = {
  id: string;
  name: string;
  status: "active" | "archived";
  paper_count: number;
  parsed_paper_count: number;
  noted_paper_count: number;
  tasks: Record<TaskStatus | "overdue", number>;
  reading_coverage?: ReadingCoverage;
  reading_topics?: OverviewTopicCoverage[];
  writing_progress?: {
    manuscripts: number;
    outline_only: number;
    drafted: number;
    unknown: number;
    tracked_manuscripts: number;
    chapters: number;
    confirmed_chapters: number;
    current_citations: number;
    unchecked_citations: number;
    latest_saved_at: string | null;
  };
  progress?: {
    completed_tasks: number;
    eligible_tasks: number;
    percent: number | null;
    waiting_tasks: number;
    overdue_tasks: number;
    empty_reason: "no_tasks" | "all_cancelled" | null;
    milestones?: {
      accepted: number;
      planned: number;
      overdue: number;
    };
  } | null;
  last_activity_at: string | null;
};

export type OverviewTask = {
  id: string;
  title: string;
  status: TaskStatus;
  priority: TaskPriority;
  due_date: string | null;
  overdue: boolean;
  project_id: string;
  project_name: string;
  dependencies: TaskReference[];
};

export type Milestone = {
  id: string;
  project_id: string;
  version: number;
  current_version: number;
  title: string;
  criteria: string;
  due_date: string | null;
  state: "planned" | "accepted" | "archived";
  verification: string | null;
  updated_by: string;
  updated_at: string;
};

export type MilestonesPage = { items: Milestone[]; total: number };

export type OverviewEvent = {
  id: string;
  event_type: string;
  project_id: string | null;
  project_name: string | null;
  actor_name: string | null;
  created_at: string;
  milestone_id?: string | null;
  milestone_version?: number | null;
};

export type OverviewDay = {
  date: string;
  total: number;
  papers: number;
  notes: number;
  tasks: number;
  projects: number;
  meetings: number;
};

export type Meeting = {
  id: string;
  title: string;
  starts_at: string;
  location: string | null;
  timezone: string | null;
  repeat_weeks: 1 | 2 | null;
  repeat_until: string | null;
  duration_minutes: number | null;
  cancelled_at: string | null;
  occurrences: MeetingOccurrence[];
  past: boolean;
  created_by: string;
  created_by_name: string;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_at: string;
  updated_at: string;
};

export type MeetingOccurrence = { id: string; original_starts_at: string; starts_at: string; ends_at: string | null };

export type MeetingsPage = { items: Meeting[]; total: number };

export type OverviewMeeting = {
  id: string;
  title: string;
  starts_at: string;
  location: string | null;
  project_id: string;
  project_name: string;
  seconds_until: number;
  timezone: string | null;
  occurrence_id: string | null;
};

export type SubmissionDeadline = {
  id: string;
  project_id: string;
  venue: string;
  deadline_at: string;
  timezone: string;
  date_source: string;
  verified_at: string | null;
  seconds_until: number;
  past: boolean;
  created_by: string;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_at: string;
  updated_at: string;
};

export type SubmissionDeadlinesPage = { items: SubmissionDeadline[]; total: number };

export type OverviewSubmission = {
  id: string;
  venue: string;
  deadline_at: string;
  project_id: string;
  project_name: string;
  seconds_until: number;
  timezone: string;
  date_source: string;
  verified_at: string | null;
};

export type Overview = {
  today: string;
  reading_coverage?: ReadingCoverage;
  task_progress_at?: string;
  totals: {
    active_projects: number;
    archived_projects: number;
    papers: number;
    open_tasks: number;
    overdue_tasks: number;
    parsed_papers: number;
    noted_papers: number;
  };
  projects: OverviewProject[];
  my_tasks: { total: number; items: OverviewTask[] };
  recent_events: OverviewEvent[];
  activity: OverviewDay[];
  next_meeting: OverviewMeeting | null;
  next_submission: OverviewSubmission | null;
};

export type CapabilityWindow = {
  since: string | null;
  until: string;
  basis: "current_versions" | "current_manuscripts" | "current_tasks" | "last_90_days";
};

export type CapabilityEvidence = { key: string; label: string; count: number };

export type CapabilityDimension = {
  key: "reading" | "notes" | "writing" | "tasks" | "experiments" | "collaboration";
  label: string;
  scope: "user" | "workspace";
  status: "ok" | "insufficient";
  reason: string | null;
  numerator: number;
  denominator: number;
  percent: number | null;
  sample_size: number;
  minimum_sample: number;
  unit: string;
  window: CapabilityWindow;
  rule: string;
  evidence: CapabilityEvidence[];
};

export type CapabilityProfile = {
  generated_at: string;
  dimensions: CapabilityDimension[];
  summary: {
    total: number;
    measured: number;
    insufficient: number;
    headline: string;
    rule: string;
  };
};

export type DnaDimensionKey =
  | "reading"
  | "experiment"
  | "code"
  | "writing"
  | "expression"
  | "management"
  | "method";

export type DnaEvidence = {
  key: string;
  label: string;
  count: number;
  ids: string[];
  truncated: boolean;
};

export type DnaDimension = {
  key: DnaDimensionKey;
  label: string;
  scope: "user" | "workspace";
  definition: string;
  formula: string;
  cap: number;
  target: number;
  raw: number;
  value: number | null;
  status: "measured" | "no_data";
  data_coverage: boolean;
  empty_reason: string | null;
  window: {
    since: string | null;
    until: string;
    basis: "current_pdfs" | "current_manuscripts" | "last_90_days";
  };
  evidence: DnaEvidence[];
};

export type DnaSelfAssessmentPolicy = {
  persisted: boolean;
  range_min: number;
  range_max: number;
  note: string;
};

export type ResearchDna = {
  generated_at: string;
  scope: "workspace" | "project";
  project_id: string | null;
  dimensions: DnaDimension[];
  summary: {
    total: number;
    measured: number;
    no_data: number;
    headline: string;
    rule: string;
  };
  self_assessment: DnaSelfAssessmentPolicy;
  disclaimer: string;
};

export type DnaSelfAssessmentEntry = {
  key: DnaDimensionKey;
  score: number;
  note: string;
};

export type DnaSelfAssessmentResult = DnaSelfAssessmentPolicy & {
  assessments: DnaSelfAssessmentEntry[];
};

export type Evidence = {
  block_id: string;
  paper_id: string;
  paper_title: string | null;
  version_id: string;
  seq: number;
  page_no: number;
  text: string;
  range?: [number, number] | null;
  range_bbox?: PdfBox | null;
};

export type AnswerSegment = { text: string; supported: boolean; evidence: Evidence[] };

export type Answer = {
  answerable: boolean;
  segments: AnswerSegment[];
  unavailable: { paper_id: string; paper_title: string | null; reason: string }[];
  dropped_citations: number;
  retrieved?: boolean;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type SurveyReference = {
  paper_id: string;
  paper_title: string | null;
  authors: string[];
  year: number | null;
  doi: string | null;
  arxiv_id: string | null;
  version_id: string;
};

export type SurveyEvidence = {
  paper_id: string;
  paper_title: string | null;
  version_id: string;
  block_id: string;
  seq: number;
  page_no: number;
  quote: string;
  range: [number, number];
  range_bbox: PdfBox | null;
};

export type SurveySection = {
  heading: string;
  text: string;
  references: SurveyReference[];
  evidence: SurveyEvidence[];
};

export type Survey = {
  title: string;
  introduction: SurveySection;
  sections: SurveySection[];
  future_directions: SurveySection;
  references: SurveyReference[];
};

export type SurveyResult = {
  status: "completed" | "empty";
  empty_reason: "no_papers" | "no_parsed_papers" | "no_text" | null;
  unavailable: { paper_id: string; paper_title: string | null; reason: string }[];
  topic: string | null;
  survey: Survey | null;
  dropped_references: number;
  dropped_citations: number;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
  generated_at: string | null;
};

export type Motivation = {
  author_statements: AnswerSegment[];
  interpretations: AnswerSegment[];
  dropped_statements: number;
  dropped_citations: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type ReferenceEntry = {
  index: number;
  number: number | null;
  label: string | null;
  authors: string[];
  title: string | null;
  venue: string | null;
  year: number | null;
  doi: string | null;
  doi_status: "missing" | "unverified" | "invalid_format";
  raw_text: string;
  missing_fields: string[];
  cited: boolean;
  page_no: number | null;
  evidence: Evidence[];
};

export type CitationOccurrence = {
  raw_marker: string;
  style: "numeric" | "author_year";
  page_no: number;
  author_surname: string | null;
  year: number | null;
  matched: boolean;
  confidence: "high" | "medium" | "low" | null;
  ambiguous: boolean;
  reference_indices: number[];
  reference_labels: string[];
  unresolved_numbers: number[];
  evidence: Evidence[];
};

export type UnmatchedMarker = {
  raw_marker: string;
  style: "numeric" | "author_year";
  reason: "no_matching_reference" | "partial_numbers" | "ambiguous";
  page_no: number;
  unresolved_numbers: number[];
  evidence: Evidence[];
};

export type ReferenceAnalysis = {
  paper_id: string;
  version_id: string;
  version_no: number;
  parse_job_id: string;
  generated_at: string;
  mode: "parsed_blocks" | "grobid";
  grobid: {
    configured: boolean;
    status: "used" | "not_configured" | "failed" | "empty";
    detail: string | null;
  };
  references: ReferenceEntry[];
  citations: CitationOccurrence[];
  unmatched_markers: UnmatchedMarker[];
  uncited_references: number[];
  counts: {
    references: number;
    citations: number;
    matched_citations: number;
    unmatched_citations: number;
    uncited_references: number;
  };
  truncated: boolean;
  empty_reason: "no_references" | "no_text" | null;
  warnings: string[];
};

export type LimitationItem = {
  text: string;
  quote: string | null;
  evidence: Evidence[];
};

export type Limitations = {
  paper_id: string;
  version_id: string;
  version_no: number;
  parse_fingerprint: string;
  coverage: string;
  author_stated: LimitationItem[];
  model_inferred: LimitationItem[];
  author_stated_not_found: boolean;
  model_inferred_not_found: boolean;
  dropped_statements: number;
  dropped_inferred: number;
  dropped_citations: number;
  warnings: string[];
  prompt_version: number;
  model: string;
  model_settings: string;
  generated_at: string;
  cached: boolean;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type DailyReportSource = {
  id: string;
  event_type: string;
  label: string;
  title: string | null;
  project_id: string | null;
  project_name: string | null;
  actor_name: string | null;
  object_type: string;
  object_id: string;
  created_at: string;
};

export type DailyReportSection = {
  heading: string;
  items: { text: string; source_ids: string[] }[];
};

export type DailyReport = {
  status: "completed" | "empty";
  generated_at: string;
  date: string;
  reason: "no_events" | null;
  truncated: boolean;
  sources: DailyReportSource[];
  report: {
    summary: string;
    sections: DailyReportSection[];
    dropped_sources: number;
    dropped_items: number;
    model: string;
    usage: { input_tokens: number | null; output_tokens: number | null };
  } | null;
};

export type ExperimentDesignItem = {
  text: string;
  inferred: boolean;
  evidence: Evidence[];
};

export type ExperimentDesign = {
  version_id: string;
  parse_job_id: string | null;
  generated_at: string;
  baselines: ExperimentDesignItem[];
  datasets: ExperimentDesignItem[];
  metrics: ExperimentDesignItem[];
  ablations: ExperimentDesignItem[];
  conditions: ExperimentDesignItem[];
  limitations: ExperimentDesignItem[];
  dropped_items: number;
  dropped_quotes: number;
  dropped_citations: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type FormulaSymbol = {
  symbol: string;
  meaning: string | null;
  shape: string | null;
  dimension_names: string[];
  inferred: boolean;
  evidence: Evidence[];
};

export type FormulaStatement = {
  statement: string;
  evidence: Evidence[];
};

export type FormulaItem = {
  text: string;
  inferred: boolean;
  evidence: Evidence[];
};

export type FormulaAnalysis = {
  version_id: string;
  parse_job_id: string | null;
  generated_at: string;
  focus_block_id: string;
  focus_page_no: number;
  focus_excerpt: string | null;
  symbols: FormulaSymbol[];
  formulas: FormulaStatement[];
  steps: FormulaItem[];
  assumptions: FormulaItem[];
  not_found: boolean;
  dropped_items: number;
  dropped_quotes: number;
  dropped_citations: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type TaskDraft = {
  title: string;
  description: string;
  priority: TaskPriority;
  rationale: string;
  supported: boolean;
  evidence: Evidence[];
  after_tasks: TaskReference[];
  after_drafts: number[];
};

export type TaskDrafts = {
  drafts: TaskDraft[];
  dropped_drafts: number;
  dropped_references: number;
  tasks_sent: number;
  tasks_open: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type SearchKeyword = { language: "en" | "zh"; text: string };

export type SearchPlan = {
  id: string;
  query: string;
  topic: string;
  field: string;
  year_from: number | null;
  year_to: number | null;
  keywords: SearchKeyword[];
  model: string;
  created_at: string;
  can_delete: boolean;
};

export type SearchPlanResult = {
  plan: SearchPlan;
  dropped_keywords: number;
  dropped_fields: number;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type Translation = {
  block_id: string;
  text: string;
  model: string;
  created_at: string;
  stale: boolean;
};

export type GlossaryLanguage = "zh" | "en";

export type GlossaryTerm = {
  id: string;
  language: GlossaryLanguage;
  source: string;
  target: string;
  created_at: string;
  updated_at: string;
};

export type GlossaryPage = { items: GlossaryTerm[]; total: number };

export type TranslationsResult = {
  items: Translation[];
  remaining: string[];
  missing: string[];
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};

export type MemoryKind = "direction" | "preference";

export type Memory = {
  id: string;
  kind: MemoryKind;
  text: string;
  origin: "stated" | "inferred";
  basis: { project_id: string; name: string }[];
  version: number;
  created_at: string;
  updated_at: string;
};

export type MemoriesPage = { items: Memory[]; total: number; limit: number };

export type MemoryInferResult = {
  added: Memory[];
  dropped: number;
  projects_sent: number;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type ProjectAnalyticsTasks = {
  todo: number;
  doing: number;
  blocked: number;
  done: number;
  cancelled: number;
  open: number;
  overdue: number;
  blocked_count: number;
  waiting_prerequisite: number;
  cancelled_prerequisite: number;
  completed_tasks: number;
  eligible_tasks: number;
  percent: number | null;
  empty_reason: "no_tasks" | "all_cancelled" | null;
};

export type ProjectAnalyticsMilestones = {
  planned: number;
  accepted: number;
  archived: number;
  overdue: number;
  empty_reason: "no_milestones" | null;
};

export type ProjectAnalyticsSubmissionItem = {
  id: string;
  venue: string;
  deadline_at: string;
  days_left: number;
  timezone: string;
  date_source: string;
};

export type ProjectAnalyticsSubmission = {
  upcoming: ProjectAnalyticsSubmissionItem | null;
  empty_reason: "no_upcoming_submission" | null;
};

export type ProjectAnalyticsRun = {
  id: string;
  name: string;
  outcome: "completed" | "failed";
  created_at: string;
};

export type ProjectAnalyticsExperiments = {
  completed: number;
  failed: number;
  total: number;
  window: "all_recorded";
  example_limit: number;
  latest: ProjectAnalyticsRun[];
  empty_reason: "no_runs" | null;
};

export type ProjectAnalyticsRiskExample = { id: string; name: string };

export type ProjectAnalyticsRisk = {
  id: string;
  severity: "critical" | "warning" | "info";
  count: number;
  message_zh: string;
  examples: ProjectAnalyticsRiskExample[];
};

export type ProjectAnalytics = {
  project_id: string;
  project_status: "active" | "archived";
  read_only: boolean;
  generated_at: string;
  today: string;
  tasks: ProjectAnalyticsTasks;
  milestones: ProjectAnalyticsMilestones;
  submission: ProjectAnalyticsSubmission;
  experiments: ProjectAnalyticsExperiments;
  risks: ProjectAnalyticsRisk[];
  risks_empty_reason: "no_risks" | null;
};

export type GoalType = "paper_submission" | "thesis_chapter" | "experiment_campaign";

export type PlanPhase = {
  id: string;
  title: string;
  rationale_zh: string;
  start_date: string;
  due_date: string;
};

export type PlanMilestone = {
  client_id: string;
  phase_id: string;
  title: string;
  criteria: string;
  due_date: string;
  rationale_zh: string;
};

export type PlanTaskItem = {
  client_id: string;
  phase_id: string;
  title: string;
  priority: TaskPriority;
  due_date: string;
  dependency_client_ids: string[];
  rationale_zh: string;
};

export type GoalPlan = {
  kind: "proposal";
  project_id: string;
  project_name: string;
  goal_type: GoalType;
  target_date: string;
  today: string;
  generated_at: string;
  horizon_days: number;
  total_days: number;
  saturated: boolean;
  saturation_reason_zh: string | null;
  disclaimer_zh: string;
  basis_zh: string;
  constraints: string[];
  phases: PlanPhase[];
  milestones: PlanMilestone[];
  tasks: PlanTaskItem[];
};

export type AdjustmentProgress = {
  completed_tasks: number;
  eligible_tasks: number;
  percent: number | null;
  waiting_tasks: number;
  overdue_tasks: number;
  milestones: { accepted: number; planned: number; overdue: number };
  empty_reason: "no_tasks" | "all_cancelled" | null;
};

export type AdjustmentEvidence = {
  object_type: "task" | "milestone" | "submission" | "user";
  id: string;
  name: string;
  due_date: string | null;
  status: string | null;
  count: number | null;
};

export type AdjustmentChange = {
  object_type: "task" | "milestone";
  object_id: string;
  expected_version: number;
  due_date: string | null;
  status: "doing" | null;
  assignee_id: string | null;
};

export type AdjustmentSuggestion = {
  id: string;
  kind:
    | "overdue_milestone"
    | "overdue_task"
    | "critical_path_task"
    | "slipping_target"
    | "workload_imbalance";
  severity: "critical" | "warning" | "info";
  title_zh: string;
  rationale_zh: string;
  evidence: AdjustmentEvidence[];
  change: AdjustmentChange;
};

export type ProjectAdjustments = {
  project_id: string;
  project_status: "active" | "archived";
  read_only: boolean;
  generated_at: string;
  today: string;
  basis_zh: string;
  suggestion_limit: number;
  evidence_limit: number;
  progress: AdjustmentProgress;
  suggestions: AdjustmentSuggestion[];
  suggestions_empty_reason: "no_suggestions" | null;
};

export type ProjectMemoryKind = "fact" | "context" | "preference" | "constraint";

export type MemorySourceRef = {
  object_type:
    | "paper"
    | "note"
    | "task"
    | "meeting"
    | "submission"
    | "milestone"
    | "decision";
  object_id: string;
  label: string | null;
};

export type ProjectMemory = {
  id: string;
  project_id: string;
  kind: ProjectMemoryKind;
  title: string;
  body: string;
  source_refs: MemorySourceRef[];
  created_by: string;
  updated_by: string;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_at: string;
  updated_at: string;
};

export type ProjectMemoriesPage = {
  items: ProjectMemory[];
  total: number;
  offset: number;
  limit: number;
};

export type ProjectMemoryContext = {
  items: ProjectMemory[];
  total: number;
  limit: number;
};

export type DecisionStatus = "open" | "superseded" | "revisit";

export type Decision = {
  id: string;
  project_id: string;
  title: string;
  decision: string;
  rationale: string;
  alternatives: string;
  status: DecisionStatus;
  decided_at: string;
  review_at: string | null;
  due: boolean;
  created_by: string;
  updated_by: string;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_at: string;
  updated_at: string;
};

export type DecisionsPage = {
  items: Decision[];
  total: number;
  offset: number;
  limit: number;
};

export type RemindersPage = {
  items: Decision[];
  total: number;
  now: string;
  horizon_days: number;
};

export type WorkspaceReminder = Decision & { project_name: string };

export type WorkspaceRemindersPage = {
  items: WorkspaceReminder[];
  total: number;
  now: string;
  horizon_days: number;
};

export type PaperFigure = {
  id: string;
  kind: "figure" | "table";
  label: string;
  page_no: number;
  caption: string;
  caption_bbox: number[] | null;
  bbox: number[] | null;
  has_image: boolean;
};

export type PaperFigures = { parsed: boolean; extracted: boolean; items: PaperFigure[] };

/** Matrix trend timeline (specs/matrix-trend-timeline). Derived from papers + matrix cells. */
export type TrendSource = {
  block_id: string;
  version_id: string;
  page_no: number;
  status: "current" | "superseded_version" | "superseded_parse" | "missing";
};

export type TrendLabel = {
  dimension: "method" | "dataset" | "innovation";
  text: string;
  truncated: boolean;
  cell_version: number;
  source: TrendSource | null;
};

export type TrendPaper = {
  paper_id: string;
  title: string | null;
  year: number | null;
  venue: string | null;
  labels: TrendLabel[];
};

export type TrendBucket = { year: number | null; count: number; papers: TrendPaper[] };

export type TrendTimeline = {
  buckets: TrendBucket[];
  first_appearances: {
    method: { text: string; year: number }[];
    dataset: { text: string; year: number }[];
  };
  total_papers: number;
  included_papers: number;
  limit: number;
  truncated: boolean;
  empty_reason: "no_papers" | "no_years" | null;
};

export type LabEmptyState = {
  code: "corpus_too_small" | "no_papers";
  message: string;
  required_parsed_papers: number;
  available_parsed_papers: number;
};

export type LabCorpus = {
  paper_count: number;
  parsed_paper_count: number;
  matrix_cell_count: number;
  papers_with_matrix: number;
  minimum_parsed_papers: number;
  ready: boolean;
  truncated: boolean;
  unavailable: {
    paper_id: string;
    title: string | null;
    reason: "no_file" | "not_parsed";
  }[];
  empty: LabEmptyState | null;
};

export type LabPaperRef = {
  paper_id: string;
  title: string | null;
  year: number | null;
  venue: string | null;
  parsed: boolean;
};

export type LabScore = {
  score: number | null;
  status: "scored" | "evidence_insufficient";
  reason: string | null;
  inputs: Record<string, number>;
  rationale: string;
};

export type LabReport = {
  status: "ok" | "insufficient_corpus";
  generated_at: string;
  scope: {
    paper_count: number;
    parsed_paper_count: number;
    matrix_cell_count: number;
    included_papers: number;
    truncated: boolean;
  };
  directions: {
    name: string;
    summary: string;
    representative_papers: (LabPaperRef & { reason: string })[];
    evolution: {
      paper_id: string;
      title: string | null;
      year: number;
      contribution: string;
    }[];
  }[];
  gaps: {
    description: string;
    kind: "stated_limitation" | "missing_comparison";
    evidence: {
      paper_id: string;
      title: string | null;
      quote: string;
      page_no: number | null;
    }[];
  }[];
  candidate_questions: {
    rank: number;
    question: string;
    rationale: string;
    gap_index: number | null;
    gap_description: string | null;
    evidence: LabPaperRef[];
    novelty: LabScore;
    feasibility: LabScore;
    rank_score: number | null;
    unknowns: string[];
    validation_path: string;
  }[];
  risks: string[];
  next_actions: string[];
  rubric: {
    version: string;
    novelty_formula: string;
    feasibility_formula: string;
    note: string;
  };
  dropped_references: number;
  empty: LabEmptyState | null;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};

export type ProtocolTemplateId = "accuracy" | "macro_f1" | "mse" | "mae" | "r2";

export type ProtocolUnknownSection =
  | "objective"
  | "hypothesis"
  | "independent_variables"
  | "dependent_variables"
  | "controls"
  | "dataset"
  | "metrics"
  | "statistical_method"
  | "seeds"
  | "compute_resources"
  | "stopping_conditions"
  | "ablation_plan";

export type ProtocolMetricSpec = {
  name: string;
  definition: string;
  direction: "higher_is_better" | "lower_is_better";
};

export type ProtocolAblationSpec = {
  name: string;
  change: string;
  expected_effect: string;
};

export type ProtocolDatasetContent = {
  name: string;
  split_protocol: string;
  split: {
    method: "random" | "stratified" | "temporal";
    future_free: boolean;
    ratios: { train: number; validation: number; test: number };
  };
};

export type ProtocolTrainingConfig = {
  optimizer: "sgd" | "adam" | "adamw" | "rmsprop";
  epochs: number;
  batch_size: number;
  seed: number;
  hyperparameters: {
    name: string;
    minimum: number;
    maximum: number;
    step?: number | null;
  }[];
};

export type ExperimentProtocolContent = {
  objective: string;
  hypothesis: string;
  independent_variables: string[];
  dependent_variables: string[];
  controls: string[];
  dataset: ProtocolDatasetContent | null;
  metrics: ProtocolMetricSpec[];
  statistical_method: string;
  seeds: number[];
  compute_resources: string;
  stopping_conditions: string[];
  ablation_plan: ProtocolAblationSpec[];
  unknowns: ProtocolUnknownSection[];
  evaluation_template_id: ProtocolTemplateId;
  config: ProtocolTrainingConfig;
};

export type ExperimentProtocolVersion = {
  id: string;
  version_no: number;
  created_by: string;
  created_at: string;
  content: ExperimentProtocolContent;
};

export type ExperimentProtocolSummary = {
  id: string;
  project_id: string;
  name: string;
  latest_version: number;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type ExperimentProtocolsPage = {
  items: ExperimentProtocolSummary[];
  total: number;
  offset: number;
  limit: number;
};

export type ExperimentProtocol = ExperimentProtocolSummary & {
  versions: ExperimentProtocolVersion[];
  versions_truncated: boolean;
};

export type ProtocolEvaluationMetric = {
  name: string;
  label: string;
  value: number | null;
  unit: string;
};

export type ProtocolEvaluation = {
  template_id: ProtocolTemplateId;
  template_version: string;
  definition: string;
  metrics: ProtocolEvaluationMetric[];
  result_template: {
    columns: { key: string; label: string; unit: string }[];
    aggregation: string;
    unit: string;
  };
  note: string | null;
  template_check: boolean;
  persisted: boolean;
};

export type EvaluationTemplate = {
  id: ProtocolTemplateId;
  version: string;
  label: string;
  kind: "classification" | "regression";
  definition: string;
  result_template: {
    columns: { key: string; label: string; unit: string }[];
    aggregation: string;
    unit: string;
  };
};

// --- Meeting recording, transcript, minutes and virtual advisor (MEET-07/08/09/12) -----------

export type RecordingConsent = {
  granted: boolean;
  granted_at: string | null;
  revoked_at: string | null;
  granted_by: string | null;
  granted_by_name: string | null;
  note: string | null;
};

export type AdapterStatus = {
  available: boolean;
  provider: string;
  reason: string | null;
  fallback: string | null;
};

export type RecordingSession = {
  id: string;
  status: "recording" | "stopped";
  started_at: string;
  ended_at: string | null;
  started_by: string;
  started_by_name: string;
  last_seq: number;
  next_sequence: number;
  chunk_count: number;
  total_bytes: number;
};

export type RecordingStatus = {
  consent: RecordingConsent | null;
  asr: AdapterStatus;
  tts: AdapterStatus;
  active_session: RecordingSession | null;
  sessions: RecordingSession[];
  can_record: boolean;
};

export type RecordingChunk = {
  sequence: number;
  size_bytes: number;
  sha256: string;
  duplicate: boolean;
  next_sequence: number;
  chunk_count: number;
  total_bytes: number;
};

export type TranscriptSegment = {
  id: string;
  sequence: number;
  start_ms: number;
  end_ms: number;
  text: string;
  speaker_id: string;
  speaker_name: string | null;
  source: "browser_speech" | "manual";
  created_at: string;
};

export type TranscriptSpeaker = {
  speaker_id: string;
  display_name: string | null;
  segment_count: number;
};

export type Transcript = {
  items: TranscriptSegment[];
  speakers: TranscriptSpeaker[];
  total: number;
  offset?: number;
  limit?: number;
  has_more?: boolean;
  next_offset?: number | null;
};

export type MinutesItem = {
  text: string;
  at_ms: number | null;
  segment_id: string | null;
};

export type MinutesRevision = {
  revision_no: number;
  status: "provisional" | "final";
  immutable: boolean;
  minutes: string;
  key_questions: MinutesItem[];
  highlights: MinutesItem[];
  created_by: string;
  created_by_name: string;
  created_at: string;
  finalized_at: string | null;
};

export type MeetingMinutes = {
  provisional: MinutesRevision | null;
  final: MinutesRevision | null;
  revisions: MinutesRevision[];
};

export type AdvisorCitation = {
  segment_id: string;
  sequence: number;
  start_ms: number;
  end_ms: number;
  speaker_id: string;
  quote: string;
};

export type AdvisorTurn = {
  id: string;
  question: string;
  answer: string;
  answerable: boolean;
  citations: AdvisorCitation[];
  dropped_citations: number;
  input_kind: "text" | "asr";
  input_note: string | null;
  tts_available: boolean;
  tts_fallback: string;
  label: string;
  model: string | null;
  created_at: string;
};

export type AdvisorTurns = { items: AdvisorTurn[]; total: number };

export type OutcomeStage =
  | "draft"
  | "submitted"
  | "under_review"
  | "revision"
  | "accepted"
  | "published"
  | "withdrawn";

export type OutcomeHistory = {
  id: string;
  from_stage: OutcomeStage | null;
  to_stage: OutcomeStage;
  actor_id: string;
  actor_name: string;
  reason: string | null;
  created_at: string;
};

export type OutcomeManuscript = {
  manuscript_id: string;
  question_id: string;
  version_no: number;
  title: string;
};

export type ProjectOutcome = {
  id: string;
  project_id: string;
  title: string;
  venue: string;
  stage: OutcomeStage;
  manuscript_version_id: string | null;
  manuscript: OutcomeManuscript | null;
  submitted_on: string | null;
  revised_on: string | null;
  accepted_on: string | null;
  published_on: string | null;
  doi: string | null;
  doi_status: "not_registered" | "unverified";
  code_url: string | null;
  data_url: string | null;
  notes: string;
  version: number;
  created_by: string;
  updated_by: string;
  editable: boolean;
  created_at: string;
  updated_at: string;
  history: OutcomeHistory[];
};

export type ProjectOutcomesPage = {
  items: ProjectOutcome[];
  total: number;
  truncated?: boolean;
};

export type ManuscriptVersionOption = {
  id: string;
  manuscript_id: string;
  question_id: string;
  question: string;
  version_no: number;
  title: string;
  created_at: string;
};

export type ManuscriptVersionOptions = { items: ManuscriptVersionOption[]; total: number };

export type DoiVerification = {
  doi: string | null;
  status: "not_registered" | "unverified" | "verified";
  source: string | null;
  metadata: Record<string, string> | null;
  message: string;
};

// TEAM-04/05/06: team hub, team daily report and collaboration recommendations.

export type TeamProjectStatus = "active" | "archived";

export type TeamHubProject = {
  id: string;
  name: string;
  status: TeamProjectStatus;
  updated_at: string;
  read_only: boolean;
  href: string;
};

export type TeamHubProjects = {
  total: number;
  active: number;
  archived: number;
  items: TeamHubProject[];
  truncated: boolean;
};

export type TeamHubMeeting = {
  meeting_id: string;
  occurrence_id: string | null;
  title: string;
  project_id: string;
  project_name: string;
  project_status: TeamProjectStatus;
  starts_at: string;
  href: string;
};

export type TeamHubOutcome = {
  title: string;
  detail: string | null;
  project_id: string;
  project_name: string;
  project_status: TeamProjectStatus;
  at: string;
  version: number | null;
  href: string;
};

export type TeamHubResource = {
  project_id: string;
  project_name: string;
  project_status: TeamProjectStatus;
  datasets: number;
  environments: number;
  artifacts: number;
  href: string;
};

export type TeamHubFeedback = {
  kind: "problem" | "discussion";
  label: string;
  text: string;
  text_truncated: boolean;
  project_id: string;
  project_name: string;
  project_status: TeamProjectStatus;
  report_id: string;
  period_start: string;
  period_end: string;
  version: number;
  at: string;
  href: string;
};

export type TeamHub = {
  workspace_id: string;
  generated_at: string;
  project_filter: "active" | "archived" | "all";
  limit: number;
  recent_days: number;
  projects: TeamHubProjects;
  meetings: {
    upcoming: TeamHubMeeting[];
    recent: TeamHubMeeting[];
    truncated_upcoming: boolean;
    truncated_recent: boolean;
  };
  outcomes: {
    manuscripts: TeamHubOutcome[];
    deliveries: TeamHubOutcome[];
    submissions: TeamHubOutcome[];
    truncated_manuscripts: boolean;
    truncated_deliveries: boolean;
    truncated_submissions: boolean;
  };
  resources: {
    datasets: number;
    environments: number;
    artifacts: number;
    items: TeamHubResource[];
    truncated: boolean;
  };
  feedback: { items: TeamHubFeedback[]; truncated: boolean; note: string };
  privacy_note: string;
};

export type TeamReportItem = {
  event_id: string;
  event_type: string;
  label: string;
  title: string | null;
  project_id: string;
  project_name: string;
  project_status: TeamProjectStatus;
  actor_id: string | null;
  actor_name: string;
  object_type: string;
  object_id: string;
  href: string;
  created_at: string;
};

export type TeamDailyReport = {
  workspace_id: string;
  generated_at: string;
  status: "ok" | "empty";
  reason: "no_activity" | null;
  window: {
    start: string;
    end: string;
    timezone: "UTC" | "Asia/Shanghai";
    start_at: string;
    end_at: string;
    days: number;
  };
  totals: {
    events: number;
    members: number;
    projects: number;
    days: number;
    truncated: boolean;
    note: string;
  };
  items: TeamReportItem[];
  by_member: {
    actor_id: string | null;
    actor_name: string;
    event_count: number;
    event_ids: string[];
  }[];
  by_project: {
    project_id: string;
    project_name: string;
    project_status: TeamProjectStatus;
    event_count: number;
    event_ids: string[];
  }[];
  privacy_note: string;
};

export type OverlapEvidence = {
  kind: "project" | "paper" | "method";
  id: string;
  label: string;
  project_id: string;
  project_name: string;
  href: string;
};

export type CollaborationCandidate = {
  viewer_id: string;
  member_id: string;
  member: { user_id: string; display_name: string };
  score: number;
  overlap: {
    projects: {
      id: string;
      name: string;
      status: TeamProjectStatus;
      href: string;
    }[];
    topics: { label: string; mine: OverlapEvidence[]; theirs: OverlapEvidence[] }[];
    papers: { title: string; mine: OverlapEvidence[]; theirs: OverlapEvidence[] }[];
    methods: {
      dimension: string;
      term: string;
      mine: OverlapEvidence[];
      theirs: OverlapEvidence[];
    }[];
    dimensions: string[];
  };
  reason: string;
  privacy_note: string;
};

export type CollaborationRecommendations = {
  workspace_id: string;
  viewer: { user_id: string; display_name: string };
  generated_at: string;
  status: "ok" | "empty";
  reason: "no_members" | "no_overlap" | null;
  items: CollaborationCandidate[];
  limit: number;
  truncated: boolean;
  signals_truncated: boolean;
  privacy: {
    scope: "workspace_shared";
    uses: string[];
    excludes: string[];
    note: string;
  };
};


export type ExperimentDataRef = {
  name: string;
  unit: string | null;
  evidence: Evidence[];
};

export type ExperimentDataTable = {
  table_no: string | null;
  caption: string | null;
  page_no: number;
  rows: string[][];
  quote: string;
  evidence: Evidence[];
};

export type ExperimentDataResult = {
  dataset: string | null;
  metric: string | null;
  method: string | null;
  value: string;
  unit: string | null;
  table_no: string | null;
  source: "table" | "text" | "figure";
  estimated: boolean;
  quote: string;
  evidence: Evidence[];
};

export type ExperimentData = {
  paper_id: string;
  version_id: string;
  version_no: number;
  parse_job_id: string | null;
  parse_fingerprint: string;
  coverage: string;
  datasets: ExperimentDataRef[];
  metrics: ExperimentDataRef[];
  baselines: ExperimentDataRef[];
  tables: ExperimentDataTable[];
  results: ExperimentDataResult[];
  datasets_not_found: boolean;
  metrics_not_found: boolean;
  baselines_not_found: boolean;
  tables_not_found: boolean;
  results_not_found: boolean;
  dropped_items: number;
  dropped_quotes: number;
  dropped_citations: number;
  dropped_values: number;
  warnings: string[];
  prompt_version: number;
  model: string;
  model_settings: string;
  generated_at: string;
  cached: boolean;
  usage: { input_tokens: number | null; output_tokens: number | null };
};


export type BilingualBlockState = "current" | "stale" | "untranslated" | "no_text";

export type BilingualBlock = {
  block_id: string;
  seq: number;
  page_no: number;
  kind: string;
  source: string;
  translation: string | null;
  state: BilingualBlockState;
  stale: boolean;
  model: string | null;
  created_at: string | null;
};

export type BilingualProgress = {
  blocks: number;
  translatable: number;
  current: number;
  stale: number;
  untranslated: number;
  no_text: number;
};

export type BilingualResult = {
  version_id: string;
  parse_job_id: string | null;
  language: GlossaryLanguage;
  parsed: boolean;
  items: BilingualBlock[];
  total: number;
  offset: number;
  limit: number;
  progress: BilingualProgress;
  complete: boolean;
  missing: string[];
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};


export type CopilotEvidence = {
  kind: "project" | "paper" | "task" | "note" | "meeting" | "event";
  id: string;
  title: string;
  detail: string;
  project_id: string | null;
  project_name: string | null;
  route: string;
  occurred_at: string | null;
};

export type CopilotSegment = {
  text: string;
  supported: boolean;
  evidence: CopilotEvidence[];
};

export type CopilotTool = {
  name: "projects" | "papers" | "tasks" | "notes" | "meetings" | "events";
  count: number;
  truncated: boolean;
};

export type CopilotAnswer = {
  status: "completed" | "empty";
  reason: "no_context" | null;
  answerable: boolean;
  segments: CopilotSegment[];
  dropped_citations: number;
  scope: {
    workspace_id: string;
    workspace_name: string;
    project_id: string | null;
    project_name: string | null;
  };
  tools: CopilotTool[];
  truncated: boolean;
  generated_at: string;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};


export type DigitalTwinSourceKey =
  | "papers"
  | "notes"
  | "experiments"
  | "tasks"
  | "manuscripts"
  | "meetings";

export type DigitalTwinWindow = {
  since: string;
  until: string;
  days: number;
  basis: "last_90_days";
};

export type DigitalTwinSource = {
  key: DigitalTwinSourceKey;
  label: string;
  count: number;
  percent: number | null;
  evidence_ids: string[];
};

export type DigitalTwinActivity = {
  status: "ok" | "insufficient";
  reason: "no_recorded_activity" | "insufficient_activity" | null;
  total: number;
  minimum_sample: number;
  window: DigitalTwinWindow;
  rule: string;
  sources: DigitalTwinSource[];
};

export type DigitalTwinCoverageGroup = {
  key: string;
  label: string;
  count: number;
  percent: number | null;
  evidence_ids: string[];
};

export type DigitalTwinCoverage = {
  status: "ok" | "insufficient";
  reason: "no_papers" | "small_sample" | null;
  total_papers: number;
  minimum_sample: number;
  truncated: boolean;
  rule: string;
  by_venue: DigitalTwinCoverageGroup[];
  by_year: DigitalTwinCoverageGroup[];
};

export type DigitalTwinRhythmBucket = {
  key: string;
  label: string;
  count: number;
  percent: number | null;
};

export type DigitalTwinRhythm = {
  status: "ok" | "insufficient";
  reason: "no_events" | "small_sample" | null;
  total_events: number;
  minimum_sample: number;
  active_days: number;
  active_weeks: number;
  truncated: boolean;
  peak_weekday: string | null;
  peak_hour: string | null;
  rule: string;
  weekday: DigitalTwinRhythmBucket[];
  hour: DigitalTwinRhythmBucket[];
  evidence_ids: string[];
};

export type DigitalTwinEvidenceRef = {
  kind: string;
  id: string;
  label: string;
  occurred_at: string;
  project_id: string | null;
  route: string | null;
};

export type DigitalTwin = {
  scope: "workspace" | "project";
  scope_id: string;
  scope_name: string;
  generated_at: string;
  researcher_id: string;
  researcher_name: string;
  status: "ok" | "insufficient";
  reason: "no_recorded_activity" | "insufficient_activity" | null;
  disclaimer: string;
  projects: { active: number; archived: number };
  window: DigitalTwinWindow;
  activity: DigitalTwinActivity;
  coverage: DigitalTwinCoverage;
  rhythm: DigitalTwinRhythm;
  evidence: DigitalTwinEvidenceRef[];
  limits: {
    window_days: number;
    minimum_activity: number;
    minimum_papers: number;
    minimum_rhythm_events: number;
    evidence_per_source: number;
    evidence_total: number;
    group_limit: number;
    paper_scan_limit: number;
    event_scan_limit: number;
  };
};


export type DebateSourceKind = "paper" | "note" | "claim";
export type DebateUncertainty = "low" | "medium" | "high";

export type DebateSource = {
  source: number;
  kind: DebateSourceKind;
  label: string;
  characters: number;
  paper_id: string | null;
  paper_title: string | null;
  version_id: string | null;
  block_id: string | null;
  page_no: number | null;
  object_id: string;
};

export type DebateEvidence = {
  source: number;
  kind: DebateSourceKind;
  label: string;
  quote: string;
  paper_id: string | null;
  paper_title: string | null;
  version_id: string | null;
  block_id: string | null;
  page_no: number | null;
  object_id: string;
};

export type DebateTurn = {
  role: "proposer" | "challenger" | "synthesizer";
  role_label: string;
  text: string;
  uncertainty: DebateUncertainty;
  uncertainty_label: string;
  open_questions: string[];
  evidence: DebateEvidence[];
  dropped_evidence: number;
};

export type Debate = {
  project_id: string;
  question: string;
  turns: DebateTurn[];
  sources: DebateSource[];
  dropped_turns: number;
  dropped_evidence: number;
  warnings: string[];
  disclaimer: string;
  generated_at: string;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};


export type DetectedFormula = {
  formula_id: string;
  kind: "latex" | "display" | "inline";
  confidence: "high" | "medium" | "low";
  signals: string[];
  evidence: Evidence;
};

export type FormulaDetection = {
  version_id: string;
  parse_job_id: string;
  generated_at: string;
  formulas: DetectedFormula[];
  count: number;
  truncated: boolean;
};

export type FormulaExplanationSegment = {
  text: string;
  evidence: Evidence[];
};

export type FormulaExplanation = {
  version_id: string;
  parse_job_id: string;
  generated_at: string;
  formula: DetectedFormula;
  segments: FormulaExplanationSegment[];
  not_found: boolean;
  ai_label: "AI 解释";
  dropped_items: number;
  dropped_quotes: number;
  dropped_citations: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};


export type PaperCodeDetail = {
  detail: string;
  evidence: Evidence[];
};

export type PaperCodeResult = {
  name: string;
  value: string;
  evidence: Evidence[];
};

export type PaperCode = {
  paper_id: string;
  version_id: string;
  version_no: number;
  parse_fingerprint: string;
  coverage: string;
  code_language: "python";
  notes_language: "zh" | "en";
  filename: string;
  code: string | null;
  summary: string;
  grounded_details: PaperCodeDetail[];
  dependencies: string[];
  assumptions: string[];
  reported_results: PaperCodeResult[];
  dropped_details: number;
  dropped_citations: number;
  dropped_results: number;
  truncated: boolean;
  not_found: boolean;
  warnings: string[];
  disclaimer: string;
  prompt_version: number;
  model: string;
  model_settings: string;
  generated_at: string;
  cached: boolean;
  usage: { input_tokens: number | null; output_tokens: number | null };
};


export type ExperimentMemoryCategory = "tried" | "outcome" | "lesson" | "decision";

export type ExperimentMemoryLink = {
  object_type:
    | "paper"
    | "note"
    | "task"
    | "meeting"
    | "submission"
    | "milestone"
    | "decision";
  object_id: string;
  label: string | null;
};

export type ExperimentMemoryRunRef = {
  id: string;
  title: string;
  outcome: "completed" | "failed" | null;
  available: boolean;
};

export type ExperimentMemoryInputRef = {
  id: string;
  label: string;
  available: boolean;
};

export type ExperimentMemory = {
  id: string;
  project_id: string;
  category: ExperimentMemoryCategory;
  title: string;
  body: string;
  run: ExperimentMemoryRunRef;
  dataset_input: ExperimentMemoryInputRef | null;
  environment_input: ExperimentMemoryInputRef | null;
  links: ExperimentMemoryLink[];
  created_by: string;
  updated_by: string;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_at: string;
  updated_at: string;
  last_confirmed_at: string;
};

export type ExperimentMemoriesPage = {
  items: ExperimentMemory[];
  total: number;
  offset: number;
  limit: number;
};

export type ExperimentMemoryReminder = ExperimentMemory & {
  next_review_at: string;
  due: boolean;
};

export type ExperimentMemoryRemindersPage = {
  items: ExperimentMemoryReminder[];
  total: number;
  now: string;
  stale_after_days: number;
};

// BRAIN-01/03/04 graph contract, reused read-only by the BRAIN-05 star map.
export type BrainGraphNodeType =
  | "paper" | "method" | "experiment" | "dataset" | "note"
  | "decision" | "meeting" | "question" | "hypothesis" | "technique" | "draft"
  | "author" | "direction";

export type BrainGraphRelation =
  | "支持" | "反驳" | "改进" | "派生" | "验证" | "复用" | "对比" | "冲突" | "依赖";

export type BrainGraphProvenance = {
  object_type: string;
  object_id: string;
  field: string;
  quote: string | null;
};

export type BrainGraphNode = {
  id: string;
  type: BrainGraphNodeType;
  type_label: string;
  title: string;
  detail: string | null;
  created_at: string | null;
  updated_at: string | null;
  link: string;
  provenance: BrainGraphProvenance[];
};

export type BrainGraphEdge = {
  id: string;
  source: string;
  target: string;
  relation: BrainGraphRelation;
  relation_label: string;
  provenance: BrainGraphProvenance[];
};

export type BrainGraphRow = {
  node_id: string;
  type: BrainGraphNodeType;
  type_label: string;
  title: string;
  relation: BrainGraphRelation | null;
  relation_label: string | null;
  target_id: string | null;
  target_title: string | null;
  source: BrainGraphProvenance;
};

export type BrainGraphResponse = {
  project_id: string;
  generated_at: string;
  empty: boolean;
  nodes: BrainGraphNode[];
  edges: BrainGraphEdge[];
  table: BrainGraphRow[];
  node_types: { type: BrainGraphNodeType; label: string }[];
  relation_types: { relation: BrainGraphRelation; label: string }[];
  counts: { nodes: number; edges: number; table_rows: number };
  coverage: {
    source_objects: Record<string, number>;
    candidate_edges: number;
    accepted_edges: number;
    dropped_edges: number;
    dropped_by_reason: Record<string, number>;
    truncated: boolean;
    node_cap: number;
    edge_cap: number;
    notes: string;
  };
  expansion: {
    root: string;
    depth: number;
    visited: number;
    truncated: boolean;
  } | null;
};

export type NotebookCellType = "code" | "markdown";

export type NotebookCell = {
  id: string;
  index: number;
  type: NotebookCellType;
  content: string;
};

export type NotebookSummary = {
  id: string;
  name: string;
  description: string;
  current_version: number;
  cell_count: number;
  created_at: string;
  updated_at: string;
};

export type NotebookDetail = {
  id: string;
  project_id: string;
  name: string;
  description: string;
  current_version: number;
  version_id: string;
  cells: NotebookCell[];
  created_at: string;
  updated_at: string;
  created_by: string;
};

export type NotebookVersionSummary = {
  version_no: number;
  version_id: string;
  created_at: string;
  created_by: string;
  cell_count: number;
};

export type NotebookVersionDetail = {
  version_no: number;
  version_id: string;
  notebook_id: string;
  created_at: string;
  created_by: string;
  cells: NotebookCell[];
};

export type NotebookExecutionStatus = "unavailable" | "running" | "succeeded" | "failed";

export type NotebookExecution = {
  id: string;
  notebook_id: string;
  version_id: string;
  version_no: number;
  cell_id: string;
  status: NotebookExecutionStatus;
  runner_name: string | null;
  runner_job_id: string | null;
  output: string | null;
  error_code: string | null;
  error_message: string | null;
  duration_ms: number | null;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type GpuResourceStatus = "active" | "disabled";

export type GpuResource = {
  id: string;
  name: string;
  gpu_model: string;
  memory_gb: number;
  total_count: number;
  status: GpuResourceStatus;
  active_grants: number;
  queued_requests: number;
  available: number;
  created_at: string;
  updated_at: string;
};

export type GpuAllocationStatus = "queued" | "granted" | "denied" | "cancelled" | "expired";

export type GpuAllocation = {
  id: string;
  resource_id: string;
  resource_name: string;
  gpu_count: number;
  duration_minutes: number;
  purpose: string;
  status: GpuAllocationStatus;
  reason: string | null;
  created_at: string;
  granted_at: string | null;
  expires_at: string | null;
};

export type CodeFileSummary = {
  path: string;
  language: string;
  version: number;
  sha256: string;
  size_bytes: number;
  source_url: string;
  updated_at: string;
  updated_by: string;
};

export type CodeFileContent = CodeFileSummary & {
  content: string;
  message: string;
  change_set_id: string;
  created_at: string;
};

export type CodeFileTree = {
  items: CodeFileSummary[];
  limit: number;
  has_more: boolean;
};

export type CodeVersionItem = {
  version: number;
  sha256: string;
  size_bytes: number;
  message: string;
  source_url: string;
  change_set_id: string;
  created_at: string;
  created_by: string;
};

export type CodeVersionPage = {
  path: string;
  items: CodeVersionItem[];
  has_more: boolean;
};

export type CodeDiff = {
  path: string;
  from_version: number;
  to_version: number;
  from_sha256: string;
  to_sha256: string;
  unified_diff: string;
  added_lines: number;
  removed_lines: number;
};

export type CodeGitCommit = {
  commit: string;
  change_set_id: string;
  message: string;
  file_count: number;
  created_at: string;
  created_by: string;
};

export type CodeGitCommitPage = {
  items: CodeGitCommit[];
  has_more: boolean;
};

export type CodeGitStatus = {
  mode: "patch_export";
  external_git_configured: boolean;
  note: string;
  file_count: number;
  commit_count: number;
  latest_commit: string | null;
  latest_commit_at: string | null;
  source_urls: string[];
};

export type CodeEvidence = {
  line: number;
  quote: string;
};

export type CodeSuggestion = {
  title: string;
  explanation: string;
  evidence: CodeEvidence[];
  proposed_code: string | null;
};

export type CodeAssistAction = "generate" | "explain" | "debug" | "optimize";

export type CodeAssistResult = {
  action: CodeAssistAction;
  path: string;
  version: number;
  sha256: string;
  answerable: boolean;
  summary: string;
  suggestions: CodeSuggestion[];
  proposed_content: string | null;
  caveats: string[];
  dropped_evidence: number;
  disclaimer: string;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};

/** LAB-18/19/20/22: experiment flow DAG versions, compiled runs and the digital twin. */
export type FlowNodeType = "dataset" | "preprocess" | "train" | "evaluate" | "statistics" | "chart";

export type FlowPort = { name: string; data_type: string };

export type FlowNodeSpec = {
  node_key: string;
  node_type: FlowNodeType;
  label: string;
  params: Record<string, string | number | boolean>;
  input_ports: FlowPort[];
  output_ports: FlowPort[];
  position: { x: number; y: number };
};

export type FlowEdgeSpec = {
  source_node_key: string;
  source_port: string;
  target_node_key: string;
  target_port: string;
};

export type FlowIssue = {
  code: string;
  message: string;
  node_key?: string | null;
  field?: string | null;
};

export type FlowValidation = {
  valid: boolean;
  checksum: string;
  errors: FlowIssue[];
  created_at: string;
};

export type FlowVersionSummary = {
  id: string;
  version: number;
  title: string;
  checksum: string;
  created_at: string;
  node_count: number;
  edge_count: number;
  valid: boolean;
};

export type FlowVersionDetail = FlowVersionSummary & {
  nodes: FlowNodeSpec[];
  edges: FlowEdgeSpec[];
  validation: FlowValidation | null;
};

export type FlowRunStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "unavailable";

export type FlowRunNodeStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "blocked"
  | "skipped"
  | "cancelled"
  | "not_executed";

export type FlowRunner = { status: "available" | "unavailable"; code: string; message: string | null };

export type FlowRef = { id: string; version: number; title: string; checksum: string };

export type FlowRunSummary = {
  id: string;
  mode: "manual" | "auto_loop";
  status: FlowRunStatus;
  attempt: number;
  max_attempts: number;
  runner: FlowRunner;
  failure_reason: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  flow_version: FlowRef;
};

export type FlowRunNode = {
  node_key: string;
  node_type: FlowNodeType;
  label: string;
  params: Record<string, string | number | boolean>;
  input_ports: FlowPort[];
  output_ports: FlowPort[];
  position: { x: number; y: number };
  status: FlowRunNodeStatus;
  attempt: number;
  inputs: Record<string, unknown>;
  outputs: Record<string, unknown>;
  resources: Record<string, unknown>;
  duration_ms: number | null;
  failure_reason: string | null;
  updated_at: string;
  evidence_ids: string[];
};

export type FlowRunDetail = FlowRunSummary & {
  project_id: string;
  budget_seconds: number;
  nodes: FlowRunNode[];
  edges: FlowEdgeSpec[];
  compiled_job: Record<string, unknown>;
  loop: Record<string, unknown>;
};

export type FlowRunPage = { items: FlowRunSummary[]; has_more: boolean };

// --- WRITE-02: manuscript comments and collaboration ----------------------------------------

export type ManuscriptComment = {
  id: string;
  thread_id: string;
  author_id: string;
  author_name: string;
  body: string;
  version: number;
  created_at: string;
  edited_at: string | null;
};

export type ManuscriptCommentThread = {
  id: string;
  manuscript_id: string;
  version_no: number;
  field: "title" | "outline" | "draft";
  start: number;
  end: number;
  quote: string;
  status: "open" | "resolved";
  version: number;
  created_by: string;
  created_by_name: string;
  created_at: string;
  updated_at: string;
  resolved_by: string | null;
  resolved_at: string | null;
  comments: ManuscriptComment[];
};

export type ManuscriptCommentThreadPage = {
  items: ManuscriptCommentThread[];
  total: number;
};

export type CollabEvent = {
  seq: number;
  kind: "update" | "awareness";
  actor_id: string;
  actor_name: string;
  data: string;
  created_at: string;
};

export type CollabPoll = {
  transport: "poll";
  events: CollabEvent[];
  cursor: number;
  has_more: boolean;
  truncated: boolean;
};

export type CollabStatus = {
  transport: string;
  websocket_path: string;
  poll_path: string;
  cursor: number;
  snapshot_version: number;
};

export type CollabSnapshot = {
  version_no: number;
  manuscript_id: string;
  sha256: string;
  size_bytes: number;
  created_by: string;
  created_by_name: string;
  created_at: string;
  data: string | null;
};

export type CollabSnapshotPage = {
  items: CollabSnapshot[];
  latest_version: number;
};

// Imported presentations and simulated audience questions (MEET-11).

export type PresentationEvidence = {
  kind: "paper_block" | "note";
  source_id: string;
  title: string;
  quote: string;
  page_no: number | null;
};

export type ImportedSlide = {
  slide_number: number;
  title: string;
  body: string;
  notes: string;
};

export type ImportedPresentation = {
  id: string;
  meeting_id: string;
  filename: string;
  format: "pptx" | "pdf" | "text";
  size_bytes: number;
  sha256: string;
  slide_count: number;
  created_by: string;
  created_at: string;
  question_count: number;
};

export type ImportedQuestion = {
  id: string;
  slide_number: number;
  question: string;
  rationale: string;
  quote: string;
  evidence: PresentationEvidence[];
  dropped_citations: number;
  ai_generated: boolean;
  ai_label: string;
  model: string;
  created_at: string;
};

export type ImportedPresentationDetail = {
  presentation: ImportedPresentation;
  slides: ImportedSlide[];
  questions: ImportedQuestion[];
};

export type ImportedQuestionList = {
  presentation_id: string;
  questions: ImportedQuestion[];
  dropped_citations: number;
  ai_generated: boolean;
  ai_label: string;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

export type ImportedAnswerCitation = {
  slide_number: number;
  quote: string;
  evidence: PresentationEvidence[];
};

export type ImportedTurn = {
  id: string;
  role: "user" | "assistant";
  body: string;
  citations: ImportedAnswerCitation[];
  dropped_citations: number;
  ai_generated: boolean;
  ai_label: string | null;
  model: string | null;
  created_at: string;
};

export type ImportedAskOut = {
  turns: ImportedTurn[];
  answerable: boolean;
  dropped_citations: number;
  ai_generated: boolean;
  ai_label: string;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
};

// --- Submission targets, checks and reviewer responses (WRITE-14) --------------------------

export type SubmissionRequirementKind =
  | "word_limit"
  | "page_limit"
  | "required_section"
  | "min_references"
  | "min_figures"
  | "anonymization";

export type SubmissionRequirement = {
  key: string;
  kind: SubmissionRequirementKind;
  label: string;
  limit?: number;
  heading?: string;
  minimum?: number;
  terms?: string[];
};

export type SubmissionTargetStatus = "preparing" | "submitted" | "closed";

export type SubmissionTarget = {
  id: string;
  project_id: string;
  manuscript_id: string;
  venue: string;
  deadline_at: string;
  timezone: string;
  requirements: SubmissionRequirement[];
  status: SubmissionTargetStatus;
  task_id: string | null;
  task_title: string | null;
  task_status: string | null;
  attempt_count: number;
  version: number;
  editable: boolean;
  deletable: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type SubmissionTargetsPage = { items: SubmissionTarget[]; total: number };

export type SubmissionCheckStatus = "satisfied" | "missing" | "not_checkable";

export type SubmissionCheckItem = {
  key: string;
  kind: SubmissionRequirementKind;
  label: string;
  status: SubmissionCheckStatus;
  observed: number | string | null;
  expected: number | string | null;
  note: string | null;
};

export type SubmissionAttemptStatus = "prepared" | "submitted" | "withdrawn";

export type SubmissionAttempt = {
  id: string;
  project_id: string;
  target_id: string;
  manuscript_id: string;
  manuscript_version_no: number;
  requirements_snapshot: SubmissionRequirement[];
  checklist: SubmissionCheckItem[];
  satisfied: number;
  missing: number;
  not_checkable: number;
  ready: boolean;
  status: SubmissionAttemptStatus;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type SubmissionAttemptsPage = { items: SubmissionAttempt[]; total: number };

export type SubmissionEvidenceKind = "manuscript" | "experiment";

export type SubmissionMappingInput = {
  evidence_kind: SubmissionEvidenceKind;
  version_no?: number | null;
  field?: "outline" | "draft" | null;
  quote: string;
  section?: string;
  experiment_run_id?: string | null;
};

export type SubmissionMapping = {
  evidence_kind: SubmissionEvidenceKind;
  version_no: number | null;
  field: "outline" | "draft" | null;
  start: number | null;
  end: number | null;
  start_paragraph: number | null;
  end_paragraph: number | null;
  quote: string;
  section: string;
  experiment_run_id: string | null;
  experiment_title: string | null;
  stale: boolean;
};

export type ReviewCommentSeverity = "minor" | "major" | "critical";
export type ReviewCommentStatus = "open" | "addressed" | "rejected";

export type ReviewComment = {
  id: string;
  project_id: string;
  target_id: string;
  body: string;
  severity: ReviewCommentSeverity;
  status: ReviewCommentStatus;
  reject_reason: string | null;
  mapping: SubmissionMapping | null;
  mapping_origin: "manual" | "ai";
  version: number;
  editable: boolean;
  deletable: boolean;
  created_by: string;
  created_at: string;
  updated_at: string;
};

export type ReviewCommentsPage = { items: ReviewComment[]; total: number };

export type MappingSuggestion = {
  label: "AI 建议";
  version_no: number;
  suggestions: SubmissionMapping[];
  dropped: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
};

export type ResponseLetterItem = {
  comment_id: string;
  severity: ReviewCommentSeverity;
  comment: string;
  status: ReviewCommentStatus;
  mapping: SubmissionMapping | null;
  diff_reference: string;
  reject_reason: string | null;
};

export type ResponseLetter = {
  target_id: string;
  venue: string;
  generated_at: string;
  addressed: number;
  rejected: number;
  pending: number;
  items: ResponseLetterItem[];
  markdown: string;
};

export type NotificationChannel = "inapp" | "email";
export type NotificationStatus = "pending" | "sent" | "failed" | "suppressed" | "read";
export type NotificationEventType =
  | "meeting_reminder"
  | "task_assignment"
  | "task_deadline"
  | "task_overdue"
  | "experiment_completed"
  | "experiment_failed"
  | "advisor_feedback"
  | "daily_report";

export type NotificationItem = {
  id: string;
  channel: NotificationChannel;
  event_type: NotificationEventType;
  event_id: string | null;
  object_type: string;
  object_id: string | null;
  object_version: number;
  workspace_id: string | null;
  project_id: string | null;
  title: string;
  body: string;
  status: NotificationStatus;
  created_at: string;
  sent_at: string | null;
  retry_at: string | null;
  read_at: string | null;
  content_available: boolean;
};

export type NotificationsPage = {
  items: NotificationItem[];
  unread_count: number;
  offset: number;
  limit: number;
  has_more: boolean;
};

export type NotificationPreferences = {
  inapp_enabled: boolean;
  email_enabled: boolean;
  quiet_start_minute: number | null;
  quiet_end_minute: number | null;
  timezone: string;
  event_opt_outs: NotificationEventType[];
  unsubscribed: boolean;
  updated_at: string | null;
};


export type BrowserArtifact = {
  id: string;
  kind: "screenshot" | "download";
  filename: string | null;
  media_type: string;
  size_bytes: number;
  sha256: string;
  import_status: "staged" | "imported" | "rejected" | null;
  paper_id: string | null;
  created_at: string;
};

export type BrowserSource = {
  kind: "web_page";
  fetch_id: string;
  project_id: string;
  url: string;
  final_url: string | null;
  title: string | null;
  fetched_at: string;
};

export type BrowserFetch = {
  id: string;
  project_id: string;
  requested_url: string;
  final_url: string | null;
  title: string | null;
  text: string | null;
  text_truncated: boolean;
  status: "succeeded" | "failed";
  error_code: string | null;
  error_message: string | null;
  fetched_at: string;
  created_at: string;
  source: BrowserSource;
  screenshot: BrowserArtifact | null;
  downloads: BrowserArtifact[];
};

export type BrowserImportResult = {
  fetch_id: string;
  download_id: string;
  import_status: "imported";
  paper_id: string;
};


export type ProjectUpdateAction =
  | "update_summary"
  | "refresh_statistics"
  | "create_tasks"
  | "update_goal"
  | "start_paid_experiment"
  | "widen_sharing"
  | "archive_project"
  | "delete_project";

export type ProjectUpdatePolicy = {
  auto_summary: boolean;
  auto_tasks: boolean;
  require_confirmation: ("goal" | "sharing" | "paid_experiment" | "archive" | "delete")[];
};

export type ProjectUpdateSettings = {
  project_id: string;
  summary: string;
  description: string;
  update_policy: ProjectUpdatePolicy;
  policy_default: boolean;
  project_version: number;
  read_only: boolean;
  updated_at: string | null;
};

export type ProjectUpdateChange = { before: string | null; after: string | null };

export type ProjectUpdateTaskResult = {
  idempotency_key: string;
  task_id: string;
  title: string;
  created: boolean;
};

export type ProjectUpdateProposal = {
  id: string;
  project_id: string;
  action: ProjectUpdateAction;
  status: "pending_confirmation" | "confirmed" | "rejected" | "expired";
  proposed_fields: Record<string, unknown>;
  evidence: Record<string, unknown>;
  source_event_id: string | null;
  requested_by: string;
  requested_by_name: string | null;
  expires_at: string;
  created_at: string;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  result: Record<string, unknown>;
  applied: boolean;
  effect_zh: string | null;
};

export type ProjectUpdateProposals = {
  items: ProjectUpdateProposal[];
  total: number;
  now: string;
};

export type ProjectUpdateResult = {
  applied: boolean;
  action: ProjectUpdateAction;
  project_id: string;
  project_version: number;
  changes: Record<string, ProjectUpdateChange>;
  statistics: Record<string, unknown> | null;
  tasks: ProjectUpdateTaskResult[];
  proposal: ProjectUpdateProposal | null;
  message_zh: string;
  now: string;
};


export type CodeTestCommandLabel = "pytest" | "npm_test" | "cargo_test" | "go_test";

export type CodeTestRunStatus =
  | "unavailable"
  | "running"
  | "succeeded"
  | "failed"
  | "timeout"
  | "error";

export type CodeTestCommand = {
  label: CodeTestCommandLabel;
  command: string;
  language: string;
  available: boolean;
  reason: string | null;
};

export type CodeTestCommands = {
  change_set_id: string;
  commit: string;
  items: CodeTestCommand[];
  default_timeout_seconds: number;
  max_timeout_seconds: number;
  caveat: string;
};

export type CodeTestRun = {
  id: string;
  project_id: string;
  change_set_id: string;
  commit: string;
  input_file_count: number;
  command: CodeTestCommandLabel;
  command_text: string;
  language: string;
  timeout_seconds: number;
  status: CodeTestRunStatus;
  runner_name: string | null;
  exit_code: number | null;
  duration_ms: number | null;
  passed: number | null;
  failed: number | null;
  skipped: number | null;
  failed_cases: string[];
  log: string | null;
  log_truncated: boolean;
  log_parsed: boolean;
  failed_cases_note: string | null;
  error_code: string | null;
  error_message: string | null;
  requested_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  caveat: string;
};

export type CodeTestRunPage = {
  items: CodeTestRun[];
  has_more: boolean;
};


export type MethodTemplateInfo = {
  id: string;
  title: string;
  description: string;
};

export type MethodField = {
  key: string;
  label: string;
  value: string;
  evidence: Evidence[];
};

export type MethodDiagramNode = {
  id: string;
  kind: string;
  label: string;
  detail: string;
  x: number;
  y: number;
  width: number;
  height: number;
};

export type MethodDiagramEdge = {
  id: string;
  source: string;
  target: string;
  label: string | null;
};

export type MethodDiagram = {
  kind: "flow" | "svg_bars";
  nodes: MethodDiagramNode[];
  edges: MethodDiagramEdge[];
  bars: { count: number; order: "ascending" | "descending" } | null;
};

export type MethodStep = {
  index: number;
  title: string;
  detail: string;
  active_nodes: string[];
  active_edges: string[];
  highlight: number[];
};

export type MethodAnimation = {
  status: "ok" | "unsupported" | "empty";
  version_id: string;
  generated_at: string;
  language: "zh" | "en";
  template: MethodTemplateInfo | null;
  config: Record<string, unknown> | null;
  fields: MethodField[];
  diagram: MethodDiagram | null;
  steps: MethodStep[];
  reason: string | null;
  hints: MethodTemplateInfo[];
  missing_fields: string[];
  dropped_fields: number;
  dropped_citations: number;
  dropped_quotes: number;
  model: string;
  usage: { input_tokens: number | null; output_tokens: number | null };
  cached: boolean;
};


export type ExperimentConsistencyLocation = {
  section: "outline" | "draft";
  canonical_section: string;
  path: string[];
  paragraph: number;
  char_start: number;
  char_end: number;
  sentence: string;
};

export type ExperimentConsistencyClaim = {
  kind: "metric" | "sample_size";
  metric_name: string;
  metric_unit: string | null;
  operator: string;
  value: number;
  value_end: number | null;
  precision: number;
  left_label: string | null;
  right_label: string | null;
};

export type ExperimentConsistencyRecorded = {
  run_id: string;
  run_title: string;
  method: string;
  dataset: string;
  metric_name: string;
  metric_unit: string;
  value: number;
  outcome: string;
  seed: number;
};

export type ExperimentConsistencyTableCell = {
  index: number;
  number: number | null;
  caption: string | null;
  row: number;
  column: number;
  row_label: string;
  column_label: string;
  cell_value: number | null;
};

export type ExperimentConsistencyEvidence = {
  section: string;
  section_title: string;
  quote: string;
  offset_start: number;
  offset_end: number;
  note: string | null;
};

export type ExperimentConsistencyFinding = {
  id: string;
  source: "rule" | "model";
  category: "numeric" | "table" | "cross_section" | "numbering" | "model";
  type: string;
  status: string;
  severity: "high" | "warning" | "info";
  message: string;
  why_uncertain: string;
  location: ExperimentConsistencyLocation | null;
  claim: ExperimentConsistencyClaim | null;
  recorded: ExperimentConsistencyRecorded[];
  table: ExperimentConsistencyTableCell | null;
  evidence: ExperimentConsistencyEvidence[];
  source_ids: string[];
  reasons: string[];
  suggested_fix: string | null;
  confirmation_status: "pending";
  ai_assisted: boolean;
};

export type ExperimentConsistencyReport = {
  manuscript_id: string;
  question_id: string;
  version_id: string | null;
  version_no: number | null;
  available: boolean;
  reason: string | null;
  generated_at: string;
  ai_assisted: boolean;
  model: string | null;
  usage: { input_tokens: number | null; output_tokens: number | null } | null;
  findings: ExperimentConsistencyFinding[];
  counts: {
    total: number;
    numeric: number;
    table: number;
    cross_section: number;
    numbering: number;
    model: number;
    by_status: Record<string, number>;
    by_type: Record<string, number>;
    by_severity: Record<string, number>;
  };
  bounds: {
    max_findings: number;
    max_claims: number;
    max_runs: number;
    max_tables: number;
  };
  coverage: {
    rule: string;
    label: string;
    status: "ran" | "not_checkable";
    findings: number;
    note: string | null;
  }[];
  tables: {
    index: number;
    number: number | null;
    caption: string | null;
    section: string;
    paragraph: number;
    rows: number;
    columns: number;
    cells_checked: number;
    mismatches: number;
  }[];
  total_findings: number;
  truncated: boolean;
  empty_reasons: string[];
  claims_extracted: number;
  runs_considered: number;
  dropped_model_findings: number;
  confirmation: {
    mode: "client_local";
    server_persisted: false;
    triage_states: ("pending" | "confirmed" | "ignored")[];
    note: string;
  };
};

export type ExperimentConsistencyRequest = {
  version: number | null;
  include_model: boolean;
};


// --- AUDIT-09 agent evaluation ---------------------------------------------------------

export type AgentEvalTaskKind =
  | "retrieval_qa"
  | "matrix_writing"
  | "experiment_repro"
  | "ppt_meeting"
  | "agent_flow";

export type AgentEvalRunStatus = "running" | "completed" | "failed" | "unavailable";

export type AgentEvalFrozenSource = { source_id: string; text: string };

export type AgentEvalExpectedEvidence = { source_id: string; quote: string };

export type AgentEvalExpectedNumber = {
  name: string;
  value: number;
  tolerance: number | null;
};

export type AgentEvalExpectedField = { name: string; value: string };

export type AgentEvalLimits = {
  max_retries: number | null;
  max_tool_errors: number | null;
  max_latency_ms: number | null;
  max_tokens: number | null;
  max_cost: number | null;
  required_artifacts: string[];
};

export type AgentEvalCaseInput = {
  paper_version: { id: string; version_no: number; sha256: string } | null;
  manuscript_version: {
    id: string;
    version_no: number;
    manuscript_id: string;
  } | null;
  experiment_runs: { id: string; created_at: string }[];
  meeting: { id: string; version: number } | null;
  dataset_version: {
    id: string;
    name: string;
    version: string;
    sha256: string | null;
  } | null;
  question: string | null;
  outline: string | null;
  goal: string | null;
  frozen_sources: AgentEvalFrozenSource[];
};

export type AgentEvalCase = {
  id: string;
  position: number;
  case_key: string;
  task_kind: AgentEvalTaskKind;
  input: AgentEvalCaseInput;
  input_sha256: string;
  expected_evidence: AgentEvalExpectedEvidence[];
  expected_numbers: AgentEvalExpectedNumber[];
  expected_fields: AgentEvalExpectedField[];
  limits: AgentEvalLimits;
  no_answer: boolean;
};

export type AgentEvalRevision = {
  id: string;
  dataset_id: string;
  revision_no: number;
  case_count: number;
  input_sha256: string;
  note: string | null;
  created_by: string;
  created_at: string;
  cases: AgentEvalCase[];
};

export type AgentEvalRevisionSummary = {
  id: string;
  revision_no: number;
  case_count: number;
  input_sha256: string;
  note: string | null;
  created_at: string;
};

export type AgentEvalDatasetSummary = {
  id: string;
  name: string;
  task_kind: AgentEvalTaskKind;
  description: string;
  latest_revision: number;
  case_count: number;
  input_sha256: string;
  created_at: string;
  updated_at: string;
};

export type AgentEvalDataset = AgentEvalDatasetSummary & {
  project_id: string;
  created_by: string;
  revision: AgentEvalRevision;
};

export type AgentEvalDatasetDetail = {
  id: string;
  project_id: string;
  name: string;
  task_kind: AgentEvalTaskKind;
  description: string;
  latest_revision: number;
  created_by: string;
  created_at: string;
  updated_at: string;
  revisions: AgentEvalRevisionSummary[];
  latest: AgentEvalRevision;
};

export type AgentEvalDatasetPage = {
  items: AgentEvalDatasetSummary[];
  has_more: boolean;
};

export type AgentEvalRun = {
  id: string;
  project_id: string;
  dataset_id: string;
  dataset_revision_id: string;
  revision_no: number;
  input_sha256: string;
  model_name: string;
  prompt_version: string;
  graph_version: string;
  tool_versions: Record<string, string>;
  optimization_steps: string[];
  sample_count: number;
  status: AgentEvalRunStatus;
  error_code: string | null;
  error_message: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  submitted_results: number;
  missing_results: number;
};

export type AgentEvalRunSummary = {
  id: string;
  dataset_id: string;
  dataset_revision_id: string;
  revision_no: number;
  model_name: string;
  prompt_version: string;
  graph_version: string;
  sample_count: number;
  status: AgentEvalRunStatus;
  submitted_results: number;
  created_by: string;
  created_at: string;
};

export type AgentEvalRunPage = {
  items: AgentEvalRunSummary[];
  has_more: boolean;
};

export type AgentEvalResult = {
  id: string;
  run_id: string;
  case_id: string;
  case_key: string;
  observed_output: string;
  citations: { source_id: string; quote: string; locator: string | null }[];
  numbers: { name: string; value: number }[];
  fields: { name: string; value: string }[];
  artifacts: string[];
  no_answer_claimed: boolean;
  completed: boolean;
  tool_calls: number;
  tool_errors: number;
  retries: number;
  latency_ms: number;
  tokens: number;
  cost: number;
  submitted_by: string;
  created_at: string;
  updated_at: string;
};

export type AgentEvalTraceExport = {
  adapter: string;
  status: "sent" | "failed" | "configured_not_sent" | "unavailable";
  uploaded: boolean;
  detail: string;
  reason?: string;
  status_code?: number;
};

export type AgentEvalMetricAggregate = {
  name: string;
  label_zh: string;
  direction: "higher" | "lower";
  kind: "quality" | "cost";
  value: number | null;
  count: number;
  unverifiable: number;
  status: "available" | "unverifiable";
};

export type AgentEvalCaseScore = {
  case_key: string;
  input_sha256: string;
  submitted: boolean;
  status: "scored" | "unverifiable";
  metrics: Record<string, number | null>;
  numeric_checks: {
    name: string;
    expected: number;
    observed: number | null;
    tolerance: number | null;
    passed: boolean;
  }[];
  field_checks: {
    name: string;
    expected: string;
    observed: string | null;
    passed: boolean;
  }[];
  unverifiable: string[];
  observed: Record<string, unknown>;
};

export type AgentEvalReport = {
  run_id: string;
  dataset_id: string;
  dataset_revision_id: string;
  revision_no: number;
  revision_input_sha256: string;
  sample_count: number;
  case_count: number;
  submitted_results: number;
  missing_results: number;
  status: AgentEvalRunStatus;
  model_name: string;
  prompt_version: string;
  graph_version: string;
  tool_versions: Record<string, string>;
  optimization_steps: string[];
  input_versions: {
    dataset_revision_id: string;
    revision_no: number;
    revision_input_sha256: string;
    case_inputs: Record<string, string>;
    references: Record<string, Record<string, unknown>>;
  };
  metrics: AgentEvalMetricAggregate[];
  cost: {
    measured_cases: number;
    avg_latency_ms: number | null;
    max_latency_ms: number | null;
    total_tokens: number | null;
    total_cost: number | null;
    total_tool_calls: number | null;
    total_tool_errors: number | null;
    total_retries: number | null;
  };
  cases: AgentEvalCaseScore[];
  trace_export: AgentEvalTraceExport;
  caveats: string[];
  no_single_score: boolean;
  generated_at: string;
};

export type AgentEvalCompare = {
  verdict: "improved" | "quality_regressed" | "no_quality_gain" | "inconclusive";
  reason_zh: string;
  baseline_run_id: string;
  candidate_run_id: string;
  dataset_revision_id: string;
  sample_count: number;
  quality: Record<
    string,
    {
      label_zh: string;
      direction: "higher" | "lower";
      baseline: number;
      candidate: number;
      delta: number;
      regressed: boolean;
      improved: boolean;
    }
  >;
  cost: Record<
    string,
    {
      label_zh: string;
      baseline: number | null;
      candidate: number | null;
      delta: number | null;
      improved: boolean;
    }
  >;
  regressions: string[];
  quality_improved: boolean;
  comparable_quality_metrics: number;
  trace_export: AgentEvalTraceExport;
};

// --- PaperAgent external autonomous research (specs/paperagent-integration.md) -------------

export type PaperAgentStatus = {
  configured: boolean;
  enabled: boolean;
  credentials_configured: boolean;
  base_url_configured: boolean;
  upstream_commit: string;
  message: string;
};

export type PaperAgentAttachment = {
  filename: string;
  sha256: string;
  size_bytes: number;
};

export type PaperAgentRunStatus =
  | "starting"
  | "created"
  | "running"
  | "paused"
  | "completed"
  | "failed"
  | "unavailable";

export type PaperAgentRun = {
  id: string;
  project_id: string;
  external_work_id: string | null;
  title: string;
  question: string;
  manuscript_question_id: string | null;
  task_id: string | null;
  status: PaperAgentRunStatus;
  upstream_commit: string;
  attachments: PaperAgentAttachment[];
  last_seen_at: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  reachable: boolean | null;
  task: Record<string, unknown> | null;
  research: Record<string, unknown> | null;
  // Latest upstream assistant text; null when unavailable, never synthesized locally.
  reply: string | null;
};

export type PaperAgentRunPage = {
  items: PaperAgentRun[];
  total: number;
};

export type PaperAgentFile = {
  path: string;
  name: string;
  size_bytes: number;
  modified: number | null;
  category: string;
  imported: boolean;
  sha256: string | null;
};

export type PaperAgentOutput = {
  id: string;
  filename: string;
  path: string;
  kind: "file" | "paper";
  sha256: string;
  size_bytes: number;
  source_modified_at: number | null;
  created_at: string;
};

export type PaperAgentOutputs = {
  run_id: string;
  upstream_available: boolean;
  error_code: string | null;
  error_message: string | null;
  files: PaperAgentFile[];
  imported: PaperAgentOutput[];
};

export type PaperAgentImportResult = {
  run_id: string;
  imported: PaperAgentOutput[];
  skipped_existing: number;
};
