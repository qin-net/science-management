# AUDIT-11：账号恢复与管理员停用

## 配置（只读环境变量，未改 `config.py`）

- `PASSWORD_RESET_SECRET`：HMAC 密钥。空值使两个重置接口返回 `503 password_reset_unavailable`。
- `PASSWORD_RESET_PUBLIC_URL`：重置链接前缀，默认 `/login`。
- `RESEARCHOS_ADMIN_EMAILS`：逗号分隔的全局管理员邮箱；空列表使所有管理接口返回 403 `forbidden`。
- 邮件复用现有 SMTP 传输：仅在 `SMTP_HOST` 配置时发送；测试通过 monkeypatch 捕获令牌。

## 接口

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| POST | `/api/v1/auth/password-reset/request` | 邮箱存在且启用时生成令牌并尝试发信；任何输入都返回 202 `{"status":"accepted"}`，不枚举账号。 |
| POST | `/api/v1/auth/password-reset/confirm` | `{token,new_password}`；校验签名、30 分钟有效期、单次使用、用户启用状态与密码哈希前缀，成功后撤销该用户所有会话。失败返回 400 `invalid_reset_token` 或 403 `account_inactive`。 |
| GET | `/api/v1/auth/admin/config` | 当前登录者是否为全局管理员。 |
| POST | `/api/v1/auth/admin/users/{user_id}/disable` | 设 `is_active=false` 并撤销全部会话；幂等。 |
| POST | `/api/v1/auth/admin/users/{user_id}/enable` | 设 `is_active=true`；幂等。 |

## 令牌

标准库 HMAC-SHA256，令牌为 `base64url(payload).base64url(signature)`。载荷绑定用户 id、当前 Argon2 编码哈希前 64 个字符、签发时间与随机 nonce；改密后旧令牌立即失效。已用令牌摘要保存在有界进程内集合中；多进程严格单次使用需要共享存储（当前限制）。

## 前端

登录页新增 `PasswordReset.tsx`：可请求链接，携带 `reset_token` 打开时显示设置新密码表单；不把令牌渲染回页面。`LabView` 在全局管理员配置启用时显示成员账号停用/启用按钮。
