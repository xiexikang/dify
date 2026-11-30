# AIP SSO 验收步骤与本地结果

本文用于验证用户从 AIP 管理端 Agent 列表进入 Dify 发布页，完成 AIP 登录、用户关联、Agent 准入和发消息。执行日期为 2026-11-30，时区为 Asia/Shanghai，源码基准为 `ca84998a18`。

配置见 [AIP SSO 配置](aip-sso.md)，源码改动见 [Dify 改动记录](aip-sso-changes.md)。

## 本轮实际结果

本轮验收结论为未通过。完整浏览器登录与发消息仍待执行。

| 检查 | 实际结果 | 判定 |
| --- | --- | --- |
| AIP 前端 `http://localhost:1110` | HTTP 200。 | 可访问 |
| AIP 管理后端 `http://localhost:9999/api` | 最初连接被拒，复查返回 HTTP 200。只确认服务可达。 | 已恢复可达 |
| AIP 认证服务 9090 | `/auth/agent/oauth2/authorize` 可达，无参数探测返回业务错误。 | OAuth 成功流程待验证 |
| Dify 部署 | API 和 Web 使用 `langgenius/dify-api:1.20.0`、`langgenius/dify-web:1.20.0` 镜像。API 仅挂载 storage，Web 无源码挂载。API 内缺少 `controllers/web/aip_sso.py`。 | 当前服务未加载本次实现 |
| SSO 配置 | API 的五项 `AIP_*` 配置及 Web 的 `NEXT_PUBLIC_AIP_SSO_ENABLED` 均未设置。 | 配置缺失 |
| Dify SSO 登录地址 | `/api/aip/sso/login?app_code=jcboNswKVWmbgHAr&redirect_url=%2Fchat%2FjcboNswKVWmbgHAr` 返回 HTTP 404。 | 失败 |
| 匿名 Passport | 无登录凭证，携带 `X-App-Code: jcboNswKVWmbgHAr` 调用 `GET /api/passport`，返回 HTTP 200 且包含 `access_token`。 | 当前服务仍允许匿名签发 |
| 当前源码定向测试 | `test_web_passport_service.py` 与 `test_web_passport_gateways.py` 共 22 项通过。 | 通过，范围见下文 |
| 当前源码 Passport 请求校验 | `_validate_webapp_token({"auth_type": "aip", "token_source": "webapp"}, False, False)` 抛出 `Unauthorized`，消息为 `webapp token expired.`。 | 已复现函数冲突 |
| 当前源码回跳校验 | `_safe_redirect("http://localhost/chat/jcboNswKVWmbgHAr")` 抛出 `ValueError`。相对路径 `/chat/jcboNswKVWmbgHAr` 被接受。前端解析允许同源绝对地址。 | 前后端回跳契约存在冲突 |
| 前端相对路径回跳表达式 | 在 Node 中执行当前回调所用表达式 `new URL('/chat/jcboNswKVWmbgHAr')`，抛出 `TypeError`。 | 已复现表达式错误，页面流程待验证 |
| 浏览器操作 | Chrome 窗口选择报归属错误，内置浏览器页面连接超时。 | 本轮未完成页面操作 |
| 首登、复登、身份隔离、撤权与发消息 | 当前部署和源码问题阻塞完整链路。 | 待执行 |

匿名 Passport 的结果对应当前运行镜像。源码测试对应工作区实现，两者应按各自验证对象解读。

### 定向测试的执行范围

本机缺少 API 虚拟环境，本轮使用 API 容器已有 Python 和依赖。在容器临时目录中装载当前工作区的 Passport service、gateway 和 entities，执行上述两个现有测试文件。测试沿用原有测试替身，隔离了全仓 `conftest`。最近一次输出为 `22 passed, 1 warning in 0.12s`，退出码为 0。

函数冲突通过 AST 提取当前源码的原函数并执行复现。该检查覆盖函数行为，部署后的 HTTP 行为需要继续验证。

具备本地 API 开发依赖后，在 Dify 根目录按仓库约定重跑定向测试。

```powershell
uv run --project api pytest api/tests/unit_tests/services/test_web_passport_service.py api/tests/unit_tests/services/test_web_passport_gateways.py -q
```

该标准本机命令待开发依赖安装后执行。完整后端集成测试遵循仓库 CI 流程。

