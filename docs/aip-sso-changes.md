# AIP SSO 的 Dify 改动记录

本记录用于定位 AIP SSO 的专属代码、Dify 原生挂点和部署文件。核对日期为 2026-11-30，时区为 Asia/Shanghai。配置与部署步骤见 [部署 AIP SSO](aip-sso.md)，实际验证结果见 [AIP SSO 验收](aip-sso-validation.md)。

## 当前登录流程

1. 用户在 iam-auth 工作台打开 Agent，AIP 检查用户状态、Agent 状态和使用授权，返回 Dify `/api/aip/sso/login` 地址，参数包含发布码和对应发布页回跳路径。
2. Dify Passport 入口根据发布码解析 App，按 `Agent.backing_app_id` 或 `Agent.app_id` 查找 roster Agent。
3. Dify 调用 AIP `dify-client`，获得该发布 App 对应的 Agent OAuth client。
4. 受管应用要求 AIP 登录。`webapp-signin` 调用独立 hook，跳到 Dify `/api/aip/sso/login`。
5. Dify 保存一次性 state、PKCE verifier、App 和 client 绑定，同时设置 HttpOnly、SameSite=Lax 的事务 Cookie，跳到 AIP 授权地址。
6. AIP 授权后回调 Dify。Dify 先核对同一浏览器的 Cookie，再消费 state、复核绑定、交换授权码，并调用 userInfo。
7. Dify 校验 `userId`、`agentId` 和 `clientId`，按租户、App 和 `aip:{userId}` 查找或创建 EndUser。
8. Dify 把上游 Token 保存在 Redis session，创建有效期 60 秒的一次性票据。
9. 浏览器通过 callback fragment 接收 `aip_ticket`，携带事务 Cookie POST 兑换。后端匹配应用和原回跳路径，单次消费票据并清除 Cookie，返回本地登录 Token 和 Passport。前端按应用保存、清除 fragment，然后打开发布页面。
10. 发送消息时，Dify 校验 Passport 的 App 和 AIP 绑定。新建或续期 Passport 时重新调用 userInfo。

直接打开受管 Dify 发布页从第 2 步进入同一流程。管理端 Agent 列表的运行入口也可使用该发布页准入流程。

## ID 对应关系

| 字段 | 含义 |
| --- | --- |
| AIP Agent ID | AIP 数据库的 Agent 标识，参与 OAuth 和使用授权 |
| `externalAgentId` | Dify roster Agent UUID |
| `Agent.backing_app_id` | Agent 对应的实际运行 App UUID，优先于 `Agent.app_id` |
| `App.id` | Dify 发布运行应用 UUID |
| `Site.code` | 发布 URL 最后一段，也是 `app_code` |
| `clientId` | 当前发布 App 对应的 AIP Agent OAuth client |
| `userId` | AIP 稳定用户标识，组成 `aip:{userId}` |

discovery 请求同时传递 `externalAgentId`、`appId`、`appCode` 和 `redirectUri`。Dify 校验返回的 App、发布码和回调地址，并将 Agent 和 client 绑定写入本地凭证。

## 专属实现目录

| 路径 | 职责 |
| --- | --- |
| `api/services/aip_sso/__init__.py` | 独立后端包入口 |
| `api/services/aip_sso/service.py` | OAuth、PKCE、浏览器事务绑定、一次性 state 与票据、App 绑定、登录会话及 Passport 编排 |
| `api/services/aip_sso/adapters.py` | SQLAlchemy、Redis、JWT、SSRF 代理及 AIP HTTP 适配 |
| `web/service/aip-sso/use-login.ts` | 按应用查询纳管状态、发起登录、接收票据并向后端兑换凭证、回到发布页 |
| `web/service/aip-sso/storage.ts` | 按 WebApp scope 存取 AIP 本地登录 Token |
| `docker/aip-sso/Dockerfile` | 基于现有 API 镜像构建 AIP SSO 镜像 |
| `docker/aip-sso/web.Dockerfile` | 复用现有 Node 工作区依赖，仅复制 Web 源码并构建自定义 Web 镜像 |
| `docker/aip-sso/web.Dockerfile.dockerignore` | 将 Web 构建上下文收窄到工作区清单、共享包和 Web 源码 |
| `docker/aip-sso/patch_runtime.py` | 对运行镜像的配置、路由和装配添加局部挂点 |
| `docker/aip-sso/compose.override.yaml` | API 与 Web 自定义镜像、构建参数和私有环境文件 |
| `docker/aip-sso/sso.env.example` | 五项后端 SSO 配置模板 |

