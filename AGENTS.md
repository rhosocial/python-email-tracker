# python-email-tracker 项目规则

> 本文件为初版，随设计定稿迭代。市场调研与设计决策的完整记载见本地
> `.claude/plan/2026-11-06/`（不纳入 git 跟踪），其中包含组织级决议：
> 家族名 Agent Data Plane、框架名 python-agentplane（待 email-tracker 第二实例
> 截面收敛后建仓，届时吸收 python-mcpserver）、模式名 Service-MVC-App。

## 项目定位

电子邮件的跟踪、缓存与检索服务，为 LLM Coding Agent 设计。承接
`python-github-actions-tracker` 的成功经验：**有界输出、增量检索、异步任务流**，
把 Agent 从"每次现拉完整原始邮件"中解放出来。

三大接口分工：

| 接口 | 定位 | 约束 |
|---|---|---|
| **MCP**（主力） | Coding Agent 的邮件访问 | 无运维工具；输出严格有界：头部摘要分页 → 单封结构化正文 → 附件只给元数据 |
| **REST** | 运维 + 有限邮件访问 + **隐私通道** | 账号管理、同步任务、维护；被标注敏感的正文/附件只经 REST 提供，MCP 只返回引用 |
| **CLI** | 运维便利 | 只做账号初始化、连接诊断、手动同步、导出；不作为邮件访问主力 |

MCP 不参与运维、不接凭据，是结构性约束，不是配置项。

## 架构原则

1. **单库，不分仓**：全部服务商都在 `python-email-tracker` 一个仓库内，避免兄弟仓
   版本互锁。按"协议族 × 服务商模块"正交划分。
2. **协议族是契约**：`ImapProtocol` / `PopProtocol` / `SmtpProtocol`（及未来
   Gmail API 等新族）。用户**按协议**就知道该服务商怎么交互。
3. **服务商是独立模块，选择性实现协议族**：`providers/gmail/`、`providers/qqmail/`、
   `providers/netease163/`、`providers/tencent_exmail/`、`providers/aliyun_exmail/`、
   `providers/netease_qiye/`。每个模块只实现它实际支持的族，并覆写自己的特异行为
   （Gmail 标签/线程/`X-GM-RAW`；QQ/163 的 `ID` 命令握手等）。**新增服务商只加模块，
   核心零改动**。
4. **能力开关（对标 activerecord 的 protocol 支持开关）**：在协议族层声明基线，
   服务商模块覆写，服务端 `CAPABILITY` 实测取交集。不支持的项返回降级结果或
   `supported: false`，不报错、不静默假装支持。
5. **数据库是缓存与镜像，邮箱是权威**：邮件远端真实状态每次从协议现取；本地
   `status` 只是镜像；状态变更写**只追加**的 history（沿用财务语义的审计纪律）。
6. **凭据不进 MCP 通道**：密码/授权码/客户端密码全走 OS keyring；MCP 工具结构上
   接触不到凭据。
7. **发送是真实世界效果**：撰写即落库（outbox），`send` 显式确认提交；收件人等
   策略采用注入（同 ledger 哲学），核心不写死。
8. **分层**：`adapters（MCP / REST / CLI）→ controllers → services → models`，
   只允许向下调用；核心 API 与协议族 API 双口径，
   **MCP/REST 只走核心口径，协议族口径留给库调用方与 CLI**。

## 技术栈（与姊妹服务一致）

- **ORM**: rhosocial-activerecord（**PostgreSQL 后端**——中心化部署、大体量缓存，
  不用 SQLite）
- **MCP 基础层**: `rhosocial-agentplane[mcp]`——MCP 传输壳、凭据源、逐工具 scope
  与 PRM 都由框架提供。
- **身份库**: `rhosocial-user`（`rhosocial.user`）——`local` 模式的账号、资料、
  密码、签名会话、不透明令牌与可挂载登录面都来自它；`agentplane` 模式不构造它。
- **存储**: PostgreSQL（FTS 先用 pg_trgm + GIN；中文解析器 zhparser/pg_jieba 为
  部署可选项，核心不强依赖非标扩展）
- **Python**: 3.10+

## 部署身份模式

一份部署在整个生命周期内只选一种身份系统，由 `RHOSOCIAL_MAIL_IDENTITY_SYSTEM`
决定；业务核心与工具集合不因此改变。

| 模式 | 身份来源 | 必需的变量 |
|---|---|---|
| `local`（默认） | 身份库的独立（standalone）系统：浏览器会话 cookie + 不透明访问令牌 | `RHOSOCIAL_MAIL_DB_HOST/DB_NAME/DB_USER` + `RHOSOCIAL_MAIL_IDENTITY_SESSION_SECRET`（port/schema/pool 与 cookie 名有默认值） |
| `agentplane` | Keycloak JWT，本地 JWKS 验签 | `RHOSOCIAL_MAIL_IDENTITY_OAUTH_ISSUER` |

