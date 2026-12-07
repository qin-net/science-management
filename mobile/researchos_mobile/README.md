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

- 登录 / 注册 / 工作区切换
- 工作区首页、项目列表、项目概览与成员管理
- PDF 上传、DOI / arXiv 导入、多源文献检索、解析块阅读、提问与摘要、笔记
- 任务与项目笔记
- 组会、研究问题与稿件编辑 / 导出
- PaperAgent：状态、模板、启动运行、输出导入、实验策略
- 通知与通知偏好、服务器地址、退出登录

## 已知限制

- 不包含 Web 端的原生 PDF 画布、字符框批注、Monaco 编辑器、React Flow 与 3D 星图。
- 稿件导出只提供后端支持的 LaTeX 源码（`format=tex`）；DOCX/PDF 二进制导出留在 Web。
- 不包含离线缓存；所有内容实时来自后端。
- Cookie 存在应用私有 SharedPreferences 中。后续可迁移到 Android Keystore。
- 开发期允许明文 HTTP；生产部署必须使用 HTTPS，并收紧
  `usesCleartextTraffic`。

## 检查

```bash
flutter analyze
flutter test
```

按要求不在此阶段打 APK 包。
