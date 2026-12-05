# Architecture Assessment (Phase 1 — pre-change inspection)

Written before any code was modified. Every statement below comes from reading
the actual source, not the folder names.

## 1. Current architecture

```
Slack (Socket Mode, slack/run.py)
  └─ slack/events.py, commands.py, actions.py, messages.py
       └─ graph/lang_graph.py  (one LangGraph StateGraph, 28 nodes)
            ├─ ai_agents/research_agent/*   (OpenAI Agents SDK, Gemini via OpenAI-compat endpoint)
            ├─ ai_agents/research_agent/writer_agent.py  → JiraPRD (Pydantic)
            ├─ ai_agents/evaluation/*  (PRD + design auto-evaluators, 1 auto-fix attempt)
            ├─ ai_agents/jira/*  (httpx REST v3 client, epic + child creation)
            ├─ ai_agents/design_agent/*  → DesignSpecification (Pydantic)
            ├─ ai_agents/learning/store.py  (Qdrant: approved_prds / approved_designs / reviewer_feedback)
            ├─ rag/*  (Qdrant collection sdlc_knowledge, built from rag_knowledge/*.md)
            └─ integrations/figma/publisher.py → HTTP → api/main.py (FastAPI, port 8787)
                                                     └─ in-memory job queue ← Figma plugin polls
Checkpointing: langgraph-checkpoint-mongodb (mongodb://localhost:27017), thread_id = Slack root ts
```

## 2. Existing working features

| Area | What works today | Where |
|---|---|---|
| Intake | `/sdlc` command and `@mention` start a run; duplicate Slack redelivery guarded | `slack/commands.py`, `slack/events.py` |
| Scope guardrail | Rejects off-topic / prompt-injection input before spending LLM calls | `search_planer_agent.py` |
| PRD | Structured `JiraPRD`, revision mode that preserves untouched fields | `writer_agent.py` |
| Quality gate | LLM evaluator + 1 auto-fix + best-of tracking | `graph/lang_graph.py`, `ai_agents/evaluation/` |
| HITL | Approve/Reject buttons → `interrupt()`; free-text reason → revise loop | `lang_graph.py`, `slack/actions.py`, `slack/messages.py` |
| Jira | Epic + child Tasks (concurrent), ADF descriptions, per-work-type assignee env vars, retries on transport errors | `ai_agents/jira/` |
| Design | `DesignSpecification` (screens, components, states) + evaluator + revision | `ai_agents/design_agent/` |
| Figma | Render-plan compiler (Python) → thin plugin interpreter (Plugin API) creates pages/frames/text/auto-layout/components in a real file | `integrations/figma/` |
| Learning | Approved PRD/design + all reviewer feedback upserted to Qdrant, retrieved as few-shot context | `ai_agents/learning/store.py` |
| RAG | 800 chunks of generic SDLC standards in Qdrant `sdlc_knowledge` | `rag/` |

## 3. Existing integrations (verified)

- **LLM**: Gemini (`gemini-3.6-flash` / `gemini-3.5-flash-lite`) through `openai-agents` + Google's OpenAI-compatible endpoint. Embeddings: `gemini-embedding-001` (3072-d).
- **Jira**: REST v3 with email + API token. No idempotency: a retry after partial failure creates duplicates.
- **Figma**: Plugin API through a polling plugin. REST API not used. **No Figma MCP inside Python**: the Figma MCP visible in Claude Code is a claude.ai connector and is not reachable from the LangGraph process.
- **GitHub / Bitbucket**: none in code. **Playwright**: none in code.
- **MCP config**: no `.mcp.json`; the only global MCP server is the JetBrains `idea` server. The `mcp` Python package (2.3.0) is installed transitively via `openai-agents`.

## 4. Persistence (verified)

| Store | Used for | Durability |
|---|---|---|
| MongoDB | LangGraph checkpoints (legacy Slack graph) | durable |
| Qdrant | RAG + learning collections | **container has no volume mount**: removing the container loses data |
| In-memory dict | Figma job queue | **lost on restart**: a paused pipeline waiting for Figma can never resume after an API restart |
| PostgreSQL 18 | running locally, **not used by the project** | — |

There is no domain database: features, artifact versions, approvals, reviewers and
Jira keys live only inside checkpoint blobs.

## 5. Current data flow (Slack)