- `local` 是 `rhosocial-user` 的独立身份系统，不是静态 operator 令牌：
  - 账号在部署自己的身份表中（`users` / `user_infos` / `password_auths` /
    `local_tokens` 四张表，模型与 DDL 都来自库）；登录名是 `user_infos.username`，
    `user_infos.status` 是每次校验都重读的开关；
  - 浏览器在**本应用自己的 origin** 上使用库的
    `LocalLoginSurface`（`GET/POST /auth/login`、`POST /auth/logout`），会话是
    host-only 的 HMAC 签名 cookie（`sub` / `issued_at` / `expires_at` /
    `session_epoch`），每次请求都重读账号行；改密或停用都会 bump epoch，旧 cookie
    立即失效；
  - 机器调用方用部署签发的不透明令牌（SHA-256 摘要入库，过期与撤销每次重读）。
    用 `rar-user token issue --user <id> --scope mail.messages:read` 签发；
  - MCP 面只有一个凭据验证器：库的 `AsyncLocalTokenVerifier`（`resource` 由部署
    给出）；`metadata()` 为 `None`，所以本地 PRM 回答 404；
  - MCP 工具的 scope 词表不变，仍为 `mail.messages:read` / `mail.messages:write`；
    令牌带的外来 scope 不会满足任何工具（词表是封闭的）。
- **静态令牌已退役**：`RHOSOCIAL_MAIL_TOKEN` / `TOKEN_FILE`（旧名 `MAIL_TOKEN`）
  在 `local` 不再作为凭据读取。理由是部署级密钥无法按账号撤销、会跨过用户目录
  继续有效，并会让同一模式存在第二条身份路径。启动时若仍配置该值只打一条
  warning 并忽略；迁移方式是先建用户、再 `rar-user token issue`。
- **Web 管理面（最小）**：本服务没有业务 Web 页面。挂载的是库自带的登录页（/auth/login，
  local 模式）和一个只读的权限申告页（/admin/permissions）。权限申告页不查库、不读密钥、
  不回源 console；数据来自与工具/路由同一份 scope 表与 manifest。会话门（session gate）每次
  请求校验 cookie 并把结果发布出来，供页面复用。
- **应用自有数据库**：`<BRAND>_MAIL_DB_HOST` / `_DB_PORT` / `_DB_NAME` /
  `_DB_USER` / `_DB_PASSWORD` / `_DB_SCHEMA` / `_DB_POOL_MIN` / `_DB_POOL_MAX`
  （host / name / user 必填；port 默认 5432，schema 默认 `mail`，池默认 1/8）。
  身份表（`users` / `user_infos` / `password_auths` / `local_tokens`）就建在这个库的
  配置 schema 里：ASGI lifespan 的 startup 打开连接池，并用
  `LocalIdentitySchema` 幂等执行库的命名查询（含 `CREATE SCHEMA IF NOT EXISTS`，
  表与索引 `IF NOT EXISTS`；表名**和每个外键引用**都带 schema，不依赖 `search_path`）。
  坐标缺失在装配阶段即以配置错误报出并点名变量；连不上或角色无权建 schema 时以
  `lifespan.startup.failed` 失败，**不在请求路径上崩**。测试走同一条 provisioning 路径，
  只是把后端换成一次性 SQLite（方言无 schema，名称保持未限定）。
- **邮箱缓存仍是内存**：邮件不跨重启、无检索索引、无状态史 / outbox / 多实例共享。
  认证**不依赖**它——身份行是数据库里的真实记录；邮箱存储层落地后并入同一个库与 schema。
- 规范变量名：数据库块为 `RHOSOCIAL_MAIL_DB_*`（见上）；`local` 另有
  `RHOSOCIAL_MAIL_IDENTITY_SESSION_SECRET`、`..._COOKIE`、`..._SECURE`、
  `..._TTL_SECONDS`、`RHOSOCIAL_MAIL_IDENTITY_CSRF_COOKIE`、
  `RHOSOCIAL_MAIL_IDENTITY_LOCALE_COOKIE`；`agentplane` 的其余坐标都有默认值：
  `RHOSOCIAL_MAIL_IDENTITY_OAUTH_AUDIENCE`（默认 `mail`）、
  `RHOSOCIAL_MAIL_IDENTITY_OAUTH_JWKS_URI`（默认
  `<issuer>/protocol/openid-connect/certs`）、`RHOSOCIAL_MAIL_IDENTITY_RESOURCE`
  （默认 `<RHOSOCIAL_MAIL_PUBLIC_URL>/mcp`）。
