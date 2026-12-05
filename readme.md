# Agentic SDLC Platform

A web-based, approval-driven platform that automates the **early stages of the software
development lifecycle** at FundsIndia.

A product manager describes a feature once. The platform then drafts, in order:

1. a context-aware **PRD** (Product Requirements Document),
2. an editable **Jira epic + tasks** plan, which is then created in Jira,
3. **Web and Mobile Figma designs**, generated and reviewed independently, that reuse the existing design system.

AI does the drafting; **people make every decision**. Each stage stops at a review gate
where a reviewer can edit, comment, request changes, regenerate, reject or approve.
Approved work is saved as knowledge, so each new feature is drafted with the lessons of
the previous ones.

> **Further reading**
> - Architecture and design decisions: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
> - Review of the original Slack-based project: [`docs/ARCHITECTURE_ASSESSMENT.md`](docs/ARCHITECTURE_ASSESSMENT.md)

---

## Table of contents

- [Why this exists](#why-this-exists)
- [How it works (the 30-second version)](#how-it-works-the-30-second-version)
- [A feature's journey, step by step](#a-features-journey-step-by-step)
- [Key concepts](#key-concepts)
- [Who does what (roles)](#who-does-what-roles)
- [How the platform learns](#how-the-platform-learns)
- [Safety guarantees](#safety-guarantees)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Run it locally](#run-it-locally)
- [Configuration](#configuration)
- [Repository layout](#repository-layout)
- [API overview](#api-overview)
- [Extending the platform](#extending-the-platform)
- [FAQ](#faq)

---

## Why this exists

Turning a feature idea into work that engineers and designers can start on normally takes
several people and several rounds of rework:

- a PM writes the PRD,
- a tech lead breaks it into a Jira epic and tasks, then types them into Jira,
- a designer builds the screens in Figma,
- and every stage goes back and forth on review.

Most of that time goes into **drafting**, not deciding. This platform automates the
drafting and keeps the **decisions with people**:

| Without the platform                             | With the platform                                               |
|--------------------------------------------------|-----------------------------------------------------------------|
| PRD written from scratch each time               | PRD drafted from the request, attachments and past features     |
| Jira tickets typed in by hand                    | Jira plan generated from the approved PRD, edited, then created |
| Designs start from a blank canvas                | Designs generated in Figma using the existing design system     |
| Past decisions live in people's heads            | Approved decisions are stored and reused automatically          |
| Hard to see who approved what, and which version | Every version, comment and approval is recorded                 |

---

## How it works (the 30-second version)

```mermaid
flowchart LR
    REQ["Feature request<br/>+ attachments"] --> PRD["PRD"]
    PRD --> R1{"Review"}
    R1 -- "changes requested" --> PRD
    R1 -- "approved" --> JP["Jira plan"]
    JP --> R2{"Review"}
    R2 -- "changes requested" --> JP
    R2 -- "approved" --> JC["Create epic + tasks<br/>in Jira"]
    JC --> FD["Figma design"]
    FD --> R3{"Review"}
    R3 -- "changes requested" --> FD
    R3 -- "approved" --> DONE["Done"]

    KB[("Knowledge<br/>application docs · similar features · past decisions")]
    KB -.-> PRD
    KB -.-> JP
    KB -.-> FD
    DONE -. "approved work is saved" .-> KB
```

**In one sentence:** each stage is drafted by AI using company knowledge, checked by a
person, and only an approved stage feeds the next one.

---

## A feature's journey, step by step

Example request: *"Let investors pause a SIP for up to 3 months from the app."*

1. **Submit** _(PM)_\
   The PM fills in the **New Feature** form and attaches any supporting documents.
2. **Gather context** _(Platform)_\
   The platform collects relevant application knowledge, similar approved features and past decisions, and labels each item as *authoritative* or *historical only*.
3. **Draft PRD** _(AI)_\
   The AI writes the PRD. Claims marked as evidence must cite a knowledge item; otherwise they are downgraded to *assumptions*.
4. **Review PRD** _(PM)_\
   The PM reads it in the workspace, edits fields inline, comments, and either approves or requests changes. A revision keeps the PM's manual edits.
5. **Draft Jira plan** _(AI)_\
   From the **approved** PRD, the AI proposes an epic and tasks: priority, team, assignee, acceptance criteria and dependencies.
6. **Review Jira plan** _(PM / Tech lead)_\
   The PM or tech lead edits the plan and approves it.
7. **Create in Jira** _(Platform)_\
   The epic and tasks are created in Jira. Re-running never creates duplicates; keys and links are stored.
8. **Draft Web and Mobile designs** _(AI + Platform)_\
   Using the approved PRD, the Jira plan and the design system read from Figma, the AI writes a **web** design (desktop/tablet) and a **mobile** design (mobile frames) independently. Each version is rendered on its own Figma page, e.g. `FEAT-0007 / WEB / v1`.
9. **Review each design** _(PM / Designer)_\
   Web and Mobile each have their own feedback, **Revise**, **Approve** and **Reject** buttons and version history. Revising web never changes mobile, and every earlier version and its Figma page stays available.
10. **Learn** _(Platform)_\
    Approved PRD, plan and design become authoritative feature history for future requests.

If something fails, for example Jira is down or Figma is not configured, the stage shows
**failed** or **not configured** with a **Retry** button. Nothing is faked as a success.

---

## Key concepts

| Term          | Meaning                                                                                                                                                         |
|---------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Feature**   | One request moving through the pipeline. It has its own workspace page.                                                                                         |
| **Stage**     | One step of the pipeline: `prd`, `jira`, `design_web` or `design_mobile`. Stages are defined in a registry.                                                     |
| **Artifact**  | What a stage produces for a feature (one PRD, one Jira plan, one design spec).                                                                                  |
| **Version**   | An immutable snapshot of an artifact. AI output, manual edits, revisions and regenerations each create a new version.                                           |
| **Approval**  | A decision on **one exact version**. Editing an approved artifact removes the approval and reopens review.                                                      |
| **Gate**      | The point where the workflow pauses until a reviewer decides.                                                                                                   |
| **Knowledge** | Documents the AI uses as context: *application knowledge* (architecture, business rules, standards) and *feature history* (past requests, decisions, feedback). |
| **Promote**   | A reviewer action that turns a comment into an authoritative rule or correction.                                                                                |
| **Skill**     | A reusable Markdown procedure in `skills/` that tells the AI how to do a task (for example, `prd_generation`).                                                  |

---

## Who does what (roles)

| Role        | Can do                                            |
|-------------|---------------------------------------------------|
| `pm`        | Create features; review PRD, Jira plan and design |
| `tech_lead` | Review the Jira plan                              |
| `designer`  | Review the design                                 |
| `viewer`    | Read only                                         |
| `admin`     | Everything                                        |

Roles come from `PLATFORM_API_TOKENS` (format `user:role1|role2:token,...`). In
development, if it is empty, you are a local admin with no login.

---

## How the platform learns

The platform improves with use, but only from **trusted** input:

| Input                           | Becomes                                                 |
|---------------------------------|---------------------------------------------------------|
| Approved version                | **Authoritative** feature history, reused as guidance   |
| Rejected version                | Historical only, used as context but never as a rule    |
| Review comment                  | Historical feedback                                     |
| Comment a reviewer **promotes** | **Authoritative** business rule, decision or correction |

Knowledge documents have a status (`active`, `superseded`, `rejected`) and a version.
Re-uploading a changed document supersedes the old one, so outdated guidance is not used.
All indexed text, uploads and feature text go through PII and secret redaction first.

---

## Safety guarantees

- **People decide.** No stage moves forward without an approval from a user with the
  right role.
- **Approvals are tied to versions.** A stale browser tab cannot approve a version the
  reviewer has not seen.
- **No lost edits.** Edits use optimistic concurrency; a conflicting save returns `409`
  instead of overwriting someone else's work.
- **No duplicates.** Jira creation is idempotent (database key + Jira label), and a
  partial failure can be safely retried.
- **Survives restarts.** Workflow state is checkpointed in PostgreSQL; interrupted runs
  resume after a restart.
- **No LLM-written code runs in Figma.** The AI produces a validated design spec; a fixed,
  tested renderer turns it into Figma frames.
- **No destructive actions.** Jira issues are never deleted, and repository writes are off
  by default and never target the main branch.

---

## Architecture

```mermaid
flowchart TD
    WEB["Web app<br/>React + TypeScript"] -->|HTTP| API["API routers<br/>sdlc_platform/api"]
    API --> SVC["Services<br/>approvals · knowledge · history · context · jira · auth · security"]
    SVC --> DB[("PostgreSQL<br/>system of record + workflow checkpoints")]
    SVC --> WF["Workflow<br/>stage registry → LangGraph graph → durable runner"]
    WF --> LLM["LLM provider + Skills<br/>Gemini or OpenAI-compatible"]
    WF --> JIRA["Jira<br/>Atlassian MCP or REST"]
    WF --> FIGMA["Figma<br/>MCP client + render compiler"]
    WF --> REPO["Bitbucket<br/>read; guarded writes"]
    SVC -.-> QD[("Qdrant<br/>optional vector search")]
```

**Each stage inside the workflow graph:**

```mermaid
flowchart LR
    G["generate"] --> GATE{"gate<br/>(waits for review)"}
    GATE -- "changes requested /<br/>regenerate" --> RV["revise"]
    RV --> GATE
    GATE -- "approved" --> A["approved"] --> NEXT["next stage"]
    GATE -- "rejected" --> END["end"]
    G -. "error" .-> F["failed<br/>(retry resumes here)"]
    RV -. "error" .-> F
```

The gate reads the decision from the database, not from the request that resumed it, so
a forged or outdated resume cannot advance the workflow. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design.

---

## Tech stack

| Layer         | Technology                                                                   |
|---------------|------------------------------------------------------------------------------|
| Frontend      | React, TypeScript, Vite                                                      |
| Backend       | Python 3.13, FastAPI, SQLAlchemy, Alembic                                    |
| Orchestration | LangGraph with PostgreSQL checkpoints                                        |
| Database      | PostgreSQL (system of record), Qdrant (optional vectors)                     |
| AI            | Gemini by default, or any OpenAI-compatible endpoint                         |
| Integrations  | Jira and Bitbucket via Atlassian MCP or REST, Figma via the Figma MCP server |

---

## Run it locally

**Prerequisites:** Python 3.13 virtualenv at `.venv`, PostgreSQL 18, Node 26.
Optional: Qdrant (`docker start qdrant`) for vector retrieval.

```bash
cp .env.example .env                          # then fill in the keys (see Configuration)
scripts/setup.sh                              # dependencies, migrations, default knowledge, web deps
scripts/run_api.sh                            # API + workflow runner  → http://127.0.0.1:8787
scripts/run_web.sh                            # web app                → http://localhost:5173
scripts/test.sh                               # 47 backend tests + web typecheck

python -m integrations.mcp.login atlassian    # one time: Jira + Bitbucket via Atlassian MCP
python -m integrations.mcp.login figma        # one time: Figma MCP
```

Then open <http://localhost:5173>, click **New Feature**, and follow the workspace.

> **iCloud note.** This folder is on an iCloud-synced Desktop. Files that iCloud has
> evicted block reads, so the scripts keep Python bytecode outside the folder, and `.env`
> must be downloaded first (Finder → right-click → *Download Now*), or the scripts stop
> with an error.

---

## Configuration

Minimum settings in `.env`:

| Variable                                                      | Needed for                                                                                            |
|---------------------------------------------------------------|-------------------------------------------------------------------------------------------------------|
| `GEMINI_API_KEY`                                              | Any AI generation. Alternatively `LLM_PROVIDER=openai_compatible` with `LLM_API_KEY` and `LLM_MODEL`. |
| `PLATFORM_API_TOKENS`                                         | Real users and roles. Empty in development means local admin, no login.                               |
| `JIRA_PROJECT_KEY` + Atlassian MCP login                      | Creating Jira issues. REST alternative: `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`.              |
| `FIGMA_TARGET_FILE_KEY` or `FIGMA_PLAN_KEY` + Figma MCP login | Rendering designs.                                                                                    |
| `FIGMA_DESIGN_SYSTEM_FILE_KEYS`                               | Reusing the existing design system.                                                                   |
| `DESIGN_REQUIRED_TYPES`                                       | Design types that must be approved to complete a feature (default `web,mobile`).                      |
| `BITBUCKET_WORKSPACE` + Atlassian MCP login                   | Reading repository code for context.                                                                  |
| `BITBUCKET_USERNAME` + `BITBUCKET_API_TOKEN`                  | Creating branches and pull requests.                                                                  |

Missing integrations never fake success: the stage shows *not configured* or *failed*
with a safe **Retry** once configured. The **Integrations** page shows the status of each one.

---

## Repository layout

```
api/main.py           FastAPI entry point (uvicorn api.main:app)
sdlc_platform/
  db/                 SQLAlchemy models (system of record)
  services/           approval engine, knowledge/learning, context, Jira, features, auth, security
  workflow/           stage registry, LangGraph graph, durable runner, PRD/Jira/Design stages
  api/                thin routers + serializers
  schemas/            PRD document, Jira plan
ai_agents/
  llm/                LLM provider abstraction + Skills loader
  schemas/            design spec (v2) + evaluation schemas
  jira/               Jira REST client + ADF helpers
integrations/
  mcp/                generic MCP client, OAuth login, server list
  jira/               Jira transports (MCP and REST)
  figma/              Figma MCP client, render compiler, JS runtime, design service
  repository/         Bitbucket provider (REST + Atlassian MCP)
skills/               reusable procedures (Markdown) used as agent instructions
rag_knowledge/        seed application knowledge (Markdown)
migrations/           Alembic database migrations
web/                  React + TypeScript (Vite) frontend
tests/                pytest suite (fakes only at the LLM / Jira HTTP / Figma MCP boundaries)
scripts/              setup, run, test
docs/                 architecture notes
```

---

## API overview

All endpoints require `Authorization: Bearer <token>`, except in development auth mode.

| Method    | Path                                                     | Purpose                                                            |
|-----------|----------------------------------------------------------|--------------------------------------------------------------------|
| GET       | `/api/dashboard`                                         | Counts, recent features, activity                                  |
| GET, POST | `/api/features`                                          | List features / create one and start its workflow                  |
| POST      | `/api/features/{id}/attachments`                         | Upload supporting documents                                        |
| GET       | `/api/features/{id}`                                     | Workspace: stages, run, Jira issues, Figma links, related features |
| GET       | `/api/features/{id}/artifacts/{stage}`                   | Current version, history, approvals, comments                      |
| PUT       | `/api/artifacts/{id}`                                    | Manual edit (`base_version_id` required; `409` if stale)           |
| POST      | `/api/approvals/{id}/decision`                           | Approve, request changes, reject or regenerate                     |
| POST      | `/api/features/{id}/stages/{stage}/regenerate`           | Regenerate a stage                                                 |
| POST      | `/api/features/{id}/stages/{stage}/retry`                | Safely retry a failed stage                                        |
| GET       | `/api/features/{id}/designs/{type}`                      | Web or mobile design: status, latest / latest approved, history    |
| GET       | `/api/features/{id}/designs/{type}/versions`             | Version history (each with its own Figma page link)                |
| GET       | `/api/features/{id}/designs/{type}/approved`             | Latest approved version of that design type                        |
| POST      | `/api/features/{id}/designs/{type}/generate`             | Generate (or generate a new version after approval / rejection)    |
| POST      | `/api/features/{id}/designs/{type}/revise`               | New revision from feedback, for that design type only              |
| POST      | `/api/features/{id}/designs/{type}/versions/{v}/approve` | Approve that version (must be the one awaiting review)             |
| POST      | `/api/features/{id}/designs/{type}/versions/{v}/reject`  | Reject that version                                                |
| POST      | `/api/features/{id}/designs/{type}/render`               | Retry the Figma render of the latest version                       |
| POST      | `/api/artifacts/{id}/comments`                           | Add a review comment                                               |
| POST      | `/api/comments/{id}/promote`                             | Promote a comment to authoritative knowledge                       |
| GET, POST | `/api/knowledge/...`                                     | Documents, upload, search, supersede, ingest defaults              |
| GET       | `/api/integrations/status`                               | Status of LLM, Jira, Figma MCP, repository and retrieval           |
| GET, POST | `/api/repositories/...`                                  | Browse Bitbucket repositories                                      |
| GET, POST | `/api/features/{id}/repository/...`                      | Branch and PR linked to the feature's Jira keys                    |

---

## Extending the platform

- **Add a stage** (for example backend, Flutter or QA): append a `StageDefinition` in
  `sdlc_platform/workflow/registry.py` with its generate, revise and validate functions and
  reviewer roles. The workflow graph is built from the registry automatically.
- **Change how the AI does a task:** edit the matching Markdown file in `skills/`.
- **Add company knowledge:** upload documents on the **Knowledge** page, or add Markdown
  to `rag_knowledge/` and re-ingest. FundsIndia-specific business rules, API docs and
  schemas should be added here; the seed content is generic SDLC standards.
- **Add another MCP server:** add one entry to `integrations/mcp/servers.py`.
- **Use a different LLM:** set `LLM_PROVIDER=openai_compatible` with an endpoint and model.

---

## FAQ

**Does the AI make decisions on its own?**

No. It only drafts. Every stage needs a human approval before the next one starts.

**What if a reviewer edits the AI output and then asks for a revision?**

The revision starts from the version the reviewer saw, including their manual edits, and
is told which fields were edited by hand so it keeps them.

**What if an approved PRD is changed later?**

The approval is cleared and the PRD goes back to review. Once it is approved again, later
stages are regenerated as "upstream changed" revisions.

**What happens if the server restarts mid-workflow?**

The run resumes from its last checkpoint. Steps are idempotent, so nothing is generated
or created twice.

**Can it work without Figma or Jira configured?**

Yes. Those stages show *not configured*. A design can be approved as a spec only when Figma
is unavailable.

**Where does the AI's context come from, and can I trust it?**

From the knowledge base, labelled per item as *authoritative* or *historical only*. A PRD
claim without a valid citation is marked as an assumption.
