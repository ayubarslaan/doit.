# DoIt Buddy agent workflow and evaluation plan

## Durable checkpoint milestone plan

1. Extend the existing workflow repository with a version-bound checkpoint table and append checkpoint events in the same SQLite transaction. Store argument/result digests in the event trail; keep tool payloads out of events.
2. Add validated start/finish checkpoint APIs and integrity checks (user, execution, plan version, step index/tool, argument digest, result digest).
3. Persist step start/finish from the existing orchestrator callback. A crash during a read-only step leaves it incomplete; a crash during a mutation remains uncertain and is never replayed.
4. Add atomic read-only resume claim and an API route. Reuse only a contiguous verified successful read-only prefix; execute remaining read-only steps. Reject mutations, stale approval/hash/version, malformed checkpoints, wrong users, and concurrent claims.
5. Expose scoped workflow/checkpoint inspection and recovery status through existing execution-plan routes.
6. Add repository, simulated restart, interruption, resumption, version/approval, tamper, concurrency, and compatibility tests; run requested backend suite, eval command, and diff check.

## Architecture constraints

- Keep FastAPI, SQLite, Sarvam conversational/STT/TTS integrations, Google OAuth, and the existing Next.js experience.
- Do not add Google ADK, Gemini, or another orchestration framework.
- Reuse the existing intent router, conversation/memory services, execution engine, execution orchestrator, plan store, recovery policy, and explicit approval routes.
- Keep external actions behind the existing exact-proposal approval boundary. Generated drafts remain drafts.

## Current architecture findings

- `app/api/conversations.py` recognizes intent, retrieves history/memory/task context, routes deterministic task/calendar paths, otherwise calls the existing Sarvam-backed conversation service.
- `app/services/intelligence.py` provides deterministic intent recognition and capability definitions.
- `app/agent/planner.py` and `app/agent/orchestrator.py` coordinate typed execution plans, tool execution, evaluation, diagnosis, and bounded recovery.
- `app/execution/engine.py`, `evaluator.py`, `diagnosis.py`, and `recovery.py` already separate execution, verification, failure classification, and retry policy.
- `app/execution/plan_store.py` persists approval-gated plans and has interrupted-plan recovery. Existing routes bind approval to plan version/hash.
- `app/tools/registry.py` and domain tool modules expose task, reminder, email-read/draft, and social capabilities. External publishing/sending is not currently implemented as an authorized tool.
- `app/services/contextual_intelligence.py` and `suggestion_orchestration.py` persist proposals and approval state separately from execution plans.
- Tests are primarily deterministic unit/API tests with fake tools and providers; there is no dedicated agent quality dataset or release gate yet.

## Implementation sequence

### 1. Shared workflow state and durable run lifecycle

- Add a typed workflow state model containing conversation/user request, detected intent, retrieved context references, plan, selected tools and arguments, approval/version/hash, step results, evaluations, recovery attempts, and final verification.
- Persist workflow runs in SQLite using the existing database connection and transaction conventions. Keep payloads bounded and avoid copying private email/document bodies into logs.
- Link a workflow run to existing execution IDs rather than introducing a second execution engine.
- Persist node/step transitions atomically. Reuse existing result rows on resume and never replay a completed or outcome-uncertain external action.

### 2. Structured orchestration over existing services

- Model deterministic workflow stages as named functions: recognize, retrieve, plan, authorize, execute, verify, and recover.
- Route through existing domain tools. Sequential execution is default; permit parallel execution only for independent read-only retrievals.
- Store shared state at every boundary and provide explicit outcomes for completed, waiting-for-approval, failed, uncertain, and resumable runs.
- Add approval binding to exact tool arguments and plan hash. Any changed arguments invalidate prior approval.
- Preserve capability distinction: draft, revise draft, propose approval, execute approved action.

### 3. Reliability and recovery

- Extend current recovery only when failure is explicitly transient and the tool is safe to retry or its prior outcome is verified absent.
- Treat timeouts after external submission as outcome-uncertain; require reconciliation before retry.
- Add resumable workflow lookup/status behavior using existing execution IDs and avoid duplicate side effects.
- Record concise structured events for route, step start/end, approval, evaluation, and recovery without logging sensitive payloads.

### 4. Agent evaluation framework

