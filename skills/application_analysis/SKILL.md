---
name: application_analysis
description: Build the context pack for a feature -- relevant modules, rules, dependencies, similar features -- from retrieval and real sources.
stage: prd
---
This procedure is executed in code by sdlc_platform/services/context.py; it is
documented here so the steps stay reviewable and reusable by other stages.

1. Query APPLICATION knowledge (active documents only) with the feature title +
   description + business context. Prefer categories: business_rule, regulatory,
   module, api, database, workflow, architecture.
2. Query FEATURE HISTORY for similar features: approved PRDs, approved Jira plans,
   approved designs, decisions, promoted corrections (authoritative) and, separately,
   rejected drafts / raw feedback (historical-only, clearly labelled).
3. Record similar features as feature_relationships (type "similar", with score).
4. When repositories are configured, read real sources (README, top-level tree, API
   specs) from the repository provider instead of relying on embeddings. Current code
   and schemas are the source of truth over indexed copies.
5. Label every item with a short id (K1..Kn) so generated artifacts can cite it.
6. Never include credentials, customer identifiers or production data in the pack.
