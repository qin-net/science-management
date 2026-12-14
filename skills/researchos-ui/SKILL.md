---
name: researchos-ui
description: ResearchOS 前端视觉与交互规范（Flutter Android 客户端 + Next.js Web 工作台）。当用户要求美化界面、改 UI、做设计评审、新增页面或组件、适配深色模式、检查 Material 3 一致性、提升移动端观感，或提到「界面太丑 / 不好看 / 排版 / 配色 / 间距 / 圆角 / 动效 / 空状态」时使用。内置项目设计令牌、组件配方与审查清单，并路由到 material-3、refactoring-ui、mobile-app-ui-design 三个上游 skill。
---

# ResearchOS UI

一句话：**把界面做成安静的科研仪器，而不是消费级 App。** 信息密度高、视觉噪音低、状态永远说得清。

这个 skill 是项目适配层：它规定「在本仓库里什么算好看、什么算违规」。需要组件语义、视觉原理或移动端流程时，再按文末路由打开上游 skill。

## 设计方向

| 维度 | 取向 |
| --- | --- |
| 气质 | 克制、可信、学术。像实验室仪器与论文排版，不像营销落地页。 |
| 色彩 | 单一种子蓝 `#235789`，由 Material 3 派生；强调色只用于状态和可操作项。 |
| 层次 | 用描边、留白和字重建立层级，不用阴影堆叠。 |
| 密度 | 移动端一屏 3–6 个信息块；Web 允许高密度表格，但每块只回答一个问题。 |
| 动效 | 只解释状态变化，不做装饰。150–220ms。 |
| 文案 | 中文、动词开头、陈述事实。不用感叹号，不用「魔法」「一键起飞」。 |

**一个记忆点**：所有卡片都是「白纸 + 一像素细线」，没有阴影。这就是 ResearchOS 的视觉签名。

## 先检测，再动手

改任何界面前，先读这几处，禁止凭印象设计：

| 平台 | 必读 |
| --- | --- |
| Flutter | `mobile/researchos_mobile/lib/ui/theme.dart`、`lib/ui/widgets.dart`、目标页面 |
| Web | `web/src/app/globals.css`、目标组件的 `*.module.css` 与 `*.tsx` |
| 规范 | `specs/REQUIREMENTS.md` 中对应功能条目，确认权限与空/失败状态 |

然后回答三个问题，写进你的回复：

1. 这个页面/组件属于哪个功能 ID？
2. 现有同类界面用的是什么模式？（表格、Panel、列表行、底部抽屉）
3. 用户在这一屏最先要看到的一件事是什么？

## 硬规则（Flutter / Android）

1. **主题优先。** 颜色只用 `Theme.of(context).colorScheme` 的角色，文字只用 `textTheme`。功能代码里唯一的例外是图表 / 知识图谱的语义色板，且必须集中定义一次。
2. **种子色固定 `#235789`。** 浅色 scaffold 为 `#F6F7F9`，深色用 `scheme.surface`。不要新增第二套品牌色。
3. **圆角只用一套刻度**：8（小控件、列表项）、10（内部容器）、12（输入框、按钮）、14（提示条）、16（Panel / Card）、999（标签、chip）。不引入新数值。
4. **卡片无阴影。** `elevation: 0` + `outlineVariant` 70% 描边 + 16 圆角。不要用 `Card` 默认阴影。
5. **间距用 2 / 4 / 6 / 8 / 10 / 12 / 16 / 28。** 页面左右 16，Panel 内边距 16，信息块之间 12–16。
6. **触控热区 ≥ 48×48dp**，紧凑控件也不低于 44。图标按钮保持默认 48，不要缩到 32。
7. **字重最多三档**：页面标题 `headlineSmall` w800，Panel 标题 `titleMedium` w700，正文/元信息常规。元信息用 `bodySmall + onSurfaceVariant`，徽标 11–12sp w600。
8. **底部导航保持 3 个目的地**，高度 68，标签常显。新增第 4 个入口前先写 DECISIONS。
9. **每个远程视图必须有三态**：加载用 `LoadingView`，空用 `EmptyView`（带下一步动作），失败用 `ErrorView`（带重试、错误码、requestId）。禁止白屏。
10. **列表用 `ListView.builder` / sliver**；滚动容器里不套 `shrinkWrap: true` 的长列表。行要有稳定 Key。
11. **输入框**：`surfaceContainerLow` 填充、无描边、聚焦时 primary 1.5px、12 圆角；错误信息紧贴字段下方，不用 SnackBar 代替表单错误。
12. **深色模式是验收项。** 禁止硬编码黑/白文字，禁止纯黑背景配纯白正文。两种模式都要截图。
13. **文案**：按钮动词开头（「保存笔记」「重试」），状态名词化（「已解析」「队列中」）。不用英文裸标签。
14. **无障碍**：图标按钮加 `tooltip` / `Semantics`；正文对比度 ≥ 4.5:1；文字放大到 1.3× 仍不溢出（用 `Wrap`/`Flexible`，避免固定高度）。
15. **状态不能只靠颜色。** 颜色必须搭配文字或图标。

## 硬规则（Web / Next.js）

