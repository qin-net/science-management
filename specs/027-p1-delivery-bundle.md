# 027：可核对的组会成果包（P1.6 首版）

## 1. 目标

基于 Spec 025/026，将所选周报版本的纯文本和可编辑 PPTX 一起下载。落实 `PROMPT.md` P1.6 的 manifest 要求及 EXTRA-10 的组会子路径；不做 Radar、其他文件格式或服务端归档。

## 2. 使用与权限

从已保存周报的当前或历史版点击「下载成果包 ZIP」。再次读取确切版本；不可读则不生成文件。只在浏览器组装，不外发。与项目报告相同的读权限；不从预览生成。

## 3. 数据与接口

复用版本固定的周报 JSON 和 TXT 接口与 `meetingPptx.ts`。ZIP 内为 `weekly-report.txt`、`meeting.pptx` 和 UTF-8 `manifest.json`。manifest v1 记录项目 ID、周报 ID、日期/时区、版本号、事件样本数及截断状态、模板/工具版本、每个实际交付文件的路径、字节数、SHA-256、`complete` 和 `failures`。哈希由浏览器 Web Crypto 计算，需要 HTTPS 或 localhost。报告不可读或完整性校验基础能力不可用时直接提示失败，不下载。单一文件生成失败且另一文件成功时下载标为 `partial` 的包，manifest 记固定错误码，界面明确提示缺件；两个文件都失败不下载。报告采样截断不等于文件缺件，单独标记。

## 4. 验收

浏览器端下载旧版成果包；解压核验文件哈希、所选版本、中文文本和确切事件出处；模拟 TXT 读取失败时验证 partial 标记、文件清单和用户提示；模拟报告本身不可读时拒绝导出。不开真实模型。

## 5. 取舍

用已锁入依赖树的 JSZip 3.10.2（采用 MIT 选项）直接锁定组包。manifest 校验内容完整性，不是签名，也不保证结论正确。

## 6. 后续

P1.6 继续 Radar 来源与差异、服务端产物归档、稿件等其他成果格式。

## 7. 验收记录

2026-11-30：`backend/.venv/bin/python scripts/e2e.py e2e/manuscripts.spec.ts e2e/weekly-report.spec.ts e2e/radar.spec.ts` 3/3 通过。同一浏览器用例打开保存过两版的中文周报并取第 1 版，验证完整 ZIP 内 TXT、PPTX 和 manifest；用独立 Python ZIP/XML/hashlib 校验字节、哈希、版本、原生文本和来源备注。模拟 TXT 返回 503，下载带 partial 后缀的成果包并显示缺件；模拟所选周报返回 404，显示版本不可用。未触碰开发库或收费模型。
