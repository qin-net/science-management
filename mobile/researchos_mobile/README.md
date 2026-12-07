# ResearchOS Android 客户端（Flutter）

这是 `web/` 现有流程的 Flutter/Android 客户端，直接调用仓库内 FastAPI 后端
`/api/v1`，不复制后端代码。规格见
[`specs/mobile-flutter-client.md`](../../specs/mobile-flutter-client.md)。

## 运行环境

- Flutter 3.38+ / Dart 3.10+
- 可访问的 ResearchOS 后端
- Android 模拟器或真机

## 启动

```bash
cd mobile/researchos_mobile
flutter pub get
flutter run
```

默认 API 地址是 `http://10.0.2.2:8000`（Android 模拟器访问宿主机）。真机调试时在
登录页的「服务器地址」中填写电脑的局域网地址，例如 `http://192.168.1.10:8000`。
地址会自动补全 `/api/v1`。

登录复用 Web 的 HttpOnly Cookie 会话：客户端保存 `Set-Cookie: ros_session`，
后续请求通过 `Cookie: ros_session=...` 发送。没有新增后端接口，也没有绕过 CSRF 的
特殊请求头。

## 功能范围

- 登录 / 注册 / 工作区切换、找回密码与时间机器
- 工作区首页、项目列表、项目概览与成员管理
- PDF 上传、DOI / arXiv 导入、多源文献检索、解析块阅读、提问与摘要、笔记
- 任务与项目笔记；任务草稿、依赖图与排期
- 组会、研究问题与稿件编辑 / 导出
- PaperAgent：状态、模板、启动运行、输出导入、实验策略
- 通知与通知偏好、服务器地址、退出登录
- 项目详情右上角「功能中心」：按业务域进入 Web 端的全部长尾面板

## Web 组件覆盖矩阵

`web/src/components` 共 109 个 TSX 组件。状态含义：

- **已实现**：原生 Flutter 页面/表单，调用同一 `/api/v1` 端点并保留写操作与权限。
- **功能等价**：桌面专属交互（React Flow、Monaco、PDF.js、3D 星图）用 Flutter 原生画布、
  列表、源码编辑框或 `pdfx` 实现，数据与操作结果一致，不追求逐像素一致。
- **受限**：仅缺少无法在移动端等价实现的能力，原因见下文。

| Flutter 入口 | 覆盖的 Web 组件 | 状态 |
| --- | --- | --- |
| 首页 / 项目八个标签页 | Overview、Tasks、Notes、Meetings、PaperAgentPanel、AskPanel、ui | 已实现 |
| `PlanningModulesPage` | ProjectMaterials、ProjectMemory、ProjectOutcomes、Submissions、SubmissionWorkflow、ProjectPlanning、ProjectUpdateSettings、Milestones、Decisions、Glossary、Memories | 已实现 |
| `ResearchQuestionsPage` | ResearchQuestions、ResearchPlan、LabOpportunityPanel | 已实现 |
| `TaskModulesPage` | TaskDrafts、TaskDependencies、TaskGraph、TaskSchedule | 功能等价 |
| `IntelligenceModulesPage` | WorkspaceCopilot、ProjectAnalytics、ResearchPulse、NextSteps、RadarPanel、RadarSummary、DailyReport、WeeklyReport、WorkspaceReminders | 已实现 |
| `GraphModulesPage` | BrainGraph、BrainStarMap、ResearchDna、DigitalTwinPanel、IdeaGalaxy、MindmapPanel、DebatePanel、AnalysisPanel | 功能等价 |
| `LiteratureSearchModulesPage` | LiteratureSearch、MultiRoundSearch、SearchPlans、SurveyPanel、MultiSummaryPanel、ExportCitations、ReferencePanel | 已实现 |
| `BrowserWorkerPage` | BrowserWorkerPanel | 已实现 |
| `LiteratureMatrixModulesPage` | LiteratureMatrix、MatrixTrend、LiteratureComparison、RelatedWorkPanel、RelatedResearchPanel、ConflictsPanel、CitationNetworkPanel、CitationFlow | 功能等价 |
| `ReaderDeepModulesPage` | PaperStructurePanel、FiguresPanel、FormulaPanel、TranslationPanel、BilingualView、PaperReadingMark、PaperCodePanel、LimitationsPanel、MotivationPanel、MethodAnimationPanel、SummaryPanel | 功能等价 |
| `PdfCanvasPage` | PdfView、PdfOutline、PdfSelection | 功能等价 |
| `ExperimentModulesPage` | ExperimentProtocols、ExperimentRuns、ExperimentMemory、ExperimentConsistencyPanel、ExperimentProgress、ExperimentDesignPanel、ExperimentDataPanel、ExperimentTwin、ExperimentMetricCharts、MeetingExperimentControls | 功能等价 |
| `LabModulesPage` | LabNotebook、LabAutoml、LabFlowPanel、FlowGraphNode、CodeWorkspace、EvaluationPanel、ReproducibilityPanel、TeamHub、LabView | 功能等价 |
| `MeetingModulesPage` | MeetingIntelligence、MeetingRecordingPanel、MeetingPptImport、SpeechControls | 功能等价 |
| `WritingModulesPage` | Manuscript、ManuscriptRichDoc、ManuscriptRichDocEditor、ManuscriptLatex、LatexSourceEditor、WriteCollab、QualityReport、MockReview | 受限（实时 Yjs 编辑） |
| `TeamModulesPage` | Members、TeamRolesPanel、CapabilityProfile、Notifications、NoteBody | 已实现 |
| `AccountModulesPage` | PasswordReset、TimeMachine | 已实现 |

