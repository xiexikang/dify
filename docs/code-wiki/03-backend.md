# 03 · 后端详解（api/）

## 1. 应用装配与启动

### 入口

| 文件 | 角色 |
| --- | --- |
| `api/app.py` | 开发/调试入口（`python -m app`，gevent monkey-patch + pywsgi） |
| `api/app_factory.py` | Flask 应用工厂：创建 `DifyApp`，注册扩展与蓝图，装配 license 门控 |
| `api/dify_app.py` | `DifyApp(Flask)`：带 Dify 扩展属性与文件运行时作用域的 Flask 子类 |
| `api/celery_entrypoint.py` | Celery worker 入口（gevent patch 后导出 `app`、`celery`） |

### 装配链

`create_app()` 先调用 `create_flask_app_with_configs()` 创建 `DifyApp`，再调用 `initialize_extensions(app)`。扩展初始化顺序由 `api/app_factory.py:175` 的列表固定，主要顺序是时区与日志、数据库和迁移、Redis、对象存储、密钥、Celery、登录、邮件、蓝图、命令、FastOpenAPI、OpenTelemetry、请求日志、KnowledgeFS 可观测性、应用服务和 OAuth Bearer。完成后把 Socket.IO 与 Flask 应用包装成 `socketio.WSGIApp`。

`api/extensions/ext_application_services.py` 是组合根。`build_application_services()` 在这里构造 repository、gateway、权限、知识库、应用、工作流、触发器、账号和 tracing 等服务，并把结果放入 `app.extensions`。`application_services()` 只从当前 Flask 应用取出已装配容器，约 707 个调用点通过这个入口获取应用服务。

## 2. 传输层（controllers/）

Handler 职责：准入（角色/权限校验，产出框架无关的 caller identity）→ 校验并映射为用例输入 → 恰好调用一个应用服务 → 把应用错误翻译为既有协议错误 → 序列化返回。`controllers/common/` 提供共享 schema、错误、RBAC 检查与访问控制辅助。

关键蓝图：

| 蓝图 | 面向 | 示例 |
| --- | --- | --- |
| `controllers/console/` | 控制台（管理端） | `app/`、`datasets/`、`auth/`、`explore/`、`agent/`、`billing/` |
| `controllers/service_api/` | 应用 API（BaaS） | 数据集/文档/消息/会话 |
| `controllers/web/` | WebApp 运行时 | 聊天、完成、消息 |
| `controllers/inner_api/` | 企业控制面 | 工作空间、插件 |
| `controllers/trigger/` | 触发器（webhook / schedule） | 工作流触发 |

## 3. 应用服务层（services/）

应用服务负责用例编排：接收 caller identity 与用例输入，通过端口加载事实、调用领域行为、调用端口保存，返回 records。代表模块：

| 服务 | 职责 |
| --- | --- |
| `services/app/` | 应用创建、发布、运行、评论、统计 |
| `services/workflow/` | 工作流编排、运行、草稿变量 |
| `services/knowledge/`、`knowledge_fs/`、`rag_pipeline/` | 知识库、KnowledgeFS、RAG 流水线 |
| `services/model_provider/` | 模型供应商配置、凭据、限流 |
| `services/account/`、`auth/` | 账号、认证 |
| `services/plugin/` | 插件安装/升级/管理 |
| `services/trigger/` | 触发器生命周期 |
| `services/feature_service.py`、`system_feature_service.py` | 功能开关 / 系统级策略（DeploymentEdition 的唯一入口） |

## 4. 领域层（domain/）

纯业务模型，无 I/O。当前已抽取的领域切片：

- `domain/workflow/`：工作流领域模型（如 `agent_node` 判定）。
- `domain/workflow_comments/`：工作流评论聚合 `WorkflowCommentAgg`（内容规则、仅创建者可编辑、单向解决）。
- `domain/tracing/`：追踪领域。

## 5. 基础设施层

| 组件 | 说明 |
| --- | --- |
| `repositories/` | 实现应用端口；每次操作自持 session，按完整 owner 链过滤 |
| `clients/` | 外部系统客户端（如 `agent_backend`） |
| `tasks/` | Celery 任务（幂等、记录资源标识） |
| `schedule/` | Beat 定时任务 |
| `extensions/ext_storage.py` | 对象存储抽象（S3/Azure/GCS/OSS…） |
| `core/helper/ssrf_proxy.py` | SSRF 安全的出站 HTTP 出口 |

## 6. 关键类与函数（部分，经 codegraph 定位）

### 应用与装配

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `DifyApp` | `api/dify_app.py` | Flask 子类，持有 `login_manager`，并在 app context 中挂工作流文件运行时作用域 |
| `create_app` | `api/app_factory.py` | 组装 Flask 应用（蓝图、扩展、license 门控） |

