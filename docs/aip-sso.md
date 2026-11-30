# AIP SSO 配置

源码改动、接入点、独立目录建议和待验证问题见 [AIP SSO 的 Dify 改动记录](aip-sso-changes.md)。

测试步骤与 2026-11-30 本地验证结果见 [AIP SSO 验收](aip-sso-validation.md)。当前完整闭环验收仍受部署、配置和源码问题阻塞。

在 API 和 Web 构建环境分别设置以下变量。

```dotenv
AIP_SSO_ENABLED=true
AIP_IAM_BASE_URL=https://iam.example.com
AIP_CLIENT_ID=<agent-oauth-client-id>
AIP_CLIENT_SECRET=<agent-oauth-client-secret>
AIP_REDIRECT_URI=https://dify.example.com/api/aip/sso/callback
NEXT_PUBLIC_AIP_SSO_ENABLED=true
```

将 `AIP_REDIRECT_URI` 加入 AIP 对应 Agent 的 OAuth 回调白名单。Dify WebApp 的 `app_code` 由发布页面地址解析并传递给 API。回调成功后，Dify 按租户、发布应用和 `aip:{userId}` 复用 EndUser，并签发现有 Passport。

直接访问发布应用时，Passport 接口会要求 AIP 登录，前端转入 `/webapp-signin` 完成授权。当前配置使用一个全局 AIP OAuth client，适用于单 Agent 或统一准入场景。多个 Agent 需要增加 WebApp 与 AIP Agent 的独立 client 映射。

配置变更后需要重启 API，并重新构建 Web。不要将 `AIP_CLIENT_SECRET` 写入前端环境变量或提交到仓库。