### 原生替代

- React Flow / 3D 星图 / 思维导图 → `CustomPainter` 画布、节点边列表与
  `InteractiveViewer` 平移缩放；不伪造布局数据，节点与边全部来自接口。
- Monaco 与 LaTeX 编辑器 → 等宽 `TextField` + 真实保存/版本接口，无语法高亮。
- PDF.js → `pdfx` 渲染真实 PDF 字节；`selection-geometry` 的逐字符框直接叠加在页面上，
  点按起点/终点即可选择并复制真实原文。
- 浏览器下载/截图 → 通过已登录的 `ApiClient` 取回字节，写入应用文档目录后用系统应用打开；
  “在浏览器打开”使用服务端返回的真实 `final_url`。
- 浏览器 `SpeechRecognition`/`SpeechSynthesis` → Android `SpeechRecognizer` 与设备 TTS；
  语音输入结果以 `input_kind=asr` 提交，回答仍由服务端依据真实转写生成；阅读器每个文本块
  也可用设备 TTS 朗读/停止。
- 稿件导出 → 直接调用后端 `export?format=docx|pdf|tex`，保存到应用文档目录并用系统应用打开。
- 浏览器 `MediaRecorder` → `record` 采集 16 kHz PCM，按约 5 秒封装为 WAV 分片上传到
  现有录音会话；同时保留音频文件选择与服务端 ASR。
- 任务排期 → 时间线条可整体拖动，左右把手分别调整开始/期限，保存时携带
  `expected_version` 并处理版本冲突。

### 受限项

- **PDF 大纲**：`pdfx` 不暴露 PDF 书签树，移动端以真实页码跳转和解析结构代替；
  字符框选择已按服务端坐标复现。
- **实时协同编辑**：Web 的 `WriteCollab` 使用 Yjs + WebSocket/轮询；Flutter 已接入版本批注、
  协作传输状态和快照浏览/恢复，但没有内嵌 Yjs 引擎，因此不做多人实时文本合并。
- **语音能力**：`SpeechRecognizer`/设备 TTS 是否存在取决于系统语音服务；不可用时页面
  明确提示并允许直接输入文字，不生成假转写或假音频。
- 不包含离线缓存；所有内容实时来自后端。Cookie 存在应用私有 SharedPreferences 中，
  后续可迁移到 Android Keystore。开发期允许明文 HTTP，生产部署必须使用 HTTPS。

## 检查

```bash
flutter analyze
flutter test
```

按要求不在此阶段打 APK 包，不生成 APK/AAB 构建产物。
