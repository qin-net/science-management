# Keycloak / OpenID Connect 单点登录（AUDIT-11）

## 1. 问题、目标、范围/非目标、需求映射

- **问题**：开发文档第 19 节推荐 Keycloak，但 P0 只有内置邮箱密码账号（D-003），公网部署缺少标准身份接入。
- **目标**：用真实 Authlib 实现标准 OpenID Connect Relying Party，兼容 Keycloak realm：
  - discovery（`.well-known/openid-configuration`）与 JWKS；
  - authorization code + PKCE（S256）；
  - 服务端一次性 state/nonce/PKCE 事务；
  - ID Token 签名、`iss`、`aud`、`exp`、`sub`、`nonce`、`azp` 校验；
  - 一次性授权码兑换；登录成功后签发与密码登录相同的 `ros_session` Cookie；
  - 保留本地密码注册/登录/退出。
- **非目标**：账号恢复、管理员停用、Keycloak 全量用户同步、RP-Initiated Logout、刷新令牌、跨 workspace 组映射。
- **需求映射**：AUDIT-11（第 19 节用户系统）。

## 2. 用户场景与行为

### 2.1 登录页

1. 浏览器打开 `/login`，前端调用 `GET /api/v1/auth/oidc/config`。
2. `enabled=true` 时显示「使用 Keycloak 登录」按钮；点击后整页跳转 `/api/v1/auth/oidc/start`。
3. `enabled=false` 或探测失败时只显示原有的邮箱密码表单，页面行为与之前一致。

### 2.2 首次与再次登录

- 首次：provider 返回已验证邮箱；若本地无同邮箱账号，则创建无可用密码的本地用户，并创建其个人工作区（owner），与密码注册的初始状态一致。
- 同邮箱已有本地账号：把外部身份链接到该账号，不复制工作区。
- 再次登录：按 `provider + subject` 直接找到同一本地用户，邮箱变化只记录在 `external_identities.email`，不擅自改登录邮箱。
- 未验证邮箱（`email_verified` 非真）：拒绝创建/链接，返回 `403 oidc_email_unverified`。

### 2.3 禁用与失败状态

- 功能禁用：`/oidc/start`、`/oidc/callback` 返回 `404 oidc_disabled`，不读写数据库；`/oidc/config` 返回 `200 {"enabled": false}`。
- 配置不完整（缺 issuer/client/redirect/openid scope）：`503 oidc_misconfigured`。
- discovery/JWKS 不可用：`502 oidc_discovery_unavailable` / `502 oidc_jwks_unavailable`。
- state 缺失/过期/已用：`400 oidc_invalid_state`。
- 授权码被 provider 拒绝（含重放）：`400 oidc_token_exchange_failed`。
- 签名、issuer、audience、exp、sub、alg 非法：`401 oidc_id_token_invalid`；nonce 不匹配：`401 oidc_nonce_invalid`。
- provider 回传 `error`：`400 oidc_provider_error`，不回显 provider 的描述。

## 3. 数据与接口

### 3.1 配置

```dotenv
OIDC_ENABLED=false
OIDC_ISSUER=https://keycloak.example.com/realms/researchos
OIDC_CLIENT_ID=researchos-web
OIDC_CLIENT_SECRET=change-me
OIDC_REDIRECT_URI=https://research.example.com/api/v1/auth/oidc/callback
OIDC_SCOPES="openid profile email"
OIDC_STATE_TTL_SECONDS=600
OIDC_HTTP_TIMEOUT_SECONDS=10
OIDC_POST_LOGIN_REDIRECT=/
```

- `OIDC_CLIENT_SECRET` 使用 `SecretStr`，不会出现在日志或错误信息中。留空表示 Keycloak public client（仅 PKCE，不推荐生产使用）。
- `OIDC_POST_LOGIN_REDIRECT` 只接受站内相对路径；`//evil.example` 等会被强制改回 `/`，避免 open redirect。
- 默认 `OIDC_ENABLED=false`，未安装 `oidc` extra 时应用仍可启动并使用密码登录；启用但 Authlib 缺失时返回 `503 oidc_unavailable`。

### 3.2 迁移 0062（down_revision = `0061`）

`external_identities`：

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | UUID | PK |
| user_id | UUID | FK users.id, ON DELETE CASCADE, index |
| provider | varchar(255) | issuer URL，1–255 |
| subject | varchar(255) | provider 的 `sub`，1–255 |
| email | varchar(320) | 最近一次已验证邮箱 |
| created_at | timestamptz | 默认 UTC |
| — | — | UNIQUE(provider, subject) |

`oidc_login_states`（服务端一次性登录事务）：

| 列 | 类型 | 约束 |
| --- | --- | --- |
| id | UUID | PK |
| state_hash | varchar(64) | UNIQUE，SHA-256(state) |
| nonce | varchar(128) | 1–128 |
| code_verifier | varchar(128) | 43–128（RFC 7636） |
| redirect_uri | varchar(500) | 1–500 |
| created_at | timestamptz | UTC |
| expires_at | timestamptz | index |
| consumed_at | timestamptz | 回调时原子置位 |

### 3.3 接口

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| GET | `/api/v1/auth/oidc/config` | `{"enabled": bool, "login_url": "/api/v1/auth/oidc/start"}`；不访问数据库 |
| GET | `/api/v1/auth/oidc/start` | 302 到 provider `authorization_endpoint`；携带 `response_type=code`、`client_id`、`redirect_uri`、`scope`、`state`、`nonce`、`code_challenge`、`code_challenge_method=S256` |
| GET | `/api/v1/auth/oidc/callback?code&state` | 303 到站内路径并在响应上设置 `ros_session`；失败返回结构化错误 |
| POST | `/api/v1/auth/logout` | 不变，仍然撤销本地会话 |

