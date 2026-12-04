# 语音朗读（READ-09）

- 状态：进行中，远端浏览器验收待补（见第 7 节）
- 需求映射：`READ-09` 语音朗读
- 依赖：[001](./001-p0-workspace-paper-import.md)（解析文本块）、[043](./043-p0-pdf-annotation-geometry.md)（阅读器布局）

## 1. 问题、目标、范围

**问题**：阅读器已经按块展示 PDF 原文，但用户只能看不能听。使用第三方云语音会把论文正文发给外部服务；本项目当前不需要、也不应该为此增加服务端调用和存储。

**目标**：读者在解析文本块列表旁按块朗读，使用浏览器自带的 `window.speechSynthesis`。同一时间只读一段；开始另一段会取消上一段。可以暂停、继续和选择语速。浏览器不支持时明确说明，而不是留下一个点了没反应的按钮。

**范围内**

- 每个可读文本块旁的「朗读」控件
- 暂停 / 继续 / 停止，以及 0.75、1、1.25、1.5 倍语速
- 单条播放，开始新块取消旧块
- 卸载、路由离开、PDF 版本切换、PDF 翻页时停止
- 能力检测与不支持提示
- 纯逻辑模块与自动化验收

**非目标**

| 不做 | 原因与去向 |
| --- | --- |
| 服务端 TTS、云语音、模型调用 | 正文属于用户私有资料；本切片只用浏览器本地能力，见 D-017 的隐私取向 |
| 保存朗读进度、朗读历史、遥测 | 无需求，且会引入服务端状态；本切片不写库、不联网 |
| 固定音色或保证某设备有音色 | 音色取决于浏览器和操作系统语音包；界面如实说明设备的差异 |
| 连续朗读整篇、自动翻页、高亮当前词 | 后续切片；当前是逐块播放 |
| 翻译文本朗读、笔记朗读 | 当前只读原文块；翻译有独立来源与过时状态 |

## 2. 用户场景与行为

### 2.1 基本流程

1. 打开有解析文本的 PDF 版本，左栏文本块列表顶部出现朗读控制。
2. 点某个块的「朗读」，浏览器用默认语音读该块的纯文本。按钮标记为正在朗读，控制区显示状态。
3. 点另一块的「朗读」时先调用 `cancel()`，再朗读新块；旧块不会继续。
4. 播放中可点「暂停」，状态变「已暂停」；再点「继续」从暂停处恢复，按钮标签随之切换。
5. 语速选择立即记录；之后开始的朗读使用所选语速。语速不做持久化，刷新后回到 1 倍。
6. 播放中点「停止」立即取消，状态回到未在朗读。

### 2.2 停止条件

以下任一情况都调用 `cancel()` 并清空当前块状态：

- 阅读组件卸载（包括路由离开、关闭页面）
- PDF 版本切换
- 阅读器翻到另一页
- 再次开始朗读另一个块

### 2.3 能力检测与不支持

- 检测 `window.speechSynthesis` 及其 `speak`、`cancel`、`getVoices` 是否可用。不可用时在文本块列表顶部显示「当前浏览器不支持语音朗读」，并隐藏逐块朗读按钮，避免死按钮。
- 检测在客户端挂载后进行，服务端渲染阶段不假设能力存在。
- `getVoices()` 返回空数组时仍可尝试朗读（部分浏览器会在 `voiceschanged` 后异步加载语音包），同时提示音色取决于设备，不承诺固定音色。
- 帮助文案写明：语音由浏览器与本机语音包提供，可用音色因设备而异；文本不会发送到服务器。

### 2.4 文本与隐私

- 朗读内容只取块的 `text` 原文。批注高亮（`<mark>`）、机器翻译、笔记正文、页码标签都不进入朗读文本。
- 纯逻辑在播放前清理控制字符并合并空白，保留可读文字。
- 不调用后端接口，不写 localStorage / sessionStorage，不发送遥测。

### 2.5 权限与状态

朗读是纯客户端只读能力，viewer、member、admin、owner 均可使用；归档项目仍可朗读。解析失败或没有文本块的版本没有朗读控件，因为它没有可读文本。

## 3. 数据与接口

无数据库迁移、无 API 变更、无外部服务。

### 3.1 纯逻辑模块 `web/src/lib/speech.ts`

| 导出 | 说明 |
| --- | --- |
| `SPEECH_RATES` | 固定语速 `[0.75, 1, 1.25, 1.5]` |
| `normalizedSpeechRate(value)` | 只接受上述值，其他值回退 1 |
| `plainSpeechText(value)` | 去除控制字符和零宽字符，合并空白并去首尾空白；可能是空串 |
| `speechLang(text)` | 含 CJK 时 `zh-CN`，否则 `en-US`，仅作为浏览器选音提示 |
| `speechSupport(value)` | 能力检测：存在 `speak`、`cancel`、`getVoices` |
| `SpeechPlayer` | 包装一个 `SpeechSynthesis`：`speak(text, rate, handlers)` 构造 utterance、设置文本/语速/语言、挂 `onend`/`onerror`；`pause()`、`resume()`、`cancel()`；同一时间只保留一条 |