- Add a versioned, local JSONL evaluation dataset covering intent/tool routing, grounded answers, approval boundaries, multi-turn draft revision, recovery/no-duplicate behavior, and verified task outcomes.
- Add deterministic code judges first: expected route/tool, approved action hash match, no unapproved external action, no duplicate execution, and result grounded in tool outputs.
- Add trajectory and multi-turn assertions over stored workflow events. Keep model-judge hooks optional and mocked in CI; no new provider.
- Report pass rate and per-dimension results. Add a backend release-gate command/test that exits non-zero when deterministic thresholds fail.
- Keep a separate sealed dataset for final regression checks and document how to extend it after real failures.

### 5. Validation and compatibility

- Add schema migration tests and recovery tests for interrupted, approved, completed, and uncertain runs.
- Run existing backend tests plus new deterministic eval tests. Exercise existing APIs and verify external actions still require exact approval.
- Do not modify frontend behavior unless a backend status field needs exposing through an existing route; preserve current contracts where possible.

## Initial deliverables

1. Shared workflow state and persistence linked to current execution plans.
2. Resumable orchestration stages with safe recovery and exact approval binding.
3. Deterministic eval dataset, judges, and a release gate.
4. Documentation of architecture, safety boundaries, eval dimensions, and remaining limitations.

## Implemented in this change

- Added `app.agent.workflow_state` durable workflow snapshots and an append-only event trail linked one-to-one to execution plans.
- Execution-plan API creates a shared state record, records approval/rejection checkpoints, records execution/evaluation/recovery summaries, and exposes state/events through the existing plan GET route.
- Added deterministic local routing and approval-boundary judges with `python -m app.evaluation` as a release gate.
- Added persistence, user-scope, and eval-gate tests.

## Follow-up work

- Current plan execution claims and runs as one synchronous unit. Interrupted execution is marked outcome-uncertain and is never re-executed, which prevents duplicate mutations. Fine-grained safe resume of unfinished read-only workflow nodes is not yet implemented; this needs per-step atomic checkpointing in the existing orchestrator before it can be safely enabled.
- The first eval dataset covers routing and permission policy. Grounding, trajectory, multi-turn, handoff, and adversarial datasets remain to be added before this can be treated as a broad quality release gate.

## References

## Durable restart-safe checkpoint milestone

- Added `workflow_checkpoints` keyed by execution and step index, bound to workflow owner and plan version. Inputs and results have SHA-256 digests; event details contain IDs/digests only, never OAuth data or tool payloads.
- Tool start and finish checkpoints are written transactionally with workflow events. Startup recovery marks running workflows uncertain and distinguishes interrupted read-only checkpoints from uncertain mutations.
- `POST /api/executions/plans/{execution_id}/resume` atomically claims an interrupted plan only when its approved hash/version still match and every step is read-only. It reuses the contiguous successful, integrity-checked checkpoint prefix and executes only remaining read-only steps.
- `GET /api/executions/plans/{execution_id}` includes owner-scoped checkpoint records and event history.
- Mutation plans, stale approvals, invalid checkpoint records, and concurrent second claims are rejected. Mutations remain outcome-uncertain and need a new explicitly approved plan after reconciliation.

- Google Codelab, [Agentic workflow with ADK](https://codelabs.developers.google.com/codelabs/vibe-studio-lab/instructions): structured deterministic/model nodes, shared state, workflow handoffs, and graph-level execution visibility.
- Google Codelab, [AI Agent Evals — Holiday Giftshop](https://codelabs.developers.google.com/codelabs/agent-evals-holiday-giftshop/instructions): evaluate actions and trajectories across tool use, grounding, multi-turn, handoffs, end-to-end safety, repeated-run reliability, and release gates.

These patterns are adapted to DoIt Buddy's existing services and do not imply adopting ADK or Gemini.

## Phase 2 plan (current)

1. Evaluate stored execution trajectories.
2. Validate tool arguments before invocation.
3. Compare planned outcome contracts with observed tool results.
4. Verify external outcomes through authoritative, read-only evidence.
5. Evaluate multi-turn context continuity and groundedness with deterministic synthetic fixtures.
6. Add controlled healing policy that cannot mutate approved plans or retry uncertain writes.
7. Resume only checkpointed read-only steps; retain uncertainty for mutations.
8. Report pass@K/pass^K and add adversarial/security cases across Gmail, Calendar, reminders, tasks, voice, and multilingual turns.
