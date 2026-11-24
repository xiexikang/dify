# 01 · 整体架构

## 项目定位

Dify 是一个面向 LLM 应用、Agent 工作流和 RAG 流水线的平台。仓库采用 monorepo，把 Web 控制台、Flask API、异步任务、Agent 编排服务、Go 沙箱、CLI、SDK、E2E 和 Docker 部署资产放在同一套代码树中。

## Monorepo 布局

```text
dify/
├── api/                    Python API、应用服务、工作流、RAG、Celery
├── web/                    Next.js App Router 与控制台/WebApp
├── packages/               pnpm workspace 共享包
├── dify-agent/             Python Agent 运行服务
├── dify-agent-runtime/     Go 沙箱运行时
├── cli/                    difyctl 命令行
├── e2e/                    Cucumber + Playwright 端到端测试
├── sdks/                   Node.js 与 PHP SDK
├── docker/                 Docker Compose 和环境模板
├── docs/                   架构、数据库和开发文档
├── dev/                    源码开发脚本
└── scripts/                仓库检查和维护脚本
```

## 运行时拓扑

```text
浏览器
  │
  ▼
nginx ──► web（Next.js / vinext）
             │ 生成的 @dify/contracts 客户端
             ▼
          api（Flask + Socket.IO）
             ├── PostgreSQL 或 MySQL
             ├── Redis
             ├── Celery worker / beat
             ├── 对象存储
             ├── 向量库和 Trace provider
             ├── plugin-daemon
             └── dify-agent（Python）──► dify-agent-runtime（Go + Landlock）
```

控制台请求通常从 `web/app/` 的 Server Component 或客户端组件进入 `web/service/console/`，通过生成的 oRPC 客户端到达 API。API 由 Flask 蓝图接收请求，应用服务读取领域事实并调用仓库、Redis、外部客户端或任务队列。应用执行时再进入 `api/core/app/` 的 runner，工作流 runner 调用 `WorkflowEntry`，模型调用统一经过 `ModelManager`。

## 后端分层

```text
controllers/       HTTP、OpenAPI、认证和协议错误
services/          用例编排和应用服务
 domain/           领域实体、值对象和纯业务规则
repositories/      持久化与查询适配器
models/            SQLAlchemy 表映射
clients/           外部服务客户端
tasks/             Celery 异步任务
extensions/        Flask 扩展和组合根
core/              迁移中的执行内核
```

`api/extensions/ext_application_services.py` 是应用服务组合根。它创建仓库、网关和应用服务，并由 `application_services()` 提供给控制器和其他边界适配器。领域代码不依赖控制器、服务、仓库、模型、扩展、配置、任务或 `core`。

## API 启动链

```text
create_app()
  ├── create_flask_app_with_configs()
  │     └── DifyApp(__name__) + 配置 + before_request / after_request
  └── initialize_extensions(app)
        ├── 数据库、Redis、存储、Celery、登录
        ├── 蓝图、FastOpenAPI、Socket.IO
        ├── OpenTelemetry、Sentry、请求日志
        └── application services 组合根
```

`create_app()` 位于 `api/app_factory.py:161`，返回 `(socketio.WSGIApp, DifyApp)`。`create_flask_app_with_configs()` 在 `api/app_factory.py:100` 创建 Flask 子类并注册租户版本门控、请求上下文和 Trace 响应头。`initialize_extensions()` 在 `api/app_factory.py:175` 按依赖顺序初始化扩展，先准备数据库和存储，再初始化 Celery、蓝图、观测和应用服务。

## 一次应用调用

```text
HTTP controller
  └── AppGenerateEntity
        └── AppRunner / WorkflowAppRunner
              ├── 输入审核、文件和数据集上下文
              ├── DatasetRetrieval.retrieve()
              ├── WorkflowEntry.run()
              └── ModelManager.get_model_instance()
                    └── graphon.model_runtime / plugin provider
                          └── 流式事件或最终响应
```

生成任务发生错误时，`BasedGenerateTaskPipeline` 将队列错误映射为协议响应，并处理输出审核替换。异步文档索引、触发器和清理由 Celery worker 承担。

## Agent 运行时边界

Python `dify-agent` 提供 FastAPI 控制面和运行生命周期。其 `create_app()` 在 lifespan 中创建 Redis 运行存储、内部 API 客户端、plugin-daemon 客户端和 `RunScheduler`，再注册 runs、execution bindings、home snapshots、binding files、E2B usage 和 agent stub 路由。需要执行 shell 或文件操作时，运行时后端进入 Go 沙箱，由 Landlock 限制可访问路径。