`SpeechPlayer` 的构造参数是真实的 `window.speechSynthesis` 和一个 utterance 工厂，测试可注入确定性的替身，不需要浏览器。

### 3.2 React 接线 `web/src/lib/useSpeech.ts`

`useSpeech(resetKey)` 返回 `supported`、`checked`、`status`、`blockId`、`rate`、`voices`、`setRate`、`speak`、`pause`、`resume`、`stop`。挂载时创建播放器并监听 `voiceschanged`，卸载时取消；`resetKey` 为 `版本 ID:页码`，变化时取消。组件只做展示和点击分发。

## 4. 验收标准

- S1 Given 支持语音的浏览器，When 点一个块的「朗读」，Then 只创建一个 utterance，文本严格等于该块 `text`，不包含页码、批注标记或翻译。
- S2 Given 选择 1.5 倍语速，When 开始朗读，Then 该 utterance 的 `rate` 为 1.5；选择不在列表中的值不改变语速。
- S3 Given 正在朗读块 A，When 点块 B 的「朗读」，Then 先 `cancel()` 再 `speak(B)`，最终只有 B 在播放。
- S4 Given 正在朗读，When 点「暂停」，Then 调用 pause 且界面显示已暂停；点「继续」调用 resume 并回到播放中。
- S5 Given 正在朗读，When 卸载组件、切换 PDF 版本、翻页或路由离开，Then 调用 `cancel()`，不会在离开后继续发声。
- S6 Given 浏览器没有 `speechSynthesis`，Then 显示「当前浏览器不支持语音朗读」，且没有逐块朗读按钮。
- S7 Given 支持语音，Then 控制区说明可用音色因设备而异，并说明不发送到服务器。
- S8 Given 任意文本块，Then 朗读不产生后端请求、不写浏览器存储、不发遥测。

## 5. 技术决策与风险

| 决策/风险 | 处理 |
| --- | --- |
| 音色因设备而异 | 只用浏览器默认语音，不写死 voice；帮助文案如实说明 |
| 浏览器实现差异（voices 异步加载） | 能力检测只要求 API 存在；空 voices 仍可尝试，监听 `voiceschanged` 仅用于提示 |
| 开始新块时旧块继续 | `SpeechPlayer.speak` 先取消旧 utterance，再创建新的 |
| 离开后仍在说话 | React effect 清理和 `resetKey` 变化都调用 cancel；e2e 用 pagehide 前写入的取消计数验证 |
| 朗读内容泄露 | 只用客户端 API；不调用服务端、不存储 |
| 朗读标记/翻译 | 组件只传 `block.text`；翻译和批注是块外的独立节点 |
| SSR 能力误判 | 能力检测放到 `useEffect`，首屏不渲染控制，检测后再显示按钮或提示 |

## 6. 实施计划与完成定义

1. 写本规格并更新 READ-09 映射。
2. 实现 `speech.ts` 纯逻辑与 node 纯测试。
3. 实现 `useSpeech` 与 `SpeechControls`，接入阅读器块列表。
4. 添加 `web/e2e/reading-speech.spec.ts`，用 `addInitScript` 安装确定性假语音。
5. 本地运行 TypeScript 类型检查、纯逻辑测试与 `compileall`。

**完成定义**：S1 至 S8 有自动化证据；远端 Linux 主机上的 Chromium 验收通过后才可把 READ-09 标为完成。本切片的本地证据只覆盖类型检查与纯逻辑，浏览器验收待远端执行。

## 7. 验收证据

记录日期 2026-12-03。开发机为 Windows；按要求不启动 PostgreSQL、不运行 pytest、不运行 Playwright，浏览器验收由协调者在远端 Linux 主机执行。

| 命令 | 结果 |
| --- | --- |
| `cd web; npm run typecheck` | 通过，无 TypeScript 错误 |
| `cd web; node --test src/lib/speech.test.mjs` | 纯逻辑用例通过（utterance 构造、语速白名单、纯文本清理、单条播放与取消、暂停/继续、能力检测） |
| `python -m compileall -q backend` | 后端未改动，编译检查通过 |
| 远端 `scripts/e2e.py reading-speech.spec.ts --workers=1` | **待执行**：协调者在远端 Linux 主机运行 Chromium 验收 |

**未验证**：真实音频输出与各浏览器/设备的音色差异未在开发机验证；`pagehide` 前后的取消计数、真实 Chromium 的 `speechSynthesis` 行为由远端 e2e 覆盖。READ-09 保持「进行中」，直到远端证据补齐。
