# AIP-managed Dify Agent v2 runtime authorization

## Definition of done

For each AIP-managed Agent v2 invocation, Dify derives the AIP identity from a validated Passport-backed session. Every in-scope resource call is authorized against its resolved resource and action before dispatch. Denials and AIP failures prevent dispatch. Completion audit events identify the user, Agent, Dify app, tenant, conversation, run, invocation, resource, action, decision, and terminal outcome. Concurrent invocations keep separate identity and correlation values. Existing non-AIP calls retain their current behavior.

## Phases

1. Trusted identity and model calls. Verify request-scoped session propagation, resolved model identity, deny-before-provider behavior, completion outcomes, and redaction.
2. Dataset retrieval. Trace Agent v2 KnowledgeFS and existing retrieval paths, then authorize each managed Dataset read before query execution.
3. API tools. Trace Agent v2 API tool dispatch and authorize managed API resource/action before outbound invocation.
4. MCP. Trace Agent v2 MCP discovery and tool dispatch, then authorize each managed MCP server/tool call.
5. Audit and verification. Complete the audit contract, cover concurrency, retries, async boundaries, revocation timing, fail-closed behavior, and compatibility. Run relevant checks in each repository.

## Throughput checkpoint

Complete one resource family at a time. Do not begin the next family until the current family's changed paths, targeted tests, and diff checks pass. A temporary Maven 3.9.9 distribution was installed under the user temp directory and used for the targeted AIP backend test. It is outside the repository.

## Current status

The Agent App model gateway resolves the configured provider and model, requests an AIP decision, then calls `ModelInstance.invoke_llm`. Dify's model load balancer may retry with another credential for the same provider and model. AIP model bindings use provider, model type, and model name, so one decision covers that logical invocation. Agent backend retries send a new model request and receive a new decision.

Agent v2 `knowledge.sets` sends Dataset IDs to `POST /inner/api/knowledge/retrieve` with the Passport session, a new invocation ID, the Agent run ID, the conversation ID, and the trace ID. The API authorizes each Dataset `read` before retrieval. It also authorizes each configured model used for retrieval. Single retrieval requires an explicit LLM provider and model. Dataset embedding and rerank selections come from each Dataset's saved retrieval configuration. Automatic metadata filtering uses an LLM only when the request supplies a model configuration. No hidden tenant-default model dispatch remains on these paths.

Agent App API and MCP tool calls carry the Passport session and distinct invocation metadata to the API execution boundary. AIP authorization runs before tool-runtime construction. AIP resolves API tools by provider and operation. It resolves MCP tools by server and discovered tool name. AIP decisions are requested for each model, Dataset, API, and MCP invocation without a local authorization cache. Denials and AIP failures prevent dispatch. Tool and model completion calls record success, upstream failure, or an unknown outcome after cancellation. AIP audit records the AIP user and Agent from the bound token, along with the Dify app, tenant, conversation, run, invocation, resource, action, decision, and outcome.

Agent App request context is copied before the background worker starts. The worker reads the captured Passport session when it builds the Agent backend request. Knowledge retrieval passes that identity explicitly for each asynchronous call. Tests verify that concurrent knowledge queries keep separate sessions, run IDs, conversation IDs, trace IDs, and invocation IDs.

The AIP-managed Agent App builder rejects plugin tool layers and KnowledgeFS spaces. KnowledgeFS uses a separate Dify capability system and does not identify its spaces as Dataset resources. The builder omits the shell and `dify.config` layers for AIP sessions because the config layer requires the general shell layer. This also disables shell-based Agent config file and skill loading for AIP-managed runs. Non-AIP Agent App runs keep their existing behavior. Workflow Agent v2, redirect tools, Workflow HTTP Request, and plugin execution remain outside this first scope.

Targeted verification passed on December 1, 2026. The Dify Agent LLM, tool, Dataset retrieval, Agent App runtime request builder, Agent backend request builder, and Agent App worker-context test files passed 225 cases. AIP SSO service and adapter tests passed 21 cases. Dify Agent knowledge client tests passed 8 cases, including concurrent per-request identity isolation. The AIP Maven reactor built the required modules and `DifyRuntimeResourceAccessServiceTest` passed 9 cases with no failures. Ruff, formatting, and `git diff --check` passed. The Dify working tree still contains an uncommitted `api/uv.lock` diff. Its origin is unverified, and this work leaves it untouched.