后端 service 通过 gateway 依赖现有系统能力，导入边界由 `api/.importlinter` 记录。

## Dify 原生挂点

| 文件 | 本次职责 |
| --- | --- |
| `api/configs/feature/__init__.py` | 五项 SSO 配置，删除旧全局 client 配置 |
| `api/controllers/web/__init__.py` | 注册 `aip_sso` Web 路由，沿用前次已有挂点 |
| `api/controllers/web/aip_sso.py` | status、login、callback、exchange 的薄 HTTP transport，事务 Cookie、错误转换和 no-store |
| `api/extensions/ext_application_services.py` | 装配 AIP service 及基础设施，并注入 Passport 和发布应用认证 gateway |
| `api/services/web_passport_service.py` | 在现有 Passport 签发流程委派受管应用处理 |
| `api/services/web_passport_gateways.py` | 删除旧全局 `is_aip_sso_enabled` 判断 |
| `api/services/web_authentication_adapters.py` | 在现有发布应用会话认证入口调用 AIP Passport 校验 |
| `api/controllers/web/wraps.py` | 校验请求发布码与 Passport 绑定，再执行 AIP Passport 检查 |
| `web/app/(shareLayout)/webapp-signin/page.tsx` | 调用 AIP 独立 hook 并使用现有等待、错误组件 |
| `web/service/webapp-auth.ts` | 获取当前应用的 AIP 本地登录 Token，退出时清理当前应用 Token |
| `api/.importlinter` | 声明 AIP service 导入边界 |
| `docker/.gitignore` | 忽略 `.env.aip-sso.local` 私有配置 |
| `.dockerignore` | 排除本地环境配置、虚拟环境、运行数据和索引，限制源码构建上下文 |

`api/services/system_feature_service.py` 的 Enterprise 开关继续由现有功能判断管理。

## 复用能力

| 文件 | 能力 |
| --- | --- |
| `web/Dockerfile` | 原生 Web 构建结构和 4096 MiB Node 构建堆配置的来源 |
| `api/controllers/web/passport.py` | Passport API 入口和既有错误契约 |
| `api/repositories/web_passport_repository.py` | 发布 App、Site、tenant 解析 |
| `api/services/app_scoped_end_user_service.py` | 按租户、App 和外部用户标识解析 EndUser |
| `api/libs/passport.py` | 现有 JWT 签发与验证 |
| `api/core/helper/ssrf_proxy.py` | 现有 SSRF 代理出站请求 |
| `web/service/webapp-address.ts` | 发布页面地址和应用作用域解析 |
| `web/app/(shareLayout)/webapp-signin/login-redirect.ts` | 现有登录回跳解析 |

## 部署与升级范围

本地 API 基础镜像为 `langgenius/dify-api:1.20.0`。部署 overlay 复制专属包、薄控制器、Passport service 和 gateway、发布应用认证 adapter、wraps。装配、配置及路由注册使用脚本局部补丁。升级时逐一比较这些文件与目标镜像。

`patch_runtime.py` 的每个锚点要求恰好出现一次。脚本可对从镜像提取的文件副本运行，核对装配、配置、路由三处结果。源码与运行镜像之间存在其他任务的版本差异，因此装配文件的部署补丁保留镜像原有内容。

Web 源码通过 `aip-sso/web.Dockerfile` 构建。该文件沿用原生 `web/Dockerfile` 的 Node 工作区安装、4096 MiB 构建堆和生产运行结构，在 builder 阶段只复制 `web` 源码，并由同目录的 `web.Dockerfile.dockerignore` 限制构建上下文。原生 `web/Dockerfile` 保持不变，部署使用 `aip-sso/compose.override.yaml` 指定的自定义 Web 镜像。

