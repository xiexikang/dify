# AIP 工作台 SSO 验收

更新于 2026-11-30。部署方式见 [配置文档](aip-sso.md)，源码挂点见 [改动清单](aip-sso-changes.md)。

## 验收对象

| 项目 | 当前联调对象 |
| --- | --- |
| 工作台 | `http://10.30.1.53:2224` |
| iam-auth | `http://localhost:9090/auth` |
| 容器访问 iam-auth | `http://host.docker.internal:9090/auth` |
| AIP Agent | `23`，`agent-11-30` |
| Dify Agent UUID | `01a22a23-c208-7abd-8f6d-57b278c03624` |
| Dify backing App | `2b16972f-d7f7-4e84-b91c-090a94000521` |
| Site code | `RezTz37lTNSnaRU2` |
| 发布页面 | `http://localhost/agent/RezTz37lTNSnaRU2` |
| OAuth callback | `http://localhost/api/aip/sso/callback` |

用户 715 是前期入口和安全边界检查的合法身份。最终完整 OAuth、Passport 和消息验收使用用户 574。多用户隔离使用正常 API 创建的临时用户 1004，验收完成后已删除临时用户和授权。

## 流程验收

1. 工作台调用 `POST /auth/work/enter-user-agent`，请求体为 `{"id":23}`。
2. AIP 核验用户、Agent 使用授权、Agent 启停与纳管状态，并读取 Dify 发布映射。
3. 入口返回 `/api/aip/sso/login?app_code=RezTz37lTNSnaRU2&redirect_url=/agent/RezTz37lTNSnaRU2`。
4. Dify 从 AIP discovery 获取该应用已有的 Agent OAuth client，生成一次性 state、PKCE verifier 和 HttpOnly 事务 Cookie。
5. AIP 复用工作台登录态完成授权码流程，Dify 回调并校验浏览器 Cookie、state、授权码、userInfo、App、Agent 和 client。
6. Dify 以 `external_user_id=aip:{userId}` 在 tenant 和 App 作用域查找或创建 EndUser。
7. Dify 只向前端返回 60 秒一次性票据。前端在同一浏览器提交票据、发布码和原回跳路径，通过 `/api/aip/sso/exchange` 取得按应用隔离的本地 Token 和 Passport。
8. 前端清理 fragment 后进入发布对话页。首次和重复登录均复用同一 EndUser。

## 自动化结果

### AIP 后端

2026-11-30 定向 Maven test lifecycle 通过 60 项。

```powershell
& 'G:\www-dabai\IAM\cclawd-auth\apache-maven-3.9.6\bin\mvn.cmd' -o -pl iam-auth,iam-console -am '-Dtest=AgentOAuthPkiProxyTest,DifyAgentManagementConfigTest,AgentServiceDifyEntryTest' '-Dsurefire.failIfNoSpecifiedTests=false' '-DskipTests=false' test
```

iam-auth 已以新代码运行，监听 9090。工作台入口、逐应用 discovery、用户和 Agent 状态、授权、停用、取消纳管及恢复检查均已连接真实服务与数据库执行。

### Dify service 与 Passport

`api/services/aip_sso` 的 service、adapter 和 Passport 定向测试通过 29 项，覆盖成功登录、未纳管显式 null 契约、浏览器 Cookie、跨浏览器请求、票据与回调重放、App 与回跳路径绑定、EndUser 复用和 Passport 重建。

最终 API 运行镜像还使用真实 `ClientResponse` schema 验证了三种 discovery 输入：

- 未纳管且绑定字段显式为 null。
- 已纳管且完整绑定匹配。
- 已纳管但绑定缺失或被拒绝。

Ruff、Python 编译和 `git diff --check` 通过。

### 工作台前端

工作台 `pnpm build:dist` 通过。首页和 Agent 广场均调用工作台进入接口。Dify 返回 URL 时跳转 SSO，否则继续使用原生聊天页。完整类型检查有 5 项既有错误，位于本次未修改的文件。

## 真实 OAuth 与用户关联

用户 574 的完整流程已通过：

- 工作台可见 Agent 23。
- Dify login 返回 302 到 AIP Agent OAuth authorize。
- AIP 授权、换码和 userInfo 校验通过。
- Dify callback 返回一次性票据，URL 中没有 AIP access token 或 Passport。
- 同浏览器票据交换成功，生成的 Passport 包含正确的 AIP user、EndUser、App 和 Agent。
- Passport 续期成功，上述绑定保持不变。
- 新会话再次登录用户 574，继续使用同一 EndUser `4a233695-3c70-4921-b178-c265677cf262`。

多用户隔离使用临时用户 1004 完成。其 EndUser 为不同的 `de05a2a1-c70d-4830-980d-0aeb7fa7fa70`，与用户 574 的会话重叠数为 0。临时用户再次登录复用其自身 EndUser，临时授权和用户随后删除。

## 安全边界

以下请求均被 Dify 拒绝，且没有建立新会话：

| 场景 | 实际结果 |
| --- | --- |
| 匿名申请 Passport | 401 `web_sso_auth_required` |
| 缺少发起浏览器 Cookie 的 callback | 401 |
| 缺少发起浏览器 Cookie 的票据交换 | 401 |
| 错误 state | 401 |
| 重放 callback | 401 |
| 重放票据 | 401 |
| 改写 ticket 的 App | 401 |
| 改写 ticket 的回跳路径 | 401 |
| 使用应用 A 的 Passport 访问应用 B | 401 |
| 使用应用 A 的 login token 访问应用 B | 401 |
| 外部或错误回跳地址 | 400 |

