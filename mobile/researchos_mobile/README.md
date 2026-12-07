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
- **受限**：仅缺少浏览器/设备专属能力，原因见下文。

| Flutter 入口 | 覆盖的 Web 组件 | 状态 |
| --- | --- | --- |
| 首页 / 项目八个标签页 | Overview、Tasks、Notes、Meetings、PaperAgentPanel、AskPanel、ui | 已实现 |
| `PlanningModulesPage` | ProjectMaterials、ProjectMemory、ProjectOutcomes、Submissions、SubmissionWorkflow、ProjectPlanning、ProjectUpdateSettings、Milestones、Decisions、Glossary、Memories | 已实现 |
| `ResearchQuestionsPage` | ResearchQuestions、ResearchPlan、LabOpportunityPanel | 已实现 |
| `TaskModulesPage` | TaskDrafts、TaskDependencies、TaskGraph、TaskSchedule | 功能等价 |
| `IntelligenceModulesPage` | WorkspaceCopilot、ProjectAnalytics、ResearchPulse、NextSteps、RadarPanel、RadarSummary、DailyReport、WeeklyReport、WorkspaceReminders | 已实现 |
| `GraphModulesPage` | BrainGraph、BrainStarMap、ResearchDna、DigitalTwinPanel、IdeaGalaxy、MindmapPanel、DebatePanel、AnalysisPanel | 功能等价 |
| `LiteratureSearchModulesPage` | LiteratureSearch、MultiRoundSearch、SearchPlans、SurveyPanel、MultiSummaryPanel、ExportCitations、ReferencePanel | 已实现 |
| `BrowserWorkerPage` | BrowserWorkerPanel | 受限 |
| `LiteratureMatrixModulesPage` | LiteratureMatrix、MatrixTrend、LiteratureComparison、RelatedWorkPanel、RelatedResearchPanel、ConflictsPanel、CitationNetworkPanel、CitationFlow | 功能等价 |
| `ReaderDeepModulesPage` | PaperStructurePanel、FiguresPanel、FormulaPanel、TranslationPanel、BilingualView、PaperReadingMark、PaperCodePanel、LimitationsPanel、MotivationPanel、MethodAnimationPanel、SummaryPanel | 功能等价 |
| `PdfCanvasPage` | PdfView、PdfOutline、PdfSelection | 功能等价 |
| `ExperimentModulesPage` | ExperimentProtocols、ExperimentRuns、ExperimentMemory、ExperimentConsistencyPanel、ExperimentProgress、ExperimentDesignPanel、ExperimentDataPanel、ExperimentTwin、ExperimentMetricCharts、MeetingExperimentControls | 功能等价 |
| `LabModulesPage` | LabNotebook、LabAutoml、LabFlowPanel、FlowGraphNode、CodeWorkspace、EvaluationPanel、ReproducibilityPanel、TeamHub、LabView | 功能等价 |
| `MeetingModulesPage` | MeetingIntelligence、MeetingRecordingPanel、MeetingPptImport、SpeechControls | 受限 |
| `WritingModulesPage` | Manuscript、ManuscriptRichDoc、ManuscriptRichDocEditor、ManuscriptLatex、LatexSourceEditor、WriteCollab、QualityReport、MockReview | 功能等价 |
| `TeamModulesPage` | Members、TeamRolesPanel、CapabilityProfile、Notifications、NoteBody | 已实现 |
| `AccountModulesPage` | PasswordReset、TimeMachine | 已实现 |

### 原生替代

- React Flow / 3D 星图 / 思维导图 → `CustomPainter` 画布、节点边列表与平移缩放；
  不伪造布局数据，节点与边全部来自接口。
- Monaco 与 LaTeX 编辑器 → 等宽 `TextField` + 真实保存/版本接口，无语法高亮。
- PDF.js → `pdfx` 渲染真实 PDF 字节；目录来自 PDF，文本选择来自解析块。
- Markdown 下载 → 展示服务器真实返回并支持复制，不写本地文件（应用未引入文件写入插件）。

### 受限项

- **BrowserWorkerPage**：下载文件只能复制真实 URL，最终页面为可选文本；应用未引入
  `url_launcher`/`path_provider`，不能直接打开或保存到本地。
- **MeetingModulesPage**：没有设备麦克风插件，录音面板只提供真实的录音会话/音频分片
  上传 API 与文件选择；浏览器 `SpeechRecognition`/`SpeechSynthesis` 回退未复刻，
  服务端 TTS 暂未接入播放。转写、纪要、PPT 导入与服务端 ASR 均为真实端点。
- **PDF 字符框批注**：移动端以解析文本块选择代替坐标框，避免伪造像素级定位。
- **任务图/排期**：依赖图与 56 天时间轴为只读/对话框改期，不含 Web 的拖拽缩放与月历拖动。
- **稿件导出**：仅提供后端支持的 LaTeX 源码（`format=tex`）；DOCX/PDF 二进制导出留在 Web。
- 不包含离线缓存；所有内容实时来自后端。Cookie 存在应用私有 SharedPreferences 中，
  后续可迁移到 Android Keystore。开发期允许明文 HTTP，生产部署必须使用 HTTPS。

## 检查

```bash
flutter analyze
flutter test
```

按要求不在此阶段打 APK 包，不生成 APK/AAB 构建产物。
