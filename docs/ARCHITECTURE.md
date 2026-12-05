# Platform Architecture

## Original vs. new

| | Original (Slack) | New (web platform) |
|---|---|---|
| Interface | Slack Socket Mode bot, buttons + thread replies | React/TypeScript web app (dashboard, workspace, editors) |
| Backend | Slack process + separate FastAPI job service for the Figma plugin | One FastAPI app (`api/main.py`) hosting the API and the workflow runner |
| Workflow | One hard-wired 28-node LangGraph, Slack calls inside nodes | Graph **generated from a stage registry**; nodes call services, never a UI |
| State | Everything inside MongoDB checkpoint blobs | PostgreSQL system of record + PostgreSQL LangGraph checkpoints holding ids only |
| Approvals | Three Slack-specific approve/reject loops | One approval engine: versioned artifacts, version-bound decisions, optimistic concurrency |
| Editing | Not possible (free-text rejection reason only) | Structured + JSON editing; manual edits preserved through regeneration |
| Jira | Created immediately on PRD approval, no preview, retries duplicated | Editable plan → approval → idempotent creation (DB key + Jira label), safe partial retry |
| Figma | Polling plugin + in-memory job queue (lost on restart) | Official **Figma MCP** (`use_figma`) from the backend, design system read through MCP |
| Learning | Every approved PRD/design **and every comment** stored as guidance | Two knowledge domains, authority + status + versions; feedback becomes knowledge only by explicit promotion |
| LLM | Gemini hard-wired in each agent | Provider abstraction (Gemini default, any OpenAI-compatible endpoint) + Skills |
| Repository | none | Bitbucket provider behind a host-neutral interface, write-guarded |

## Components

```
web (React)  ──HTTP──►  sdlc_platform/api (thin routers)
                             │
                             ▼
              sdlc_platform/services ──────────────► PostgreSQL (system of record)
     approvals · knowledge · history · context        features, artifacts, artifact_versions,
     jira_service · features · auth · security         approval_requests, review_comments, jira_issues,
                             │                         figma_references, knowledge_*, workflow_*, logs
                             ▼
              sdlc_platform/workflow                   LangGraph checkpoints (PostgreSQL)
     registry → graph (generate/gate/revise/approved/rejected/failed per stage, one run per lane) → runner
                             │
         ┌───────────────────┼───────────────────────┬──────────────────────┐
         ▼                   ▼                       ▼                      ▼
   ai_agents/llm        ai_agents/jira       integrations/figma      integrations/repository
   provider + Skills    Jira REST            Figma MCP client         Bitbucket (REST/MCP)
   (Gemini default)                          + render compiler        (read; guarded writes)
                                             + use_figma JS runtime
```

## Approval & revision engine (`sdlc_platform/services/approvals.py`)

* `Artifact` (one per feature × stage) → immutable `ArtifactVersion`s (`generated`,
  `manual_edit`, `revision`, `regenerated`) with `previous_version_id`, author,
  change summary, knowledge trace (`generation_context`) and evaluator verdict.
* `ApprovalRequest` per submitted version; partial unique index guarantees one pending
  request per artifact. Statuses: draft, submitted, approved, changes_requested,
  rejected, revision_in_progress, superseded.
