# 部署 AIP SSO

本文用于部署社区版 Dify 的 AIP 登录、用户关联和 Agent 准入。源码接入点见 [Dify 改动记录](aip-sso-changes.md)，实际联调结果见 [AIP SSO 验收](aip-sso-validation.md)。

## 配置 AIP

1. 在 AIP 配置 Dify 的服务地址及发布页面地址。
2. 将 Dify Agent 纳管到 AIP，确认 Agent 已启用、上游已发布。
3. 给用户或用户所属组织分配 Agent 使用权限。
4. 在 iam-auth 配置 `config.agent-oauth.dify-service-secret` 或环境变量 `AIP_DIFY_SERVICE_SECRET`，并为 Dify 设置相同的 `AIP_SSO_SERVICE_SECRET`。
5. 在 iam-auth 工作台打开 Agent。工作台入口返回经过准入检查的 Dify SSO 登录地址，并带上对应发布页回跳路径。

AIP 的 `/agent/oauth2/dify-client` 根据 Dify roster Agent UUID、发布 App UUID、发布码和回调地址查找现有 OAuth client，并核验该 Agent 的回调白名单。每个 Dify App 使用独立 client。

## 配置 Dify

将 `docker/aip-sso/sso.env.example` 复制到 `docker/.env.aip-sso.local`，填入本地环境配置。该文件已加入 Git 忽略规则。

```dotenv
AIP_SSO_ENABLED=true
AIP_IAM_BASE_URL=http://host.docker.internal:9090/auth
AIP_AUTHORIZE_URL=http://localhost:9090/auth/agent/oauth2/authorize
AIP_SSO_SERVICE_SECRET=<与 iam-auth 一致的服务密钥>
AIP_REDIRECT_URI=http://localhost/api/aip/sso/callback
```

`AIP_IAM_BASE_URL` 由 Dify API 容器访问。`AIP_AUTHORIZE_URL` 由用户浏览器访问。生产环境将以上地址替换成对应 HTTPS 地址。

`AIP_REDIRECT_URI` 必须与 AIP 配置的回调地址一致，路径为 `/api/aip/sso/callback`。前端通过后端 status 接口识别应用，Web 构建使用现有公共 API 地址配置。

如果 iam-auth 位于私有网络，在 `docker/.env` 的 `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` 中追加其确切主机，并保留已有白名单。本地配置使用 `host.docker.internal`。Dify 的 discovery、Token 和 userInfo 请求都经过现有 `ssrf_proxy`。目的端口还须符合现有代理端口规则。

修改后重建 SSRF 代理容器。

```powershell
docker compose -f docker-compose.yaml -f docker-compose.windows.yaml up -d --no-deps ssrf_proxy
```

## 构建并启动

在 `docker` 目录执行，沿用当前实例使用的 Windows Compose 覆盖文件。

```powershell
docker compose -f docker-compose.yaml -f docker-compose.windows.yaml -f aip-sso/compose.override.yaml build api web
docker compose -f docker-compose.yaml -f docker-compose.windows.yaml -f aip-sso/compose.override.yaml up -d --no-deps api web
```

API 镜像默认基于 `langgenius/dify-api:1.20.0`。`docker/aip-sso/Dockerfile` 复制 AIP 独立实现及已核对的薄钩子文件，然后执行 `patch_runtime.py`，将配置、路由和服务装配挂到运行镜像。补丁脚本要求每个原文锚点恰好出现一次，锚点变化会使构建失败。

通过 `AIP_DIFY_API_BASE_IMAGE` 指定兼容的 API 基础镜像。通过 `AIP_DIFY_API_IMAGE` 和 `AIP_DIFY_WEB_IMAGE` 指定输出镜像名。升级基础镜像时，先比较薄钩子文件和装配锚点，再运行验收。

Web 使用仓库根目录作为构建上下文，通过 `docker/aip-sso/web.Dockerfile` 从源码构建。该文件复用原生 Web 构建的 Node 工作区依赖、4096 MiB 堆和生产运行结构，只复制 `web` 源码。同目录的 `web.Dockerfile.dockerignore` 进一步把构建上下文收窄到工作区清单、共享包和 Web 源码。

部署后检查容器。

```powershell
docker compose -f docker-compose.yaml -f docker-compose.windows.yaml -f aip-sso/compose.override.yaml ps api web
```

## 验证入口

1. 登录 iam-auth 工作台，打开已授权 Agent。
2. 确认浏览器经 AIP 授权回到 Dify 发布页面。
3. 发送一条消息，确认消息请求通过 Passport 校验。
4. 再次登录同一 Agent，核对 EndUser 继续使用相同记录。
5. 清理该应用浏览器凭证，直接打开 Dify 发布地址，确认进入相同 AIP 登录流程。
6. 使用未授权用户访问，并验证停用用户、停用 Agent、取消纳管和上游失效等拒绝场景。

详细步骤及本地完成情况以 [AIP SSO 验收](aip-sso-validation.md) 为准。

## 会话与撤权

OAuth state 在 Redis 保存 300 秒，登录入口同时设置 `aip_sso_transaction` 事务 Cookie。Cookie 使用 HttpOnly、SameSite=Lax、`Path=/api/aip/sso`，HTTPS 请求使用 Secure。回调必须携带与 state 相符的 Cookie，校验通过后才消费 state。

回调通过 URL fragment 交付 `aip_ticket`，有效期为 60 秒。前端携带同一 Cookie 向 `/api/aip/sso/exchange` POST `{ticket, app_code, redirect_url}`。后端验证浏览器、应用和原回跳路径后单次消费票据，返回 `{access_token, passport}` 并删除 Cookie。前端按应用保存凭证、清理 fragment 后进入发布页。PKCE verifier、AIP access token 和 client secret 由后端处理。

Dify 按租户、发布 App 和 `aip:{AIP userId}` 复用 EndUser。浏览器凭证也按应用作用域存储。

新建或续期 Passport 时，Dify 调用 AIP userInfo，重新检查用户状态和授权。已签发 Passport 使用现有 `ACCESS_TOKEN_EXPIRE_MINUTES`，且有效期受上游会话剩余有效期限制。用户停用或撤权对已有 Passport 的生效上限为该 Passport 的 `exp`。

消息请求会重新 discovery Agent 绑定，停用 Agent、取消纳管和上游失效可以在下一次请求被拒绝。该流程依赖 AIP 对已有绑定保留拒绝状态。AIP 对 Dify 来源 Agent 限制直接删除，取消纳管保留 OAuth 绑定，上游删除流程先删除 Dify Agent，再删除绑定。

SSO 关闭或应用从未被 AIP 纳管时，Dify 继续执行该应用原有认证流程。启用 SSO 后，AIP discovery 失败会返回认证错误。Enterprise WebApp Auth 沿用现有分支。
