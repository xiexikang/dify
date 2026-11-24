# 05 · 前端详解（web/ 与 packages/）

## 1. 技术栈

- Next.js（App Router）+ React 19 + TypeScript。
- 开发/构建默认走 `vinext`（Vite + RSC 的构建器）；`next` 包为仓库定制版本，Next.js 专属行为才切回 `next dev`。
- 状态：Jotai（含 `jotai-scope`、`nuqs-jotai`）；服务端数据：TanStack Query + `@orpc/*`。
- 样式：Tailwind CSS + `@langgenius/dify-ui` 设计 token；表单/浮层/选择等优先 Base UI。
- 构建工具：`@vitejs/plugin-rsc`、`vite`；测试：Vitest（unit + browser 两套 project）+ Testing Library。

## 2. 目录与职责

### app/（App Router）

```text
web/app/
  layout.tsx, error.tsx, get-query-client.ts, query-provider.tsx
  (commonLayout)/    控制台主布局（agents、apps、datasets、explore、marketplace、plugins、tools…）
  (shareLayout)/     WebApp 分享/发布页
  (humanInputLayout)/ 人机交互页
  (auth)/            认证页
  account/、notifications/、oauth-callback/…
  components/        通用组件（base 图标、表单、工作流画布…）
```

根布局通过 `web/app/(commonLayout)/layout.tsx` 装配 `ConsoleRuntimeProviders`、`ConsoleContextProviders`、`MainNavLayout` 和 `CommonLayoutGlobalMounts`。分享页使用 `WebAppStoreProvider` 与 `Splash`，人机交互和认证页按独立路由组提供更窄的运行时上下文。

`web/app/query-provider.tsx` 创建 `TanStackQueryProvider`，通过 `getQueryClient()` 获取 QueryClient，并把同一个实例注入 `jotai-tanstack-query`。服务端请求每次创建 QueryClient，浏览器端复用单例，避免跨请求共享缓存。

### service/

数据访问层，业务 API 使用生成的 `consoleQuery` / `consoleClient`（来自 `@dify/contracts`），不手写 REST 辅助函数或 DTO 镜像：

- `service/console/`：控制台业务查询/变更。
- `service/knowledge/`、`service/knowledge-fs/`：知识库相关。
- `service/access-control/`：权限。

`web/service/console/query-policies.ts` 的 `createConsoleQuery()` 接收生成的 `ConsoleClient`，通过 `createTanstackQueryUtils()` 生成 query 和 mutation 工具。这里集中定义 mutation 成功后的缓存失效、局部缓存更新、删除状态同步和错误后的 token 刷新策略，页面只消费类型安全的 query options。

### features/

按功能域组织的自包含模块（`agent-v2`、`new-rag`、`marketplace`、`human-input`、`file-scan`、`knowledge-fs-availability`、`system-features`、`theme`、`contacts`…），承载该域的页面、组件、状态与副作用。

### i18n/

多语言以 `web/i18n/locales/en-US/` 为键源；新增/改名 key 时必须同步所有支持的 locale。

## 3. 关键契约（来自 web/AGENTS.md）

- 组件组合遵循 `packages/dify-ui` 的原语与契约：Button、IconButton、Input Group、Form、Overlay、Selection、Keyboard commands、Accessible names、Responsive layout、Toasts、Page landmarks、Truncated text disclosure。
- 用户可见字符串必须走 i18n；保存/提交流程必须有真实 form 边界与可访问错误。
- 自定义 SVG 图标遵循 `packages/iconify-collections/README.md`，不要往 `app/components/base/icons/src/` 手写生成图标。
- 后端新调用使用生成的 oRPC 客户端，不直接改生成契约。

## 4. packages/ 关键包

### @langgenius/dify-ui

独立原语包，边界：

- 不依赖路由、i18n、应用状态、schema、数据获取或业务 API。
- 一个原语一个 `src/<name>/` 目录（可选 colocated stories/tests）；同族用 `src/<family>/<primitive>/` 公开入口，族内共享实现放 `src/<family>/internal/`。
- 优先 `@base-ui/react` 的 headless 行为，`cva` + `cn` + Dify 设计 token 做样式，用 Base UI data 属性表达状态样式。

### @dify/contracts

从后端 OpenAPI 生成 TypeScript/Zod（及 oRPC）契约。生成命令：

```bash
pnpm -C packages/contracts gen-api-contract
```

契约是前后端/ E2E 的单一事实来源；校验失败视为契约失败，应回到 `api/controllers/API_SCHEMA_GUIDE.md` 修 schema 后重新生成，而不是在消费端关校验。

`packages/contracts/generated/api/console/*` 是生成产物，包含控制台 API 的 TypeScript 类型和 oRPC/Zod 路由契约。`web/service/console/code-based-extension-query.ts` 等业务封装通过 `consoleQuery.<route>.<method>.queryOptions()` 获取查询选项，形成页面、缓存和 API 契约之间的固定连接。

### 其它

- `dev-proxy`：本地开发把浏览器请求代理到后端。
- `tooling` / `tsconfig`：共享 lint（a11y、browser-spec-policy、tsslint）与 TS 配置。
- `openapi-content-mapper`：`web` 构建前需要 `pnpm --filter @dify/openapi-content-mapper build`。

## 5. 开发命令

```bash
pnpm -C web dev          # 仅前端（本地后端已单独启动）
pnpm dev                 # 根目录：vinext + API 代理（远程后端场景）
pnpm -C web dev:next     # 切回 Next.js 开发服务器
pnpm -C web build        # 生产构建
pnpm -C web test         # Vitest unit
pnpm -C web test:browser # Vitest browser
```