1. **只用 `globals.css` 的 CSS 变量**：`--bg --panel --panel-raised --line --text --muted --blue --purple --cyan --green --amber --red`。组件里不写十六进制。
2. **浅色纸面是默认，深色是石墨，不是藏青**：浅色画布 `#f3f2ed`，面板 `#fffefa`，分隔线 `#d2d1c8`，正文 `#1b1e1a`；深色画布 `#151614`，面板 `#1d1f1b`。禁止蓝紫径向光晕、渐变文字、毛玻璃标题栏和彩色投影。
3. **唯一强调色是种子蓝 `#235789`**。`--purple/--cyan/--green/--amber/--red` 只用于图表分类与状态，不用于装饰；同一屏最多一个主强调动作。
4. **圆角 2–4px**：按钮/输入/标签 2px，Panel 4px，徽标 2px。禁止 12px 以上圆角和 999 胶囊（除非语义上真是圆点）。
5. **字体分工**：页面级 `h1` 用衬线（`--font-serif`，宋体优先），正文与控件用无衬线，数字与编号用等宽 + `tabular-nums`。全站最多三个字族。
6. **高密度但可扫描**：正文 14px / 1.6，元信息 12px；面板标题 13px / 650，配 4px 实心蓝方块；表格在容器内横向滚动，不让整页横滚。
7. **卡片签名**：白纸面 + 1px 细线 + 无阴影。统计卡可用 2px 顶部语义色条；禁止悬浮位移、发光和内部模糊色斑。
8. **焦点可见**：`:focus-visible` 用 2px `--blue` 描边，offset 2px。不要 `outline: none`。
9. **图表统一用 ECharts**，颜色从变量取；必须有单位、空状态和来源说明，禁止编造数据。React Flow 图用 `.react-flow` 变量接管节点、边和控件，不写死深色。
10. **组件样式用 CSS Modules**，全局样式只进 `globals.css`。新增全局类前先确认没有可复用的 `.panel/.row/.stack/.grid-2/.list-item/.empty/.notice/.badge`。
11. **加载不抖动**：骨架或固定高度占位，避免数据到达后布局跳动。
12. **响应式**：≥ 1024px 保持双栏；窄屏降为单列；阅读器三栏在窄屏退化为可切换的单栏。
13. **客户端边界**：`"use client"` 只加在需要交互的组件；默认服务端渲染，避免水合不一致。

## 组件配方

完整代码见 [references/component-recipes.md](references/component-recipes.md)。

- **页面骨架**：`Scaffold` → `AppBar`（标题 + 工作区副标题）→ 页面 16px 内边距的 `ListView` → 底部 3 项 `NavigationBar`。
- **Panel**：`Card` + 标题行（标题 / 副标题 / 右侧动作）+ 14px 间距 + 内容。
- **列表行**：左侧标题 + 一行元信息，右侧状态徽标或箭头；上下 10–12px，行间不画分隔线，靠间距分组。
- **状态徽标**：`StatusBadge`，语义 tone（success / warning / danger / info / neutral），映射复用 `statusTone()`。
- **空状态**：图标 40px `outline` 色 + 一句说明 + 一个主行动按钮。
- **错误**：`errorContainer` 55% 透明底 + `onErrorContainer` 文字 + 错误码 / requestId + 重试。
- **表单**：标签在上，字段间距 12–16，主按钮在表单底部右对齐或整行；提交中禁用并显示进度。

## 工作流

1. **审查**：按 [references/review-checklist.md](references/review-checklist.md) 过一遍，只列影响最大的 5 条。
2. **改**：最小 diff，优先改共享组件（`ui/widgets.dart`、`globals.css`、`components/ui.tsx`），让同类页面一起受益。
3. **不新增依赖**：需要 UI 库、图标包、动画库时，先写 `specs/DECISIONS.md`，说明拒绝了哪条捷径。
4. **验证**（能跑就跑，不能跑要说明）：
   ```bash
   cd mobile/researchos_mobile && flutter pub get && flutter analyze && flutter test
   cd web && npm run typecheck && npm run build
   ```
   视觉验收至少覆盖：浅色 / 深色、360dp 宽、文字 1.3×、空 / 加载 / 失败三态。
5. **汇报**：改了哪些文件、影响了哪些页面、命令与真实结果、未验证项。

## 反模式

| 反模式 | 为什么不行 |
| --- | --- |
| 大渐变、玻璃拟态、霓虹描边、彩色投影 | 与「安静仪器」方向冲突，且深色下对比度不可控 |
| 每张卡片不同圆角 / 阴影 | 破坏统一签名，用户会觉得「拼出来的」 |
| 用自绘 Widget 替换 Material 组件 | 丢失无障碍、水波纹、键盘与主题联动 |
| 用假数据 / 占位图冒充完成 | 违反项目验收规则；空态就老实写空态 |
| 状态只用颜色表达 | 色弱用户不可辨；必须加文字或图标 |
| 深色模式纯黑 + 纯白 | 刺眼且层级消失；用 scheme 的 surface 系列 |
| 移动端整页横向滚动 | 与系统返回手势冲突，信息也扫不完 |
| 为了「高级感」加动画 | 科研场景里动效必须解释状态变化 |

## 上游 skill 路由

| 需要什么 | 打开 |
| --- | --- |
| Material 3 令牌、30+ 组件语义、主题生成、MD3 合规审计 | [`../material-3/SKILL.md`](../material-3/SKILL.md) |
| 视觉层级、间距、字体、颜色、阴影、设计令牌与审查评分 | [`../refactoring-ui/SKILL.md`](../refactoring-ui/SKILL.md) |
| 移动端流程、导航模式、行业惯例、触控与可访问性 | [`../mobile-app-ui-design/SKILL.md`](../mobile-app-ui-design/SKILL.md) |

**冲突时以本文件为准。** 上游给的是通用原理；本仓库的种子色、圆角刻度、卡片签名和中文文案规则不可被覆盖。

## 出处

- Material 3 skill：`hamen/material-3-skill` @ `14385f2`，MIT。
- Refactoring UI skill：`edisonmbli/refactoring-ui-skill` @ `6a69966`，MIT。
- Mobile App UI/UX Design：`ceorkm/mobile-app-ui-design` @ `0ad61f0`，MIT。
- 本适配层为本仓库自写，随仓库走。
