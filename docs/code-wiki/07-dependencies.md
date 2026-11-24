# 07 · 依赖关系

## 1. 模块间依赖（内部）

```text
web/ ──► packages/contracts（oRPC/Zod 契约）
web/ ──► packages/dify-ui（原语组件）
web/ ──► packages/dev-proxy（本地代理）
web/ ──► api（HTTP，经 dev-proxy / nginx）

e2e/ ──► packages/contracts + web 产物 + api 运行时

cli/ ──►（独立，与 API 通过 HTTP 通信）

api/ ──► dify-agent（editable 路径依赖）
api/ ──► graphon（git rev 锁定，含 model_runtime / engine）
api/ ──► api/providers/{vdb,trace}/*（uv workspace 插件）
api/ ──► dify-agent-runtime / plugin-daemon（运行时服务，非代码依赖）
```

关键点：

- `dify-agent` 以 `path = "../dify-agent", editable = true` 作为 API 依赖（`api/pyproject.toml` 的 `[tool.uv.sources]`）。
- `graphon` 是 langgenius fork，锁定在 git rev（`graphon==0.8.0`，见 `api/pyproject.toml` 的 `[tool.uv.sources]`），承载工作流引擎与模型运行时。
- VDB / Trace 供应商以 uv workspace 插件形式存在（`api/providers/vdb/*`、`api/providers/trace/*`），各声明自己的第三方依赖并注册 `dify.vector_backends` / trace 入口点。
- 前端共享包通过 pnpm workspace + `catalog:` 统一版本（`pnpm-workspace.yaml`）。

## 2. 外部技术栈（主要）

### 后端（api/pyproject.toml）

| 类别 | 依赖 |
| --- | --- |
| Web | Flask、flask-cors、flask-restx、flask-login、flask-migrate、flask-compress、flask-orjson、gunicorn、werkzeug |
| 并发 | gevent、gevent-websocket、psycogreen、python-socketio |
| 异步 | celery、croniter |
| 数据 | SQLAlchemy、psycopg2-binary、redis[hiredis]、Flask-Migrate |
| 模型/编排 | `dify-agent`、`graphon`、litellm（override）、fastopenapi |
| 可观测 | opentelemetry-distro 及 exporter/instrumentation 系列、sentry-sdk、dify-trace-sdk |
| 存储/KMS/工具 | boto3、azure-*、google-cloud-*、oss2、cos、tos、supabase、opendal、azure-keyvault-keys、cloudscraper、nltk |
| 集成 | slack-sdk、wechatpy、lark-oapi、sendgrid、resend、botframework、google-api-python-client、google-cloud-aiplatform |
| 其它 | pydantic-settings、pyjwt、httpx、httpx-sse、zstandard、tzdata、json-repair、markdown-it-py、readabilipy |

Python 要求 `~=3.13.0`；运行用 `uv`。`[tool.uv.workspace]` 成员是 `providers/vdb/*` 与 `providers/trace/*`。

### Agent（dify-agent/pyproject.toml）

- 核心：`pydantic-ai-slim`、`pydantic-ai-harness`、`pydantic`、`httpx2`。
- 服务端：FastAPI、uvicorn、e2b、graphon、redis、logfire、openshell、grpcio、jwcrypto、jsonschema。
- `dify-agent-stub-server` 入口脚本 → `dify_agent.agent_stub.server.cli:main`。

### 沙箱（dify-agent-runtime/go.mod）

- Go 1.26；`go-landlock`、`cobra`、`modernc.org/sqlite`、`klauspost/compress`。

### 前端（web/package.json）

- 框架：next（定制）、react/react-dom、vinext、vite、@vitejs/plugin-rsc。
- 数据/状态：@tanstack/react-query、@orpc/*、jotai、zustand、zundo。
- 表单/UI：@base-ui/react、cva、@floating-ui/react、react-hook 生态。
- 编辑器/画布：lexical、monaco、reactflow、elkjs、loro-crdt。
- 其它：i18next、echarts、dompurify、katex、socket.io-client、sentry。

### CLI（cli/package.json）

- Hono、zod、ajv、js-yaml、undici、@napi-rs/keyring、eventsource-parser；Node `^24.22.3`，构建/开发用 Bun。

## 3. 数据流与边界

1. 浏览器 → `web`（控制台/WebApp）→（server-side）→ `api`（Flask）。
2. `api` 传输层 → 应用服务 → 端口 → 仓库（PostgreSQL/MySQL）、Redis、存储、外部服务。
3. 工作流执行：应用服务 → `WorkflowEntry` → `graphon.Engine` → 节点 → `ModelManager` → 插件 provider。
4. 异步：Celery worker 消费队列（文档索引、工作流后台执行、清理、邮件、插件升级）；Beat 触发定时任务。
5. Agent：API → `dify-agent`（编排）→ `dify-agent-runtime`（Go 沙箱执行 shell/文件）。

一次同步应用请求的主要依赖方向是 `web/app` → `web/service/console` → 生成的 `@dify/contracts` client → Flask controller → `application_services()` 或应用 runner。需要模型时继续经过 `ModelManager`，需要知识上下文时经过 `DatasetRetrieval`，需要后台工作时提交 Celery。这个方向把协议、用例、执行内核和基础设施隔开，页面不直接依赖 provider SDK 或数据库模型。

## 4. 构建 / 校验链

| 模块 | 命令 | 说明 |
| --- | --- | --- |
| api | `make lint` / `make type-check` / `make test` | ruff、pyrefly、pytest |
| web | `pnpm -C web build`、`pnpm -C web test`、`pnpm -C web type-check` | vite/vinext 构建、Vitest、TypeScript |
| dify-agent | `make check` / `make typecheck` / `make test` | ruff、pyrefly、pytest |
| cli | `pnpm -C cli tree:check`、`pnpm -C cli test`、`pnpm -C cli build` | 命令树校验、Vitest、vp pack |
| e2e | `pnpm -C e2e e2e` 等 | Cucumber + Playwright（见 e2e/AGENTS.md） |
