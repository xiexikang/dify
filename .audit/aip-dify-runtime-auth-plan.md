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

## Current checkpoint

The existing model gateway checks resolved Agent App LLM calls before dispatch and records completion outcomes. Agent v2 KnowledgeFS remains separate from AIP Dataset identity. Classic Dataset retrieval now checks every requested Dataset before retrieval. Agent App API and MCP tool invocations now carry the Passport session to the API execution boundary, where AIP authorization precedes tool-runtime construction. AIP resolves API tools by provider and operation and resolves MCP tools by server and discovered tool name. Targeted Dify tests, Dify Agent client tests, Ruff, diff checks, and the AIP Maven test pass.

DatasetRetrieval now pre-authorizes its resolved embedding, rerank, single-retrieval LLM, and automatic metadata-filter LLM selections after Dataset reads and before query execution. Each high-quality Dataset embedding dispatch gets its own authorization decision, including when several datasets use the same model. Model type is part of Dify-to-AIP identity resolution and audit. Custom or tenant-default models that are not supplied in the inner retrieval request are not yet covered and must be resolved at the actual dispatch boundary before this phase is complete.

API and MCP tool tests now verify that a dispatched failure completes its AIP decision with an upstream-error outcome. Remaining work includes broader async and concurrency verification, exact model dispatch coverage for defaults and internal retries, and completing the final audit contract review. The Dify api/uv.lock diff predates this continuation's changes and remains unverified, so it must stay out of a related commit.
