# AIP SSO 的 Dify 改动记录

本记录用于查找 AIP SSO 对 Dify 的改动，辅助后续升级、排查和目录整理。

记录日期为 2026-11-30，时区为 Asia/Shanghai。源码基准为 `b6bec6a0c0`。配置方式见 [AIP SSO 配置](aip-sso.md)。

测试步骤和实际结果见 [AIP SSO 验收](aip-sso-validation.md)。2026-11-30 的定向测试共 22 项通过，Passport 请求校验与回跳契约存在问题，完整闭环仍待验证。

## 已有提交

| 提交 | 内容 |
| --- | --- |
| `d0c6fe1d5b` | 接入 AIP 登录与 Dify Passport |
| `16781e2536` | 补充 Dify SSO 配置说明 |
| `708bd78674` | 完善发布应用登录会话校验 |
| `128ea071f9` | 拦截发布应用匿名直达入口 |
| `b6bec6a0c0` | 补充直达入口与 Agent 映射说明 |

这组提交涉及以下 8 个文件。清单依据 `git diff --name-status d0c6fe1d5b^..b6bec6a0c0` 核对。

## 已改文件与职责

| 文件 | 改动 | SSO 职责 |
| --- | --- | --- |
| [api/configs/feature/__init__.py](../api/configs/feature/__init__.py) | 修改 | 定义 `AIP_SSO_ENABLED`、`AIP_IAM_BASE_URL`、`AIP_CLIENT_ID`、`AIP_CLIENT_SECRET` 和 `AIP_REDIRECT_URI`。 |
| [api/controllers/web/__init__.py](../api/controllers/web/__init__.py) | 修改 | 在 Web API 控制器加载流程中注册 `aip_sso`。 |
| [api/controllers/web/aip_sso.py](../api/controllers/web/aip_sso.py) | 新增 | 实现登录、回调、PKCE、state、发布应用检查、AIP Token 交换、userInfo 校验、EndUser 关联和回跳。 |
| [api/services/web_passport_gateways.py](../api/services/web_passport_gateways.py) | 修改 | 增加 `is_aip_sso_enabled()`，判断 AIP 配置是否启用且完整。 |
| [api/services/web_passport_service.py](../api/services/web_passport_service.py) | 修改 | 识别 `auth_type="aip"` 的登录 Token，签发 AIP Passport，并在 AIP 启用时要求登录。 |
| [api/tests/unit_tests/services/test_web_passport_service.py](../api/tests/unit_tests/services/test_web_passport_service.py) | 修改 | 覆盖 Passport 服务中的 AIP Token 兑换与登录要求。 |
| [web/app/(shareLayout)/webapp-signin/page.tsx](../web/app/(shareLayout)/webapp-signin/page.tsx) | 修改 | 使用 `NEXT_PUBLIC_AIP_SSO_ENABLED` 控制 AIP 登录跳转，接收回调凭证，复用现有方法保存凭证并返回发布页。 |
| [docs/aip-sso.md](aip-sso.md) | 新增 | 记录环境变量、回调白名单和全局 client 的适用范围。 |

## 现有登录链路

1. 用户在 AIP 管理端 Agent 列表点击“运行”，AIP 检查准入后返回 Dify 发布页地址。
2. 浏览器打开 Dify 发布页。Dify 通过现有登录与 Passport 流程将用户引导到 `/webapp-signin`。
3. 登录页携带 `app_code` 和 `redirect_url` 跳到 `/api/aip/sso/login`。
4. Dify 检查发布应用，生成 PKCE 和有效期为 5 分钟的签名 state，跳到 AIP `/agent/oauth2/authorize`。
5. AIP 授权后回调 `/api/aip/sso/callback`。Dify 验证 state，再次检查发布应用，并调用 AIP Token 和 userInfo 接口。
6. Dify 校验 userInfo 中的 `userId` 和 `clientId`，按租户、Dify 应用和 `aip:{userId}` 查找或创建 EndUser。
7. Dify 签发 `webapp_login_token`，经 `WebPassportService.issue()` 获取 Passport。
8. 回调返回 `/webapp-signin`，通过 `aip_access_token` 和 `aip_passport` 查询参数传递 Dify 凭证。登录页保存凭证后回到发布页。

直接访问 Dify 发布页也会进入其登录与 Passport 流程。上述链路来自源码追踪，浏览器端到端联调仍待完成。

## 复用的 Dify 接入点

以下文件提供现有能力，位于上述 SSO 提交范围之外。