## 验收准备

1. 确认 API 和 Web 部署包含 SSO 提交。API 容器应具有 `controllers/web/aip_sso.py`，Web 构建时应设置 `NEXT_PUBLIC_AIP_SSO_ENABLED=true`。
2. 按配置文档设置 API 的 `AIP_SSO_ENABLED`、`AIP_IAM_BASE_URL`、`AIP_CLIENT_ID`、`AIP_CLIENT_SECRET` 和 `AIP_REDIRECT_URI`。直连本地认证服务时，核对根地址是否包含 `/auth`。容器内的 AIP 地址需能从容器访问。
3. 在 AIP OAuth client 中登记完全一致的回调白名单。记录对应 AIP Agent ID、client ID、Dify Agent UUID、App UUID、Site code 和发布 URL。凭据保存在现有安全配置中。
4. 准备一个有权使用目标 Agent 的测试用户，以及一个无权使用目标 Agent 的测试用户。涉及停用、撤权、取消纳管和上游失效的用例使用可恢复的测试对象，并记录原状态。
5. 确认目标应用已发布且可运行，模型配置可用。数据库中的 `enable_site=true` 和 `status=normal` 仍需结合发布快照及真实消息请求确认。
6. 修复本轮发现的 Passport 校验冲突与回跳处理问题后，依次执行以下用例。每次记录用户、Agent、时间、可观察结果和服务错误码。日志及截图中的 token、code、state 和 secret 应脱敏。

### 已核对的 Dify 映射

以下映射通过本地 PostgreSQL 只读查询确认。AIP Agent 与 OAuth client 的对应关系仍待核对。

| Dify 名称 | Dify Agent UUID | `backing_app_id` / App UUID | Site code |
| --- | --- | --- | --- |
| 测试Agent111 | `01a20c25-ed04-74df-b668-cb1bcff4993f` | `b97eb956-c2b4-4608-bce8-e68b64a265d8` | `jcboNswKVWmbgHAr` |
| 联调测试Agent-20261126-1424 | `01a21687-c3bd-784e-bc3c-4150b90bb4c6` | `ee8f487d-17dc-4549-99b9-79a534f29d93` | `gUWraNYVgD1rrhZM` |

核对映射时，在数据库执行以下只读查询。

```sql
select g.id, g.name, g.backing_app_id, s.code
from agents g
left join sites s on s.app_id = g.backing_app_id
order by g.created_at;
```

## 按用户入口验证

| 用例 | 操作 | 预期结果 |
| --- | --- | --- |
| 首次从 AIP 进入 | 在干净浏览器会话中登录 AIP。进入管理端 Agent 列表，对已授权且已发布的 Dify Agent 点击“运行”。 | AIP 调用 `/api/agent/dify-entry`。新窗口经过 Dify 登录页、AIP 授权、Dify 回调后进入对应发布页。应用与所点 Agent 映射一致。 |
| 发送消息 | 在上述发布页发送带有唯一测试标记的问题，等待响应完成。 | 消息请求成功，显示完整回复。对话关联当前用户对应的 EndUser，流式请求完成且无 401 或登录循环。 |
| 重复登录 | 记录该用户在该应用的 EndUser ID。退出并重新完成 AIP 登录，再次点击“运行”。 | 复用相同 EndUser ID。相同租户、应用和外部用户标识的记录数量保持为 1。 |
| 多用户隔离 | 使用另一个独立浏览器会话登录第二名已授权用户，进入相同 Agent 并发送消息。 | 两名用户各有自己的 EndUser，对话记录按用户隔离。 |
| 多 Agent 隔离 | 仅给用户授予 Agent A，分别从 AIP 入口及直接 URL 访问 Agent A、Agent B，再用 A 的凭证请求 B。 | A 可使用，B 被拒绝。凭证与目标应用绑定。当前全局 client 缺少逐应用 AIP Agent 绑定，该用例仍有实现缺口。 |
| 直接访问 | 在无痕窗口打开目标 Dify 发布 URL，例如 `http://localhost/chat/jcboNswKVWmbgHAr`。 | 进入 AIP 登录与授权流程。成功后返回原应用，匿名请求无法取得可用 Passport。 |
| 回跳相对路径 | 使用 `redirect_url=/chat/<site-code>` 完成登录。 | 回调保存凭证后返回目标发布页。前端当前使用无 base 的 `new URL(loginRedirect.target.href)`，此用例需特别检查浏览器异常。 |
| 同源绝对回跳 | 使用与 Dify 同源的完整发布 URL 作为 `redirect_url`。 | 前后端采用一致契约并返回目标应用。当前后端 `_safe_redirect` 拒绝该地址，已复现函数行为。 |