私有配置使用 `docker/.env.aip-sso.local`。Redis key 前缀为 `aip:sso:state:`、`aip:sso:ticket:` 和 `aip:sso:session:`。state 为 300 秒，票据为 60 秒，session 使用 AIP Token 返回的有效期。事务 Cookie 名为 `aip_sso_transaction`，有效期 300 秒、HttpOnly、SameSite=Lax、`Path=/api/aip/sso`，HTTPS 请求设置 Secure。

回跳形式为 `/webapp-signin?redirect_url=<原回跳路径>#aip_ticket=<票据>`。`POST /api/aip/sso/exchange` 接受 JSON `{ticket, app_code, redirect_url}`，要求同一事务 Cookie。成功返回 `{access_token, passport}`，同时删除 Cookie。凭证交付响应使用 `Cache-Control: no-store`。

## 权限生效时点

| 变更 | 校验位置与生效时点 |
| --- | --- |
| 未授权用户、停用用户、用户撤权 | 授权和 userInfo 拒绝，新建或续期 Passport 时生效。已有 Passport 按 `exp` 过期 |
| Agent 停用、取消纳管、上游失效 | AIP discovery 拒绝，下一次发布应用请求可生效 |
| App、Agent 或 client 绑定变化 | callback、Passport 新建续期及消息请求均拒绝旧绑定 |
| 无有效登录或使用匿名 Passport | 受管应用认证入口拒绝 |
| 从未纳管的应用 | 继续原有应用认证路径 |

上述 Agent 状态校验依赖 AIP discovery 对已有绑定返回拒绝。取消纳管保留 OAuth 绑定，Dify 来源 Agent 受现有删除限制，上游删除先处理 Dify 再清理绑定。

## 调用约束

登录入口接受已发布应用的 `app_code` 和指向同一发布码的站内回跳路径。AIP discovery 必须返回与 App、发布码和回调地址一致的 client 绑定。未纳管响应允许绑定字段显式为 null。回调要求与 state 匹配的浏览器事务 Cookie、有效且未消费的 state、有效授权码及匹配 Agent 的 userInfo。

成功回调后，Redis 保存上游会话，EndUser 归属当前 tenant 与 App。票据兑换要求同一浏览器、相同 App 和原回跳路径，成功后本地登录 Token 和 Passport 绑定同一用户、App、Agent 与 client。错误浏览器的回调或兑换均在消费前拒绝。消费成功的 state 和票据保持失效。Passport 新建续期必须通过当前 AIP userInfo，消息请求必须通过当前 App 与 Agent 绑定校验。

定向 service 测试验证上述流程及拒绝分支，镜像副本补丁检查验证装配锚点。HTTP、签名、数据库及浏览器行为由真实联调记录证明。

## 验证记录入口

`api/tests/unit_tests/services/test_aip_sso_service.py` 测试实际 SSO service，外部 gateway 使用内存实现。测试覆盖首次登录、重复身份、多应用隔离、state 单次消费、浏览器 Cookie 缺失及错误、票据浏览器/App/回跳绑定与重放、绑定变化、匿名阻断及续期撤权。`api/tests/unit_tests/services/test_web_passport_service.py` 验证现有 Passport 委派及原有应用行为。`api/tests/unit_tests/services/test_aip_sso_adapters.py` 验证 AIP 未纳管响应的真实 schema。

2026-11-30 定向执行 service 和 Passport 两份测试共 29 项通过，其中包括本轮新增的 6 项浏览器及票据绑定检查。测试依赖隔离执行时存在 `pytest-env` 缺失导致的配置警告。真实 HTTP、JWT、数据库、浏览器回跳和发消息的结果由 [AIP SSO 验收](aip-sso-validation.md) 记录。

## 历史提交

| 提交 | 历史内容 |
| --- | --- |
| `d0c6fe1d5b` | 初始 AIP 登录与 Passport |
| `16781e2536` | 初始配置说明 |
| `708bd78674` | 发布应用会话校验 |
| `128ea071f9` | 发布页匿名入口拦截 |
| `b6bec6a0c0` | 直达入口与 Agent 映射说明 |

本轮将全局 client 迁移为按应用 discovery，并完成独立目录组织。最新提交以 `git log --oneline -- api/services/aip_sso web/service/aip-sso docker/aip-sso` 为准。
