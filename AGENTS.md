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
- **存储**: PostgreSQL（FTS 先用 pg_trgm + GIN；中文解析器 zhparser/pg_jieba 为
  部署可选项，核心不强依赖非标扩展）
- **Python**: 3.10+

## 部署身份模式

一份部署在整个生命周期内只选一种身份系统，由 `RHOSOCIAL_MAIL_IDENTITY_SYSTEM`
决定；业务核心与工具集合不因此改变。

| 模式 | 身份来源 | 必需的变量 |
|---|---|---|
| `local`（默认） | 一个 operator bearer 令牌 | `RHOSOCIAL_MAIL_TOKEN` 或 `RHOSOCIAL_MAIL_TOKEN_FILE` |
| `agentplane` | Keycloak JWT，本地 JWKS 验签 | `RHOSOCIAL_MAIL_IDENTITY_OAUTH_ISSUER` |

- 规范变量名只有上述这一套；`agentplane` 的其余坐标都有默认值：
  `RHOSOCIAL_MAIL_IDENTITY_OAUTH_AUDIENCE`（默认 `mail`）、
  `RHOSOCIAL_MAIL_IDENTITY_OAUTH_JWKS_URI`（默认
  `<issuer>/protocol/openid-connect/certs`）、`RHOSOCIAL_MAIL_IDENTITY_RESOURCE`
  （默认 `<RHOSOCIAL_MAIL_PUBLIC_URL>/mcp`）。
- 变量名统一为 `<BRAND>_MAIL_<FIELD>`：`<BRAND>` 取自 `APP_BRAND`（默认
  `RHOSOCIAL`，设成 `ACME` 即得 `ACME_MAIL_*`）。无品牌前缀的旧名
  （`EMAIL_TRACKER_<FIELD>`）在本次发布仍作为别名接受，下个版本移除。
- `agentplane` 模式**不读**静态令牌变量；`local` 模式**不读** OAuth 变量。
  选中的系统决定 PRM（`/.well-known/oauth-protected-resource`）是否有内容：
  `agentplane` 回答 200 并列出 `authorization_servers`，`local` 回答 404。
- 验签由 agentplane 安全核完成：`AsyncJwksCache` + `JwtTokenVerifier`，只接受非对称
  算法（`HS*` 在查密钥之前就被拒绝），请求路径不回源发行者。
- 身份永远是令牌的属性：任何 MCP 工具 / REST 字段都不得出现 `user_id` /
  `tenant_id` 一类参数。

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