| 文件 | 当前依赖 |
| --- | --- |
| [api/controllers/web/passport.py](../api/controllers/web/passport.py) | 发布应用的 Passport API 入口。 |
| [api/repositories/web_passport_repository.py](../api/repositories/web_passport_repository.py) | 发布状态检查，以及租户和应用作用域内的 EndUser 解析。 |
| [api/services/app_scoped_end_user_service.py](../api/services/app_scoped_end_user_service.py) | 根据外部用户标识查找或创建 EndUser。 |
| [api/extensions/ext_application_services.py](../api/extensions/ext_application_services.py) | 装配 Passport 与 EndUser 服务，通过 `application_services()` 提供访问。 |
| [api/libs/passport.py](../api/libs/passport.py) | Token 签名与验证。 |
| [api/controllers/web/wraps.py](../api/controllers/web/wraps.py) | 发布应用 API 请求的 Passport 校验。 |
| [api/services/system_feature_service.py](../api/services/system_feature_service.py) | Enterprise WebApp Auth 能力判断。 |
| [web/service/webapp-auth.ts](../web/service/webapp-auth.ts) | 浏览器凭证存储和 Passport 请求。 |
| [web/app/(shareLayout)/webapp-signin/login-redirect.ts](../web/app/(shareLayout)/webapp-signin/login-redirect.ts) | 登录回跳地址解析。 |
| [web/app/(shareLayout)/components/splash.tsx](../web/app/(shareLayout)/components/splash.tsx) | 发布应用初始化与登录引导。 |

## 独立目录的分析结论

建议的目录组织为 `api/services/aip_sso/` 和 `web/features/aip-sso/`，分别适配 Python API 与 TypeScript Web。该建议处于分析阶段，当前实现仍位于“已改文件与职责”表中的路径。

| 可集中到专属目录的逻辑 | 需要保留的 Dify 接入点 |
| --- | --- |
| OAuth、PKCE、state、AIP Token 与 userInfo 调用、身份关联编排。 | Web 路由注册，以及薄路由入口。 |
| AIP 配置完整性和应用准入策略。 | `dify_config` 配置定义与 Passport 签发调用。 |
| AIP Passport 专属处理。 | Passport 签发服务与发布应用 API 请求校验。 |
| 前端 AIP 跳转、回调凭证处理。 | `/webapp-signin` 页面对专属组件或函数的调用。 |

目录集中方案继续调用现有 EndUser、Passport、数据库和凭证存储能力。若专属服务需要依赖注入，装配位置为 `ext_application_services.py`。具体函数边界和迁移文件范围需在实施时确定。

AIP 侧可以承接身份、Agent 映射和授权判断。Dify 侧仍承担发布应用识别、用户会话建立以及 Passport 准入。源码检查范围内尚未发现可直接承接这整段流程的认证插件接口。

## 已知限制与待验证问题

| 项目 | 当前源码表现与验证状态 |
| --- | --- |
| 社区版 Passport 接受路径 | `_exchange_aip_token()` 签发 `token_source="webapp"`。`wraps.py` 中 `_validate_webapp_token()` 在 Enterprise WebApp Auth 未启用或应用为公开模式时拒绝该来源。`is_webapp_auth_enabled()` 仅在 Enterprise 版返回启用。2026-11-30 执行原校验函数已复现 `Unauthorized`，部署后的真实请求待验证。 |
| 回跳处理 | 后端 `_safe_redirect()` 接受本地相对路径，拒绝同源绝对地址。前端回跳解析允许同源绝对地址，保存回调凭证时又使用无 base 的 `new URL(loginRedirect.target.href)`。需对相对和同源绝对地址分别联调。 |
| 多 Agent 映射 | 使用一个全局 AIP OAuth client，回调校验 `userId` 与 `clientId`。具体 Dify `app_code` 与 AIP `agentId` 的对应校验仍待实现。 |
| 直接访问范围 | AIP 配置启用且完整时，`WebPassportService.issue()` 对全部 WebApp 要求 AIP 登录。当前判断缺少按应用区分是否受 AIP 纳管的条件。 |
| 撤权生效时点 | 当前 Dify Passport 签发和请求路径依靠本地凭证，没有在每次请求或兑换 Passport 时回查 AIP。已签发凭证按 `exp` 过期。签发的新 Passport 沿用登录 Token 的有效期。 |
| 真实闭环 | 首次登录、重复登录、多用户与多 Agent 隔离、直接访问、撤权及发消息仍需要浏览器端到端验证。现有 Passport 单元测试的覆盖范围见“已改文件与职责”。 |

## 本次文档记录

本次新增 `docs/aip-sso-changes.md`，并在 `docs/aip-sso.md` 添加本文入口。文档核对包括源码路径、基准提交文件清单和 Markdown 相对链接。后续实现、迁移或修复 SSO 时，可沿用本记录补充提交与文件职责。
