# Skills

本目录存放项目可用的 agent skill。`researchos-ui` 是项目适配层，另外四个是筛选过的上游 skill。

| Skill | 来源 | 版本 / 提交 | 许可 | 用途 |
| --- | --- | --- | --- | --- |
| [researchos-ui](researchos-ui/SKILL.md) | 本仓库自写 | — | 随仓库 | **入口**：ResearchOS 设计令牌、硬规则、组件配方、审查清单 |
| [material-3](material-3/SKILL.md) | [hamen/material-3-skill](https://github.com/hamen/material-3-skill) | `14385f2` | MIT | Material 3 令牌、30+ 组件、主题、MD3 合规审计（Compose 优先，Flutter 次之） |
| [refactoring-ui](refactoring-ui/SKILL.md) | [edisonmbli/refactoring-ui-skill](https://github.com/edisonmbli/refactoring-ui-skill) | `6a69966` | MIT | 视觉层级、间距、字体、颜色、阴影、设计令牌与审查评分 |
| [mobile-app-ui-design](mobile-app-ui-design/SKILL.md) | [ceorkm/mobile-app-ui-design](https://github.com/ceorkm/mobile-app-ui-design) | `0ad61f0` | MIT | 移动端流程、导航、行业惯例、触控与可访问性 |
| [oil-ui](oil-ui/SKILL.md) | [oil-oil/oil-ui](https://github.com/oil-oil/oil-ui) | `3d2c720` | MIT | 视觉北极星、「用块不用框」、中性基底、可读性交付门禁 |

## 使用顺序

1. 改 ResearchOS 界面前，先读 [`researchos-ui/SKILL.md`](researchos-ui/SKILL.md)。它决定「什么算好看、什么算违规」。
2. 需要 Material 3 组件语义或主题细节 → `material-3`。
3. 需要视觉原理与审查评分 → `refactoring-ui`。
4. 需要重做整体视觉方向、减少边框和视觉噪音 → `oil-ui`。
5. 需要移动端流程和平台惯例 → `mobile-app-ui-design`。
6. **冲突时以 `researchos-ui` 为准**：项目种子色、圆角刻度、卡片签名和中文文案规则优先于上游通用建议。

## 让 Claude Code 自动发现

Claude Code 读取 `.claude/skills/<name>/SKILL.md`。本仓库在 `.claude/skills/` 下为每个 skill 建了指向 `skills/` 的符号链接：

```bash
ls -l .claude/skills
```

如果克隆后符号链接失效（例如在不支持 symlink 的环境），可重新创建：

```bash
mkdir -p .claude/skills
for s in researchos-ui material-3 refactoring-ui mobile-app-ui-design oil-ui; do
  ln -sfn "../../skills/$s" ".claude/skills/$s"
done
```

也可以只把某个 skill 拷到全局目录：

```bash
cp -R skills/researchos-ui ~/.claude/skills/
```

## 更新上游

上游是固定提交的快照，不在运行时拉取。升级步骤：

```bash
git clone --depth 1 https://github.com/<owner>/<repo>.git /tmp/skill-update
# 对比 /tmp/skill-update 与 skills/<name>，确认许可证与改动
rsync -a --delete /tmp/skill-update/<skill-path>/ skills/<name>/
# 更新本文件的提交号
```

升级后重读 `researchos-ui`，确认令牌与上游建议没有冲突；有冲突时改适配层，不改上游原文。

## 许可

四个上游 skill 均为 MIT，许可证随目录保存（`material-3/LICENSE`、`refactoring-ui/LICENSE`、`oil-ui/LICENSE`）。`mobile-app-ui-design` 上游 README 标注 MIT，本目录保留其 README 作为出处。`researchos-ui` 为本仓库自写内容。
