# Web 设计令牌

来源：`web/src/app/globals.css`。**组件不写十六进制，只用变量。**

## 颜色变量

| 变量 | 值 | 用途 |
| --- | --- | --- |
| `--bg` | `#080b14` | 页面背景 |
| `--panel` | `#101625` | 面板、侧栏 |
| `--panel-raised` | `#182033` | 列表项、按钮、抬升面 |
| `--line` | `#27314a` | 边框、分隔线 |
| `--text` | `#e6eaf3` | 正文 |
| `--muted` | `#9aa5bd` | 次要文字、说明 |
| `--blue` | `#3b82f6` | 主操作、链接焦点、信息 |
| `--purple` | `#8b5cf6` | 图表系列、次要强调 |
| `--cyan` | `#22d3ee` | 链接、活跃态、高亮 |
| `--green` | `#10b981` | 成功 |
| `--amber` | `#f59e0b` | 警告、注意 |
| `--red` | `#f87171` | 失败、危险 |

图表系列顺序：blue → purple → cyan → green → amber → red。超过 6 类时合并为「其他」，不要新造颜色。

## 排版

| 元素 | 规则 |
| --- | --- |
| 正文 | 14px / 1.55，`-apple-system, "PingFang SC", "Microsoft YaHei", "Segoe UI"` |
| h1 | 20px / 600 |
| h2 | 15px / 600 |
| 次要文字 | 12px，`--muted` |
| 数字 | `font-variant-numeric: tabular-nums` |
| 代码 / ID | `.mono`，12px |

## 圆角与间距

| 元素 | 圆角 |
| --- | --- |
| 按钮、输入、提示 | 6 |
| 列表项、空状态 | 8 |
| Panel | 10 |
| 徽标 | 999 |

间距刻度：4 / 6 / 8 / 10 / 12 / 16 / 20。`.page` 为 20px 内边距 + 16px 网格间距，`max-width: 1080px`。

## 已有骨架类

优先复用，不要重复造：

- `.page` — 页面容器
- `.panel` — 面板（`--panel` 底 + `--line` 边 + 10 圆角 + 12 间距）
- `.row` / `.row-between` / `.stack` — 布局
- `.grid-2` — 2fr / 1fr 双栏
- `.list` / `.list-item` — 列表
- `.empty` — 虚线空状态
- `.notice` + `.notice.error/.warn/.info` — 提示条（左侧 3px 语义边）
- `.badge` + `.badge.running/.succeeded/.failed/.cancelled/.queued`
- `.shell-header` — 顶部 48px 栏
- `.reader` / `.reader-pane` — 阅读器三栏

## 交互

- `:focus-visible`：`outline: 2px solid var(--blue); outline-offset: -1px`。
- `:hover` 只改边框或颜色，不做位移和缩放。
- 按钮禁用：`opacity: .5; cursor: not-allowed`。
- 链接色 `--cyan`，正文里不要整段变色。

## 布局

- ≥ 1024px：`.grid-2` 双栏，阅读器三栏（340 / 1fr / 300）。
- < 1024px：单列；三栏阅读器改为标签切换或上下堆叠。
- 表格：外层 `overflow-x: auto`，表头 `position: sticky; top: 0`，数字右对齐或等宽。
- 加载：固定高度占位，禁止数据到达后大幅跳动。

## 图表

使用 `echarts`，通过 `useEffect` 挂载并 `dispose`。要求：

1. 轴有单位，图有标题或说明。
2. 空数据时显示 `.empty`，不要画空坐标轴冒充有数据。
3. 颜色从上面的变量取，深浅一致。
4. 数据来源写在图下方（例如「来源：当前工作区 · 最近 14 天」）。

## 主题边界

Web 当前只有深色主题。不要擅自加浅色主题；若需求方明确要求，先写 `specs/DECISIONS.md`，并同步检查所有 CSS Modules。
