# 08 · 运行方式

## 1. 快速开始（Docker，推荐）

前置：Docker（daemon 运行中）、Docker Compose ≥ 2.35.0、OpenSSL。

```bash
cd docker
cp .env.example .env
openssl rand -hex 32          # 生成 token，填入 .env 的 DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN
# 保持 COMPOSE_PROFILES 默认值
docker compose up -d
docker compose ps --all
```

打开 http://localhost/install 完成初始化。一次性服务 `init_permissions` 预期以退出码 `0` 结束。

配置分层（`docker/` 内）：

- `docker/.env`：部署输入与显式覆盖（含 Compose 设置）。
- `docker/envs/**/*.defaults`：各服务默认值（自动加载）。
- `docker/envs/**/*.env`：可选覆盖（复制对应 `.defaults` 后编辑）。
- 公共 URL 集中在 `envs/core-services/urls.defaults`（`CONSOLE_API_URL`、`SERVICE_API_URL`、`APP_API_URL`、`APP_WEB_URL`）。

修改配置后用 `docker compose up -d`（不是 `restart`）让 Compose 重建受影响容器。

## 2. 源码开发

前置：`uv`、Docker Compose、仓库根 `package.json` 固定的 Node.js 与 pnpm 版本。

```bash
./dev/setup                  # 新检出初始化：复制 env、装依赖（会覆盖 api/.env、web/.env.local、docker/middleware.env）
./dev/start-docker-compose   # 启动中间件（PostgreSQL / Redis / Weaviate）
./dev/start-api              # 启动后端（先跑迁移）
./dev/start-web              # 启动前端（依赖经根 workspace 安装）
./dev/start-worker           # 启动 Celery worker
./dev/start-beat             # 启动 Celery Beat（定时任务，KNOWLEDGE_FS_LIFECYCLE_WORKER_ENABLED=true 时必需）
```

这些脚本对应真实入口。`dev/start-api` 先执行数据库迁移，再以 `python -m app` 启动 gevent/WSGI 服务。`dev/start-worker` 在 `api/` 下运行 `celery -A app.celery worker`，默认按部署版本选择队列。`dev/start-beat` 运行 `celery -A app.celery beat`。

浏览器打开 http://localhost:3000 完成设置。环境变量要点：跨子域部署时设 `COOKIE_DOMAIN` 为站点顶级域；`SECRET_KEY` 留空则由 Dify 在存储目录生成持久密钥，或 `openssl rand -base64 42` 显式设置。

## 3. 各模块独立运行

### 后端（api/）

```bash
uv run --project api flask --app app.py db upgrade   # 迁移
uv run --project api flask --app app.py run          # 开发服务器
uv sync --project api --group dev                    # 安装开发依赖
make lint && make type-check && make test            # 从仓库根运行
make test TARGET_TESTS=./api/tests/unit_tests/<path> # 定向测试
```

仓库脚本优先使用 `uv run`。开发服务器也可以在 `api/` 目录执行 `uv run python -m app`，与 `dev/start-api` 使用同一应用模块。

后端集成测试 CI-only，本地不跑。单元测试目录需镜像生产目录，文件名加 `test_` 前缀。

### 前端（web/）

```bash
pnpm -C web dev              # 仅前端（本地后端已单独启动）
pnpm dev                     # 根目录：vinext + API 代理（远程后端）
pnpm -C web dev:next         # Next.js 开发服务器
pnpm -C web build            # 生产构建
pnpm -C web test             # Vitest unit
pnpm -C web test:browser     # Vitest browser
```

### Agent（dify-agent/）

```bash
make serve                         # uvicorn dify_agent.server.app:app
make dev                           # 带 reload 的 FastAPI 服务
make check && make typecheck && make test
```

默认监听 `127.0.0.1:8000`。服务工厂是 `dify_agent.server.app:create_app`，模块级 `app` 供 Uvicorn 直接加载。

### CLI（cli/）

```bash
pnpm -C cli dev <command>    # 源码运行
pnpm -C cli test             # 测试
pnpm -C cli build            # 构建
pnpm -C cli build:bin:local  # 本地二进制（DIFYCTL_CHANNEL=dev）
pnpm -C cli tree:gen / tree:check
```

### E2E（e2e/）

```bash
pnpm install && pnpm -C e2e e2e:install      # 一次性安装依赖与浏览器
pnpm -C e2e e2e                              # 已初始化实例
pnpm -C e2e e2e:full                         # 重置 + 初始化 + 确定性场景
pnpm -C e2e e2e -- --tags @smoke             # 标签子集
pnpm -C e2e e2e:accessibility:aa             # WCAG AA 扫描
```

一次只跑一个本地 `e2e` 进程（共享端口/认证态/日志路径）。详细标签语义见 `e2e/AGENTS.md`。

## 4. API 契约生成

```bash
pnpm -C packages/contracts gen-api-contract
uv run --project api python api/dev/generate_swagger_markdown_docs.py \
  --swagger-dir packages/contracts/openapi --markdown-dir api/openapi/markdown --keep-swagger-json
```

改 schema 时回到 `api/controllers/API_SCHEMA_GUIDE.md` 修源，再重新生成契约，不手改生成文件。
