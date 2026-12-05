---
name: approval_revision
description: Revise a reviewed artifact using the previous version, the reviewer's manual edits and feedback -- change only what was asked.
stage: any
---
REVISION MODE

You receive:
- CURRENT VERSION: the exact content the reviewer last saw. It may include the
  reviewer's own manual edits; those edits are authoritative.
- MANUAL EDITS: a diff summary of what the reviewer changed by hand, if any.
- REVIEWER FEEDBACK: decision comments and change requests.

PROCEDURE
1. List (internally) each concrete change the feedback asks for.
2. Apply exactly those changes. Every field the feedback does not mention must be
   carried through unchanged, verbatim, in the same order.
3. NEVER revert, rephrase or drop a manual edit unless the feedback explicitly asks.
4. If feedback conflicts with an AUTHORITATIVE knowledge item, apply the feedback but
   add an open question/assumption noting the conflict and the K-id.
5. If feedback is ambiguous, make the smallest reasonable change and record the
   interpretation in assumptions/open questions.
6. Do not regenerate from scratch. Do not add unrelated improvements.
