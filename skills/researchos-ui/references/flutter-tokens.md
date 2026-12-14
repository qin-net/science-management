# Flutter 设计令牌

来源：`mobile/researchos_mobile/lib/ui/theme.dart`。改令牌先改 `theme.dart`，不要在页面里覆盖。

## 颜色

种子色 `const _seed = Color(0xFF235789)`，由 `ColorScheme.fromSeed` 派生。**页面只消费角色，不消费十六进制。**

| 用途 | 角色 | 说明 |
| --- | --- | --- |
| 页面背景（浅色） | `scaffoldBackgroundColor = #F6F7F9` | 固定的浅灰，衬托白卡片 |
| 页面背景（深色） | `scheme.surface` | 不要用纯黑 |
| AppBar | `scheme.surface` / `onSurface` | 扁平，滚动时才出现 1px 抬升 |
| 卡片 / Panel | `scheme.surface` + `outlineVariant` 70% | 无阴影 |
| 主操作 | `scheme.primary` / `onPrimary` | 种子蓝派生 |
| 主操作弱化 | `scheme.primaryContainer` / `onPrimaryContainer` | 选中态、成功徽标 |
| 次操作 | `scheme.secondaryContainer` / `onSecondaryContainer` | 信息徽标 |
| 警示 | `scheme.tertiaryContainer` / `onTertiaryContainer` | 警告徽标 |
| 危险 | `scheme.error` / `errorContainer` / `onErrorContainer` | 失败、删除 |
| 输入框底 | `scheme.surfaceContainerLow` | 聚焦描边 `primary` 1.5px |
| 次要文字 | `scheme.onSurfaceVariant` | 元信息、说明 |
| 分隔线 / 描边 | `scheme.outlineVariant` | 卡片 70%，分割线 60% |

**例外**：知识图谱节点、图表系列色可以固定在 const map（如 `graph_modules_page.dart` 的 `_nodeTypeColors`），但必须集中定义并支持深色模式下的可读性。

## 圆角

| 值 | 用在哪 |
| --- | --- |
| 8 | 小控件、列表项、紧凑容器 |
| 10 | Panel 内部的子容器、代码块 |
| 12 | 输入框、按钮、分段控件 |
| 14 | 提示条、错误块 |
| 16 | Panel、Card、主卡片 |
| 999 | 徽标、chip、筛选胶囊 |

不要在页面里出现 3、4、6、22、24 等孤立值；如果旧代码有，重构时就近归并。

## 间距

刻度：`2, 4, 6, 8, 10, 12, 16, 28`。

| 位置 | 值 |
| --- | --- |
| 页面左右内边距 | 16 |
| 页面底部留白 | 28–32 |
| Panel 内边距 | 16 |
| Panel 标题与内容之间 | 14 |
| 信息块之间 | 12–16 |
| 列表项上下 | 10–12 |
| 图标与文字 | 6–8 |
| 徽标内边距 | 横向 9，纵向 4 |

## 排版

| 元素 | 样式 |
| --- | --- |
| 页面标题 | `headlineSmall`，w800 |
| 页面副标题 | `bodyMedium`，`onSurfaceVariant` |
| Panel 标题 | `titleMedium`，w700 |
| Panel 副标题 | `bodySmall`，`onSurfaceVariant` |
| 正文 | `bodyMedium` |
| 元信息 / 时间 | `bodySmall`，`onSurfaceVariant` |
| 徽标 | 11–12，w600 |
| 数字读数 | 等宽数字，`FontFeature.tabularFigures()` |

## 组件默认值（theme.dart 已设置）

```dart
ThemeData(
  useMaterial3: true,
  colorScheme: ColorScheme.fromSeed(seedColor: Color(0xFF235789)),
  scaffoldBackgroundColor: light ? Color(0xFFF6F7F9) : scheme.surface,
  appBarTheme: AppBarTheme(
    centerTitle: false,
    elevation: 0,
    scrolledUnderElevation: 1,
    backgroundColor: scheme.surface,
  ),
  cardTheme: CardThemeData(
    elevation: 0,
    color: scheme.surface,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(16),
      side: BorderSide(color: scheme.outlineVariant.withValues(alpha: 0.7)),
    ),
  ),
  inputDecorationTheme: /* 12 圆角、无边框、surfaceContainerLow 填充 */,
  navigationBarTheme: NavigationBarThemeData(
    height: 68,
    elevation: 0,
    backgroundColor: scheme.surface,
    indicatorColor: scheme.primaryContainer,
    labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
  ),
  dividerTheme: DividerThemeData(
    color: scheme.outlineVariant.withValues(alpha: 0.6),
  ),
)
```

## 深色模式检查

- 卡片与背景至少有一级明度差；不要 `Colors.black` / `Colors.white`。
- 半透明覆盖层用 `withValues(alpha:)`，禁止旧 API `withOpacity`。
- 图表色板在深色下重新取值，必要时按 `Theme.brightness` 分支。
- 图片、PDF 画布、公式（KaTeX）在深色下要单独看一次。

## 兼容性

项目 SDK 为 `^3.10.4`，使用 `withValues`、`surfaceContainerLow` 等新 API。不要为了兼容旧版本退回 `withOpacity` 或 `surfaceVariant`。
