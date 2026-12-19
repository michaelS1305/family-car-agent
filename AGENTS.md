# Development agent instructions

Scope: this repository. Owner instructions for the current task determine authorization; these instructions are not permission to publish or operate live services.

## Start every task or new chat

1. Read [PROJECT_STATUS.md](PROJECT_STATUS.md).
2. Read root `WORK_STATUS.md` if it exists. It is local and must never be published. If absent, reconstruct only verified state using the structure below; do not invent history or approvals.
3. Read relevant component guides and [central documentation](docs/README.md).
4. Check current branch, HEAD, staged/unstaged changes and relevant untracked files. Preserve existing work.
5. Verify actual source/configuration/tests before relying on a document. Identify the active task, authorized scope, acceptance criteria and exact next step.
6. If owner instructions, code and documentation conflict, report the conflict. Do not settle it through unsupported assumptions.

## Work and authorization

- Use develop by default. Do not create branches, clones or worktrees without explicit approval.
- Do not commit, push, merge, force-push or deploy without approval. Production changes require explicit approval.
- Do not change external-service settings, run paid provider calls or test live services without approval.
- Never rerun already-applied migrations. Check the execution record and compatibility prerequisites; source filenames are not proof of live schema state.
- Preserve owner-local changes and ignored material, including local artwork and legal drafts. Do not reset, delete or overwrite unrelated work.
- Stay within approved scope. Apply [proportionate design](#proportionate-design) across the project.
- Preserve compatibility between Backend, database, Android, iOS and website. Respect the documented permission, idempotency, recovery and consent boundaries.
- Before authorized staging/commit, inspect exact paths and the staged diff. Never force-add `WORK_STATUS.md`, legal drafts, local artwork, credentials or private operational records. Broad staging is not permission to include them.

## Proportionate design

- Choose the simplest solution that meets approved requirements. Reuse suitable infrastructure. Require demonstrated need for extra layers, services, dependencies, abstractions or mechanisms. Avoid speculative design for unapproved features.
- Weigh maintenance cost, code complexity and resource use. Justify duplicate logic or safeguards. Preserve justified defense in depth, security, reliability, atomicity, consistency, performance and test quality.
- Require evidence of benefit before rewriting or optimizing. Never set artificial reduction targets for lines, files or components.

## Verification

This is a permanent definition of done across Backend, database, Android, iOS, website, smart agent, integrations and infrastructure. Scale effort to risk, complexity and affected consumers. Judge tests by the defects they can expose and business rules they cover. Test counts and green runs alone cannot establish correctness.

- Derive expected outcomes independently from approved requirements, policy and contracts. Challenge existing tests, fixtures and assertions for shared implementation assumptions.
- Exercise realistic user journeys and state transitions. Include applicable successes, negative cases, boundaries, authorization, concurrent operations, duplicates, partial failures, recovery and unexpected event ordering.
- Prefer proportionate integration with real components where feasible. Never mock away the behavior under test. For critical mechanisms perform focused mutation testing or controlled fault injection in isolation. Verify failures for the intended reasons, report surviving faults and remove temporary changes.
- Never weaken assertions, change expectations to accommodate defects, hide failures or skip tests to obtain a pass. Investigate failures and distinguish product regressions, pre-existing failures and environment limitations. Within authorization fix the root cause and add a regression test. Otherwise report and request the required decision.
- Distinguish unit, integration and simulation results from physical and live verification. State assumptions, coverage limitations, untested scenarios and unresolved findings.

Report local/static, synthetic PostgreSQL, CI, simulator, physical and live-provider checks separately. State counts and which tests passed, failed, skipped or were not run. A local implementation is not a release or live verification. Do not declare completion while acceptance conditions remain unmet.

## Maintain the local work record

Update root `WORK_STATUS.md` when it exists:

- At the start of a task and after a significant decision/approval.
- After a completed stage or substantial code change.
- After receiving test results.
- After each authorized commit, push, merge or deployment.
- When a new blocker/finding appears.
- Before finishing a task or handing work to another chat.

Do not wait until the end of the whole task. Edit existing sections rather than accumulating repeated diary entries; condense completed work while preserving useful decisions/evidence. A recorded approval has its original scope and is not blanket authorization for a new action.

Use these sections when creating or reconstructing the record:

1. **Current snapshot:** update time/timezone, branch, SHA, recovery point, active task/stage, local changes.
2. **Work plan:** ID, task, status, dependencies, closure criteria, next action.
3. **Active task:** goal, approved scope, requirements, steps, acceptance, decisions, actions done/remaining, exact next step.
4. **Changes and publication:** files/components, uncommitted work, commit IDs, push/merge/CI, verified deployment state, artifacts, owner actions.
5. **Tests and acceptance:** numerical results, failures/skips/not-run checks, environment limits, remaining checks and owner-reported physical acceptance.
6. **Decisions and blockers:** significant decisions, unresolved questions/findings, deferred work with reasons and approved future tasks.
7. **New-chat handoff:** goal, completed work, approved/not-approved actions, protected scope and next action.

Use consistent statuses: טרם התחיל; בתכנון; ממתין לאישור; בביצוע; ממומש מקומית; בבדיקות; ממתין לפרסום; הושלם; חסום; נדחה. Code written is not sufficient for הושלם. Mark unknown facts explicitly and distinguish owner reports from directly verified evidence.

## Maintain permanent documentation

Update PROJECT_STATUS.md and the relevant depth/operating guides when changes affect architecture, API/DB contracts, product behavior, capabilities added/removed, build/test/sign/release procedures, configuration requirements or an architectural decision. A small fix that leaves the documented contract unchanged does not require rewriting permanent docs; work progress still belongs in WORK_STATUS.md.

Document responsibilities: README presents the product; PROJECT_STATUS describes architecture/capabilities; AGENTS defines work rules; WORK_STATUS tracks local work; docs contains central operating guides; component documents hold detailed contracts. Link rather than duplicate. Public documents must not become operational diaries.

## Public-repository confidentiality

Public documents must contain no secrets/credentials, personal or user/Production data, internal financial figures, open security findings, unnecessary incident details, unapproved internal business plans or unnecessary account/resource identifiers. Use names of settings, not their secret values. Removing content from the current tree does not remove it from Git history; do not rewrite history without explicit approval.

WORK_STATUS.md is also not a secret store: never record tokens, passwords, private keys or unnecessary personal information. Internal decisions, summarized blockers and recovery points are allowed there. Keep `/WORK_STATUS.md` ignored and untracked; verify both, including before any authorized broad staging. If it is already tracked, stop and report rather than assuming `.gitignore` repairs that state.

## End a significant stage

Summarize changes, test outcomes, limitations and blockers; update the local work record and permanent docs where necessary. State remaining work and the next action. Wait for owner approval whenever the next step requires it; do not perform an unapproved publication, live operation or scope expansion.
