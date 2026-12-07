/** Every failure reaches the UI as an ApiFailure carrying the server's code and request ID. */

import type { BrowserFetch, BrowserImportResult } from "@/lib/types";

const MESSAGES: Record<string, string> = {
  not_authenticated: "请先登录",
  session_expired: "登录已过期，请重新登录",
  invalid_credentials: "邮箱或密码不正确",
  email_taken: "该邮箱已注册",
  registration_closed: "此服务器已关闭注册",
  oidc_disabled: "此服务器未启用单点登录",
  oidc_misconfigured: "单点登录配置不完整，请联系管理员",
  oidc_provider_error: "身份提供方拒绝了这次登录",
  oidc_invalid_request: "单点登录响应不完整，请重新登录",
  oidc_invalid_state: "登录状态已失效，请重新登录",
  oidc_nonce_invalid: "身份令牌校验失败，请重新登录",
  oidc_id_token_invalid: "身份令牌校验失败，请重新登录",
  oidc_email_unverified: "身份提供方未验证该邮箱，无法登录",
  oidc_token_exchange_failed: "授权码已失效，请重新登录",
  account_inactive: "该账号已停用",
  password_reset_unavailable: "此服务器未配置账号恢复，请联系管理员",
  invalid_reset_token: "重置链接无效、已过期或已使用，请重新申请",
  forbidden: "你的角色无权执行此操作",
  not_found: "内容不存在，或你无权访问",
  csrf_rejected: "请求来源未被允许，请检查 ALLOWED_ORIGINS",
  weekly_report_not_saved: "该范围没有这个周报版本",
  meeting_invalid_timezone: "请填写有效的组会时区，例如 Asia/Shanghai。",
  meeting_nonexistent_time: "组会时区在夏令时切换时跳过了这个时间，请另选时间。",
  meeting_invalid_recurrence: "请为周期组会设置时区和结束日期。结束日期应在首场当天起 366 天内。",
  meeting_invalid_time: "请选择有效的开始时间。单次改期必须选未来的时间。",
  meeting_cancelled: "组会已取消。",
  meeting_occurrence_inactive: "该场次已开始、取消或重新排期，请刷新列表。",
  meeting_occurrence_collision: "这个时间已有同一系列的场次，请选择其他时间。",
  consent_required: "请先记录录音同意，再开始录音。",
  consent_revoked: "录音同意已撤销，新的录音已被阻止。",
  session_already_active: "这场组会已有正在进行的录音会话，请刷新后重连续传。",
  recording_stopped: "这次录音会话已经停止，不能继续上传。",
  chunk_out_of_order: "音频分片序号不连续，请从服务端给出的下一段序号继续上传。",
  idempotency_conflict: "同一个幂等键被用于不同的音频内容，请为新分片使用新的幂等键。",
  chunk_too_large: "单个音频分片不能超过 2 MiB。",
  chunk_limit: "这次录音的音频分片数量已达到上限。",
  session_too_large: "这次录音的总大小已达到上限。",
  chunk_type_not_allowed: "音频分片类型不受支持，请使用 webm、ogg、wav、mp4、mpeg 或 aac。",
  empty_chunk: "音频分片不能为空。",
  transcript_limit: "这场组会的转写片段已达到上限。",
  timestamp_not_in_transcript: "时间点不在任何转写片段内，无法回听定位。",
  timestamp_required: "关键问题和重点标记需要时间点或转写片段。",
  invalid_segment_reference: "所选转写片段不属于这场组会。",
  no_minutes_draft: "请先保存一份临时纪要，再定为最终版。",
  minutes_revision_limit: "这场组会的纪要修订已达到上限。",
  no_transcript: "还没有转写片段，虚拟导师无从回答。请先补充转写。",
  transcript_too_long: "转写太长，一次问答放不下，请缩小范围。",
  advisor_turn_limit: "这场组会的虚拟导师问答已达到轮次上限。",
  session_required: "请先开始录音会话，再补充转写。",
  invalid_segment: "请填写有效的开始/结束秒数和转写文本。",
  tts_unavailable: "此浏览器不支持语音合成回退。",
  asr_fallback_unavailable: "此浏览器不支持语音识别回退，请直接输入文字。",
  unsupported_presentation_format: "仅支持 .pptx、.pdf、.txt 或 .md 演示文稿。",
  presentation_too_large: "演示文稿超过 8 MiB，或页数/文字超出上限。",
  pptx_parse_failed: "无法解析这个 PPTX，请确认文件未损坏且包含幻灯片。",
  presentation_empty: "演示文稿没有可读取的文字；图片和宏不会读取。",
  imported_slide_limit: "演示文稿超过 60 页上限。",
  upload_aborted: "上传中断，请重试。",
  invalid_report_period: "请选择 1970 至 2099 年间的 1 至 7 个连续自然日",
  invalid_report_date: "请选择 1970 至 2099 年间的 UTC 日期",
  invalid_report_window: "请选择 1970 至 2099 年间、最多 32 个连续自然日的日期窗口",
  invalid_time_range: "时间范围无效：结束时间不能早于开始时间，且必须带 UTC 时区",
  time_range_too_large: "时间范围不能超过 366 天",
  invalid_cursor: "分页游标无效，请刷新后重试",
  invalid_snapshot_request: "请选择事件，或给出对象和时刻，不要同时提供",
  unsupported_snapshot_object: "该对象没有可重建的版本历史",
  version_conflict: "内容已被他人修改，请刷新后再试",
  invalid_transition: "当前状态不能变更为该状态，请刷新后重试",
  outcome_fields_required: "该状态缺少必填信息，请补全日期或最终稿版本",
  invalid_manuscript_version: "最终稿版本不存在，或不属于这个项目",
  invalid_date_order: "投稿、修回、录用、发表日期必须按顺序填写",
  matrix_dimension_exists: "已有同名矩阵维度（不区分大小写），请换一个名称",
  invalid_dimension_order: "维度顺序无效，请刷新后重试",
  invalid_comparison_papers: "请选择 2 至 5 篇不同文献进行对比",
  duplicate_comparison_papers: "选择的文献有重复，请重新选择",
  invalid_comparison_dimension: "对比维度无效，请刷新后重试",
  duplicate_comparison_dimension: "对比维度有重复，请刷新后重试",

  invalid_dimension: "所选矩阵维度不存在，请刷新后重试",
  experiment_attachment_size: "请选择 1 字节至 1 MiB 的结果文件",
  experiment_artifact_limit: "该实验已达到附件数量上限",
  experiment_statistics_group: "统计检验每组需要 1 至 20 条不重复的实验记录",
  experiment_statistics_selection: "基线和对比不能使用同一条实验记录",
  experiment_data_stale: "抽取结果不属于当前 PDF 版本，已丢弃，请重新抽取",
  lab_search_space_invalid: "搜索空间不合法：请检查范围、步长、候选值或组合数量",
  lab_trial_params_invalid: "试验参数不在搜索空间内，或缺少/多出了参数",
  lab_trial_reading_invalid: "请为每个目标提供一个有限的读数；失败试验不能带读数",
  lab_budget_exceeded: "已超过该研究的预算上限，本次登记被拒绝",
  lab_run_not_completed: "关联的实验运行没有完成，请登记为失败试验",
  lab_run_metric_missing: "关联的实验运行没有唯一匹配的目标指标",
  lab_reading_mismatch: "填写的读数与已登记实验运行中的指标不一致",
  lab_automl_algorithm_invalid: "AutoML 候选算法未知或重复",
  empty_experiment_artifact: "结果文件为空",
  input_version_in_use: "该数据或环境版本已被实验运行引用，不能删除",
  experiment_memory_links: "来源链接最多 20 项，请删掉一些再保存",
  notebook_name_exists: "项目里已有同名 Notebook，请换一个名称",
  notebook_version_conflict: "Notebook 已被其他人更新，请刷新后再保存",
  notebook_version_not_found: "这个 Notebook 版本不存在，请刷新后重试",
  notebook_cell_not_found: "这个单元格不在所选版本里，请刷新后重试",
  notebook_cell_not_code: "只能运行代码单元格，Markdown 不会被执行",
  notebook_cell_empty: "这个代码单元格是空的，请先写代码",
  runner_unavailable: "服务器尚未配置执行器（Notebook/实验 Runner），代码或实验没有被执行",
  gpu_resource_exists: "项目里已有同名 GPU 资源",
  gpu_capacity_exceeded: "申请卡数超过资源总容量",
  gpu_resource_disabled: "该 GPU 资源已被禁用，不能分配",
  gpu_allocation_closed: "这个 GPU 分配已结束，不能再次取消",
  code_path_invalid: "文件路径无效：请使用项目内相对路径，不能包含 ..、反斜杠或空路径段",
  code_file_exists: "项目里已有这个路径的文件，请换一个路径",
  code_file_limit: "项目代码文件已达上限（500 个），请先整理已有文件",
  code_version_conflict: "文件已被其他成员更新，请刷新后再保存",
  code_message_invalid: "版本说明最多 200 个字符",
  code_source_invalid: "文件来源地址过长",
  code_instruction_invalid: "请填写希望 AI 助手完成的具体任务",
  lab_code_unsupported_output: "模型没有给出能追溯到当前文件版本的代码或说明，请重试",
  code_test_command_invalid: "所选测试命令不适用于这个提交，请刷新后重新选择",
  code_test_runner_unavailable: "未配置代码测试 Runner，测试没有执行",
  code_test_runner_error: "测试 Runner 无法完成请求，测试结果未知",
  code_test_timeout: "测试在设定超时内没有完成，已终止，结果未通过",
  code_test_change_not_found: "所选代码提交不存在，请刷新后重试",
  code_test_snapshot_too_large: "该提交的代码快照过大，无法发送给测试 Runner",
  project_archived: "项目已归档，只读",
  flow_invalid: "实验流程未通过校验，请按列出的问题修改后再保存或运行",
  flow_version_conflict: "流程已被其他成员保存为新版本，请刷新版本历史后再试",
  flow_run_state: "该节点或运行的状态不允许此操作，请刷新后重试",
  flow_retry_limit: "这次运行已达到重试次数上限",
  flow_node_unknown: "事件引用了不属于这次运行的节点",
  flow_event_invalid: "失败事件必须写明失败原因",
  flow_event_bounds: "运行事件的输入、输出或资源数据超过大小上限",
  file_too_large: "文件超过上传上限",
  not_a_pdf: "这不是有效的 PDF 文件",
  duplicate_file: "项目里已有相同文件",
  duplicate_citation_key: "本项目已有文献使用该引用键",
  duplicate_doi: "项目里已有相同 DOI 的文献",
  invalid_doi: "DOI 格式不正确，应形如 10.1234/abc",
  invalid_arxiv_id: "arXiv ID 格式不正确，应形如 1706.03762",
  public_identifier_required: "查询引用或相关研究需要公开 DOI、arXiv ID 或 OpenAlex ID",
  duplicate_arxiv_id: "项目里已有相同 arXiv ID 的文献",
  duplicate_paper: "这篇文献已在项目中",
  search_rate_limited: "搜索太频繁，请稍后再试",
  doi_not_found: "Crossref 和 OpenAlex 都没有这个 DOI",
  arxiv_not_found: "arXiv 没有这个编号的条目",
  sources_unavailable: "所有可查的来源都没有给出答复，请稍后再试",
  record_incomplete: "来源给出的记录缺少标题，无法导入",
  invalid_anchor: "批注所指的文本块已不在这个版本的当前解析结果里，请刷新后重选",
  invalid_anchor_quote: "批注引用的原文与这一稿件版本不一致，请重新选择后再提交",
  invalid_message: "协作消息格式无效，请刷新后重试",
  comment_limit: "该稿件的批注数量已达上限",
  reply_limit: "该批注的回复数量已达上限",
  comment_thread_resolved: "该批注已解决，请先重新打开再回复",
  comment_not_author: "只有批注作者可以编辑这条内容",
  collab_update_too_large: "协作更新超过大小上限（256 KiB），请改用快照",
  collab_snapshot_too_large: "协作快照超过大小上限（1 MiB）",
  collab_rate_limited: "协作写入太频繁，请稍后再试",
  manuscript_pdf_unavailable: "PDF 编译环境或中文字体尚不可用，可先导出 DOCX 或 TEX",
  manuscript_pdf_busy: "正在编译另一份 PDF，请稍后重试",
  manuscript_pdf_timeout: "PDF 编译超时，可先导出 TEX 或 DOCX",
  manuscript_pdf_failed: "PDF 编译未成功，可先导出 TEX 或 DOCX",
  manuscript_export_failed: "稿件导出失败，请重试",
  selection_not_in_version: "所选文本不属于这一稿件版本，请先保存或刷新后再试",
  selection_too_long: "所选文本过长，请分段处理（稿件建议最多 4000 字，公式分析最多 2000 字）",
  selection_changed: "所选文本已变化，请重新选择后再生成建议",
  quality_version_changed: "稿件版本已变化，请刷新后重新生成质量报告",
  empty_manuscript: "当前稿件版本没有可审阅的大纲或草稿",
  invalid_assignee: "负责人必须是这个工作区的成员",
  nothing_to_export: "没有带标题的文献可以导出",
  too_many: "文献太多，一次最多导出 500 篇",
  model_not_configured: "服务器没有配置模型密钥（ANTHROPIC_API_KEY），暂时不能使用模型功能",
  model_unavailable: "模型服务暂时不可用，请稍后再试或联系管理员",
  model_busy: "模型服务繁忙，请稍后再试",
  model_rejected: "模型服务拒绝了这次请求",
  model_timeout: "模型回答超时，请缩小范围后再试",
  model_refused: "模型拒绝回答这个问题",
  model_bad_output: "模型返回的内容无法使用，请重试",
  lab_unsupported_output: "模型没有给出可追溯到本项目文献的报告内容，请重试",
  model_rate_limited: "使用模型太频繁或今日额度已用完，请稍后再试",
  no_readable_papers: "所选文献都没有可用的解析文本，请先等待解析完成",
  no_debate_evidence:
    "这个项目还没有可用于辩论的原文、笔记或假设，请先导入并解析文献，或添加笔记/研究假设",
  code_not_grounded:
    "模型生成的代码没有可在原文中逐字核对的依据，已拒绝；请重试或缩小选中文本块",
  invalid_blocks: "要翻译的文本块已不在这个版本的当前解析结果里，请刷新后重试",
  term_exists: "术语表里已有这个原文（不区分大小写），请直接改它的译法",
  glossary_full: "这个语言的术语表已满（最多 500 条）",
  duplicate_memory: "同一类里已有这条记忆（不区分大小写）",
  memory_limit: "记忆已满（最多 100 条），请先删掉一些",
  nothing_to_infer: "这个工作区没有进行中的项目，模型无从推断",
  context_too_large: "所选文献太长，一次问不了，请少选几篇",
  retrieval_not_ready: "部分论文的索引尚不可用，请稍后重试或缩小论文范围",
  retrieval_busy: "本地论文检索繁忙，请稍后重试",
  paperqa_unavailable: "论文问答组件暂不可用",
  summary_in_progress: "已有成员正在生成这份内容，请稍后再试",
  method_not_generated: "尚无成员为这个 PDF 版本生成方法动画",
  template_config_invalid:
    "模型给出的方法配置没有通过模板的维度或边校验，无法渲染，请重试或换一篇文献",
  summary_source_changed: "文献版本或解析结果有更新，请重新生成总结",
  version_not_parsed: "这个 PDF 版本尚未解析，无法生成复现指南，请等待解析完成",
  version_changed: "这个 PDF 版本已重新解析，请重新生成分析",
  formula_stale: "公式识别或解释结果不属于当前 PDF 版本，已丢弃，请重新识别。",
  invalid_selection: "所选文本不属于这个 PDF 版本的当前解析结果，请刷新后重试",
  references_not_parsed: "这个 PDF 版本尚未解析，暂时无法识别参考文献与引文，请等待解析完成",
  document_too_large: "这个 PDF 版本的解析文本过大，无法在限定范围内识别参考文献与引文",
  retrieval_unavailable: "本地论文检索暂不可用",
  no_retrievable_text: "当前范围内没有适合本次问题的原文片段，请缩小范围或选一段原文提问",
  copilot_empty_question: "请先输入问题",
  copilot_history_too_long: "追问历史太长，请开始新对话",
  copilot_context_too_large: "工作区内容或问题太长，无法一次发送，请缩小到单个项目或开始新对话",
  survey_evidence_invalid: "模型返回的综述里有无法核对的原文证据，已拒绝这份结果，请重试",
  nothing_to_plan:
    "项目还没有目标、背景、任务或文献，模型无从提出任务，请先补充项目信息或选几篇文献",
  goal_target_not_future: "目标日期必须晚于今天",
  goal_target_out_of_horizon: "目标日期超出允许范围（最多 365 天）",
  blocked_reason_required: "受阻的任务必须写明原因",
  task_dependency_cycle: "这组前置任务会形成环路，请移除其中一项",
  milestone_state: "当前里程碑状态不支持此操作",
  blocked_reason_not_allowed: "只有受阻的任务才有受阻原因",
  invalid_date_range: "开始日期不能晚于期限",
  job_active: "有解析任务正在进行，请先取消",
  job_finished: "任务已结束",
  parser_unavailable: "此解析器在服务器上不可用",
  notification_not_found: "这条通知不存在，或不属于你",
  notification_not_delivered: "这条通知尚未投递，请稍后再试",
  notification_invalid_timezone: "请填写有效的通知时区，例如 Asia/Shanghai",
  notification_invalid_quiet_hours: "免打扰开始和结束时间必须同时填写，且不能相同",
  user_not_found: "没有使用此邮箱的注册用户",
  already_member: "此用户已是成员",
  last_owner: "工作区至少要保留一位所有者",
  membership_expired: "外部协作者权限已过期，请联系负责人延长有效期",
  expiry_required: "外部协作者必须设置有效期",
  invalid_capabilities: "权限组合无效，请至少保留“查看”并选择该角色允许的权限",
  invalid_role_combination: "科研角色与旧版工作区角色不匹配，请刷新后重试",
  shared_list_exists: "已有同名的共享文献视图",
  already_shared: "这篇文献已在该共享视图中",
  file_missing: "存储的文件已丢失，请上传新版本",
  database_unavailable: "数据库不可用，请稍后重试",
  database_not_configured: "服务器未配置数据库",
  validation_error: "输入内容不符合要求",
  backend_unreachable: "无法连接后端服务",
  pdf_unreadable: "PDF 已损坏或被加密，无法读取",
  no_extractable_text: "未找到文本层，疑似扫描件，需要 OCR 解析器",
  parse_timeout: "解析超时",
  parser_crashed: "解析进程异常退出",
  parser_empty_output: "解析器没有产出有效内容",
  parser_bad_output: "解析器产出的数据不合法",
  browser_url_invalid: "网址格式不正确，请输入完整的 http 或 https 地址。",
  browser_scheme_blocked: "只允许读取 http 或 https 网页。",
  browser_host_blocked: "该网址指向内网、本机或云元数据地址，已阻止访问。",
  browser_domain_not_allowed: "该域名不在允许读取的范围内。",
  browser_timeout: "读取网页超时，本次未取得内容。这不代表没有相关研究。",
  browser_blocked: "网页访问被安全策略阻止，本次未取得内容。",
  browser_parse_error: "网页内容无法解析，本次未取得内容。",
  browser_unavailable: "服务器暂未部署浏览器组件（Playwright），无法读取网页。",
  browser_rate_limited: "读取网页太频繁，请稍后再试。",
  browser_download_not_staged: "这个下载不在待导入状态，可能已导入或被拒绝。",
  browser_artifact_missing: "网页截图或下载文件已不可用。",
  browser_failed: "浏览器读取失败，本次未取得内容。",
  worker_lost: "Worker 在解析中途停止",
  worker_error: "Worker 内部错误",
  submission_comment_limit: "一套投稿目标最多登记 200 条审稿意见，请先整理已有意见",
  submission_attempt_limit: "这套投稿目标已保存 100 次投稿检查，请先归档旧记录",
  submission_evidence_mismatch: "引文必须与所选稿件版本或实验记录逐字一致",
  submission_evidence_ambiguous: "这段引文在稿件中出现多次，请多选几句以便唯一定位",
  submission_mapping_required: "标记为已处理之前，请先保存意见到修改段落的映射",
  submission_reject_reason_required: "驳回审稿意见时请填写原因",
  submission_reject_reason_not_allowed: "只有被驳回的意见才能填写原因",
  submission_status_transition: "只有待提交的检查可以标记为已提交或撤回",
  experiment_consistency_too_large: "稿件版本太长，一次无法完整检查；请分段或减少内容后再试",
  agent_eval_dataset_exists: "项目里已有同名评测数据集，请换一个名称",
  agent_eval_case_invalid: "评测用例不合法：请检查冻结来源、引用、期望值或该任务类型必填的输入",
  agent_eval_sample_mismatch: "样本数必须等于所选冻结版本的用例数",
  agent_eval_run_finished: "这次评测运行已经结束，不能再提交结果或重复结束",
  agent_eval_result_conflict: "这个用例已有不同的显式结果；如需修改，请新建一次评测运行",
  agent_eval_not_comparable: "两次运行必须使用同一冻结数据集版本、相同样本数和相同已提交用例集合",
  paperagent_not_configured: "服务器尚未配置 PaperAgent 外部研究服务，未创建任何运行",
  paperagent_unreachable: "PaperAgent 服务当前不可达；没有生成或导入任何伪造结果",
  paperagent_auth_failed: "PaperAgent 拒绝了当前服务凭据，请检查服务端配置",
  paperagent_attachment_invalid: "附件不合法：请检查文件名、重复项、base64 内容或大小上限",
  paperagent_attachment_exists: "PaperAgent 工作区已有同名附件，请改名后重试",
  paperagent_message_rejected: "PaperAgent 拒绝了这次研究问题，服务端已记录真实失败原因",
  paperagent_task_not_started: "PaperAgent 未在限制的轮询次数内创建任务，本次运行已失败",
  paperagent_task_failed: "PaperAgent 研究任务失败，原因以服务端返回为准",
  paperagent_output_not_found: "所选文件不在 PaperAgent 工作区，请刷新结果列表",
  paperagent_no_outputs: "PaperAgent 还没有可导入的文件或生成的论文，未导入任何内容",
  paperagent_import_too_large: "所选结果超过一次导入的大小或数量上限",
  paperagent_not_started: "这次运行没有创建外部工作，无法读取或导入结果",
  paperagent_run_finished: "这次 PaperAgent 运行已经结束",
  paperagent_pause_ineffective: "PaperAgent 没有真正暂停任务，请查看服务端状态",
  paperagent_http_error: "PaperAgent 返回了 HTTP 错误，已记录真实状态码",
  paperagent_protocol_error: "PaperAgent 返回了无法解析的响应",
  paperagent_response_too_large: "PaperAgent 返回内容超过服务端大小上限",
};