无登录态直接打开受管发布页，最终进入 `http://10.30.1.53:2224/agent/login?context=...`，页面标题为“智能体登录”，显示账号和密码输入框。匿名 `/api/passport` 请求返回 401，不能沿用匿名会话。

## Agent 与用户状态

每项状态变更均先保存原值，验证后恢复，并再次确认工作台入口成功。

| 场景 | 入口或 Passport 重建 | 已签发 Passport 的消息请求 |
| --- | --- | --- |
| 用户停用 | 工作台返回 `8006`，Passport 重建返回 401 | 按现有 Passport TTL 保留 |
| 用户撤销直接授权 | 工作台返回 `74016`，Passport 重建返回 401 | 按现有 Passport TTL 保留 |
| Agent 停用 | 工作台、Passport 重建均返回 401 | 下一次消息请求返回 401 |
| Agent 取消纳管 | 工作台、Passport 重建均返回 401 | 下一次消息请求返回 401 |
| 上游取消发布 | 工作台、Passport 重建均返回 401 | 下一次消息请求返回 401 |
| 恢复状态 | 工作台、Passport 重建成功 | 恢复后可继续使用 |

用户撤权对已签发 Passport 的生效上限为其 `exp`，并受上游 Token 有效期约束。Agent 停用、取消纳管和上游失效会在下一次发布应用请求时重新 discovery，因此可以提前结束旧 Passport 的继续使用。

## 真实消息

真实浏览器已使用用户 574 的持久登录态完成工作台首页卡片点击，同窗口经过 AIP OAuth 和 Dify 回调后进入 `http://localhost/agent/RezTz37lTNSnaRU2`。页面标题为 `agent-11-30 - Dify`，聊天输入框和发送按钮正常显示。

浏览器随后直接打开发布页并发送“请只回复‘浏览器SSO联调成功’。”。页面真实请求 `/api/chat-messages`，收到 `agent_thought`、`agent_message`、`message` 和 `message_end`，最终回复为“浏览器SSO联调成功”，没有流式错误。该次会话为 `5042c16d-42ee-4781-b30c-536dd6896f0c`，消息为 `ff448c09-4673-429a-b562-8995a3ec80f3`，数据库归属用户 574 的 EndUser `4a233695-3c70-4921-b178-c265677cf262`。

自动化 HTTP 联调第一次冷启动还遇到过 Agent Backend `create_run_sync` 的 30 秒传输超时，执行完成后端已接受请求，但 API 已先返回超时。随后重新申请 Passport 并发送测试问题成功。该超时发生在 Agent Backend 建 run 的传输层，与 SSO、Passport 或授权准入无关。

成功消息的会话为 `db4880cc-e7fb-4c96-8e08-bffbafe8fa39`，消息为 `67c76dec-d623-4e9b-a470-52afffd0131a`。该超时发生在 Agent Backend 建 run 的传输层，与 SSO、Passport 或授权准入无关。

本次不改造模型、知识库、API 工具和 MCP 的运行时资源授权。资源执行入口及逐次审计留给后续阶段。

## 部署记录

API 镜像基于 `langgenius/dify-api:1.20.0`，通过 `docker/aip-sso/Dockerfile` 和 `patch_runtime.py` 构建。部署后的 `docker-api-1` 健康检查返回 200，真实 discovery、OAuth、userinfo、Passport 和消息请求均已通过该容器执行。

本机 iam-auth 位于 Docker 私网，Dify 的出站 discovery 经现有 `ssrf_proxy`。运行配置在既有 `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` 中保留原值并追加 `host.docker.internal`，随后仅重建 `ssrf_proxy`。生产部署必须使用实际可访问主机，并保持现有代理端口规则。

Web 通过 `docker/aip-sso/web.Dockerfile` 从源码构建。该构建复用 Node 工作区依赖，仅复制 `web` 源码，`web.Dockerfile.dockerignore` 将上下文收窄到构建所需文件。原生 `web/Dockerfile` 保持不动。最终 `docker-web-1` 使用本地镜像 `aip/dify-web:sso-local` 运行，`/webapp-signin` 和 Agent 发布页均返回 200，Next 日志显示服务已就绪。

最终镜像按仓库 lint 规则修正 public transport 和 query 定义后重新构建并部署。清除 Dify 本地凭证后再次从工作台点击 Agent，完整走 SSO，并发送“请只回复‘最终部署验证成功’。”。会话 `b16fb5ea-38aa-4435-8289-9128d0573c4e` 和消息 `5842cb42-dbd5-4885-a4d7-c6359e8ce1ae` 完整结束，最终回复为“最终部署验证成功”。

## 手工回归

1. 登录 iam-auth 工作台，从首页和 Agent 广场分别打开已授权 Agent。
2. 确认经过 AIP 登录和 Dify 回调后进入对应 `/agent/{site_code}`。
3. 发送问题并确认流式回复完成。
4. 重新登录同一用户，确认 EndUser 不变。
5. 使用第二个合法用户，确认 EndUser、会话和消息均隔离。
6. 清理该应用浏览器凭证，直接打开发布页，确认进入 AIP 登录。
7. 每次状态负向测试后恢复原值，并确认正常准入。

临时联调脚本和 Token 仅保存在本机私有临时目录，未写入仓库或文档。