mention → research (5 LLM "searches" from model memory, not real web search) → PRD →
evaluate/fix → Slack post → `interrupt` → approve → **Jira epic + tasks created immediately**
(no editable Jira preview) → design → evaluate/fix → `interrupt` → approve → Figma job →
`interrupt` until plugin reports → comment on epic + Slack post.

## 6. Gaps vs. the requested platform

1. No web UI; Slack is the only interface.
2. No editable artifacts, no version history, and approvals are not bound to a version.
3. Approval and HITL logic is hard-wired three times (PRD, design, Figma) as Slack-specific nodes.
4. No Jira preview or approval gate, and no idempotency, so retries duplicate issues.
5. The Figma job queue is in-memory, so jobs and the waiting run are lost on restart.
6. The design schema has no frame sizes, tokens (colour, type, spacing), element hierarchy or responsive variants, so Figma output is annotation boards rather than UI.
7. The design system is never read from Figma; nothing is reused from existing components.
8. Learning stores **every** reviewer comment as reusable feedback, with no status, effective dates, or approved/rejected distinction.
9. There is no FundsIndia application knowledge, only generic SDLC standards.
10. No Bitbucket, no auth, no audit of who approved, no tests directory, no migrations.
11. `writer_agent.py` raises at import if `OPENAI_API_KEY` is unset, even though generation uses Gemini.

## 7. Environment findings that block running code

- The project lives on an **iCloud-synced Desktop**. `.env`, every `__pycache__/*.pyc`, the plugin's
  `node_modules`, and the locally modified `integrations/figma/plugin/code.ts` are
  *dataless* placeholders. Any read blocks until iCloud downloads them. Python imports hang
  on the `.pyc` files. Workaround: `PYTHONPYCACHEPREFIX` (built into the run scripts).
  `.env` must be downloaded ("Download Now" in Finder) before live LLM, Jira or Slack calls can work.
- `code.ts` has uncommitted local edits that cannot be read, so it is **not modified**. See §9.

## 8. Reuse / modify / add

| Component | Decision |
|---|---|
| `api/main.py` FastAPI (port 8787) | **Extend** into the platform API; keeps the plugin's allowed domain unchanged |
| `graph/lang_graph.py` + Slack | **Retain unchanged** as the optional Slack adapter |
| Jira client / mapper / ADF | **Reuse**; add an idempotent creation service on top |
| Gemini model factory | **Wrap** in a provider abstraction (Gemini stays default) |
| PRD / design evaluators | **Reuse** their instructions through the provider |
| `DesignSpecification` | **Extend** (backward-compatible optional fields) |
| Render-plan compiler + plugin | **Extend** with visual ops; v1 output is kept for old plugins |
| Figma job service | **Reuse**, swapping in a Postgres-backed repository |
| Qdrant | **Reuse** as the vector index; Postgres is the system of record for knowledge status/versions |
| Research agent | Retained for Slack; the web flow uses knowledge retrieval instead (model-memory "research" conflicts with "do not invent") |

## 9. Design Agent (Prompt 3) — analysis and proposal

**How the approved PRD reaches design today:** `approved_prd` in LangGraph state, rendered to
text by `_approved_prd_text`, plus Qdrant design-standards chunks.

**Figma options evaluated:**

| Option | Can create editable frames? | Used for |
|---|---|---|
| Figma Plugin API | **Yes**: the only supported way to create/modify nodes | Rendering (existing plugin, extended) |
| Figma REST API | No (read files/nodes/components/styles, comments only) | Reading the design system, verifying nodes exist |
| Figma MCP (official) | **Yes** via `use_figma` (executes Plugin-API JS); usable from Python with the backend's own OAuth client | **Chosen** (correction made after inspecting the server's tools/OAuth metadata); plugin + job service removed |

**Proposal (implemented in later phases):** analysis → screen/component identification →
v2 spec with tokens, frames (desktop/tablet/mobile), flat element hierarchy and interactions →
Pydantic plus semantic validation (one repair attempt; invalid specs never reach Figma) →
v2 render plan → plugin → real frames → review → targeted per-screen regeneration → approval.
No new LLM provider and no new Python dependencies are needed for the design agent.

## 10. Migration strategy

1. Add PostgreSQL domain model + Alembic, and a Postgres LangGraph checkpointer for the new web workflow.
2. One generic approval engine with stage definitions in a registry; the web workflow graph is built from the registry.
3. Web API on the existing FastAPI app; React + TypeScript (Vite) frontend in `web/`.
4. Slack stays runnable and untouched until the web flow is verified.
