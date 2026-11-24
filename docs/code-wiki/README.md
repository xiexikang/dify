# Dify Code Wiki

本目录是 Dify 仓库的结构化代码维基，基于当前 CodeGraph 符号索引、仓库架构文档和源码关系整理。内容覆盖整体架构、模块职责、关键类与函数、依赖关系和运行方式。

> 当前仓库版本：`1.20.0`。CodeGraph 索引状态：13,231 个文件、303,042 个节点、768,303 条边，待同步变更为 0。

## 文档导航

| 文档 | 适合回答的问题 |
| --- | --- |
| [01 整体架构](01-architecture.md) | 仓库由哪些运行时组成？一次请求如何流转？ |
| [02 模块职责](02-modules.md) | 每个顶层目录和后端子目录负责什么？ |
| [03 后端详解](03-backend.md) | Flask 如何启动？控制器、服务、领域和基础设施如何协作？ |
| [04 核心领域](04-core-domains.md) | 工作流、RAG、模型、插件、触发器和 Agent 如何执行？ |
| [05 前端详解](05-frontend.md) | Web 的路由、数据访问、状态和共享包如何组织？ |
| [06 Agent 沙箱运行时](06-agent-runtime.md) | Python Agent 服务和 Go 沙箱如何启动和通信？ |
| [07 依赖关系](07-dependencies.md) | 内部模块、外部依赖和构建链如何连接？ |
| [08 运行方式](08-run.md) | Docker、源码开发、测试和契约生成怎么运行？ |

## 阅读路径

- 快速了解项目：先读 [01](01-architecture.md)，再读 [08](08-run.md)。
- 开发后端：先读仓库的 `docs/BACKEND_ARCHITECTURE.md`，再读 [03](03-backend.md) 和 [04](04-core-domains.md)。
- 开发前端：读 [05](05-frontend.md)，再看 `web/AGENTS.md` 和相关 `packages/*/AGENTS.md`。
- 调试 Agent：读 [06](06-agent-runtime.md)，同时查看 `dify-agent/docs/dify-agent/` 的运行生命周期文档。

## 仓库约束

- 后端命令使用 `uv run --project api <command>`。
- 后端集成测试只在 CI 运行，本地使用定向单元测试。
- `api/core/` 是迁移中的旧执行内核，新业务优先落在 `services/`、`domain/`、`repositories/` 和 `controllers/` 的分层切片中。
- Web API 使用生成的 `@dify/contracts` 客户端。契约源变更后重新生成，不直接修改生成文件。
- `.codegraph/` 是本地索引目录，已加入 `.gitignore`。
