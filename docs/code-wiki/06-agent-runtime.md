# 06 · Agent 沙箱运行时

Agent 执行拆成两层：Python 侧的 `dify-agent`（原生 Pydantic AI 编排）与 Go 侧的 `dify-agent-runtime`（隔离沙箱执行 shell/文件操作）。

## 1. dify-agent（Python）

### 定位

`dify-agent` 是原生 Pydantic AI 的运行宿主，经 FastAPI 暴露能力。没有单独的 agent 组合框架——实现都在 `src/dify_agent`。

服务入口是 `dify_agent.server.app.create_app()`。应用工厂创建 `FastAPI` 并注册 lifespan。启动阶段配置 server、application 和 agent observability，创建 Redis、知识会话存储、运行记录存储、plugin-daemon HTTP client、Dify API inner HTTP client 和 `RunScheduler`。运行任务在后台 asyncio task 中执行，Redis 保存 run 记录与事件流，Redis 不是任务队列。关闭阶段依次停止 scheduler、关闭 HTTP client 和 Redis，最后关闭 observability exporter。

### 模块模型

每个模块声明 Pydantic `Config`、`State`，以及恰好一个原生 `Capability` 或 `Toolset`；服务注册表把名字映射到模块：

- 名字标识配置、状态与实例；别名可用同一模块但状态独立；每次 run 新建实例。
- `ctx.deps.layers[name]` 保存 JSON `config` 与 `state`；config 只读，state 归模块所有，修改需显式 `entry["state"] = state.model_dump(mode="json")` 回写。
- `deps.services` 借 lifespan 客户端与服务器设置；`deps.resources` 仅持有操作租约、shell 会话与临时凭据，获取方在 `wrap_run` 的 `finally` 中释放。

### 已注册生产能力名

`agent_soul_prompt`、`workflow_node_job_prompt`、`workflow_user_prompt`、`agent_app_user_prompt`、`execution_context`、`runtime`、`shell`、`config`、`history`、`llm`、`tools`、`core_tools`、`knowledge`、`output`、`read_media`，以及便捷名 `prompt` / `user_prompt`。

跨模块引用（如 `execution_context`、`runtime`、`shell`）写在 Config 里，加载器在 I/O 前校验目标；原生能力顺序保持 Runtime → Shell → Config 资源作用域。

### 目录结构

| 目录 | 职责 |
| --- | --- |
| `src/dify_agent/runtime/` | 运行装配（model、output type、当前用户内容、历史） |
| `src/dify_agent/layers/` | 能力/工具集层实现 |
| `src/dify_agent/adapters/` | 适配器 |
| `src/dify_agent/protocol/` | 协议与数据契约 |
| `src/dify_agent/server/` | FastAPI 服务与注册表 |
| `src/dify_agent/storage/`、`client/` | 存储与客户端 |
| `src/dify_agent/agent_stub/` | Agent Stub：`GET/PUT /agent-stub/config/prompt` 交换原始 system prompt |
| `src/dify_agent/runtime_backend/` | 运行时后端 |
| `src/shellctl/` | 沙箱内 shell 控制 |

### 关键契约

- 本地 Runtime 启用时要求非空部署认证 token 与 shellctl 匹配；shellctl 路径隔离开启时，Landlock 配置错误会在用户脚本执行前中止任务。
- `read_media` 仅在模型显式调用并携带 Dify `file` 映射或 workspace `path` 时附加图片/音频/视频/文档；`supported_modalities` 声明 `vision/audio/video/document`，空列表禁用。
- 提示词持久化：`dify-agent config prompt pull [--to PATH]` 导出原始 system prompt；`push [PATH|-]` 全量替换并写回当前账号 build draft。
- 运行生命周期、资源与运维详见 `dify-agent/docs/dify-agent/`（`run-lifecycle`、`runtime-resources`、`guide`）。

路由由同一个应用工厂装配。核心路由包括 runs、execution bindings、home snapshots、binding files、E2B usage 和 Agent Stub。控制面路由使用 Bearer token dependency，Agent Stub 通过 `AgentStubKnowledgeHandler`、shell token factory 和文件/配置 request handler 与 API 内部服务衔接。

### 测试与命令

- 测试放在 `tests/local/`，镜像 `src/` 结构，测真实依赖边界，不用本地 mock 冒充真实网络/序列化/第三方覆盖。
- 运行命令（在 `dify-agent/` 下）：`make check` / `make fix` / `make typecheck` / `make test`。

## 2. dify-agent-runtime（Go）

### 定位

Go 编写的隔离执行沙箱，为 Agent 提供 shell 与文件操作，用 Landlock 做路径隔离。

### 目录结构

| 目录 | 职责 |
| --- | --- |
| `cmd/dify-agent-cli` | 沙箱内 `dify-agent` CLI |
| `cmd/runner` | 任务运行器 |
| `cmd/runner-exit` | 退出语义 |
| `cmd/sanitize-pty` | PTY 输出清洗 |
| `cmd/shellctl` | shell 控制 |
| `internal/agentcli` | CLI 内部实现 |
| `internal/landlock` | Landlock 路径隔离 |
| `internal/server` | 服务端 |
| `internal/snapshot` | 文件系统快照（SQLite，`modernc.org/sqlite`） |
| `internal/sanitize`、`internal/jobmode`、`internal/cmdutil`、`internal/envvar`、`internal/runner_exit` | 清洗、任务模式、命令/环境工具 |

### 关键依赖（go.mod）

- `github.com/landlock-lsm/go-landlock`：路径隔离。
- `github.com/spf13/cobra`：CLI。
- `modernc.org/sqlite`：快照存储（纯 Go SQLite）。
- `github.com/klauspost/compress`：压缩。

### 与 API 的关系

API 通过 `api/clients/agent_backend/` 与运行时后端通信；`api/models/agent_sandbox_usage.py` 记录沙箱用量，`api/schedule/collect_agent_sandbox_usage.py` 定期收集。Docker 部署中沙箱以独立服务运行，认证 token 由 `DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN` 配置。

调用边界可以概括为 `api/clients/agent_backend` 构造请求和事件适配，`dify-agent` 负责运行编排与资源租约，`dify-agent-runtime` 负责 Landlock 路径隔离、shell、文件和快照。API 不直接管理 Go 进程内部状态。