### 工作流执行

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `WorkflowEntry` | `api/core/workflow/workflow_entry.py:123` | 工作流入口：`run()` 产出 `Generator[EngineEvent]`；`single_step_run()`、`run_free_node()` 单节点/自由节点执行；`_run_node_with_layers()` 分层执行节点 |
| `Engine` / `Graph` | `graphon.engine` / `graphon.graph` | 图执行引擎（外部库），驱动节点调度、容器（循环/迭代）、事件过滤与执行限制层 |

### 应用执行器（app runners）

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `AppGenerateEntity` | `api/core/app/entities/app_invoke_entities.py:175` | 应用调用实体基类（及 `Chat/Completion/AgentChat/AdvancedChat/Workflow` 等子类） |
| `BasedGenerateTaskPipeline` | `api/core/app/task_pipeline/based_generate_task_pipeline.py:40` | 生成任务流水线（队列、流式开关） |
| `AppRunner`（各 app 的 `app_runner.py`） | `api/core/app/apps/{chat,completion,advanced_chat,agent_chat,workflow,agent_app}/` | 各应用形态的编排 runner |
| `WorkflowAppRunner` | `api/core/app/apps/workflow/workflow_app_runner.py` | 工作流应用的执行 runner |
| `MessageBasedAppGenerator` | `api/core/app/apps/message_based_app_generator.py` | 消息类应用生成器 |

### 一次 Completion 调用

`CompletionAppRunner.run()` 展示了应用调用的完整边界。它先读取并脱离 `App` 记录，执行输入审核和外部数据变量填充，再调用 `DatasetRetrieval.retrieve()` 获取知识库上下文，提交并关闭数据库 session，重新组织 prompt，最后通过 `ModelManager.for_tenant(...).get_model_instance()` 获取 LLM 并调用 `invoke_llm()`。结果交给 runner 的流式或非流式处理逻辑写入队列。

`AppGenerateEntity` 在这条链路中携带 `task_id`、`app_config`、`inputs`、`files`、`user_id`、`stream`、`invoke_from`、`call_depth`、`extras` 和 `trace_scope`，因此它既是请求上下文，也是跨 runner 和 task pipeline 的稳定数据边界。

### 模型调用

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `ModelManager` | `api/core/model_manager.py` | 统一模型调用入口（基于 `graphon.model_runtime`），处理 provider 选择、负载均衡、credit 计量、回调 |
| `ProviderManager` | `api/core/provider_manager.py` | provider 生命周期与配置管理 |
| `create_plugin_provider_manager` / `bind_model_moderation_policy` | `api/core/plugin/impl/model_runtime_factory.py` | 从插件构建 provider manager 并绑定审核策略 |
| `ProviderConfiguration` / `ProviderModelBundle` | `api/core/entities/provider_configuration.py` | 供应商配置与模型捆绑 |

`ModelManager.get_model_instance()` 的 callers 覆盖 Chat、Completion、RAG 检索、数据集 segment、LLM generator、Agent evaluator、插件 backwards invocation、音频工具和多数据集检索工具。它是 provider 选择和模型实例化的集中边界，调用方不直接拼装 provider SDK。

### 数据访问

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `TypeBase` | `api/models/base.py` | 所有新 SQLAlchemy 模型的基类（替代旧 `Base`） |
| 各持久化模型 | `api/models/*.py` | `app`、`dataset`、`workflow`、`message`、`account`、`model`、`provider`、`tool`、`trigger` 等 |

### 异步任务与命令

| 符号 | 位置 | 说明 |
| --- | --- | --- |
| `celery` | `api/extensions/ext_celery.py` | Celery 应用与队列/任务路由 |
| 任务模块 | `api/tasks/*.py` | 文档索引、工作流执行、清理、邮件、插件升级等 |
| CLI 命令 | `api/commands/*.py` | `rbac`、`data_migration`、`knowledge_fs`、`plugin`、`vector` 等 |

## 7. 数据模型要点

- `api/models/` 下按域拆分为 39 个文件，每个模型仅描述表结构与字段（不查询其它表、不含业务行为）。
- 多租户：实体普遍带 `tenant_id`，查询必须按 `tenant_id` 过滤（见 `docs/BACKEND_SQLALCHEMY.md`）。
- 方言可移植：PostgreSQL 专有类型封装在 `api/models/types.py`（`AdjustedJSON`、`LongText`、`BinaryData`），迁移脚本按 `conn.dialect.name` 分支。
- 迁移位于 `api/migrations/versions/`（Alembic + Flask-Migrate）。