重复登录前后可执行以下只读查询。将示例 UUID 换成目标 App UUID，将 `<AIP用户ID>` 换成实际稳定用户 ID。

```sql
select id, tenant_id, app_id, type, session_id, external_user_id
from end_users
where app_id = 'b97eb956-c2b4-4608-bce8-e68b64a265d8'
  and external_user_id = 'aip:<AIP用户ID>';
```

## 验证授权和失效

对状态变更用例先记录原状态，执行后恢复，再确认正常用户能够重新进入。

| 用例 | 操作 | 预期结果 |
| --- | --- | --- |
| 未授权用户 | 使用无目标 Agent 权限的用户，从 AIP 和 Dify 直达入口各完成一次访问尝试。 | 两个入口都在授权阶段拒绝准入，页面显示可理解的原因。 |
| 用户停用 | 停用测试用户，清理该测试浏览器的 Dify 凭证，重新发起 OAuth。 | AIP 拒绝授权，Dify 无法建立新会话。 |
| Agent 停用 | 停用测试 Agent，清理测试浏览器凭证，再从两个入口访问。 | AIP 拒绝授权或进入请求，Dify 无法建立新会话。 |
| 取消纳管 | 对可恢复的测试 Agent 取消 AIP 纳管，再直接访问其 Dify 发布页。 | 拒绝为该应用建立新的 AIP 授权会话。逐应用纳管绑定需要实现并验证。 |
| 上游失效 | 对测试对象撤销发布或使其上游不可用，再从两个入口访问。 | 返回应用不可用或准入失败，回调检查拒绝为失效应用建立会话。 |
| 存量会话撤权 | 用户先登录成功。记录登录 token 与 Passport 的 `exp` 时间，撤销 Agent 权限后，用原会话发请求、用原 login token 兑换 Passport，再清理凭证重新 OAuth。 | 记录三个阶段各自结果。当前实现依赖本地凭证，原 login token 兑换 Passport 沿用其 `exp`，撤权应在新 OAuth 时被 AIP 拒绝。存量凭证按有效期失效。 |
| 凭证到期 | 等待上述 `exp` 后重试请求及 Passport 兑换，再尝试以已撤权用户登录。 | 过期凭证被拒绝，重新授权也被拒绝。 |

当前实现使用一个全局 OAuth client，SSO 配置完整时对所有 WebApp 要求 AIP 登录。逐应用的纳管范围和 AIP Agent 授权对应关系仍待实现。多 Agent 与取消纳管用例需要在这些对应关系完成后验收。

## 验证回调失败

| 用例 | 操作 | 预期结果 |
| --- | --- | --- |
| 缺参数 | 在已启用 SSO 的部署访问 `/api/aip/sso/callback`，分别省略 `code`、`state`。 | HTTP 400，返回 `INVALID_CALLBACK`，无新登录会话。 |
| state 无效 | 修改一次有效流程的 state，或在 5 分钟后继续回调。 | 拒绝回调，凭证签名或有效期校验失败，页面可理解失败原因。实际 HTTP 错误映射需联调确认。 |
| code 重用 | 将已完成交换的授权码再次提交给回调。 | AIP 拒绝重用，Dify 回调失败。 |
| token 交换失败 | 使用测试配置制造 client 或回调白名单不匹配。 | AIP 拒绝交换，Dify 返回失败结果，恢复配置后可重新登录。 |
| userInfo 不匹配 | 在测试环境验证缺少 `userId` 或 `clientId` 不一致的响应。 | Dify 返回 HTTP 403 与 `AIP_USER_INVALID`，无成功回跳。 |

## 完成验收时记录

保存实际部署提交、测试用户与 Agent 对应关系、逐项通过情况、失败请求的脱敏错误及发消息结果。确认重复登录复用 EndUser，并记录撤权到存量会话失效的实际时点后，再给出完整闭环的验收结论。