- 变量名统一为 `<BRAND>_MAIL_<FIELD>`：`<BRAND>` 取自 `APP_BRAND`（默认
  `RHOSOCIAL`，设成 `ACME` 即得 `ACME_MAIL_*`）。无品牌前缀的旧名
  （`EMAIL_TRACKER_<FIELD>`）在本次发布仍作为别名接受，下个版本移除。
- 两套坐标互不越界：`local` 模式**不读**任何 OAuth 变量与已退役的静态令牌（后者
  只为告警读一次），`agentplane` 模式**不读**任何本地身份变量，也绝不构造本地
  验证器。选中的系统决定 PRM（`/.well-known/oauth-protected-resource`）是否有内容：
  `agentplane` 回答 200 并列出 `authorization_servers`，`local` 回答 404。
- `agentplane` 验签由 agentplane 安全核完成：`AsyncJwksCache` + `JwtTokenVerifier`，
  只接受非对称算法（`HS*` 在查密钥之前就被拒绝），请求路径不回源发行者。
- 身份永远是令牌的属性：任何 MCP 工具 / REST 字段都不得出现 `user_id` /
  `tenant_id` 一类参数。

## 权限申告（Permission Declaration）

本服务定义了权限（scope），因此同时提供两份同源申告：

1. **机器可读**：/.well-known/agent-app.json（AppManifest）由
   dapters/mcp/manifest.py 从 scopes.py 的同一份词表生成，供部署工具与
   console 汇总；禁止手写第二份。
2. **人类可读**：/admin/permissions 页面（dapters/web/permissions.py）展示本应用
   id/用途、每条 scope 的允许操作/建议持有人/风险/生效工具、关联系统，以及
   “本应用不枚举部署中的应用”。页面数据由 scopes.py + catalog.py + manifest
   同源生成；守护测试见 	ests/adapters/test_permissions_page_static.py。

**同源/守护**：TOOL_SCOPES（执行）→ catalog.py（人类可读声明）→ manifest（机器
可读标签）→ /admin/permissions 页面（渲染）共用同一张 scope 表；测试断言每条 scope
有申告、每个工具映射到已申告 scope、申告无孤儿。

**访问规则（/admin/permissions）**：只读、无密钥、页面本身不做 DB 查询、不回源 console。
本服务没有 admin/operator scope，因此**不发明 *.permissions:read**；有效规则是
**任意已登录会话（any signed-in session）**。local 模式下由现有 /auth/login 会话
cookie 认证（未登录浏览器重定向到登录）；agentplane 模式下本服务不签发浏览器会话，
因此该页面无法经浏览器登录到达（已知缺口），机器可读通道仍为
/.well-known/agent-app.json。有效规则在页面上展示，并在本文件记录。

**未采用的机制（明确决策）**：
- 无 delegated / capability-link 机制，也不引入。
- 无 User Task（HITL 任务交接）：当前没有需要人类在浏览器会话中确认的写操作；MCP 的
  ppend_message / delete_message 已由 scope-gated bearer 凭据认证。若未来出现真实的
  人类确认写动作，再按 User Task 规范引入，而不是发明能力链接。

**依赖方向**：兄弟依赖以 git+https direct ref 声明（activerecord/core+postgres 后端
跟踪 eature/backend-suggestions；agentplane/webui 跟踪 main；python-user 跟踪 main，
仅因 local 身份模式实际需要而保留）。不添加应用不需要的 
hosocial-user。

## 代码规范

1. **文件头注释**: 每个 .py 文件必须以路径注释开头（`# src/rhosocial/email_tracker/xxx.py`）
2. **行宽限制**: 100 字符
3. **类型注解**: 使用 Python 3.10+ 兼容语法
4. **Sync/Async 对称**: 遵循 activerecord 系列约定；服务端到端异步（CLI 用
   `asyncio.run` 起循环）
5. **行结束符**: 使用 LF（Unix 风格，`.gitattributes` 已强制）
6. **本地测试只涉及当前改动部分，单次任务不超过 180 秒**；全量测试交给远程 CI

## 目录结构（规划，P0 定稿）

```
src/rhosocial/email_tracker/
├── core/            # 统一 API、账号、同步引擎、缓存与检索编排
├── protocol/        # 协议族契约：imap.py / pop.py / smtp.py + capabilities.py
├── providers/       # 每服务商一个模块，选择性实现协议族 + registry.py
│   ├── gmail/
│   ├── qqmail/
│   ├── netease163/
│   ├── tencent_exmail/
│   ├── aliyun_exmail/
│   └── netease_qiye/
├── storage/         # PostgreSQL：缓存、状态史、outbox、watch、注解
└── adapters/        # mcp/（tools + resources）、rest/（ops + 隐私通道）、cli/
```

## 遗留决策

- **identity / 多租户**：`account.identity` 字段已预留；首期是否在同一 PostgreSQL 上
  支持多独立身份区未定，决定 REST 运维口鉴权复杂度与 storage schema 分层方式，
  P0 前必须拍板。