* `decide()` requires `expected_version_id == current version` (a stale tab can't approve
  something it didn't see), is idempotent for repeats, conflicts on contradicting repeats,
  and runs stage preconditions (design: Figma render must exist unless spec-only approval).
* `edit_version()` requires `base_version_id` (optimistic concurrency, 409 on conflict),
  validates content with the stage schema, ignores no-op edits, and clears any approval.
* Revisions receive the version the reviewer saw (including manual edits), the list of
  manually edited fields, decision feedback and change-request comments.

## Workflow (`sdlc_platform/workflow/`)

* `registry.py` — ordered `StageDefinition`s (generate, revise, validate, reviewer roles,
  `after_version_saved`, `approval_precondition`, `on_approved`). Adding frontend/backend/
  Flutter/QA stages = append definitions.
* `graph.py` — per stage: `generate → gate ⟲ revise`, `gate → approved → next stage`,
  `gate → rejected → END`, any failure → `failed` (interrupt) → retry the failed node.
  Gates read the decision from PostgreSQL, never from the resume payload.
* `runner.py` — runs graphs in the API process, mirrors interrupts into `workflow_runs`,
  refuses duplicate/stale resumes, `recover()`s interrupted runs on startup and
  `reconcile()`s gates whose decision was recorded but whose resume was lost.
  Nodes are idempotent per (run, step) so re-execution never duplicates versions.
* Editing an approved artifact after its stage passed supersedes the run and starts a new
  one at that stage's gate; downstream stages regenerate as "upstream changed" revisions.

## Web and mobile design tracks (lanes)

* Design is two registry stages, `design_web` and `design_mobile`, built by the same six
  node factories as every other stage. Each has its own artifact, so versions, numbering,
  feedback, approvals and the latest-approved reference are per design type.
* Stages belong to **lanes** (`StageDefinition.lane`). A workflow run executes one lane on
  its own LangGraph thread; the runner allows one active run per feature x lane, with
  per-lane tasks and locks. PRD -> Jira is the `main` lane; `jira_approved` starts the
  two design lanes (`then_start`), idempotently via `workflow_runs.triggered_by`.
* Design stages set `retain_approval`: a new version does not clear the approved version;
  only an explicit approval of a newer version moves `approved_version_id`.
* A rejected design ends its lane run (`rejected -> END`, as for every stage). **Generate**
  or **Revise** then starts a new run of that lane at `{stage}_revise` (entry mode
  `revise`), which uses that design type's recorded feedback only.
* Figma: one page per type and version (`FEAT-0007 / WEB / v2`); `figma_references`
  stores file URL and page URL separately; a render is claimed atomically so concurrent
  retries never build the same page twice; renders interrupted by a restart are marked
  failed (retryable) on startup.
* Feature status is derived from all stage states (`workflow/status.py`); a feature is
  completed when PRD, Jira and every type in `DESIGN_REQUIRED_TYPES` are approved.

## Knowledge & learning (`services/knowledge.py`, `history.py`, `context.py`)

* **Application** domain: architecture, modules, business rules, regulatory, API, DB,
  workflows, design system, standards, QA. **Feature history** domain: requests, approved
  and rejected artifacts, feedback, decisions, promoted corrections.
* PostgreSQL holds status (`active/superseded/rejected`), `authoritative`, effective dates,
  source + version; re-ingesting a changed source supersedes the old document.
* Qdrant (`platform_application_knowledge`, `platform_feature_history`) is an optional
  vector index with status in the payload; PostgreSQL full-text search is the fallback.
* Context packs label every item `K1..Kn` as AUTHORITATIVE or HISTORICAL-ONLY. PRD claims
  marked *evidence* without a valid citation are downgraded to *assumption* in code.
* Similar features are stored as `feature_relationships` and shown in the workspace.
* Learning rules: approved versions → authoritative; rejected versions → historical only;
  comments → historical feedback; only **Promote** (by a reviewer) creates an authoritative
  business rule/decision/correction.
* All indexed text, uploads and feature text pass through PII/secret redaction.

## Figma via MCP (`integrations/figma/`)

The Figma MCP server exposes no declarative create-frame tools; its write tool is
`use_figma`, which executes Plugin-API JavaScript. To avoid executing LLM-written code:

1. The design agent outputs a Pydantic `DesignSpecification` (tokens, per-breakpoint
   frames, flat element hierarchy, interactions).
2. `validate_design_spec()` + a dry-run compile check it; one LLM repair attempt; invalid
   specs never reach Figma.
3. `render_plan/compiler.py` resolves tokens, responsive visibility and canvas positions
   into a validated `RenderDocument`.
4. `mcp/runtime_js.py` — one fixed, tested JS runtime executes it, split into chunks under
   the 50k-character `use_figma` limit; re-runs replace frames instead of duplicating.
5. `service.py` verifies the page with `get_metadata`; only then is a `FigmaReference`
   marked completed. Each design version gets its own page, so previous designs remain.

The design system is read through MCP (`use_figma` read-only scripts for paint/text styles
and variables, `search_design_system` for library components) and passed to the agent;
matching components are instantiated via `importComponentByKeyAsync`.

## Security & reliability

* Bearer-token auth with roles; approvals check stage reviewer roles; actor recorded on
  every version, comment, decision and log entry.
* Secrets only from environment; log messages scrubbed; customer identifiers redacted.
* Bounded retries with back-off: LLM (3), Jira (429-aware), repository (Retry-After), Figma
  MCP (only when Figma reports the canvas untouched).
* No automatic merge/deploy/delete: Jira issues are never deleted (orphans reported),
  repository writes are disabled by default and never target the main branch.

## Assumptions (recorded)

* PostgreSQL is the system of record (it was installed locally; MongoDB was only used for
  checkpoints of the removed Slack graph).
* The backend authenticates to Figma MCP with its own OAuth client (dynamic registration
  advertised by `mcp.figma.com`); Claude Code's connector token is not reusable.
* Design specs are edited as JSON in the UI (validated on save); PRD and Jira plans have
  structured editors.
* `rag_knowledge/` contains generic SDLC standards only — FundsIndia-specific business
  rules, API docs and schemas must be added through the Knowledge page or uploads.

## MCP integrations (`integrations/mcp/`)

One generic MCP client (`client.py`: streamable HTTP, OAuth with dynamic client
registration + PKCE, refreshable tokens in `~/.sdlc-platform/*.json`, bounded retries)
serves every server listed in `servers.py`:

| Server | URL | Used for | Login |
|---|---|---|---|
| Figma | `https://mcp.figma.com/mcp` | read design system, render designs (`use_figma`), verify (`get_metadata`) | `python -m integrations.mcp.login figma` |
| Atlassian | `https://mcp.atlassian.com/v2/mcp` | Jira: `createJiraIssue`, `searchJiraIssuesUsingJql`, `getAccessibleAtlassianResources`; Bitbucket code: `listCodeDirectory`, `getCodeFile` | `python -m integrations.mcp.login atlassian` |

* **Jira** (`integrations/jira/transport.py`): `McpJiraTransport` and `RestJiraTransport`
  implement the same two operations (find-by-label, create). Duplicate prevention lives in
  `services/jira_service.py` and is identical for both. `JIRA_TRANSPORT=auto` picks MCP
  once the Atlassian login exists.
* **Bitbucket** (`integrations/repository/bitbucket_mcp.py`): code reads go through MCP.
  Atlassian advertises `write:bitbucket` scopes, but branch/commit/PR tool names are only
  visible after login (the login command prints them); until they are mapped, those
  operations use the REST provider and fail with an explicit message if REST credentials
  are missing. No tool name is guessed.
* Adding another MCP server = one entry in `servers.py`.
