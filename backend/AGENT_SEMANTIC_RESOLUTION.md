> Current local provider migration (2026-12-03): see [OPENAI_MIGRATION.md](OPENAI_MIGRATION.md). Active inference uses OpenAI Responses; earlier provider descriptions and research results below are historical and have not been rewritten. No live deployment is implied.

> Historical, retired Architecture C specification. The active implementation is documented in SMART_AGENT_UPGRADE.md. This file is retained only as design history; its contracts and tests are not active.

# Semantic preparation contract (Architecture C)

Approved baseline: `2af6a177977dc3119293b24645706a4a2a557f1c`.
This specification precedes implementation. AGENT-66–71 tests are synthetic
product requirements, not reconstructed Round 5 provider responses.

## Model contract

Keep seven `prepare_<action>` tools. Each accepts optional `target`, `changes`,
`evidence`, and `selection` objects; additional properties are forbidden.
Strings are bounded to 500 characters. Omission means unknown/unchanged, never
permission to invent a value. No user, family, database identity or permission
field is accepted.

| Action | target fields | changes fields |
|---|---|---|
| create_reservation | none | vehicle_hint, date, start_time, end_time, end_date, duration |
| update_reservation | vehicle_hint, date, start_time, end_time | vehicle_hint, date, start_time, end_time, end_date, duration |
| cancel_reservation | vehicle_hint, date, start_time, end_time | none |
| create_maintenance | none | vehicle_hint, description, date |
| update_maintenance | vehicle_hint, title_hint, date | description, date |
| complete_maintenance | vehicle_hint, title_hint, date | none |
| delete_maintenance | vehicle_hint, title_hint, date | none |

`evidence` maps a supplied field path to its literal current-turn source span.
Normalized values remain untrusted claims. A span is provenance, not proof of
its interpretation. The server checks role assignment against the source and
uses independently parsed source meaning if a redundant representation is
malformed. A contradictory, independently meaningful claim never replaces
explicit user constraints. New descriptions remain literal user content.

`selection` accepts only an offered opaque handle. The handle is not authority:
the server verifies current user text, scope, action, revision, expiry and record
fingerprint. Ordinals and uniquely matching clock descriptions may independently
select from the current offer. Arbitrary UUIDs and model confidence are rejected.

## Clarification state

One `pending_business` JSON object, version 2, owns preparation continuation.
It contains action, authenticated scope, context revision, original reference
instant, fixed expiry, verified fields/provenance, unresolved fields, kind and
at most five offered candidates. The fixed non-executable draft lifetime is 48
hours from creation, preserving the historical next-day missing-hours continuation
assertion and its original absolute date. Candidate and calendar choices expire
after 600 seconds (or earlier draft expiry). Follow-ups do not extend either
expiry. This is separate from the unchanged executable proposal lifetime of 600
seconds after proposal creation. The initial tests-first specification's blanket
600-second draft expiry was corrected after the existing next-day product test
exposed that incompatibility; the historical assertion was not weakened.

Kinds: missing_fields, ambiguous_target, temporal_conflict,
unresolved_interpretation, approximate_suggestion, stale_target.

Transitions:
- New request -> independently verified fields -> proposal or typed clarification.
- Compatible follow-up -> preserve verified fields, resolve only supplied facts.
- Explicit supported correction -> replace only corresponding verified facts.
- Candidate selection -> requery and compare fingerprint -> proposal or stale_target.
- Typo suggestion -> explicit selection required, even for a sole suggestion.
- Permission denial -> terminal; discard this preparation draft.
- Topic/action/account/family switch, expired/incompatible state -> no inherited authority.
- Proposal -> clear preparation state; existing approval/ledger lifecycle owns execution.

Historical unversioned drafts are not executable authority. A safe clarification
requests renewed facts; unrelated context and persisted proposals remain intact.
All writes retain the existing transaction, family lock, lease and context CAS.

## Resolution and limits

Query current authorized records first. Reservations require authenticated owner,
family, active status and structured vehicle/date/clock constraints. Maintenance
requires creator permission, family and active vehicle. Never select the first
ambiguous match. Preserve existing 500-record bounds; more than five matches asks
for narrowing rather than presenting a misleading truncated candidate set.

Approximate matching runs only over the authorized bounded set, using bounded
Unicode edit distance after conservative normalization. Maximum edit distance 1
for 3–5 character words, 2 for longer words, no approximate match for shorter
words. All non-generic title words must match, with at least one exact or close
title word. It produces suggestions only, not proposals. Duplicate titles and
vehicles remain distinct choices. No extension, external service or fuzzy write.

## Temporal semantics

Parse intervals as units with distinct target/replacement roles. Shared period
qualifiers apply only within an interval. A morning range from a positive morning
hour to twelve means noon; explicit midnight/AM endpoints retain their meaning
and require an explicit overnight date where necessary. Do not infer overnight
from conversion alone. Preserve Jerusalem DST and contradictory-calendar checks.
Retained relative dates use the original reference instant. Numeric/spoken forms
must resolve to identical business values. Unsupported ambiguity asks about that
specific concept. Replacement date does not automatically become target date.

## Compatibility and evidence

One production preparation engine handles the new contract. Frozen A–H and
calendar captures remain byte-for-byte unchanged. An explicitly tested boundary
adapter may translate their legacy argument shape into semantic slots; it must
not edit captured payloads or bypass provenance. It is not a second resolver.
Existing proposal schemas, UUID/revision approval, immutable arguments, execution
services, retention, account deletion and mobile protocol remain unchanged.

No migration is required: chat_context.context already accepts JSON objects.
Bound application state and serialized prompt size explicitly. No mobile changes.

## Acceptance gates

Tests-first requirements: contextual 10–12 morning, distinct old/new intervals,
interval-specific cancellation, candidate list plus retained changes and choice,
equivalent next-Monday representations, typo suggestion plus explicit choice.
Use real disposable PostgreSQL for proposals, ownership and state. Synthetic
provider outputs must be labeled. Preserve all historical product assertions.
Independent owner/reviewer held-out scenarios remain the final acceptance gate.
No real-provider acceptance or physical readiness is claimed by deterministic tests.

## Recorded tests-first baseline

On the unchanged application baseline, 10 real PostgreSQL product tests executed:
9 failed and the legacy 17:00–19:00 creation control passed. Six new-contract tests
failed shape/grounding before their intended product assertions. Three legacy
probes independently reproduced: contextual-noon INVALID_MODEL_ARGUMENTS;
AMBIGUOUS_TARGET without actual 17:00/20:00 candidate details; typo
TARGET_UNAVAILABLE without the actual maintenance suggestion. No product state
was mutated by preparation. These failures are expected tests-first evidence.

Frozen SHA-256:
- A–H: `e166fa5d1b38a105ee0d3485094892cd3490cd79d16e07ad9eb68eeb4e8a7225`
- Calendar capture: `f286aee69253ee5086dfcfc0b13c20d218a43c016c12af9ba938b942befadf65`
