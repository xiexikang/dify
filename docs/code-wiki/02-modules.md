# 02 · 模块职责

## 1. 顶层模块一览

| 模块 | 语言/运行时 | 一句话职责 |
| --- | --- | --- |
| `api/` | Python | 后端 API：HTTP 传输、应用服务、领域模型、RAG、工作流、模型调用、异步任务 |
| `web/` | TypeScript/React | 控制台与 Web App 前端（Next.js + vinext） |
| `packages/` | TypeScript | 共享包：`dify-ui` 原语、`contracts`、`tooling`、`dev-proxy` 等 |
| `dify-agent/` | Python | Agent 编排运行时（Pydantic AI + FastAPI），定义能力与工具集 |
| `dify-agent-runtime/` | Go | Agent 执行沙箱（shell/文件/Landlock 隔离、快照） |
| `cli/` | TypeScript | `difyctl`：认证、目录、部署、配置等命令行 |
| `e2e/` | TypeScript | Cucumber + Playwright 仓库级端到端与可访问性测试 |
| `sdks/` | JS / PHP | 官方多语言 SDK |
| `docker/` | YAML | Docker Compose 部署与各服务 env 模板 |
| `docs/` | Markdown | 开发文档（后端架构、SQLAlchemy、DB Schema 等） |
| `api/providers/` | Python | VDB / Trace 的 uv 插件包（`dify-vdb-*`、`dify-trace-*`） |
| `dev/`、`scripts/` | Shell/JS | 源码开发辅助与仓库级脚本 |

## 2. api/ 内部结构

| 目录 | 职责 |
| --- | --- |
| `controllers/` | 传输层：`console`（控制台）、`service_api`（应用 API）、`web`（WebApp）、`inner_api`、`trigger`、`files`、`mcp`、`common` |
| `services/` | 应用服务（用例编排）：`app`、`workflow`、`knowledge`、`knowledge_fs`、`rag_pipeline`、`model_provider`、`account`、`auth`、`plugin`、`trigger`、`tracing`… |
| `domain/` | 纯领域模型：`workflow`、`workflow_comments`、`tracing` |
| `repositories/` | 持久化适配器（按业务区：`app`、`knowledge`、`account`、`entities`…） |
| `models/` | SQLAlchemy 持久化模型（`app`、`dataset`、`workflow`、`account`、`model`、`provider`…） |
| `core/` | 遗留执行内核 + 业务引擎：`workflow`、`app`、`rag`、`plugin`、`agent`、`tools`、`mcp`、`moderation`、`prompt`、`helper`… |
| `tasks/` | Celery 异步任务（文档索引、工作流执行、邮件、清理、插件升级…） |
| `schedule/` | Celery Beat 定时任务 |
| `events/` | 事件与事件处理器 |
| `extensions/` | Flask 扩展装配（`ext_database`、`ext_redis`、`ext_celery`、`ext_application_services`…） |
| `configs/` | 配置（`dify_config`，按功能/中间件/远程源拆分） |
| `commands/` | Flask CLI 命令（`rbac`、`knowledge_fs`、`data_migration`、`plugin`…） |
| `clients/` | 外部系统客户端（`agent_backend` 等） |
| `migrations/` | Alembic 数据库迁移 |
| `libs/` | 业务无关工具库 |
| `factories/` | 工厂（`agent_factory`、`variable_factory`…） |
| `providers/` | VDB/Trace 插件包工作区成员 |

## 3. api/core/ 关键子域

| 目录 | 职责 |
| --- | --- |
| `workflow/` | 工作流入口、节点工厂、节点实现、系统变量、变量池 |
| `app/` | 应用执行：`apps/`（各类 app runner）、`task_pipeline/`（任务流水线）、`entities/` |
| `rag/` | RAG 全流程：`extractor`、`splitter`、`embedding`、`index_processor`、`retrieval`、`rerank`、`datasource`、`pipeline` |
| `plugin/` | 插件系统：`impl/`（含 `model_runtime*`）、`endpoint`、`entities`、`backwards_invocation` |
| `agent/` | Agent 执行策略/实体 |
| `tools/` | 工具引擎与工作流即工具 |
| `mcp/` | MCP 服务器集成 |
| `moderation/` | 内容审核 |
| `prompt/` | 提示词模板 |
| `helper/` | 通用辅助（含 SSRF 安全的 `ssrf_proxy`） |

## 4. web/ 内部结构

| 目录 | 职责 |
| --- | --- |
| `app/` | Next.js App Router：路由组、布局、页面、组件 |
| `service/` | 数据访问层（`console`、`knowledge`、`knowledge-fs`、`access-control`） |
| `features/` | 功能域模块（`agent-v2`、`new-rag`、`marketplace`、`human-input`、`file-scan`…） |
| `i18n/` | 多语言（`en-US` 为主键，全 locale 同步） |
| `models/`、`types/` | 共享模型与类型 |
| `context/` | React Context（应用、认证、工作区…） |
| `hooks/`、`utils/` | 通用 hooks 与工具 |
| `themes/` | 主题 |
| `config/`、`constants/` | 配置与常量 |
| `next/` | Next.js 版本相关定制（含 agent 规则） |

## 5. packages/ 各包

| 包 | 职责 |
| --- | --- |
| `dify-ui` | 无业务依赖的原语组件库（Button、IconButton、InputGroup、Form、Overlays…） |
| `contracts` | 从 OpenAPI 生成的 oRPC/Zod 契约，供 web 与 e2e 使用 |
| `dev-proxy` | 本地开发代理（前端 → 后端 API 代理） |
| `iconify-collections` | 图标集合生成 |
| `image-resources` | 图片资源 |
| `tooling`、`tsconfig` | 共享 lint/TS 配置与工具 |
| `openapi-content-mapper`、`nuqs-jotai`、`jotai-tanstack-form`、`migrate-no-unchecked-indexed-access` | 领域相关工具包 |

## 6. dify-agent/ 与 dify-agent-runtime/

| 模块 | 职责 |
| --- | --- |
| `dify-agent/src/dify_agent/` | `runtime`、`layers`、`adapters`、`protocol`、`server`、`storage`、`client`、`agent_stub`、`runtime_backend` |
| `dify-agent/src/shellctl/` | 沙箱内 shell 控制（配合 Go 运行时） |
| `dify-agent-runtime/` | Go 沙箱：`cmd/`（`runner`、`shellctl`、`dify-agent-cli`、`snapshot`）、`internal/`（`landlock`、`server`、`agentcli`、`snapshot`、`sanitize`、`jobmode`…） |

## 7. cli/、e2e/、sdks/、docker/

- `cli/`：`difyctl`。`src/commands/` 命令树、`src/plugins/` 插件（argv/env/config/session/http/ops…）、`src/protocol/` 与 `src/call/` 纯模块、`src/store/local-file.ts` 本地 YAML 存储。
- `e2e/`：`features/`（Gherkin + step-definitions）、`scripts/`（setup / run-cucumber / seed-runner）、`support/`（world、web-server、hooks）、`fixtures/`。
- `sdks/nodejs-client`、`sdks/php-client`：面向应用 API 的官方 SDK。
- `docker/`：`docker-compose.yaml` 主部署、`envs/` 各服务 `.defaults`/`.env.example`、`dify-env-sync` 同步脚本。