`ros_session` 与密码登录完全相同：HttpOnly、SameSite=Lax、`OIDC`/密码两条路径共用 `create_session` 与 `current_user`。

### 3.4 Keycloak realm 配置

1. 新建 realm（示例 `researchos`）。
2. 新建 Client（示例 `researchos-web`）：
   - Client authentication：ON（confidential；若使用 public client，Secret 留空并依赖 PKCE）；
   - Standard flow：ON；Implicit / Direct access grants：OFF；
   - Valid redirect URIs：`http(s)://<前端或后端地址>/api/v1/auth/oidc/callback`；
   - Web origins：前端地址；
   - Advanced → Proof Key for Code Exchange Code Challenge Method：`S256`。
3. 在 Client → Credentials 复制 secret，填入 `OIDC_CLIENT_SECRET`。
4. 确保用户具有已验证邮箱（`email`、`email_verified`），并把 `email`、`profile` 加入 scope。
5. 设置 `OIDC_ISSUER=https://<host>/realms/<realm>`，重启后端。

## 4. 验收标准（Given/When/Then）

- **A. 成功登录**：给定启用的 fake provider 与有效签名 ID Token，当完成 start→callback，则 303 返回、设置 `ros_session`、`/auth/me` 返回该邮箱；数据库只有 1 个用户、1 个外部身份、1 个个人工作区。
- **B. 同 subject 幂等**：给定同一 `sub` 两次登录，则仍只有 1 个用户与 1 条外部身份。
- **C. 邮箱链接**：给定已有密码账号与已验证同邮箱，则外部身份链接到原 `user_id`，不新建用户。
- **D. 签名非法**：使用 JWKS 之外的私钥签名，则 401 `oidc_id_token_invalid`，不建用户。
- **E. issuer/audience 非法**：篡改 `iss` 或 `aud`，则 401 `oidc_id_token_invalid`。
- **F. nonce 非法**：篡改 `nonce`，则 401 `oidc_nonce_invalid`。
- **G. state 非法/重放**：错误 state 或第二次使用同一 state，均 400 `oidc_invalid_state`；重放即使带新 code 也失败。
- **H. code 重放**：第二次兑换同一 code，provider 拒绝，返回 400 `oidc_token_exchange_failed`。
- **I. 未验证邮箱**：`email_verified=false`，则 403，不建用户/身份。
- **J. 禁用**：`OIDC_ENABLED=false` 时 config 返回 `enabled=false`，start/callback 返回 404，`oidc_login_states` 与 `external_identities` 均为 0 行。
- **K. 回归**：原密码注册/登录/会话/权限测试全部通过。

## 5. 技术决策与风险

- **Authlib 是真实依赖**：使用 Authlib 的 PKCE S256 生成、Authlib OAuth2 client 兑换授权码、Authlib JOSE 校验 JWKS 与 ID Token；测试通过 `httpx.MockTransport` 注入假 provider，从不访问真实 IdP。
- **state 服务端存储**：不用签名 Cookie，因为多进程下无法严格一次性。回调用单条 `UPDATE … WHERE consumed_at IS NULL RETURNING` 原子消费，跨 worker 也只会成功一次。
- **算法白名单**：只接受非对称签名（RS/PS/ES/EdDSA），显式拒绝 `none` 与 HMAC，避免把公开 JWKS 当共享密钥。
- **邮箱链接边界**：仅当 `email_verified` 为真才允许按邮箱链接，防止未验证邮箱接管本地账号。
- **组/角色映射（明确不启用）**：Keycloak realm 的组声明是 realm 全局的，无法安全确定它对应哪一个 ResearchOS workspace；全局授予 `admin` 会破坏多租户隔离，因此本切片不信任任何组/角色声明。自动开通用户拥有自己的个人 workspace（owner）；被邀请进入他人 workspace 的用户获得邀请时由 owner 指定的角色（默认 `member`），权限仍由 `security.py` 统一判断。
- **风险**：JWKS 每次登录重新获取（未缓存），多一次网络请求；无 RP-Initiated Logout，退出只撤销本地会话，Keycloak SSO 会话仍在；无刷新令牌，会话长度仍由 `SESSION_TTL_HOURS` 决定。

## 6. 实施计划与完成定义

1. 设置项与迁移 0062。
2. `researchos/oidc.py`：discovery、PKCE、token exchange、JWKS/ID Token 校验。
3. `/api/v1/auth/oidc/{config,start,callback}` 与用户链接/开通逻辑。
4. 登录页 SSO 按钮与错误文案。
5. `tests/test_oidc.py` 覆盖 A–J，外加原 `tests/test_auth_permissions.py` 回归。
6. 规格与需求映射更新。

完成定义：上述验收全部有命令输出；`import researchos.main`、`compileall`、`npx tsc --noEmit` 通过。

## 7. 验收证据

```text
# backend
uv sync --extra oidc          # dev dependency-group 默认包含；uv 不接受 --extra dev
RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short \
  -p no:cacheprovider tests/test_oidc.py
14 passed

RESEARCHOS_PG_OPTIONS="-c timezone=GMT" uv run pytest -q --tb=short \
  -p no:cacheprovider tests/test_auth_permissions.py
16 passed

uv run python -c "import researchos.main"
uv run python -m compileall -q researchos
# 均无输出/退出码 0

# web
npx tsc --noEmit
# 退出码 0
```

仍待外部条件：用真实 Keycloak realm 复验需要部署方提供 `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` 与已登记的 redirect URI；本切片未连接真实 IdP。