export function describeCode(code: string | null, fallback?: string | null): string {
  return (code && MESSAGES[code]) || fallback || code || "未知错误";
}

export class ApiFailure extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
    readonly requestId: string | null = null,
  ) {
    super(describeCode(code, message));
  }
}

async function failureFrom(response: Response): Promise<ApiFailure> {
  const body = await response.json().catch(() => null);
  const error = body?.error;
  if (!error) {
    // The Next proxy answers with plain text when the API process is down.
    return new ApiFailure(response.status, "backend_unreachable", `HTTP ${response.status}`);
  }
  return new ApiFailure(
    response.status,
    error.code,
    error.message,
    error.details ?? {},
    error.request_id ?? null,
  );
}

export async function api<T>(
  path: string,
  init: RequestInit = {},
  onHeaders?: (headers: Headers) => void,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, init);
  } catch (error) {
    // A caller cancelling a stale request is not a backend failure.
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiFailure(0, "backend_unreachable", "network error");
  }
  if (!response.ok) {
    throw await failureFrom(response);
  }
  onHeaders?.(response.headers);
  if (response.status === 204) {
    return undefined as T;
  }
  return response.json();
}

export function sendJson<T>(
  path: string,
  method: string,
  body?: unknown,
  onHeaders?: (headers: Headers) => void,
): Promise<T> {
  return api<T>(
    path,
    {
      method,
      headers: { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
    onHeaders,
  );
}

export function uploadPdf<T>(path: string, file: File): Promise<T> {
  const query = new URLSearchParams({ filename: file.name });
  return api<T>(`${path}?${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/pdf" },
    body: file,
  });
}

/** A file the server builds on request; failures are read as JSON like any other call. */
export async function fetchFile(path: string): Promise<{ blob: Blob; headers: Headers }> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`);
  } catch {
    throw new ApiFailure(0, "backend_unreachable", "network error");
  }
  if (!response.ok) {
    throw await failureFrom(response);
  }
  return { blob: await response.blob(), headers: response.headers };
}

export function readWebPage(
  projectId: string,
  url: string,
  options: { timeout_seconds?: number; max_redirects?: number } = {},
): Promise<BrowserFetch> {
  return sendJson(`/projects/${projectId}/browser-fetches`, "POST", { url, ...options });
}

export function importWebDownload(
  projectId: string,
  fetchId: string,
  downloadId: string,
): Promise<BrowserImportResult> {
  return sendJson(
    `/projects/${projectId}/browser-fetches/${fetchId}/downloads/${downloadId}/import`,
    "POST",
  );
}
