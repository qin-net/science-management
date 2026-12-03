# 已保存稿件的 DOCX、PDF 与 TEX 导出

对应 `WRITE-15`，沿用 [024](024-p1-writing-workspace.md) 的版本和权限约束。项目读者可导出界面上已加载的当前或历史版本。服务端重新检查项目、研究问题及确切版号。无权访问、未保存草稿和找不到的版本不会生成文件。

## 输出和安全边界

- `GET /projects/{project_id}/research-questions/{question_id}/manuscript/versions/{number}/export?format=docx|pdf|tex` 返回私有下载，文件名包含稿件标识和版号。有明确媒体类型及扩展名。
- 三种文件均包含该版本标题、大纲、草稿、关联方案版号和保存的引用锚点。正文保留 `[[cite:key]]`，出处列出论文标题、页码、版本、解析、块及哈希，并显示当前核对状态。导出历史内容时不会换绑或读取 PDF 文件。不会把锚点解释成对论文论断的语义认证。
- 文本和 Markdown 作为文字导出。DOCX 使用固定 OOXML 文档与样式，TEX 使用固定 XeLaTeX 和 xeCJK 前导，PDF 从同一 TEX 生成。三者的中文字体声明统一为 Noto Serif CJK SC。DOCX 和 TEX 直接生成，PDF 需要启用的 XeLaTeX、xeCJK 与所需中文字体。Pandoc 的 DOCX 沙箱行为取决于安装包是否内置默认数据文件；本切片保留 Pandoc 书目功能并使用可独立生成的固定布局。可参见 [Pandoc 沙箱说明](https://pandoc.org/MANUAL.html#option--sandbox)。
- 文字始终经过 OOXML 转义或 TEX 转义。稿件内容不能选择模板、字体、命令、路径、HTML、LaTeX 包、图片或网络资源。PDF 使用固定命令、空白私有临时目录、禁用 shell escape、限制文件读写、限制并发和超时。编译日志留在临时目录供分类检查，不回传稿件文字、临时路径或日志原文。缺少程序、依赖或字体时返回明确的服务错误。

## 验收

- 用含中文、多个版号、固定引用和伪装命令的稿件验证三种真实格式。读取 DOCX 的正文及样式，读取 TEX 前导和文字及转义结果，启用 PDF 运行时后使用 PDF 解析器确认中文与正文。浏览器必须从历史版下载。
- 核对已归档项目读权限、跨项目拒绝、丢失来源仍显示原锚点及状态、不泄露编译日志、缺失 PDF 编译环境的错误提示。无论编译失败或成功，DOCX 与 TEX 可独立下载。
- 通过固定工具版本的浏览器及转换验收后记录实际版本。桌面 Office 的字体替代和目视排版另行记录。
