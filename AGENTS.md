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
- **MCP 基础层**: rhosocial-mcpserver（**过渡依赖**：能力未来并入框架
  `python-agentplane`，mcpserver 冻结于最后一个 1.0 线版本；本项目先按其现状取样，
  P0/P2 期间不追求接口前瞻）
- **身份（按模式可选）**: rhosocial-user（`local` 模式，运行期可选，缺包时 static /
  agentplane 模式照常启动）
- **存储**: PostgreSQL（FTS 先用 pg_trgm + GIN；中文解析器 zhparser/pg_jieba 为
  部署可选项，核心不强依赖非标扩展）
- **Python**: 3.10+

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

## 身份系统（2026-12-21 拍板）

一次部署只选**一个**身份系统，运行期不可切换；`EMAIL_TRACKER_IDENTITY_SYSTEM` 取值
`static` / `local` / `agentplane`，未设置时保持历史行为 `static`。启动时拒绝自相矛盾的
配置（静态令牌与身份库设置并存、agentplane 缺 issuer/JWKS 等），不做"哪个优先"的猜测。

| 模式 | 身份来源 | 主体（subject） | 用途 |
|---|---|---|---|
| `static` | `EMAIL_TRACKER_TOKEN(_FILE)` 单一运算符令牌 | 配置的 subject（默认 `operator`） | 单用户、开发、兼容 |
| `local` | 随部署内置的 rhosocial-user 应用；不透明访问令牌 | `str(user.id)` | 小团队自有账号 |
| `agentplane` | Keycloak 签发的 JWT，本地验签 | Keycloak `sub` 原样 | 接中心授权服务器 |

- **主体永远是字符串**：本地整数用户 id 取 `str()`，Keycloak 是 `sub`，静态模式是配置值。
  下游（`Actor.subject`、审计、将来的存储行）只认这一种形状，切换身份系统不改变存储格式。
- **local 模式不拥有用户表**：只通过 rhosocial-user 的公开 helper 读取身份库
  （`rhosocial.user.app.local.auth.authenticate_access_token_async`），scopes 取自令牌行。
  本项目不存凭据、不建第二套用户体系、不写身份表 SQL。
- **身份库连接独立**：`EMAIL_TRACKER_IDENTITY_CONNECTION` 或
  `EMAIL_TRACKER_IDENTITY_DB_*`（`BACKEND` / `HOST` / `PORT` / `NAME` / `USER` /
  `PASSWORD` / `SQLITE_PATH`）；未给身份专用设置时回落到应用自己的连接
  `EMAIL_TRACKER_CONNECTION`。绑定范围**恰好四个模型**：`AsyncUser`、`AsyncUserInfo`、
  `AsyncUserSession`、`AsyncUserAccessToken`；首次凭据检查时惰性绑定一次。
  `rhosocial.user` 始终是运行期可选依赖，只在方法内延迟 import。
- **agentplane 模式**：`EMAIL_TRACKER_IDENTITY_ISSUER` / `_JWKS_URI` / `_AUDIENCE`，
  由 `rhosocial.mcpserver.JwtTokenVerifier` 本地验签；绝不按请求头或工具参数逐请求切换
  发行者。非 loopback 必须使用 https 的 `public_url`。
- **浏览器面尚不存在**：目前只接入不透明访问令牌（`Authorization: Bearer`）。
  将来有浏览器面时，`RHOSOCIAL_SESSION` 走 `authenticate_session_async`，届时再议。
- **身份只有一个出口**：`Actor` 是唯一的表面值对象，`current_principal()` 是唯一读取入口；
  任何工具都不得出现 `user_id` / `principal` / `actor` 参数。
- **清单随模式变化**：`IdentityView.binding` 为 `service_token`（static）、`local_token`
  （local，无 Keycloak audience）或 `token_claims`（agentplane）；`capabilities` 发布
  `identity_system`。

## 遗留决策

- **多租户**：`account.identity` 字段已预留。当前一次部署对应一个身份库、一个身份系统；
  是否在同一 PostgreSQL 上支持多独立身份区仍未定，它决定 REST 运维口鉴权复杂度与
  storage schema 分层方式，落 storage 前必须拍板。
- **邮箱的 owner 维度**：当前内存邮箱没有 owner 维度，所有调用者读同一个邮箱。接
  PostgreSQL storage 时再决定行是否携带规范 subject（`Actor.subject`）以及过滤方式；
  本次不预先改造邮箱存储。
