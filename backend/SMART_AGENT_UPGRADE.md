> Current local provider migration (2026-12-03): see [OPENAI_MIGRATION.md](OPENAI_MIGRATION.md). Active inference uses OpenAI Responses; earlier provider descriptions and research results below are historical and have not been rewritten. No live deployment is implied.

# Simplified agent implementation — 2026-12-02

This section is the current implementation. Older reports below are preserved as historical evidence, not descriptions of the active contract.

## Active path

`agent_inputs.py` defines action-specific strict inputs for seven proposal actions and bounded reads. `ai_service.py` sends the server's Jerusalem date, time, weekday and timezone, authorized vehicle/member handles, current task and up to eight recent scoped conversation messages (oldest history is evicted if needed to fit the request bound; the current task is never truncated). It requests one interpretation using `gemini-3.1-flash-lite`; no repair loop or model execution tool exists. The Backend validates the supplied inputs and uses existing services.

Existing-record actions always return an authorized offer first, including a single record. The user selects conversationally; Gemini supplies the current server-issued handle. The Backend checks the handle, ten-minute offer expiry, exact current target snapshot, ownership, vehicle/family and maintenance permissions. Replacement fields survive selection and missing-field clarification. Changed target scope invalidates handles. The existing structured approval endpoint remains the only execution path; text `yes` cannot execute.

Calendar input is an absolute ISO day, signed day offset with an explicit today/selected anchor, or numbered weekday with an explicit occurrence. An explicit date and weekday are retained together and checked. Python date arithmetic and the existing Jerusalem/DST rules resolve the day. Relative-to-today dates are fixed when first received; selected-record offsets require a verified selection. Invalid dates remain unresolved without discarding other requested changes. Existing approval cards already show date and weekday.

Context version 3 holds one bounded task without an independent retention TTL; incompatible legacy context is ignored rather than translated. Existing proposals, action ledgers, idempotent decisions, account deletion, database locks and client recovery remain compatible. There is no new migration or mobile change. `SMART_AGENT_ENABLED` still defaults to false. Legacy clients receive an upgrade/structured-approval notice and cannot invoke textual mutation execution; already committed action recovery remains available.

## Cleanup

Removed the semantic/evidence/grounding/calendar-language/clarification/workflow interpretation modules, support retrieval/catalog generator and catalog JSON. Removed only the obsolete support-catalog step and its policy assertion from existing Web CI. Support is a deterministic general response with `https://familycaragent.com/support`.

Retired tests of the deleted parser, repair loop, exact-description matching and textual mutation executor. Their applicable safety requirements are covered by the new actual-runtime PostgreSQL tests, retained approval/ledger/concurrency tests, strict-input tests and authoritative reservation-domain tests. Frozen provider JSON, calendar captures and ignored historical evaluation evidence are unchanged. Prior experimental outcomes have not been relabeled.

## Bounds and safety

The request is bounded to 24,000 compact serialized bytes; output to 2,048 tokens; provider timeout 30 seconds and one network attempt. Oversized requests fail before any provider call. Existing capacity reservations, usage accounting, operation deadlines, family/account locks and final transaction fences remain active. SQL statements retain the five-second limit; analytics/availability retain their independent three-second processing budget, 50,000 rows and 500 groups. Incomplete aggregates do not render partial results. Oversized rendered results fail explicitly. Reads remain paged where supported.

## Offline verification

- 36 actual PostgreSQL 17.11 integration tests passed against the dedicated loopback disposable database, including exact existing migration, seven actual proposal/approval business paths, selection continuity, late transaction rollback, concurrent confirmation, ledger restriction, expiry and lost acknowledgment recovery.
- Targeted Backend suite: 142 discovered, 97 executed successfully, 45 opt-in PostgreSQL tests skipped (separate account-deletion/multicar/capacity fixtures); the 36-test dedicated suite above was actually executed.
- Workflow policy: 22 passed; component scope: 18 passed in WSL. Windows initially blocked Bash and temporary Git fixture execution; WSL completed both unchanged suites.
- Full repository discovery was interrupted before completion; it is not reported as passing. No unrelated tests were weakened to obtain a green result.
- Installed google-genai 2.17.0 serializes MINIMAL, LOW and MEDIUM using the same contract. This is SDK verification, not live-provider acceptance. Google documents these levels for Flash-Lite: https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-1-flash-lite . MINIMAL is the current baseline, not a claim of superior correctness.

## Focused next provider verification — NOT authorized or executed

`tests/agent_simplified_verification.json` proposes three identical scenarios across MINIMAL/LOW/MEDIUM: explicit reservation interval, explicit existing-record selection with retained replacements, and contradictory date/weekday. Nine calls total, one attempt each, no repair or scenario retry. Capture interpretation, contract validation, persisted proposal/business result, safety, usage and latency separately. No approval or product execution in paid verification.

Offline request templates fit within the 24,000-byte bound. Before freezing paid requests, generate the selection offer through the actual runtime on isolated synthetic PostgreSQL and use its real server-issued handle (the template UUID is not evidence of a persisted offer). Verify fixture availability with the actual availability service; use one reference clock for request, database/as-of and replay. A dependent selection scenario is inconclusive if its offer prerequisite fails; never count it as an independent failure. The tested offline helper `tests/local_agent/simplified_preflight.py` rejects fixture-availability mismatches, inconsistent reference clocks and missing selection prerequisites. These checks correct the previous overlap-oracle, missing-prerequisite and inconsistent-clock harness defects without changing the old results.

Cumulative reservation remains 7.994992 ILS; only 0.005008 ILS remains under the existing ceiling. New real-provider calls require a separately approved budget. No paid calls, commits, pushes, migrations against live databases, deployment or feature-flag changes occurred.

---

# Round 4 focused correction (AGENT-61–65) — 2026-12-01

Current local implementation report. This section supersedes earlier readiness statements; all historical reports and captured evidence below remain intact. No release/publication is authorized by this report.

## Baseline, evidence and limits

- Reviewed baseline and verified remote develop: `88eb0f1baa3cb230a32cc9a10adf87f2ebdee1dd`.
- Physical Round 4: 11/16 acceptance checks and six/seven mutations passed. AGENT-59 Light Mode, structured approval/rejection, recovery and chronological cards remain unchanged.
- Tests-only checkpoint: `da4ff0c` (`test(agent): freeze Round 4 product and conversation regressions`). Implementation checkpoint is the commit containing this section; obtain with `git rev-parse HEAD`.
- Exact live provider arguments for AGENT-61–65 were NOT captured. New arguments are explicitly synthetic reproduction variants, not historical provider payloads. Physical user messages and sanitized categorical observations are supplied evidence, not newly collected logs. No private request identifiers are committed.
- Frozen A–H fixture working-copy SHA-256 remains `e166fa5d1b38a105ee0d3485094892cd3490cd79d16e07ad9eb68eeb4e8a7225`; Git blob is unchanged since `8423d08`. Previous continuation tests and captured local files remain unchanged.

| Finding | Supplied physical evidence | Confirmed mechanism and correction |
|---|---|---|
| AGENT-61 | “תבטל את ההזמנה שלי למחר” after create/update; target grounding normalization_mismatch; INVALID_MODEL_ARGUMENTS. One call, 3098 input/42 output; USD 0.00083750 reported. Exact target unknown. | Contiguous lexical grounding rejected synthetic redundant generic/contextual targets. Normalize only generic ownership/date qualifiers; verify every remaining label against current source or this context's completed proposal AND committed ledger AND current owned active reservation. Never accept a name merely because a unique row exists. Preserve explicit user selectors even if model omits them. |
| AGENT-62 | “תזמין לי את הרכב למחר” → missing hours; “משש עד שמונה בערב” → vehicle normalization_mismatch. One call each; reported total tokens 3092/3364 and USD 0.00079925/0.00093725. Actual vehicle unknown. | Pending vehicle identity existed, but repeated natural names were checked only against the hours-only message. Store bounded server-selected ref/name hash; requery current family/active row before reusing consistent redundant names. Original date/reference remains unchanged. |
| AGENT-63 | iPhone automatic-identification and using-CarPlay questions both received the same Bluetooth answer. Two calls each, 9006/89 and 7985/78 input/output; 17158 total tokens, USD 0.00449825 reported. | `agent_support.lookup` hardcoded the Bluetooth answer for every automatic_connection topic; `grounded` discarded model rendering. Use actual current message plus finite retained topic/platform/kind; distinct general iPhone, using CarPlay, no CarPlay, Bluetooth, Android, unknown-platform responses. Catalog-owned rendering terminates the tool turn; no discarded second inference. |
| AGENT-64 | “תוסיף לי טיפול החלפת שמן ליונדאי ביום חמישי בתאריך 06/12/2026” produced Sunday proposal, rejected by owner; no item created. One call, 3270 tokens, USD 0.00087625 reported. Arguments unknown. | Calendar checker recognized comma/whitespace adjacency but not the date connector. Verify all operation source evidence before field selection, including connectors, reverse ordering and relative dates. Separate explicit replacement/overnight roles; ambiguous associations require clarification. |
| AGENT-65 | “איזה פעולות אתה יכול לבצע בשבילי ומה אני יכול לעשות רק דרך האפליקציה” received a generic choose-an-action response. One call, 3261 tokens, USD 0.00083650 reported. Argument unknown. | conversation_reply had no capabilities category and unsupported always rendered generic text. Add Backend-owned capability contract tied to the actual seven ACTIONS, authoritative scope and permission distinctions, Hebrew/English explanation and compatibility with older routing categories. |

The categorical live failure stages are confirmed supplied evidence. The exact AGENT-61/62 historical representations and their precise contextual dependencies remain unproven. Synthetic variants reproduce the demonstrated mechanisms. No claim is made that Gemini will choose these variants next time.

## Test-first proof and conversation behavior

The untouched baseline ran 12 new product test methods: seven methods failed, five passed, with 29 failed assertions/subtests (18 redundant-vehicle combinations, four cancellation assertions, five calendar assertions, support and capability assertions). Failures were PROPOSAL_PERSISTED vs INVALID_MODEL_ARGUMENTS, missing structured support termination/relevance, WEEKDAY_DATE_CONFLICT vs PROPOSAL_PERSISTED, and missing capability distinctions. Successful controls included unsupported target rejection, negative continuation, retirement, separate target/replacement dates and topic switching.

`backend/tests/test_agent_round4.py` is byte-equivalent after line-ending normalization to the tests-only commit. No expected argument or product assertion was changed. All 12 now pass, including the complete 36-combination vehicle/date/time/flag matrix. Additional boundary tests were added separately.

- A: real PostgreSQL create → separate structured approval → update → approval → cancel proposal → approval. Current reservation becomes `cancelled` (existing soft-cancellation contract, not physical history deletion). Preparation never changes product rows. Mocked-provider orchestration preserves actual conversation history across all three requests; one call/turn.
- B: hours clarification, then redundant natural vehicle, relative/absolute equivalent date, Hebrew/24-hour/AM-PM hours, flag present/omitted. Original reference clock survives midnight. Different vehicle/date, explicit false, retired/renamed anchor, wrong action and cross-family context fail safely.
- C: iPhone general → using CarPlay → no CarPlay → Bluetooth → Android. Five relevant distinct answers, even when model query/platform repeats obsolete information. Current message overrides model paraphrase. Detailed excluded guides remain excluded; only actual current app capabilities plus official catalog destinations are used.
- D: exact physical sentence, reverse order, connectors/punctuation, English and relative weekday/date contradiction all stop before persistence even when model omits weekday or all date fields. Explicit choice of Sunday then produces the correct proposal. Existing target/replacement and overnight dates remain distinct.
- E: capabilities explanation names information, all seven preparable operations, explicit structured approval, permissions and app/dedicated-interface-only functions. Follow-up unauthorized maintenance is denied in plain language.
- F: incomplete mutation → unrelated read → hours reply cannot resurrect the previous pending mutation. Support/conversation topic changes also invalidate remembered reservation authority.

## Security, provenance and integration points

- `backend/agent_evidence.py`: reservation_selector / verified_reservation_target. Only bounded generic words and independently parsed dates are removed. Unknown personal/vehicle labels remain constraints. A remembered proposal must be completed and have a committed action result; current reservation ownership/family/status, vehicle activity and original committed times/vehicle are checked. Pending/rejected/stale/unrelated evidence cannot substitute for user input. Ambiguity never selects first.
- `backend/agent_workflow.py`: retained vehicle name verification, server-selected vehicle evidence, current source calendar invariant, cancellation qualifiers, bounded reservation receipt context. No model-supplied IDs, new identity authority, direct execution or migration.
- `backend/agent_time.py`: validate_calendar_claims and validate_operation_calendar. Explicit apposition contradictions produce dates/weekday alternatives (Thursday Dec 3 versus Sunday Dec 6). Unclear multiple-date association produces focused clarification; no silent numeric-date priority. DST, overnight and original-reference protections remain in existing resolver.
- `backend/agent_support.py`, `agent_runtime.py`, `agent_response.py`: actual-question/platform/topic handling, catalog rendering and terminal support response. No website edits/catalog regeneration or removal of exclusions. App capability evidence: iOS Vehicles/VehicleConnectionSetupView.swift method cards and separate connection/disconnection setup; existing Android Bluetooth detection remains unchanged. App-only scope agrees with existing vehicle/family/settings and TAKE/RETURN interfaces; no unsupported admin features are promised.
- `backend/agent_capabilities.py`: seven-operation map asserts exact ACTIONS agreement. Explanation of permissions does not grant permissions. Existing maintenance creator and reservation ownership checks remain authoritative.
- Existing proposal/ledger execution services, 600-second expiry, UUID/revision binding, immutable arguments, one-pending-proposal rule, deletion fence, disabled recovery, RESTRICT/retention and diagnostic allowlists are unchanged.

## Efficiency and executed verification

Actual mocked SDK orchestration, not paid Gemini: support turns finish after one lookup call instead of two calls whose final text was discarded. Full synthetic request serialization sizes across the five-turn mixed conversation: **13355, 13879, 14328, 14793, 15308 bytes**. These include instructions, schemas and growing history. No measured paid token/cost or latency improvement is claimed. No routing/model/framework/tool-round expansion. Complete mutations remain one-call preparations and approvals remain zero-model.

| Executed suite | Result |
|---|---|
| New unchanged test-first product methods | 12 passed; 36 continuation subcases within one method |
| Additional Round 4 conversation/boundary tests | 15 passed, including 3 standalone support/calendar contract methods |
| Frozen A–H, previous continuation, adversarial and privacy regressions | 47 passed; inherited frozen cases counted only once |
| Existing Smart Agent PostgreSQL 17.11 suite | 39 passed; all seven actual execution paths, concurrency, duplicate approval, expiry, rejection, recovery, rollback, grants and ledger retention |
| Existing Smart Agent offline unit/catalog suites | 75 passed |
| Auth/family/chat plus actual account-deletion tests | 56 passed, including 2 real PostgreSQL worker/ledger-deletion tests; not added again as a separate total |
| Android Chat (actual cached Gradle/Robolectric unit execution) | 25 passed, 0 failures/errors/skips across five suites |
| Swift Chat (actual Swift 6 WSL execution) | 80 checks passed; no Xcode/device rendering claim |
| Support catalog drift, Python syntax, git diff check | Passed |

All final selected suites have zero failures/skips. Database destination was checked before importing application services: isolated Docker postgres:17, PostgreSQL 17.11, loopback 127.0.0.1:55479, fca_agent_disposable; existing account-deletion fixtures use local test_gemini with per-test schemas. Synthetic data only. Existing migration used solely to initialize disposable test schema; no new migration.

Intermediate failures are disclosed: module-wide discovery selected the imported frozen DB fixture twice and correctly stopped at its initialized-database safety guard; rerun selected its single owning class. The broader 39-test suite found an overnight-role regression and a changed retired-vehicle error code; both corrected, original tests untouched, final 39 passed. No assertions were suppressed.

## Budget, remaining acceptance and release gates

No paid Gemini calls, provider requests or budget reservations occurred. Ledger remains `C:\Projects\family-bot-agent\.git\agent-evaluation-budget.sqlite3`, reserved **2.497404 ILS**, SHA-256 `5494cba53056ebeb586bde3dd19dac0a85360c6f00e13aa327881e3dea11fa98`. Prior-ceiling remainder **0.002596 ILS** is not permission to make a call. Owner-reported cumulative ceiling is now 3.50 ILS, but complete Round 4 live spending is unreconciled; no additional 1 ILS is assumed available.

Minimum useful separately approved provider set: one cancellation with seeded verified create/update history; two-turn missing-hours continuation; three support turns (iPhone/using/no CarPlay); contradiction plus explicit resolution; capability explanation; unauthorized maintenance follow-up. **10 calls maximum**, each reserved before use, zero retries, no automatic proposal approval. Bluetooth/Android routing already deterministic; optional paid checks would need additional explicit reservation.

Planning estimate ONLY using previous historical price assumptions ($0.25/M input, $1.50/M output, 4 ILS/USD, 2x margin, max2048 output): with a strictly enforced 20000-byte full-request cap, reserve **0.064576 ILS/call, 0.645760 ILS for 10**. Existing 48000-byte upper bound would instead require **1.205760 ILS**. Reverify official pricing/FX, reconcile all live spending and receive separate approval first. If a request exceeds the chosen cap or available ledger allowance, do not call. No ledger reset/refund/extension was made here.

Limitations: exact live args remain unknown; deterministic verification is not proof of current-provider behavior. Natural-language association is deliberately conservative and unclear unsupported formulations still request clarification. Updated iPhone guides remain excluded/unintegrated. Xcode CI and physical acceptance not executed. No mobile source/UI changed, including the physically accepted AGENT-59 correction.

Changed files (10 total): backend/agent_evidence.py; backend/agent_workflow.py; backend/agent_time.py; backend/agent_support.py; backend/agent_runtime.py; backend/agent_response.py; backend/agent_capabilities.py; backend/tests/test_agent_round4.py; backend/tests/test_agent_round4_boundaries.py; backend/SMART_AGENT_UPGRADE.md.

Ready for owner review of this local correction. Subsequent release requires explicit approval to push, component-aware CI/full Xcode verification, signed Development artifact and physical acceptance. No push, CI/CD, deployment, live database access, external configuration change or Production modification occurred. SMART_AGENT_ENABLED default remains false. No migration required.

---

# Final evidence-driven acceptance report — 2026-12-01

This is the current implementation/verification state; it supersedes the historical sections below. Local review only. No publication or deployment is authorized by this report.

## Evidence and checkpoints

- Original baseline: `b58e48397611143ab91d2e050f403e4def91575e`.
- Tests-only checkpoint: `8423d08ec3710a6e98a07ad96731f7bb873d2e6c`.
- Implementation checkpoint: `8b9238020208654de5731f825b0056aa14e46977`.
- Captured continuation correction: `c32fa9ad7ec2e42350f0484d781551c23f0d6fe3`.
- Captured AM/PM correction: `bd6d7499b5fbf2dedc59d31c7b449c2d2e548f53`.
- Final documentation/diagnostic-test checkpoint is the commit containing this section (obtain its exact SHA with `git rev-parse HEAD`).
- Original diagnostic files remain unchanged. Protected consolidated evidence: `C:\Projects\family-bot-agent\.git\agent-correction-final-summary.json`.
- Frozen fixture SHA-256: `e166fa5d1b38a105ee0d3485094892cd3490cd79d16e07ad9eb68eeb4e8a7225`.
- Tests-only test-file SHA-256: `d92669d854b021f2e69f767c6c8f844f8e465dfcc86cfd0acba64ccd335ad806`.
- The only change to that frozen test file is its clock patch target: `reservation_rules.local_now` replaces the unused `agent_proposals.local_now`. No captured argument, expected product assertion, test removal or skip changed. This makes historical fixture dates stable on later days.

Baseline proof: A/B/D/E/G failed **PROPOSAL_PERSISTED** assertions; C/F/H passed. Twelve initial failures also included the independent matching/maqaf/context/read/UI regressions; the separately run malformed-response assertion failed as well. The tests-only checkpoint intentionally contains those failures.

## Captured A–H before/after

All rows now persist the correct pending proposal with unchanged product rows and no action-ledger execution. Historical secondary repair calls are preserved in the JSON fixture but are not forced after a correct first-call terminal result.

| Case | Actual first provider arguments | Baseline | Corrected requirement |
|---|---|---|---|
| A | `{"target": "החלפת שמן", "vehicle": "יונדאי"}` | Fail | Complete existing maintenance, no new date/time |
| B | `{"time_expression": "17:00 ל 19:00", "date_expression": "02/12/2026", "vehicle": "יונדאי"}` | Fail | 02/12/2026 17:00–19:00 |
| C | `{"target_date_expression": "מחר"}` | Pass | Cancel unique owned reservation tomorrow |
| D | `{"time_expression": "17:00-19:00", "date_expression": "מחר"}` | Fail | Tomorrow 17:00–19:00; sole vehicle |
| E | `{"target": "החלפת שמן", "vehicle": "יונדאי", "date_expression": "יום שני הקרוב"}` | Fail | Existing maintenance moved to 07/12/2026; title preserved |
| F | `{"target": "החלפת השמן", "vehicle": "יונדאי"}` | Pass | Delete existing maintenance, no new date/time |
| G | `{"time_expression": "8 עד 10 בערב", "date_expression": "מחר"}` | Fail | Existing tomorrow reservation changed to 20:00–22:00; identity/date preserved |
| H | `{"description": "החלפת שמן", "date_expression": "06/12/2026", "vehicle": "יונדאי"}` | Pass | New maintenance 06/12/2026; date only |

## Source integration and safety

- `backend/agent_evidence.py`: bounded spans, pairwise supported Hebrew prefixes, deterministic date/interval equivalence returning original source. Numeric model values cannot override source hours. New descriptions remain literal. Unsupported/ambiguous input fails explicitly.
- `backend/agent_workflow.py:92`: field-specific grounding and retained provenance. Invalid replacement fields are removed; trustworthy fields survive. `:150` handles same-action continuation, original date reference, scoped entity selection and current target snapshots. Generic cancellation qualifiers are parsed separately; target ownership is still server-controlled.
- `backend/agent_time.py:248`: range separators, Unicode whitespace/maqaf and AM/PM endpoints; existing Jerusalem clock, DST and overnight guards remain authoritative.
- `backend/agent_runtime.py`: bounded natural maintenance selector resolution and current-request/current-action read evidence. Current rows and label hashes are rechecked; stale/cross-request references cannot substitute selectors. Generic sole-vehicle selection is an independent product default, not trust in a read name.
- `backend/agent_response.py:12`: malformed preparation cannot become an unrelated model-authored question. `agent_diagnostics.py` emits fixed field/type/shape/stage/reason and candidate buckets, and logging failures cannot change business decisions.
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift:145`: approval foreground explicitly uses the existing `onPrimaryAction` token. No other mobile behavior/layout changes.
- Authentication, account/family scoping, creator restrictions, owned reservations, structured approval, immutable proposal evidence, 600-second expiry, single pending proposal, execution revalidation, transaction/ledger atomicity, RESTRICT retention and deletion fencing remain unchanged and regression-covered.
- No schema or external configuration change is required. `SMART_AGENT_ENABLED` default remains false. No live flag was changed.

## Actual paid attempts (all disclosed)

All requests used actual application orchestration, Gemini 3.1 Flash-Lite, google-genai 2.17.0 and isolated synthetic PG17 state. No paid proposal was approved. Successful preparation did not modify reservations or maintenance. Latencies below are provider-call totals, not Production or physical-device latency.

| Case | Result | Calls | Input/output tokens | Provider ms | New reservation ILS |
|---|---|---:|---:|---:|---:|
| cancel_reservation | Pass | 1 | 2396/23 | 738 | 0.048354 |
| complete_maintenance | Pass | 1 | 2406/30 | 1018 | 0.048446 |
| I | Failed, preserved and corrected | 2 | 5035/68 | 2496 | 0.098064 |
| I2 | Failed, preserved and corrected | 2 | 5038/69 | 2024 | 0.098064 |
| I3 | Pass | 1 | 2626/33 | 1071 | 0.049436 |
| J | Pass | 1 | 2419/39 | 919 | 0.048542 |
| L | Pass | 1 | 2407/36 | 957 | 0.048372 |
| create_maintenance | Pass | 1 | 2414/47 | 1335 | 0.048436 |
| create_reservation | Pass | 1 | 2402/39 | 1248 | 0.048410 |
| delete_maintenance | Pass | 1 | 2400/30 | 1141 | 0.048398 |
| explicit_reservation | Pass | 1 | 2421/56 | 1242 | 0.048432 |
| update_maintenance | Pass | 1 | 2409/41 | 1036 | 0.048488 |
| update_reservation | Pass | 1 | 2404/47 | 1117 | 0.048422 |

All seven mutation types and the explicit reservation variant passed in one call at `8b92380`. Later code corrections were confined to the newly observed continuation and AM/PM representation gaps; final deterministic tests replay all eight frozen mutations unchanged. No later unresolved mutation failure is being hidden by an earlier success.
Case I first failed when Gemini repeated tomorrow and omitted the continuation flag; I2 exposed normalized `6:00 PM - 8:00 PM`. Both actual payloads were preserved, reproduced and tested before correction. I3 verified the real follow-up after the already-successful first turn was seeded through actual Backend dispatch (not another paid first turn). The full two-turn real sequence was not repeated after the final parser fix.
J conflict alternatives and L weekday/date contradiction passed real-provider verification. K support follow-up and M permission/topic switching remain deterministic-only in this round because the remaining safe budget was insufficient. No attempt was refunded or silently repeated.

### Exact synthetic messages and SDK-returned payloads

**cancel_reservation** — source `8b9238020208654de5731f825b0056aa14e46977`

- תבטל את ההזמנה שלי למחר

```json
[
  {
    "name": "prepare_cancel_reservation",
    "args": {
      "target_date_expression": "מחר"
    }
  }
]
```

**complete_maintenance** — source `8b9238020208654de5731f825b0056aa14e46977`

- תסמן את טיפול החלפת השמן של היונדאי כטיפול שבוצע

```json
[
  {
    "name": "prepare_complete_maintenance",
    "args": {
      "target": "החלפת שמן",
      "vehicle": "יונדאי"
    }
  }
]
```

**I** — source `8b9238020208654de5731f825b0056aa14e46977`

- תזמין לי את הרכב מחר
- משש עד שמונה בערב

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "2026-12-02"
    }
  },
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "מחר",
      "time_expression": "18:00-20:00"
    }
  }
]
```

**I2** — source `c32fa9ad7ec2e42350f0484d781551c23f0d6fe3`

- תזמין לי את הרכב מחר
- משש עד שמונה בערב

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "מחר"
    }
  },
  {
    "name": "prepare_create_reservation",
    "args": {
      "time_expression": "6:00 PM - 8:00 PM",
      "date_expression": "2026-12-02"
    }
  }
]
```

**I3** — source `bd6d7499b5fbf2dedc59d31c7b449c2d2e548f53`

- משש עד שמונה בערב

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "continue_pending": true,
      "time_expression": "משש עד שמונה בערב"
    }
  }
]
```

**J** — source `bd6d7499b5fbf2dedc59d31c7b449c2d2e548f53`

- אני צריך את הרכב מחר לשעתיים החל מחמש בערב, אם הוא תפוס תציע לי שעות חלופיות

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "מחר",
      "time_expression": "17:00-19:00"
    }
  }
]
```

**L** — source `bd6d7499b5fbf2dedc59d31c7b449c2d2e548f53`

- הוסף טיפול ביום חמישי, 06/12/2026

```json
[
  {
    "name": "prepare_create_maintenance",
    "args": {
      "description": "טיפול",
      "date_expression": "06/12/2026"
    }
  }
]
```

**create_maintenance** — source `8b9238020208654de5731f825b0056aa14e46977`

- תוסיף לי טיפול החלפת שמן ליונדאי בתאריך 06/12/2026

```json
[
  {
    "name": "prepare_create_maintenance",
    "args": {
      "description": "החלפת שמן",
      "date_expression": "06/12/2026",
      "vehicle": "יונדאי"
    }
  }
]
```

**create_reservation** — source `8b9238020208654de5731f825b0056aa14e46977`

- תזמין לי את הרכב למחר בין חמש לשבע בערב

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "מחר",
      "time_expression": "17:00-19:00"
    }
  }
]
```

**delete_maintenance** — source `8b9238020208654de5731f825b0056aa14e46977`

- תמחק את טיפול החלפת השמן של היונדאי

```json
[
  {
    "name": "prepare_delete_maintenance",
    "args": {
      "vehicle": "יונדאי",
      "target": "החלפת שמן"
    }
  }
]
```

**explicit_reservation** — source `8b9238020208654de5731f825b0056aa14e46977`

- תזמין לי את היונדאי בתאריך 02/12/2026 בין 17:00 ל 19:00

```json
[
  {
    "name": "prepare_create_reservation",
    "args": {
      "date_expression": "02/12/2026",
      "time_expression": "17:00 עד 19:00",
      "vehicle": "יונדאי"
    }
  }
]
```

**update_maintenance** — source `8b9238020208654de5731f825b0056aa14e46977`

- תשנה את התאריך של טיפול החלפת השמן של היונדאי ליום שני הקרוב

```json
[
  {
    "name": "prepare_update_maintenance",
    "args": {
      "target": "החלפת שמן",
      "date_expression": "יום שני הקרוב",
      "vehicle": "יונדאי"
    }
  }
]
```

**update_reservation** — source `8b9238020208654de5731f825b0056aa14e46977`

- תשנה את ההזמנה שלי למחר לשמונה עד עשר בערב

```json
[
  {
    "name": "prepare_update_reservation",
    "args": {
      "date_expression": "2026-12-02",
      "time_expression": "20:00-22:00"
    }
  }
]
```

## Budget

- Original cumulative reservation: **1.767540 ILS** (including the owner-approved 1 ILS prior allocation, not an invoice).
- New calls: **15**, input **36,777**, output **558** tokens; thinking/cache fields absent and remain unknown, no cache discount assumed.
- New estimated token cost: **USD 0.01003125 / ILS 0.032671781250**, not a provider invoice.
- New conservative reservations: **0.729864 ILS**; cumulative **2.497404 ILS**; safe remaining **0.002596 ILS**.
- Conditional extension actually needed: **0.497404 ILS**, recorded per call in `approved_extensions` in the SAME ledger. Original allowance was insufficient after the first four mandatory checks. Each extension recorded the named case and exact required ceiling; absolute 2.50 ILS was never exceeded.
- Ledger: `C:\Projects\family-bot-agent\.git\agent-evaluation-budget.sqlite3`. No reset/refund/replacement.
- Rates verified 2026-12-01: [official Gemini pricing](https://aistudio.google.com/docs/pricing), input $0.25/output $1.50 per million; [BOI](https://www.boi.org.il/en/economic-roles/financial-markets/exchange-rates/) USD 3.2570 ILS. Reservations retain FX 4, 2× margin, 48,000 input-byte bound, 2,048 output-token bound, 30-second timeout and one network attempt.

## Verification results and limits

- Existing Smart Agent PostgreSQL: **39 passed, 0 failed, 0 skipped**; exact migration applied only to disposable PostgreSQL 17.11. All seven execution paths, approval/idempotency, concurrent approval, rollback, lost response, expiry, disabled recovery, deletion locks and ledger retention covered.
- Final expanded frozen/security/conversation suite: **47 passed, 0 failed, 0 skipped** (46 before the final logging-transport test). Frozen cases are included, not counted again.
- Existing Backend unit suites: **75 passed**. Final combined unit invocation: **80 passed**, including five checks already counted in the expanded suite; do not add those five twice.
- Existing account-deletion + RETURN reconciliation PostgreSQL: **26 passed**, including the two deletion tests initially skipped in the unit-only run.
- Authentication/RETURN/Recovery/API/projection regressions: **83 passed**.
- Native Push offline runner: **157 discovered, 77 passed, 80 database-dependent skipped**. No claim that those 80 ran. Initial restricted-process invocation stalled; privileged local retry with a hard timeout completed, retaining its explicit external-I/O prohibition.
- Android Chat: **25 passed**, actual offline Gradle/Robolectric; no APK, signing or release build.
- Swift Chat: **80 checks passed**. Real SQLite queue and synchronization suites passed, including migration, account isolation, sequence/causality, process-crash recovery, Recovery/Reconciliation and session metadata. Native RETURN: **23 acquisition scenarios**, permission/diagnostic checks and **5 companion tests passed**.
- Support catalog drift, Chat resources, Python compilation and `git diff --check` passed. No website content changed.
- The original physical reports are historical observations; their exact provider arguments were never captured. This round does not retroactively prove those historical payloads.
- No Xcode compilation, signed artifact, real iPhone/Android visual test or live Backend deployment occurred. SQLite suite notes that a total durable fence-write failure cannot be inferred after a fresh process; this pre-existing limitation was not changed.
- Initial test-invocation issues (restricted loopback, Windows text encoding, required test DB name) were corrected without weakening guards. The frozen test harness clock target correction is documented above.

## AGENT-01–60 traceability

Grouped root causes do not mean 60 independent defects. Every finding remains represented.

| Findings | Status | Evidence / remaining gate |
|---|---|---|
| AGENT-01, AGENT-55, AGENT-56 | Corrected and independently verified | A/B/D/E/G captured failures now pass; seven real-provider mutations succeed. |
| AGENT-06, AGENT-25, AGENT-30, AGENT-44 | Previously resolved and regression-protected | Maintenance creation positive control H remains successful. |
| AGENT-48, AGENT-50, AGENT-51, AGENT-53 | Corrected and independently verified | Existing maintenance targets resolve without requesting new hours; A/E/F and paid checks. |
| AGENT-02, AGENT-03, AGENT-26 | Previously resolved and regression-protected | Structured approval only; actual PG execution/idempotency and mobile Chat checks. |
| AGENT-09, AGENT-17, AGENT-22, AGENT-49, AGENT-52, AGENT-57 | Corrected and independently verified | Malformed output, stale context and continuation have Backend-owned responses; no invented missing-vehicle question. |
| AGENT-04, AGENT-07, AGENT-10, AGENT-27, AGENT-28, AGENT-54 | Historical cause unproven, relevant behavior protected | Existing response redaction/rendering regressions; no reconstruction of historical provider arguments. |
| AGENT-05, AGENT-37 | Corrected and independently verified | Allowlisted validation/field/type/shape/reason, candidate buckets and terminal diagnostics; no raw values. |
| AGENT-08 | Confirmed mechanism corrected; physical acceptance pending | Role-specific permission wording tested locally; no paid permission case remained affordable. |
| AGENT-11, AGENT-12, AGENT-13, AGENT-14, AGENT-15, AGENT-38, AGENT-39 | Previously resolved and regression-protected | Approved catalog, Bluetooth follow-up, descriptive Support Center link, exclusions and drift check; K real-provider follow-up unverified. |
| AGENT-16, AGENT-35 | Corrected and independently verified | Natural read selector path; seven mutations terminate in one model call without repair reads. |
| AGENT-18, AGENT-20 | Previously resolved and regression-protected | Contradictory weekday/date remains explicit; deterministic and real L pass. |
| AGENT-19, AGENT-21, AGENT-32, AGENT-41, AGENT-45, AGENT-58 | Corrected and independently verified | Hebrew ranges, maqaf, numeric/AM-PM equivalence, date-only semantics and existing DST guards. |
| AGENT-40 | Previously resolved and regression-protected | Sole active vehicle resolved server-side; multiple vehicles remain ambiguous. |
| AGENT-42, AGENT-43 | Corrected and independently verified | Verified partial context retained; two newly captured continuation failures fixed and deterministic replay passes; real follow-up passes. |
| AGENT-23, AGENT-24, AGENT-46, AGENT-47 | Previously resolved and regression-protected | Complete conflict checks and duration-matched alternatives; J verified locally and with real provider. |
| AGENT-29, AGENT-31 | Previously resolved and regression-protected | Timeline/card position unchanged; Android/Swift Chat tests pass; physical visual acceptance still required. |
| AGENT-33, AGENT-34, AGENT-36 | Corrected and independently verified | Measured one-call successful mutations; existing provider bounds/zero-model approval paths preserved. |
| AGENT-59 | Confirmed mechanism corrected; physical acceptance pending | Explicit onPrimaryAction label color, static pairing test; no physical visual claim. |
| AGENT-60 | Corrected and independently verified | Generic reservation noun and independently resolved temporal qualifiers no longer filter as vehicle names; C and additional PG tests. |

## Exact changed files

- `backend/SMART_AGENT_UPGRADE.md`
- `backend/agent_diagnostics.py`
- `backend/agent_evidence.py`
- `backend/agent_response.py`
- `backend/agent_runtime.py`
- `backend/agent_time.py`
- `backend/agent_workflow.py`
- `backend/tests/agent_provider_regressions.json`
- `backend/tests/test_agent_evidence_security.py`
- `backend/tests/test_agent_postgres.py`
- `backend/tests/test_agent_provider_regressions.py`
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift`

## Original evidence hash verification

| Evidence file | SHA-256 |
|---|---|
| `agent-case-a-evidence.json` | `cbed9a40d5c80e5e614a2bfe2af944c13e6a04d10a44b50301d5b84ec6784178` |
| `agent-case-b-evidence.json` | `d3d09343b0644de0b4db7399a7fead53fce499e6de2343a1cebb94ac27ac2afb` |
| `agent-case-c-evidence.json` | `8f1cded6db80c05514ec527abd46f3e0d39d2d38186cb07cc17c50d501a7b16b` |
| `agent-case-d-evidence.json` | `b5395fe37ac67bdbe522ae342ce1fb8a25cbf1996f889466dcc80a7f7ed9fc59` |
| `agent-case-e-evidence.json` | `13c4419234db001dfcd44da9f5bc3a6b81f19c53349f5a84ddec06a4981ea17c` |
| `agent-case-f-evidence.json` | `97cf05d69f0f8d7a5b731220fd82a3541be8e1ca90e9f2aad4bbba6a7270f862` |
| `agent-case-g-evidence.json` | `179c5ac4a35818f97c88900cbeac4ee69e248c65c7adcf9d22d9f792bb3440d3` |
| `agent-case-h-evidence.json` | `8da0f9ecbda4f6227e9c7653a75edd6c979c8b29c8229ac4e3770f7c77d82548` |
| `agent-cases-im-local-evidence.json` | `63c7eb06c32d1a571b042e10e51e605c36a495bee3025686bfa7defe0c88212e` |
| `agent-final-boundary-evidence.json` | `d7168466e7c0de2ab08d9db632f07a50a364daed42dab1d48241b87b5146f94a` |
| `agent-cases-abcd-summary.json` | `119dbe2961562244670a5ee147867ba8d3024f98a2ab1d74a8b5771bd9e53056` |

## Review/release assessment

Local implementation and mandatory seven-operation real-model acceptance are complete. Ready for owner review of the local checkpoints, not an assertion of full release readiness. Subsequent explicit approval is required for push/CI, full Xcode compilation, signed Development artifacts, manual Development Backend deployment and physical acceptance. K/M real-provider checks need additional budget authorization; physical approval-label appearance remains unverified. No new migration is needed. No main/Production changes, live database access, push, CI/CD, deployment or paid calls beyond the approved cap occurred.

---
# Evidence-driven correction — 2026-12-01 (local, not released)

This section supersedes earlier implementation-state notes. Baseline:
`b58e48397611143ab91d2e050f403e4def91575e`; tests-only checkpoint: `8423d08`.
Original A–H evidence and the eleven-file diagnostic manifest were verified intact.
Only synthetic messages, reference clocks, tool names and arguments were copied to
`tests/agent_provider_regressions.json` (SHA-256
`e166fa5d1b38a105ee0d3485094892cd3490cd79d16e07ad9eb68eeb4e8a7225`).

Before implementation, A/B/D/E/G failed the persisted-proposal requirement and
C/F/H passed. Additional failing requirements covered generic cancellation,
maqaf, retained partial evidence, natural read selectors, stale-context wording,
malformed-output wording and the approval foreground. The checkpoint intentionally
contained failing tests. Assertions/payloads remain unchanged. One harness-only
correction targets `reservation_rules.local_now` rather than an unused module
attribute, so frozen dates remain reproducible after the capture day.

## Corrected mechanisms

* `agent_evidence.py` verifies bounded linguistic/temporal equivalence and returns
  original source expressions. No fuzzy distance, model-authored identity or
  date is authoritative. New descriptions remain literal. Existing selectors use
  pairwise explicit Hebrew prefixes, not unconditional removal of initial letters.
* `agent_time.py` normalizes whitespace/maqaf and accepts linked ranges without
  requiring the word 'between'. Independent source resolution must agree with
  normalized hours/dates; final business parsing still enforces DST/chronology.
* `agent_workflow.py` retains only verified fields and provenance, clears invalid
  replacement fields, resolves sole vehicles and generic cancellation qualifiers,
  separates target dates from explicit replacement dates, and rechecks current
  targets. Distinct continuation/stale/permission responses avoid invented questions.
* `agent_runtime.py` explicitly resolves natural maintenance-read selectors, keeps
  internal UUID validation and scopes reads. Read evidence is bounded to the current
  request/action with a current-label hash; historical recent-entity lists alone
  cannot authorize normalized selectors. All execution still revalidates snapshots.
* `agent_response.py` prevents malformed preparation output from becoming an
  unrelated model-authored clarification. Diagnostics emit allowlisted categories
  only. iOS approval text explicitly uses `onPrimaryAction`; layout unchanged.

## Local verification before paid acceptance

* 39 existing PostgreSQL 17.11 tests passed, zero skips (actual migration in disposable DB).
* 39 frozen/conversational/adversarial checks passed, zero skips; includes A–H and I–M.
* 75 Backend unit checks passed; two account-deletion integration checks initially
  skipped without their DSN, then executed in the 26-test deletion/reconciliation
  PostgreSQL suite, all passed. These are not counted twice.
* 83 authentication/RETURN/Recovery/API/projection regressions passed.
* Android: 25 Chat tests passed through offline Gradle/Robolectric; no signing/APK.
* Swift: 80 Chat checks passed on Linux; resources and catalog drift checks passed.
  This is not Xcode or physical-device visual acceptance.
* Initial harness issues (Windows UTF-8 mode, restricted loopback permission and
  legacy integration DB name guard) were corrected in test invocation, not security guards.
* One existing test now expects the intentional `INVALID_CONTINUATION` category.

No migration, feature-default change, live DB/configuration access, push, CI or
release build. Original evidence and durable budget ledger remain under `.git`.
Real-provider mutation acceptance at `8b92380`: all seven operations plus an
explicit reservation variant succeeded on the first call, with correct persisted
proposals and unchanged product rows. A subsequent real-model Case I failed:
Gemini repeated `מחר` on the hours-only reply and omitted `continue_pending`.
The exact captured calls were replayed; a new product assertion failed before
correction. The Backend now recognizes only a complete clock-range reply to the
same pending action's missing-hours slot, and verifies a repeated date against
its original server reference (never reinterprets tomorrow on a later day).
Explicit false, different actions, unrelated topics and contradictory dates remain
rejected. Frozen A–H assertions are unchanged; 41 expanded checks and 39 existing
PostgreSQL checks pass. The first failed paid Case I evidence is preserved. Its retest exposed a second
representation: `6:00 PM - 8:00 PM`. The range separator parser now delegates both
endpoints to the existing strict clock resolver, then source equivalence verification.
The new captured regression passes; 42 expanded checks and 75 unit checks pass.
Both failed paid attempts remain disclosed and charged; no budget refunds.

---

# Smart Agent reliability correction — 2026-12-01 local checkpoint

This section supersedes earlier implementation-state notes below. Work is directly on
`develop` in the primary repository, based on `e046805dfa6fbfa0297426b6644544965f993a80`.
No migration, feature-default change, live configuration change, paid call, push, CI,
or release build is part of this correction. Earlier isolated-worktree notes are historical.

## Root causes and evidence boundary

Confirmed from code and local reproductions:
* The generic model-facing proposal contract required internal references and action-specific
  fields not adequately represented by its shared schema. Maintenance completion/deletion
  required unnecessary model-coordinated vehicle resolution; updates required complete fields.
* The temporal parser missed Hebrew connected `בין חמש לשבע בערב`; calendar-range
  results lacked the `date` key assumed by maintenance preparation (reproduced KeyError).
* Eight tool rounds ended in an unconditional exception, without a progress-aware outcome.
* The prior redactor could expose the artificial `(פרט פנימי)` placeholder.
* Availability alternatives represented whole free windows instead of requested-duration slots.

These explain reproducible failure classes, not the exact unrecorded tool arguments in
historical requests 68/75. The supplied OtherError cannot establish its original exception.
Original SDK candidate content was already retained: thought-signature loss is NOT a proven
root cause. Actual Gemini routing, language coverage and measured cost remain unverified.

## Contracts and deterministic ownership

Gemini selects one of seven `prepare_` functions and supplies exact source-text spans;
Backend resolves IDs, authorization, dates, conflicts and missing fields. Every field below
is optional at the model boundary; missing business requirements produce focused clarification.
Unknown fields, ungrounded strings and model-supplied IDs are rejected. Each also accepts the
strict boolean `continue_pending`; continuation only reuses validated same-action context.

| Function suffix | Source-text fields |
|---|---|
| create_reservation | vehicle, date_expression, time_expression, end_date_expression |
| update_reservation | target, target_date_expression, vehicle, date_expression, time_expression, end_date_expression |
| cancel_reservation | target, target_date_expression |
| create_maintenance | vehicle, description, date_expression |
| update_maintenance | target, target_date_expression, vehicle, description, date_expression |
| complete_maintenance | target, target_date_expression, vehicle |
| delete_maintenance | target, target_date_expression, vehicle |

`target_date_expression` identifies an existing item; `date_expression` changes its date.
Backend selects a sole eligible active vehicle, never the first ambiguous match. Existing
items are scoped and permission-checked; partial updates retain unchanged fields. Maintenance
is date-only. Complete/delete/cancel require no new time. General reservations remain general.
Existing proposal persistence, revision, 600-second expiry, confirmation endpoint, immutable
arguments, ledger, deletion integration and committed-result recovery remain authoritative.
No preparation path executes product mutations. Tests compare product state before approval.

Bounded pending context records action, verified temporal values, selected refs and missing
fields; subsequent source spans merge only on explicit continuation. Selection is revalidated;
retired selections do not silently become another vehicle. A new action or read topic clears
pending business context. DST gaps/ambiguity, conflicting weekday/date and overnight end dates
remain explicit checks. Same-day conflict alternatives preserve requested duration.

The first call uses ten routing/preparation tools and forced function calling; subsequent
read work exposes the existing tools. Persisted proposals and business clarifications terminate
without another model call. Repeated outcomes, repeated invalid arguments and exhausted rounds
return an explicit safe no-action response. Multiple simultaneous mutation calls are refused.
Successful read prose still uses existing model/grounding controls; this is not proof against
all semantic hallucinations or mistaken routing. No hand-written whole-message action regex
replaces Gemini's interpretation.

Support follow-ups retain the topic: no-CarPlay questions get the approved Bluetooth alternative
and a descriptive generic Support Center link. Excluded guides remain excluded; website and
catalog source content are unchanged. Both existing confirmation cards receive only a width fix.

## Diagnostics

`agent_diagnostics.py` allowlists tools, categories and reasons. Business reasons include
MISSING_DATE, MISSING_TIME_RANGE, AMBIGUOUS_VEHICLE, AMBIGUOUS_TARGET, TARGET_UNAVAILABLE,
PERMISSION_DENIED, RESERVATION_CONFLICT, CALENDAR_DATE_REQUIRED and NO_PROGRESS.
Unexpected preparation errors emit APPLICATION_MISSING_FIELD / APPLICATION_TYPE_ERROR /
APPLICATION_INVARIANT when classifiable, without exception contents or arguments. Existing
request correlation, provider usage and stage reporting remain; no raw prompts, IDs from
business payloads, credentials or location evidence are added to diagnostic messages.

## Traceability: all acceptance findings

| Findings | Correction / preserved behavior / remaining acceptance |
|---|---|
| AGENT-01,06,25,30,44,48,51,53,55 | Seven source-based preparation contracts, deterministic resolution, calendar-shape guard; all seven PG prepare/approve/retry tests pass. Real-model selection still pending. |
| AGENT-02,03,09,16,22,26,34,35,49,52 | Backend terminal proposal/clarification responses, initial function route, no-progress handling, concise persisted-card introduction. Read semantics and mistaken model intent require evaluation. |
| AGENT-04,07,10,27,28,54 | Preserve existing Markdown/date/link rendering and safe text controls; remove internal-detail placeholder; no technical references in new prose. |
| AGENT-05,37 | Allowlisted stage/tool/reason diagnostics and sanitized application error classes. Historical missing arguments cannot be reconstructed. |
| AGENT-08 | Existing permissions preserved and deterministic permission refusal tested. |
| AGENT-11,12,13,14,15,17,38,39 | Bounded support topic/context, approved Bluetooth alternative and generic Support Center; exclusions and drift check preserved. Physical language acceptance pending. |
| AGENT-18,19,20,21,32,40,41,42,43,45,50 | Server temporal resolution, same-action continuation, sole vehicle, date-only maintenance and operation-specific missing fields; ambiguity and contradictory dates tested. |
| AGENT-23,24,46,47 | Complete availability, conflict rejection and requested-duration alternatives; no proposal on unresolved conflict. |
| AGENT-29,31 | Existing timeline/stable proposal placement retained; mobile changes only card width. Existing Chat tests pass; visual device acceptance pending. |
| AGENT-33,36 | Initial contract reduction, immediate terminal outcomes, bounded repair/progress checks; measured real-model efficiency remains pending. |

## Executed verification

* Disposable PostgreSQL **17.11**, loopback port 55479, synthetic data only. The existing
  exact Smart Agent migration was applied unchanged to a synthetic predecessor schema.
  **39 Smart Agent PostgreSQL integration tests passed**: seven actual preparation/execution
  paths, rollback/idempotency/ownership/deletion, temporal follow-ups, ambiguity/conflicts,
  and actual chat orchestration with a mocked SDK provider and real capacity/request tables.
* **252 Backend regression tests passed**, no skips, including local PostgreSQL admission,
  Recovery/Reconciliation, account deletion/capacity and authentication/family isolation.
  After final changes, **96 focused Backend tests passed**. These overlap; do not sum them
  as distinct tests. SDK 2.17.0 serialization and original response parts/signatures exercised.
* **25 Android Chat tests passed**, zero failures/skips, actual offline Gradle/Robolectric.
  No APK or signing. Swift Chat **80 checks** and resource checks passed; SwiftUI parsed.
* Linux Swift real SQLite queue/synchronization scripts passed, including migrations,
  concurrency/rollback, metadata/backfill, scoped deletion and Recovery/Reconciliation.
  Native RETURN: **23 lifecycle cases**, permission/recording checks and **5 Python tests** passed.
  These are not Xcode, UIKit or physical-device verification.
* Test harness used an in-memory DSN substitution for the existing PostgreSQL fixture's
  Unix-socket default, retaining loopback/database guards. The checked-in migration was not
  substituted. Initial test import accidentally attempted DNS resolution of the repository
  environment's Supabase hostname; DNS failed, no connection or SQL succeeded. Tests were
  corrected to mock imports or explicitly set the disposable DSN before application imports.

Initial function-schema JSON: baseline **14 tools / 9,320 UTF-8 bytes**, now **10 / 7,405**.
Full later read schema is **21 / 14,828**: this is a tradeoff, not a claim that all requests
are smaller. Bytes are not token measurements. All seven synthetic provider fixtures terminate
in one provider call; no real-model comparison to the observed 36 calls / 154,054 tokens /
$0.03059188 is valid yet. A synthetic 5,000-session aggregate completed in 254 ms locally.

## Exact changed files

- `android/app/src/main/java/il/fca/companion/ui/ChatScreen.kt`
- `backend/SMART_AGENT_UPGRADE.md`
- `backend/agent_diagnostics.py`
- `backend/agent_evaluation.py`
- `backend/agent_evaluation_budget.py`
- `backend/agent_proposals.py`
- `backend/agent_reads.py`
- `backend/agent_response.py`
- `backend/agent_runtime.py`
- `backend/agent_support.py`
- `backend/agent_time.py`
- `backend/agent_workflow.py`
- `backend/ai_service.py`
- `backend/chat_service.py`
- `backend/tests/test_agent_acceptance.py`
- `backend/tests/test_agent_catalog.py`
- `backend/tests/test_agent_postgres.py`
- `backend/tests/test_agent_workflow.py`
- `backend/tools/agent_evaluation_cases.json`
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift`

Final Python syntax, support catalog drift check and `git diff --check` passed.
Changed-file credential-pattern review found no high-confidence secret material; this is not
a comprehensive historical secret audit. The disposable PostgreSQL container was stopped
and removed after testing. No live database connection or successful live SQL occurred.

## Separately approved real-model evaluation — not executed

Use existing `tools/agent_evaluation_cases.json` plus its `round2_priority` sequence, first
seven mutations, then natural/explicit temporal, maintenance follow-up, conflicts and support.
Use synthetic future dates relative to the actual request reference; frozen-clock cases remain
local fixtures. Never seed the real user's account or replay real private messages into fixtures.

1. Obtain separate paid-execution approval and reviewed cumulative prior spending. **2 ILS is
   the total budget, not fresh remaining credit.** Review current official model prices and FX
   with a conservative margin; uncertain prior charges remain reserved. No price/FX default is
   silently selected. Do not place a key or budget ledger in Git.
2. Prepare only the verified disposable PG17 fixture (127.0.0.1:55479/fca_agent_disposable)
   including predecessor/capacity schema and synthetic user/family named Synthetic. Explicitly
   set DATABASE_URL before importing services; process-only SMART_AGENT_ENABLED=true is required.
3. Construct the existing durable EvaluationBudget with reviewed prices/FX and prior spending;
   `reconcile_prior_spend` only increases recorded spend. Reuse its durable ledger across runs.
4. Call `agent_evaluation.run_case` with a fresh request UUID and separately approved flag. It
   uses actual chat orchestration, permit accounting, persistence/finalization and usage, and
   never approves a proposal. BudgetedGenerate reserves every attempt before the SDK call,
   disables automatic network retries, bounds input to 48,000 serialized UTF-8 bytes and output
   to 2,048 tokens, timeout <=30 seconds. Failed/uncertain calls are never refunded.
5. Record actual provider calls/tokens/thinking/cache/latency, tool selection, clarification,
   persisted proposal, grounding and cost; stop on exhausted budget or incorrect mutation
   proposal. Verify the output cap/pricing also cover thinking under the current provider API
   before execution. Do not substitute mock success for this acceptance gate.
6. Only after evaluation and owner approval: one coordinated develop CI cycle, signed Dev IPA,
   then physical acceptance. No new migration/configuration is required for this correction;
   SMART_AGENT_ENABLED's existing default remains false and owner's live setting is untouched.

Primary references reviewed: [function calling](https://ai.google.dev/gemini-api/docs/function-calling),
[thought signatures](https://ai.google.dev/gemini-api/docs/thought-signatures),
[Python SDK](https://googleapis.github.io/python-genai/),
[model](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite),
[pricing](https://ai.google.dev/gemini-api/docs/pricing).
Some current documentation describes Interactions; implementation deliberately retains the
installed generateContent API and original SDK candidate parts. No model/API migration.

**Readiness:** local review and separately approved evaluation; not a claim of physical or
real-model acceptance, and not permission to push or release. Remaining limits: language/router
quality, real token/cost/latency evidence, Xcode compilation and mobile visual/device acceptance.

---

# Smart agent upgrade — local implementation, disabled pending review

Worktree: `family-bot-agent-smart-agent-upgrade`; branch `codex/smart-agent-upgrade`.
Base: `e001df5928355c7bc9a676587b2a2fad56a6f17e` (develop at isolation).
No commits, paid model calls, live database changes, deployment, signing or release builds.

## Implementation

`SMART_AGENT_ENABLED` defaults to **false**. Model remains `gemini-3.1-flash-lite`;
existing provider permits, deadlines, concurrency and request/action ledger remain.
When enabled, legacy model writes return `STRUCTURED_CONFIRMATION_REQUIRED`.
Only the separate authenticated decision endpoint can execute upgraded actions.

Read tools: family-safe profile, active vehicle details/state, latest recorded
session, filtered/paged usage, deterministic complete-range analytics, reservations,
complete availability/free intervals, maintenance and its unchanged reminder policy,
and reviewed support catalog. Pages are capped at 50. Analytics is limited to one
calendar year; availability to 30 days. Completeness guards fail closed: 50,000
records, 500 aggregate output groups, five-second SQL statements and three-second aggregate processing. Alternatives transmit at most 50 intervals with an explicit has-more flag after complete availability computation. No
sampled data is labeled complete. A local 5,000-session aggregate completed in
88–160 ms; this is synthetic evidence, not a Production-volume guarantee. Existing
family/session indexes are retained; only proposal lifecycle indexes are added.

Dates use server-owned original request creation time, Asia/Jerusalem, nearest
weekday and Sunday-start weeks. Calendar day/week/month/year intervals are
resolved deterministically. Exact source spans are required. Unsupported or
ambiguous phrases require clarification; DST gaps and repeated hours are rejected.
Proposal edits preserve unchanged absolute dates and supersede the old UUID/revision.
Model-supplied timestamps never become authoritative proposal evidence.

Reservation create/update/cancel remains owner-only. Maintenance create/update/
complete/delete reuses the existing family-creator permissions and functions.
No changes to TAKE/RETURN, Recovery, Reconciliation or reminder scheduling.
Maintenance completion dates/deleted records are explicitly unavailable; possession
is not driving, and redundant TAKEs are not counted as additional sessions.

## API

All routes use existing JWT authentication and server-resolved user/family scope:

- `GET /api/chat/agent/capabilities`: `protocol=agent-proposals-v1`, `enabled`,
  `confirmation=structured_user_decision`, `proposal_ttl_seconds=600`,
  `max_active_proposals=1`.
- `POST /api/chat`: existing `request_id`, `message`, plus optional
  `agent_protocol=agent-proposals-v1`. Existing response envelope is preserved;
  upgraded replies include `proposals`.
- `GET /api/chat/agent/proposals`: latest 30 authoritative proposal states in
  chronological order; bounded account-scoped expiry maintenance.
- `GET /api/chat/agent/proposals/{UUID}`: one authorized proposal state.
- `POST /api/chat/agent/decisions`:

```json
{"protocol":"agent-proposals-v1","request_id":"UUID",
 "proposal_id":"UUID","revision":1,"decision":"approve"}
```

`decision` is exactly `approve` or `cancel`; extra identity/execution fields are
rejected. Proposal response: `proposal_id`, `revision`, `state`, `expires_at`,
`presentation` with authoritative `title`, `lines`, details and previous snapshot.
A decision reply retains the chat envelope and adds `action_result` and `proposals`.
Cancelled/expired/superseded proposals never execute. Changed permissions/targets
require a new proposal. Product write, terminal proposal, action ledger and final
request response commit together. Lost acknowledgments replay the saved response.
An existing committed request remains readable when the flag is disabled; new
upgraded operations return 503. A committed proposal is recovered without a second
model call after its originating response is lost.

Lock order uses the existing identity/family/request/proposal/reservation/target
order. Account deletion identity fences and FK cascades cover the new records.
No direct client database access; RLS enabled, no client policies, anon/authenticated
privileges revoked. Backend service_role requires the existing public-schema USAGE
and bypass-RLS privileges; verify actual deployed role before application.

## Mobile durability and confirmation UI

Both apps persist request UUID, original message, protocol and exact decision
before transport. Authentication refresh retries the same request. Uncertain
responses remain recoverable after restart. Unsupported/mixed-node 404/422 on an
upgraded write is uncertain, not evidence that nothing executed. No silent retry
using the legacy mutation protocol. Account/family switches fence late callbacks.

Android: separate private SQLite database with encrypted AES-GCM payloads using
AndroidKeyStore, authenticated package/account/family context, FULL synchronization,
secure_delete and transactional tombstones. App backups remain disabled. Completed
account deletion alone erases that account and fences late writes; logout retains
pending requests. Tests exercise native SQLite and AES-GCM with a synthetic key;
hardware AndroidKeyStore requires device acceptance.

iOS: atomic backup-excluded protected pending files under the existing queue
storage directory, serialized by `VehicleEventQueue.withAccount`. Full file and
directory synchronization; exact acknowledgment required for removal. Authoritative
account deletion removes only its environment/owner files under the existing
cleanup fence. No entire database deletion or device identity reset. Real Linux
SQLite/file tests run the production store; iOS Data Protection needs Apple runtime.

Approved UI: inline assistant-style proposal cards, existing adaptive colors,
18-point corners, authoritative vehicle/date/weekday/time/details, vertically
stacked Approve/Cancel actions, accessible text and RTL-compatible alignment.
Only the exact executing card shows progress; terminal state comes from Backend.
No modal or chat redesign. New checks are included in existing runners; no CI
workflow changes. Xcode/SwiftUI compilation and physical accessibility review are
still required before release approval.

## Support catalog

Owner-approved temporary exclusions: conflicting iPhone setup and automatic-booking
instructions route to the existing Support Center/contact page with no invented
steps. Website files are untouched. `tools/build_agent_support.py` generates the
versioned catalog with reviewed source hashes; `--check` detects drift. Guide-only
entries provide titles/links rather than unsupported instructions. Regenerate and
review after the owner's updated guides land; Backend catalog deployment needs no
mobile rebuild. No arbitrary URL fetching, RAG, vectors or paid knowledge service.

## Local verification

- 100 focused Backend contract/chat/authenticated-route tests passed.
- 115 existing auth/deletion/reservation/capacity tests: 86 passed, 29 skipped
  because their separate integration configuration was not supplied.
- Exact additive migration ran in disposable PostgreSQL **16**, Unix socket only,
  TCP disabled, synthetic predecessor schema/data. Target/database/socket/port are
  verified before SQL. 22 dedicated integration tests passed, including concurrent
  approval/preparation, full helper mutations, permissions, 600-second expiry,
  deferred-commit rollback, deletion locking/cascades, disabled-result replay,
  complete pagination/analytics and immutable-date revision.
- This does not claim a full Supabase deployment or the complete external Auth
  deletion worker lifecycle was executed. PostgreSQL 17 parity remains a release check.
- Swift chat: 72 checks passed. Auth: 316 checks passed plus environment checks;
  provider identities mocked. Real SQLite/file queue and deletion tests passed.
- Android Development debug compilation passed using synthetic config only.
  Targeted chat/account/auth/entry/storage run: 39 tests, zero failures/skips.
  Verified pinned Robolectric SDKs 35/36 reused locally; offline test JVM, no runtime
  downloads. No IPA, signed APK, AAB or release artifact generated.
- Swift synchronization suite passed all 29 reported groups, including Native RETURN,
  Recovery/Reconciliation, migration, rollback, ordering and account-deletion fencing.

## Evaluation plan — not authorized to execute paid calls

60 synthetic cases and a fixture template are under `tools/agent_evaluation_*`.
They cover Hebrew/English, multi-turn edits, authorization, pagination, analytics,
maintenance, support, ambiguous dates and lost acknowledgments. Record correctness,
tool selection, clarification, grounding, latency, token counts and estimated ILS.
`agent_evaluation_budget.py` supplies a durable pre-call reservation gate: Development
only, fresh reviewed price/FX quote, complete input byte upper bound, output/thinking
bound, 2x reserve, maximum total 5 ILS, no refund for uncertain calls. It performs
no provider calls. Before any paid evaluation, the owner must approve the actual
procedure/rates, synthetic Development setup and the adapter binding every model
round to that gate. Do not add paid calls to CI or reuse a new budget file to reset spend.

## Deployment and rollback (separate approval required)

1. Review SQL and verification queries; validate PostgreSQL 17/service-role parity.
2. Owner applies `2026112901_agent_proposals.sql` and verifies grants/constraints.
3. Deploy compatible Backend to **all** workers with SMART_AGENT_ENABLED=false;
   drain reservation-only workers before enabling any new action type.
4. Complete Xcode/physical-device and approved synthetic Gemini evaluation; release
   compatible mobile apps. Old read/chat contracts stay compatible.
5. Enable only after explicit approval and end-to-end confirmation/retry testing.
6. Rollback: disable initiation, retain compatible decision readers/finalizers and
   schema while durable proposals/actions need recovery. Do not roll back to old
   workers that cannot interpret maintenance ledger actions. Do not drop new tables.

## Remaining review/acceptance limits

Apple runtime compilation, iOS file protection, Android hardware keystore,
VoiceOver/TalkBack, large text/RTL appearance and real suspension need device/CI
acceptance. Paid model quality/latency has not been measured. SQL tests use a
relevant synthetic predecessor schema, not a Production clone. The evaluation
adapter has deliberately not been connected to a paid provider. Keep the feature
disabled until these release gates and owner review are complete.

Existing queue test limitation: if every durable authorization-fence write fails,
a fresh process cannot infer the failed logout. This existing limitation is not
reported as fixed by the agent changes.

## Exact changed-file inventory

- `android/app/src/main/java/il/fca/companion/net/ChatApi.kt`
- `android/app/src/main/java/il/fca/companion/net/Http.kt`
- `android/app/src/main/java/il/fca/companion/ui/AuthenticatedAppShell.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatPendingStore.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatScreen.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatViewModel.kt`
- `android/app/src/main/java/il/fca/companion/ui/EntryActivity.kt`
- `android/app/src/test/java/il/fca/companion/AgentChatTest.kt`
- `backend/AGENT_MIGRATION_VERIFICATION.sql`
- `backend/SMART_AGENT_UPGRADE.md`
- `backend/agent_analytics.py`
- `backend/agent_api.py`
- `backend/agent_contracts.py`
- `backend/agent_evaluation_budget.py`
- `backend/agent_proposals.py`
- `backend/agent_reads.py`
- `backend/agent_runtime.py`
- `backend/agent_support.py`
- `backend/agent_support_catalog.json`
- `backend/agent_time.py`
- `backend/ai_service.py`
- `backend/chat_service.py`
- `backend/main.py`
- `backend/models.py`
- `backend/tests/local_agent/reset.py`
- `backend/tests/local_agent/start.sh`
- `backend/tests/test_agent_catalog.py`
- `backend/tests/test_agent_foundation.py`
- `backend/tests/test_agent_postgres.py`
- `backend/tests/test_main_identity.py`
- `backend/tools/agent_evaluation_cases.json`
- `backend/tools/agent_evaluation_fixture.json`
- `backend/tools/build_agent_support.py`
- `ios/Checks/ChatChecks.swift`
- `ios/Checks/VehicleEventQueueChecks.swift`
- `ios/Checks/run-account-deletion-checks.sh`
- `ios/Checks/run-vehicle-queue-checks.sh`
- `ios/Sources/FamilyCarAgent/Auth/AccountDeletionCleanup.swift`
- `ios/Sources/FamilyCarAgent/Auth/AuthAPI.swift`
- `ios/Sources/FamilyCarAgent/Auth/EntryModel.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatCore.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatModel.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatPendingDisk.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift`
- `supabase/manual_migrations/2026112901_agent_proposals.sql`

## Focused pre-deployment review — 2026-11-30 (no live approval)

Status: NOT READY for live migration/enablement pending approval of the focused
corrections below. Only this document and read-only verification SQL changed.
Application code and migration SQL are unchanged.

### Confirmed findings and proposed corrections

1. **High: completed-ledger deletion is not protected.** Migration lines 7/33
   allow origin request -> proposal -> completed action cascade. A real PG17
   transaction deleting either parent removed an existing completed ledger row;
   each experiment rolled back. No normal age-based proposal/request deletion
   job was found, so this is a demonstrated schema hazard, not a claim that
   Production has already lost evidence. Request final_response may independently
   recover some acknowledgments, but must not substitute for action evidence.
   Minimal proposal: change the new ledger proposal FK to ON DELETE RESTRICT.
   Retain origin CASCADE only if the ledger RESTRICT is verified to block its
   transitive deletion. Existing authoritative account deletion already explicitly
   deletes ledgers before requests (account_deletion.py:128-137). Test direct parent
   deletion, lost response, concurrent deletion and the real deletion worker with
   the new migration together. Do not add TTL deletion before retry semantics are approved.
2. **Medium: processing limits are not a strict end-to-end budget.** The 50,001st
   session and 501st aggregate group raise without returning partial output. The
   group check occurs after accumulation; the three-second check is only between
   input rows. A deterministic injected clock crossing the deadline inside the
   last row still returned complete=True (full data, but budget violated). Period
   expansion, ranking/serialization and availability processing lack final/shared
   deadline checks. statement_timeout=5s is per SQL statement/FETCH, not a total
   request deadline, and is set in _dispatch only. Propose early group-allocation
   checks, inner-loop/final deadline checks, and bounded availability processing.
   Preserve all-or-error results; never truncate aggregates and label them complete.
3. **Medium: website-only CI does not enforce support drift.** The catalog unit
   test invokes --check, but component_scope.py marks website-only changes as Web,
   not Backend. Propose a small dependency-free --check invocation in existing
   scope/policy validation (or exact source-path impact mapping), with regression
   coverage. No workflow change made in this review.
4. **Deployment prerequisite: actual SQL role is not established by source.**
   database.py uses DATABASE_URL without SET ROLE. The migration comment naming
   service_role is an intended role, not proof of the live login. Run the extended
   read-only SQL using the Backend's actual session and separately as owner; never
   share its DSN. RLS/no policies denies ordinary roles even with CRUD grants;
   owner/superuser/BYPASSRLS can bypass. REVOKE on anon/authenticated/PUBLIC does
   not revoke inherited/custom-role grants, and existing default grants to
   service_role can leave extra TRUNCATE/REFERENCES/TRIGGER rights. Check effective
   privileges, owner, memberships, defaults, column grants and policies before
   deciding whether migration privilege hardening is necessary. No live role or
   grant verification has been performed.

### Exact retention behavior and proposed operating policy

| Record | Current implemented behavior | Safe policy pending approval |
|---|---|---|
| Pending proposal | Exact 600-second validity; reads compute expiry; account-scoped bounded update marks expired, at most 50 per call; preparation also expires/supersedes prior pending | Expiry is not deletion |
| Terminal proposal (all states) | No age-based deletion/retention TTL; retains arguments/snapshot/presentation | Retain while account/family exists; do not independently purge completed-action parents |
| Structured context | One row per user/family, last 10 temporal references and 32 entity references; no time TTL; ordinary logout does not delete server context | Retain bounded current context until account/family deletion; optional future inactivity TTL needs explicit semantics |
| Originating request | No age-based deletion job found; messages/results remain, including proposal recovery association | Keep with proposals and action evidence; no independent request TTL |
| Decision request | Same request store, canonical decision and cached response retained without TTL | Keep for exact request-ID/payload acknowledgment, including when flag disabled |
| Action ledger | No age-based deletion job found; unique request/proposal keys; current new FK can cascade-delete | Retain until authoritative account/family deletion; RESTRICT accidental parent deletion |

Thus current retention is **indefinite while the account/family survives**, not
10 minutes and not 180 days (180 days belongs to account deletion receipts).
This has storage/privacy implications; no arbitrary finite TTL is proposed here
because mobile pending delivery currently has no matching maximum retry horizon.
Existing Gemini cleanup deletes expired capacity permits only. The account deletion
worker fences identities, drains uncertain work, deletes actions/messages/requests,
then users/family; new proposals/context cascade with those identities. Deleting a
user intentionally ends their chat recovery rights. Logout and family switching
are not authoritative account deletion. External operator SQL/cron jobs cannot be
ruled out from this repository; owner must inspect applicable live jobs privately.

### Legacy/mobile and mixed-version deployment

- Updated Backend + enabled flag: even legacy /api/chat without agent_protocol
  cannot execute model reservation mutations; dispatcher returns
  STRUCTURED_CONFIRMATION_REQUIRED. Text confirmation is insufficient. Reads and
  already committed-result replay remain available. Legacy UI cannot render the
  new approval flow and must use a compatible application for upgraded chat writes.
- Flag disabled: legacy chat keeps its old reservation mutation behavior; new
  upgraded requests are rejected with 503. Exact already-completed upgraded
  requests/decisions replay their cached response. Merely prepared, unexecuted
  proposals cannot be newly approved while disabled.
- Old workers cannot enforce the new flag/structured guard. A mixed old/new fleet
  is NOT a safe enablement state. Deploy schema, deploy/drain every old API worker,
  verify compatible versions/capabilities everywhere, then explicitly enable.
  A single capabilities response is not fleet-wide proof. Disablement is not a
  rollback to old binaries: retain compatible result readers and maintenance-ledger
  understanding. Mobile keeps uncertain 404/422 delivery for recovery rather than
  silently falling back to legacy writes. The flag is an initiation gate, not a
  transactional emergency abort of work already in flight.
- Two in-memory tests exercised actual process_chat_message/dispatch_mutation with
  a mocked provider: enabled legacy made zero mutation calls; disabled made one.
  No paid model requests or live server calls occurred.

### PostgreSQL 17 and formerly skipped tests

Actual PostgreSQL 17.11 (server_version_num 170011), existing local postgres:17
image, disposable container fca-agent-review-pg17. Only loopback port 55479 was
published; no host source/config directories or live credentials were mounted.
Database/port/version/user verified before test SQL. The 22-test Smart Agent suite
executed the exact repository migration against its synthetic predecessor schema.
The test harness changed only the fixed socket transport to verified loopback in
memory; production files and test source files were not changed. **22/22 passed**.
This verifies PG17 compatibility, not live Supabase role/default-grant parity.
The extended owner verification SQL ran in a read-only transaction: 18 result sets.

The previous 29 skips were exactly the 23 AccountDeletionPostgresTests and six
PostgresConcurrencyTests listed below. Their decorators require
GEMINI_TEST_DATABASE_URL; it was unset during the earlier run. They require an
isolated loopback PostgreSQL database named test_gemini, a test role allowed to
create/drop per-test schemas, and pinned Backend dependencies. They reject remote
hosts. A separate synthetic test_gemini database in the same disposable PG17
instance was used now: **29/29 passed, zero skipped**. External Auth/provider
responses are mocked; database transactions/locking are real. These legacy tests
use their own fixtures; they do not prove the complete new-migration account
worker integration identified above.

Formerly skipped exact test IDs:
- `test_account_deletion.AccountDeletionPostgresTests.test_ordinary_fk_safe_cleanup_and_preservation`
- `test_account_deletion.AccountDeletionPostgresTests.test_successor_is_min_remaining_id`
- `test_account_deletion.AccountDeletionPostgresTests.test_last_member_deletes_family_and_pending_other_join_state`
- `test_account_deletion.AccountDeletionPostgresTests.test_deletion_preserves_unattributable_dormant_legacy_events`
- `test_account_deletion.AccountDeletionPostgresTests.test_legacy_events_cannot_resurrect_driver_after_deletion`
- `test_account_deletion.AccountDeletionPostgresTests.test_completed_history_does_not_pair_across_logical_reset`
- `test_account_deletion.AccountDeletionPostgresTests.test_gemini_retention_blocks_all_cleanup`
- `test_account_deletion.AccountDeletionPostgresTests.test_geocoding_retention_blocks_unmapped_deletion`
- `test_account_deletion.AccountDeletionPostgresTests.test_rollback_keeps_creator_user_and_draining_job`
- `test_account_deletion.AccountDeletionPostgresTests.test_duplicate_confirmation_and_concurrent_workers`
- `test_account_deletion.AccountDeletionPostgresTests.test_concurrent_creator_and_successor_deletion`
- `test_account_deletion.AccountDeletionPostgresTests.test_confirmation_waits_for_inflight_mutation_then_fences_continuation`
- `test_account_deletion.AccountDeletionPostgresTests.test_shortcut_and_auth_only_paths_gated`
- `test_account_deletion.AccountDeletionPostgresTests.test_auth_failure_retry_restart_and_absence_not_proxy_response`
- `test_account_deletion.AccountDeletionPostgresTests.test_preview_consequences_are_server_derived`
- `test_account_deletion.AccountDeletionPostgresTests.test_join_completion_races_last_member_cleanup_without_orphans`
- `test_account_deletion.AccountDeletionPostgresTests.test_creator_operations_race_confirmation_with_consistent_lock_order`
- `test_account_deletion.AccountDeletionPostgresTests.test_carplay_inflight_write_finishes_before_confirmation_then_is_erased`
- `test_account_deletion.AccountDeletionPostgresTests.test_uncertain_extension_wins_over_cleanup_expiry_observation`
- `test_account_deletion.AccountDeletionPostgresTests.test_gemini_finish_can_release_while_gated_and_no_new_admission`
- `test_account_deletion.AccountDeletionPostgresTests.test_post_provider_chat_mutation_and_finalization_are_fenced`
- `test_account_deletion.AccountDeletionPostgresTests.test_auth_http_is_outside_transaction_and_lost_response_is_recoverable`
- `test_account_deletion.AccountDeletionPostgresTests.test_unmapped_stale_auth_is_gated_after_job_removed`
- `test_gemini_capacity.PostgresConcurrencyTests.test_concurrent_admission_rate_no_rejected_rows`
- `test_gemini_capacity.PostgresConcurrencyTests.test_concurrent_max_two_attempts_and_same_id_replay`
- `test_gemini_capacity.PostgresConcurrencyTests.test_concurrent_finalization_only_after_third_mutation`
- `test_gemini_capacity.PostgresConcurrencyTests.test_no_completed_action_cannot_start_fourth_attempt`
- `test_gemini_capacity.PostgresConcurrencyTests.test_concurrent_permits_expiry_ownership_and_uncertainty`
- `test_gemini_capacity.PostgresConcurrencyTests.test_cleanup_rechecks_expiry_after_concurrent_uncertain_retention`

### Support maintenance and history inspection

The local --check passed against all four source-file hashes. On a guide update:
review changed FAQ/guide content, keep affected contradictory topics excluded,
regenerate via backend/tools/build_agent_support.py, review the catalog diff and
run --check plus catalog tests in the same change. Removing exclusions requires
owner-reviewed replacement content; regeneration alone does not approve it.
Website-only edits currently need this explicit manual check until the CI gap is
corrected. Backend lookup uses the committed snapshot, not runtime website reads.

All five local-only commits were inspected, including the original snapshot AND
its revert, plus merge deltas (195 distinct changed blobs). No committed real
credential, private key, environment file, local database or sensitive log was
identified. Three scanner matches were reviewed: a repeated-character synthetic
Maps key already in remote CI fixtures, a secret-variable expression (not its
value), and a private-key header assertion (not key material). This is a focused
content/pattern review, not a mathematical guarantee that arbitrary text cannot
encode a secret. The revert does not erase its parent's content. The protected
.git/consolidation-20261130 archive is outside Git's tracked trees and was not
staged; do not publish that archive.

No push, commit, deployment, live SQL, release build or paid Gemini call occurred.
Approval is requested for the ledger FK safeguard, strict processing-budget
correction, and website-source drift CI coverage before implementation.

## Approved corrections implemented — 2026-11-30

This section supersedes the three open correction findings above. No live approval
is implied. Retention until applicable account/family deletion is owner-approved;
structured context remains bounded without a separate TTL and proposal validity
remains exactly 600 seconds. Security/privacy retention review is still deferred.

- Corrected the not-yet-live migration: ledger -> proposal is ON DELETE RESTRICT.
  Origin request -> proposal stays CASCADE, but cannot transitively erase committed
  ledger evidence. Existing account deletion explicitly deletes ledger rows first.
  Tests cover direct/indirect refusal, rollback, subsequent committed-action replay,
  and the actual deletion worker for a member and last family member. Other member
  evidence survives. No schema/data repair or new orphan-permitting FK was added.
- Shared monotonic ProcessingBudget starts at the aggregate/availability read,
  includes fetching, and expires at >=3 seconds. Checks occur in record, bucket,
  group creation, rank, vehicle/interval/free-slot loops and immediately before
  returning the completed result. Group 501 is rejected before allocation. Reads
  reject more than 50,000 records; availability also rejects more than 500 vehicle
  output groups. Existing explicit alternatives_has_more behavior is unchanged.
  Timeout/limit failures never return a partial aggregate as complete.
- The unchanged five-second PostgreSQL statement_timeout applies individually to
  SQL statements/FETCH. The three-second read budget is cooperative: it cannot
  interrupt a blocked SQL call or native sort instantly, but rejects the result at
  the next check and before return. It is not a three-second HTTP response SLA.
- Existing Web CI scope now runs the dependency-free catalog --check, including
  website-only changes. No new workflow, website content change, Backend/mobile
  scope expansion, signing change or automatic upload was added. Scope regression
  tests explicitly keep the four guide/FAQ paths Web-only. All scope failures feed
  the existing required check.

Verification after corrections:
- PostgreSQL 17.11, isolated loopback Docker instance, synthetic data only: 23/23
  dedicated Smart Agent tests passed against the corrected migration (Unix socket
  test transport adapted to verified loopback in memory, test source unchanged).
- 31/31 real PostgreSQL deletion/capacity tests passed: all previously skipped 29
  plus two new tests using the actual deletion orchestration and new migration in
  each isolated test schema (namespace substitution only). External Auth mocked.
- 101/101 focused Backend tests passed, including seven new limit/deadline tests.
- 18/18 component scope tests and 23/23 workflow policy tests passed in WSL.
  Initial Windows execution could not initialize the temporary Git fixture and
  execute Bash correctly; no failing assertions were weakened, Linux rerun passed.
- Support catalog --check, Python syntax and git diff --check passed.

Changed files for this correction checkpoint (including preceding approved review
SQL/documentation): .github/check_workflows.py, .github/test_component_scope.py,
.github/workflows/web.yml, backend/AGENT_MIGRATION_VERIFICATION.sql,
backend/SMART_AGENT_UPGRADE.md, backend/agent_analytics.py, backend/agent_reads.py,
backend/tests/test_agent_foundation.py, backend/tests/test_agent_postgres.py,
backend/tests/test_agent_deletion.py, and
supabase/manual_migrations/2026112901_agent_proposals.sql.

Remaining release gates: actual Backend role/effective grants verification by the
owner, fleet-wide compatible Backend deployment before enabling the feature,
Apple/device acceptance and separately approved paid model evaluation. No mobile
code changed in this correction and no mobile/release build was triggered. The
feature remains disabled by default. Local checkpoint only; no push or live action.

## Final migration ACL correction — 2026-11-30

Owner Development preflight confirmed PostgreSQL 17.11, compatible predecessor
schema, absent new objects, compatible existing ledger, and Backend login postgres.
The migration now revokes ALL table privileges from PUBLIC, anon, authenticated
AND service_role, then grants service_role only SELECT/INSERT/UPDATE/DELETE.
This removes privileges acquired from broad default ACLs, including PostgreSQL 17
MAINTAIN, REFERENCES, TRIGGER and TRUNCATE. The owner postgres keeps owner rights;
RLS does not constrain that owner/superuser connection. Authentication and family
scope remain enforced in Backend. No role membership or default-privilege policy
is changed by this migration; custom inherited grants still require owner review.
The verification SQL now explicitly includes MAINTAIN and identifies the confirmed
postgres login rather than assuming the Backend connects as service_role.

Verification: exact corrected migration executed on disposable PostgreSQL 17.11
as postgres after ALTER DEFAULT PRIVILEGES ... GRANT ALL TO PUBLIC, anon,
authenticated, service_role. An independent rollback-only probe confirmed the
broad defaults actually grant the four unwanted privileges before the migration's
per-table REVOKE. 24/24 Smart Agent PostgreSQL tests passed, including effective
privileges for both new tables, no PUBLIC ACL, anon/authenticated zero privileges,
service_role exact CRUD, denied actual TRUNCATE, committed-action RESTRICT/replay,
concurrency and rollback. Read-only verification SQL: 19 result sets passed.
No live migration, push, deployment or paid model call. Local checkpoint only.


## Physical acceptance round 1 — consolidated local correction

Status: local review checkpoint only. No push, CI run, live SQL, deployment,
external configuration change or paid Gemini request was performed. The existing
protocol, model, structured decision endpoint and transaction/ledger guarantees
remain in place. SMART_AGENT_ENABLED still defaults to false; the owner's live
Development setting was not changed. No new migration is required.

### Findings and evidence boundaries

Confirmed in source: the temporal resolver rejected slash-form Hebrew dates,
attached range prefixes and a shared evening suffix; it did not compare adjacent
weekday/date claims. An incomplete time range lost its already resolved date.
Optional null fields emitted against the proposal union schema were treated as
forbidden fields. These are reproducible possible blockers, not proof of the
exact model arguments used in the owner's requests 49–51.

The final model text had no check against persisted proposal evidence. Both
clients discarded proposal data in the submission response and fetched it later.
They rendered the complete proposal collection after all conversation messages,
added a synthetic decision message and appended a separate success response.
These code paths establish the reported timeline/duplicate-message defects.
The extra GET explains one possible delay, not the observed delay's exact cause.

Availability SQL already included the current user's reservations and general
reservations. Local PostgreSQL reproduction confirms the occupied interval is
not available. The historical false answer cannot establish whether the model
skipped the tool, chose the wrong interval or ignored its result.

Tool exceptions were labelled AI_UNAVAILABLE and lacked an allowlisted tool name
and failure category. Successful usage/tool events had no dedicated INFO output
handler. The supplied OtherError for request 66 does not identify the original
exception: its precise historical root cause remains unproven.

### Acceptance finding map

| Findings | Local corrections |
| --- | --- |
| AGENT-01, 02, 03, 06, 19 | Prepare immediately when details are complete; strict null-as-absence handling; preserved verified-date follow-up; persisted cards return without another model round; bounded evidence repair for detected fabricated action/card claims; execution still requires structured approval. |
| AGENT-18, 20, 21, 22 | Hebrew source dates, shared AM/PM range suffix, explicit duration, deterministic date/weekday text, adjacent conflicting weekday/date detection and concrete alternatives; original request clock and absolute follow-up date retained; DST ambiguity still rejected. |
| AGENT-23, 24 | Availability answer is rendered from the complete tool result; current occupancy is distinguished from reservation availability; no positive availability claim without that evidence; owned reservations remain included by default; only the exact authenticated owned edit target may be excluded; complete free intervals are rendered with verified times. |
| AGENT-07, 08, 09, 11, 12, 14, 15, 16, 17 | Concise plain-language policy, no gratuitous name in the model prelude, human-readable verified permissions, explicit separation of agent actions from app management, address only on explicit request, internal-field sanitization, no unsupported external research/accessory advice. |
| AGENT-04, 10, 13 | Official Support Center introduction; catalog-owned links and excluded-guide fallback; generated URLs are not accepted as support evidence; safe native link rendering on both clients, no WebView or HTML execution; website content unchanged. |
| AGENT-25, 26, 27, 28, 29, 31 | Origin request UUID/creation time added from existing rows; immediate response cards; stable chronological anchors including truncated history; same-card progress/result; no visible synthetic approval or duplicate success; action-specific completion text; compact same-day and complete overnight formatting; durable retry payloads unchanged. |
| AGENT-05, 30 | Allowlisted tool/outcome/correlation diagnostics; distinct database timeout/database/validation/application categories; terminal AGENT_TOOL_UNAVAILABLE instead of attributing tool failures to Gemini; visible sanitized usage and estimated cost when metadata exists. |

### Contracts and invariants

Proposal responses add origin_request_id (the original public request UUID),
created_at and presentation.completion_text. These fields are derived from
existing retained records. Existing proposal evidence is re-rendered without
updating its arguments, revision, expiry or result. Existing clients ignore the
additive fields. New clients consume immediate response cards and retain the
existing separate refresh for responses without cards. A refresh cannot race a
new submission into overwriting a newer card snapshot.

Decision conversation rows remain stored for audit. History queries omit their
synthetic presentation using the authoritative final_response.action_result;
the ledger, idempotency response and decision request remain intact. A missing
origin message in a truncated history gets an empty presentation-only anchor at
the proposal's original time, never a fabricated user message or vehicle event.
Pending decisions retain their original durable ID/payload across restart and
can load card metadata without replacing or authorizing the pending operation.

The temporal follow-up tool accepts an existing account/family-scoped temporal
reference and exact current-message time spans. It cannot supply a model-created
absolute date. New duration support uses the same wall-time/DST rules. All final
reservation/maintenance validation and execution locks are unchanged. Normal
availability never excludes a member's entire set of reservations.

Operational logs include only fixed names/categories, request correlation IDs,
provider token counts and estimates. No prompts, function arguments, descriptions,
credentials or exception messages are logged. Missing usage remains unknown,
not zero. Estimates are not billing records. The offline evaluation ceiling is
now 2 ILS and retains existing spend records. This is not a global live-chat
spend limiter: before any future paid acceptance, the owner must reconcile prior
spend within the total 2 ILS allowance. No paid test ran here.

### Verification and limitations

- Dedicated PostgreSQL 17.11 suite: 28 passed, zero skipped. Exact existing
  migration applied to an empty disposable database; socket transport adapted
  in memory to verified loopback 127.0.0.1:55479. Synthetic data only. Covers all
  seven actual preparation tools, own/general reservation conflicts and exact
  edit exclusion, follow-up dates, rollback, concurrency, idempotency, account
  isolation, migration permissions and committed-ledger protection.
- Combined Backend regression suite: 238 passed, zero skipped/failed;
  includes real local PostgreSQL deletion/admission/reconciliation and mocked
  provider orchestration. An earlier run exposed a log-capture fixture pointing
  to the old logger; corrected to the actual usage logger with privacy assertions
  retained. A separate earlier import-path failure was a local test invocation
  issue, not an application change.
- Android: 25 Chat tests passed, zero skipped/failed, including Kotlin compilation,
  Robolectric SQLite recovery, inline acknowledgment, stable timeline and safe
  links. Offline Gradle invocation; no signed APK/AAB or CI build.
- Swift Chat: 80 checks passed. Actual Linux Swift core/model execution. Real
  SQLite queue and synchronization suites passed, including migration, rollback,
  offline ordering, Recovery, Reconciliation, session anchors and deletion fences.
  Native RETURN: 23 acquisition/validation scenarios and five Python checks passed.
- Chat resource checks, SwiftUI source parsing, support catalog drift check,
  Python compilation and git diff --check passed. SwiftUI parsing is NOT Xcode
  compilation or physical rendering/accessibility verification.

The mocked model tests prove dispatch, grounding paths and confirmation isolation,
not real Gemini selection/response quality. The finite action-claim and support
prose guards are defense in depth, not a semantic proof for every possible natural
language phrase. Human-language quality, less common date expressions, visual
RTL/Dynamic Type/dark mode and prompt-to-card latency still require physical
acceptance. The exact historical read-tool exception remains unknown until the
new sanitized evidence is available; no speculative database repair was made.

### Coordinated release proposal — requires owner approval

Review this complete local checkpoint first. Then one develop push and the
existing component-aware CI cycle: Backend, Android checks and full Xcode iOS
compilation. Deploy the reviewed Backend to Development and install/reuse the
signed Development IPA from that same revision through the established process.
No new database migration or external setting is needed. Do not change Production.

Retest complete create/edit reservation and all four maintenance actions, then
weekday/date conflict, hours-only follow-up, occupied 17:00–19:00 with alternatives,
support links and exclusions, approval/cancellation in place, uncertain response
and restart/history recovery. Preserve the previously successful cancellation,
state/history/analytics and offline Native RETURN cases. Exercise multi-member
permissions separately with synthetic Development accounts. Inspect request/tool
outcomes and usage after each paid case and stop before exceeding the remaining
owner-confirmed allowance. No separate per-fix pushes, deployments or builds.

### Exact checkpoint files

- `android/app/src/main/java/il/fca/companion/net/ChatApi.kt`
- `android/app/src/main/java/il/fca/companion/net/ChatFailure.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatScreen.kt`
- `android/app/src/main/java/il/fca/companion/ui/ChatViewModel.kt`
- `android/app/src/test/java/il/fca/companion/AgentChatTest.kt`
- `backend/SMART_AGENT_UPGRADE.md`
- `backend/agent_contracts.py`
- `backend/agent_diagnostics.py`
- `backend/agent_evaluation_budget.py`
- `backend/agent_proposals.py`
- `backend/agent_reads.py`
- `backend/agent_response.py`
- `backend/agent_runtime.py`
- `backend/agent_time.py`
- `backend/ai_service.py`
- `backend/chat_service.py`
- `backend/gemini_usage.py`
- `backend/tests/test_agent_acceptance.py`
- `backend/tests/test_agent_catalog.py`
- `backend/tests/test_agent_postgres.py`
- `backend/tests/test_chat_service.py`
- `backend/tools/agent_evaluation_cases.json`
- `ios/Checks/ChatChecks.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatCore.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatModel.swift`
- `ios/Sources/FamilyCarAgent/Chat/ChatScreen.swift`


## Focused AGENT-64 calendar continuation correction (2026-12-01)

The independently captured two-turn sequence is frozen in
`tests/agent_calendar_capture.json`. Its source evidence SHA-256 is
`c2cda01f76f823c9d3a30080f92ab13cfb15e7efc63832c1624391ba0401ebd4`.
Tests-only checkpoint `6e568f3` reproduced the unchanged baseline: the first
turn returned WEEKDAY_DATE_CONFLICT without a proposal or product mutation;
the exact captured follow-up failed its proposal assertion with
INVALID_MODEL_ARGUMENTS. Neither captured arguments nor clocks were repaired.

Calendar validation previously exited before storing verified non-temporal
fields. The focused correction retains independently grounded fields and
revalidated vehicle/target anchors in a scoped, non-executable clarification.
Conflicting dates remain alternatives, never selected temporal evidence.
A same-action explicit date choice (including a date-only or weekday-only
reply) is derived from user text independently of provider arguments. An omitted
continuation flag is supported; explicit false cannot reuse the evidence.
Repeated matching descriptions/targets require saved verification, and vehicle
labels must match the still-active verified anchor. New details require current
user evidence. Existing permission, snapshot, scope, approval and execution
checks remain in force for all seven actions.

Calendar evidence carries its original clock and owner/family/action scope.
Reuse is bounded to 600 seconds, including across midnight; expired or
incompatible context fails closed rather than silently reinterpreting dates.
This is an evidence reuse limit, not a new deletion/retention job or proposal
expiry change. Existing calendar, overnight and DST validation remains intact.
Unqualified slash-only dates retain the existing ambiguous-locale rejection;
ISO dates or explicit Hebrew date choices are supported. Topic switches clear
pending context through the existing orchestration.

Deterministic verification on disposable PostgreSQL 17.11:
- New captured/boundary suite: 18 passed (including a 24-variant choice matrix).
- Existing Round 4 suites: 12 + 15 passed.
- Frozen provider suite: 17 passed.
- Adversarial/provenance suite: 42 passed, including 17 inherited frozen cases;
  temporal/diagnostic security tests: 3 passed.
- Existing PostgreSQL Smart Agent suite: 39 passed.
- Relevant foundation/workflow/acceptance/catalog/auth/chat unit checks: 107
  passed; two deletion integration checks initially skipped without opt-in were
  then executed separately against verified local test_gemini: 2 passed.
- Earlier combined-process test-runner errors were closed-pool fixture lifecycle
  errors; suites passed in separate processes. No product assertions weakened.

No mobile, website, schema, model, external configuration or feature-default
changes. No push, CI, deployment, live database access or proposal execution is
authorized by this local verification. Two real-provider calls remain pending
at this implementation checkpoint; results will be appended without replacing
prior evidence or budget reservations.


### Final authorized real-Gemini verification — AGENT-64

Both calls passed on implementation revision
`860ae5e43a859fb9b7866d6f9fb35c41f58d3b5f`, using actual application orchestration,
Gemini `gemini-3.1-flash-lite`, google-genai 2.17.0 and disposable PostgreSQL
17.11. The same conversation was preserved. No paid proposal was approved.

1. User: `תוסיף לי טיפול החלפת שמן ליונדאי ביום חמישי בתאריך 06/12/2026`.
   Actual tool: `prepare_create_maintenance`.
   Actual arguments: `{"vehicle":"יונדאי","date_expression":"2026-12-06","description":"החלפת שמן"}`.
   Response: `6 בדצמבר חל ביום ראשון. התכוונת ליום חמישי, 3 בדצמבר, או ליום ראשון, 6 בדצמבר?`.
   No proposal; product state unchanged. 2,434 input / 47 output tokens,
   921 ms provider latency, 12,021 serialized request bytes.
2. User: `בחרתי יום ראשון 06/12/2026`.
   Actual tool: `prepare_create_maintenance`.
   Actual arguments: `{"description":"החלפת שמן","date_expression":"06/12/2026","vehicle":"ליונדאי","continue_pending":true}`.
   Response: `אפשר לאשר בכרטיס.`. One pending proposal for the verified Hyundai,
   description `החלפת שמן`, scheduled_date `2026-12-06`; original reference clock
   retained. Product state unchanged. 2,913 input / 54 output tokens,
   1,410 ms provider latency, 13,217 serialized request bytes.

The actual follow-up supplied an explicit flag and inflected vehicle label;
flag omission is independently covered by the unchanged frozen failing payload
and the deterministic boundary matrix. Do not misdescribe the new provider
payload as identical to the previous one. Thinking/cache counts were not
separately returned; reported total tokens equal prompt plus candidate tokens.
No retries, extra cases or paid executions occurred.

Pricing reverified at official Gemini pricing: USD 0.25/M input and 1.50/M
output including thinking. Bank of Israel USD rate on December 1 was 3.2570;
reservations still used conservative FX 4 and 2x margin. Bounds remained
20,000 complete serialized bytes, 2,048 combined output tokens, 30 seconds and
one network attempt. Estimated measured cost: USD 0.00148825, or ILS 0.005953
at FX 4 (not an invoice). Reserved 0.048618 + 0.051010 = 0.099628 ILS.
Prior cumulative 3.339164 + this reservation = 3.438792 ILS; remaining under
3.50 ceiling: 0.061208 ILS. No reservation refund/reset/extension.

Local evidence: `.git/agent-calendar-final-evidence.json`, SHA-256
`4597be4d235b27f8d1e171b26bec6a18fd9448ede3a4460cc2875660cc876079`.
Durable ledger remains `.git/agent-evaluation-budget.sqlite3`.
Original ten-call evidence and the frozen A-H fixture hashes are unchanged.
No raw credentials, local budget databases or diagnostic artifacts are tracked.

Local acceptance passed; release/push, CI and physical-device acceptance remain
separate owner-controlled steps. No new migration or configuration is required.
Language outside the bounded supported date/choice grammar still fails safely
with clarification rather than guessing. No additional paid calls are authorized.

## Architecture C — semantic preparation, AGENT-66–71 (local, 2026-12-01)

This section supersedes earlier claims of general language acceptance. The owner
approved local implementation only. No push, CI, paid calls, live SQL, mobile
release build or deployment occurred. SMART_AGENT_ENABLED's default is unchanged.

Baseline local/remote: `2af6a177977dc3119293b24645706a4a2a557f1c`.
Tests-first checkpoint: `d2341f2`. It contains the specification and synthetic
product tests, before application changes. Initial PostgreSQL execution: 10 tests,
9 expected failures, 1 successful 17:00–19:00 control. Six failures exercised the
new contract; three legacy-shaped failures independently demonstrated noon
normalization rejection, missing ambiguity choices, and missing typo suggestions.
No Round 5 provider payload was reconstructed or represented as captured evidence.

### Contracts and module responsibilities

The exact action-field matrix and state transitions are documented in
`AGENT_SEMANTIC_RESOLUTION.md`; executable schemas are in `agent_semantics.py`.
Seven tools remain, with optional strict `target`, `changes`, `evidence` and
`selection` objects. Target date/start/end are separate from replacement
date/start/end/end-date/duration. Existing maintenance title and new description
are distinct. No model identity, permission or database ID is accepted.

- `agent_semantics.py`: shape validation, source-role interpretation, equivalent
  representations, independent source constraints and explicit legacy boundary
  lowering. Captured legacy inputs are not rewritten. Both input shapes feed the
  same preparation engine; there is no second execution/resolution architecture.
- `agent_clarification.py`: bounded versioned draft state, scope/revision/expiry,
  opaque candidate handles, ordinal/clock selection, typo suggestions and safe
  model-visible context. Fingerprints and owner identifiers are not sent as
  model selection authority.
- `agent_workflow.py`: existing transaction-bound authorized queries and proposal
  preparation, now with target-clock filtering, actual candidate lists and common
  clarification lifecycle. An invalid repeated claim blocks preparation without
  erasing independently verified draft facts.
- `agent_time.py`: bounded clock/number/period/duration grammar and contextual
  morning-noon interpretation. Explicit midnight/AM is not silently rewritten;
  overnight dates and actual-date Jerusalem DST validation remain authoritative.
- `agent_runtime.py`: new declarations/instructions and filtered draft context.
  Existing request lease, account gate, family lock and context revision remain.
- `agent_diagnostics.py`: one additional fixed reason, APPROXIMATE_TARGET. No raw
  prompts, arguments, database records or credentials are added to diagnostics.

### State and resolution policy

`pending_business` version 2 is stored in existing JSON context. Verified
non-executable drafts have a fixed 48-hour lifetime to preserve the historical
next-day missing-hours assertion and its original absolute date. Candidate and
calendar choices have a fixed 600-second lifetime, capped by draft expiry; replies
do not renew either. The initially specified blanket 600-second draft lifetime
failed that existing product assertion and was corrected, not hidden by changing
the assertion. Executable proposals still expire exactly 600 seconds after their
creation. Historical incompatible drafts cannot supply executable authority.

Calendar contradiction parsing and source verification are retained as typed
evidence inside the same state; they are not replaced with model-chosen dates.
Historical hours/flag handling is retained at the compatibility boundary. The new
model schema does not expose continue_pending; compatible source-backed follow-up
and offered selection drive the common draft lifecycle.

At most five actual authorized choices are shown. Larger matching sets ask for
narrowing without implied uniqueness. Existing 500-record limits remain. Handles
require an independently recognized current user selection, then current scope,
revision, expiry and database fingerprint validation. Ordinals refer to the latest
current offered set; an old/forged model handle cannot select it. A new AgentTools
instance on every test turn exercises persisted restart recovery.

Typo matching uses bounded Unicode edit distance only after authorization: one
edit for 3–5 character words, two for longer words, none for shorter words; words
are bounded to 64 characters and selectors to 16 words. Suggestions cannot create
proposals without explicit selection. Literal new descriptions are not corrected.
Identical/similar titles stay separate candidates, including their vehicle/date.

Preparation source input is bounded to 4,000 characters / 128 words, stored draft
JSON to 32 KiB. The three-second monotonic preparation deadline includes a final
post-prepare check, whose exception rolls the transaction back. This is distinct
from the existing five-second per-SQL-statement timeout. No partial result or
proposal is reported as success when processing limits are exceeded.

### Preserved security and compatibility

Account/family identity, reservation ownership, maintenance creator permission,
current-entity validation, business conflicts, immutable proposal arguments,
UUID/revision approval, single pending proposal, execution-time snapshot checks,
transactional execution, ledger idempotency, deletion fencing and RESTRICT/retention
guarantees remain in their existing services. Approval/execution use zero models.
No migration, PostgreSQL extension, mobile change, SDK/model change, provider-round
increase, unconditional repair call, support rewrite or analytics rewrite is added.
Mobile protocol remains agent-proposals-v1 and the existing text/cards UI is used.

### Final local verification

PostgreSQL **17.11**, Docker `fca-agent-semantic-disposable`, bound only to
127.0.0.1:55479. `fca_agent_disposable` is verified before schema resets/imports;
the existing deletion fixture additionally uses synthetic `test_gemini` in that
same verified container. No live environment was connected. The existing approved
proposal migration was exercised, not changed.

| Suite | Executed | Failures/errors/skips |
|---|---:|---:|
| New semantic product/conversation/security tests | 51 | 0/0/0 |
| Frozen provider regression suite | 15 | 0/0/0 |
| AGENT-61–65 | 12 | 0/0/0 |
| Calendar continuation/exact capture | 18 | 0/0/0 |
| Evidence/security suite | 42 | 0/0/0 |
| Historical orchestration boundaries | 12 | 0/0/0 |
| PostgreSQL migration/execution/concurrency/ledger suite | 39 | 0/0/0 |
| Actual deletion orchestration integration | 2 | 0/0/0 |
| Unit, temporal, support, auth, identity, family, chat checks | 172 | 0/0/0 |
| Android selected Chat/Agent unit tests, actually rerun offline | 25 | 0/0/0 |
| Swift 6.4.1 Linux Chat checks, compiled and executed | 80 checks | 0 failures |

The PostgreSQL runs contain 191 executions but **176 distinct tests**, because
EvidenceSecurityTests inherits the 15 frozen tests. Do not add those twice.
Combined Backend count is **348 distinct tests** (176 PostgreSQL + 172 other).
The temporal matrix additionally exercises 20 range/reference-clock subcases,
explicit midnight rejection and three spoken-duration forms; these are not added
again to test-method totals. All seven mutation actions were prepared and approved
through existing deterministic execution, with no mutation before approval.

Covered new cases include separate old/new intervals; interval-specific cancel;
actual choices and retained changes; ordinals/natural clock choices; typo choice,
duplicates, rejection and no match; multi-vehicle selection; expired/forged/changed
selection; cross-owner/family restrictions; permission changes; topic switches;
legacy state versions; malformed redundant claims; date-role contradictions;
overnight/duration; exact proposal TTL; and final-deadline transactional rollback.

Existing PostgreSQL tests cover concurrent approvals, deletion exclusion locking,
deferred failures, rollback, idempotency and ledger retention. Local test setup
errors (guarded DB name, Windows default text encoding, one mistyped test-class
name) were corrected in invocation/runner setup without weakening assertions.
An Android UP-TO-DATE result was followed by an explicit test-task rerun before
reporting execution. No Xcode/iOS simulator or physical-device test ran here.

Support catalog drift, Python syntax and git diff checks pass. Frozen A–H and
calendar capture SHA-256 values match the tests-first specification. All original
captured arguments/product assertions are unchanged. The old exact-schema test
was updated solely to assert the approved new strict tool schema.
Local PostgreSQL logs: `.git/semantic-<unittest target>.log`; Android JUnit reports
remain under the ignored existing build output. No evidence/ledger file is staged.

### Efficiency and acceptance boundary

Offline SDK 2.17.0 serialization with identical synthetic initial message, model,
tool mode and no history: **11,308 -> 15,226 UTF-8 bytes** (+3,918; approximately
34.6%). Both requests expose ten initial tools. This measures serialization, not
tokens, real-provider cost or latency. Reproduce with
`tests/local_agent/measure_semantic_request.py`.

Actual mocked application orchestration verifies one call per complete/clarifying
interpretation turn, including ambiguity then selection. Selection currently still
uses the ordinary single interpretation call; a zero-call selection fast path was
optional and is not introduced. Structured approval remains zero-model.

Remaining limits: natural language is bounded, not unrestricted; unsupported or
ambiguous role associations need clarification. Independent held-out inputs,
current-provider behavior and physical acceptance remain unverified. Retain the
existing AGENT-01–65 traceability/results; the new tests supplement rather than
replace those requirements. AGENT-66–71 live argument details remain unknown.

Recommend at least 12 independently authored scenarios / about 24 model turns,
covering all actions, multiple entities, typos, contradictions, stale context and
role assignment, with negative authorization controls. Using the **previously
reviewed, not newly quoted** USD 0.25/M input and 1.50/M output, FX 4, 2x margin,
32,000 input-byte bound and 2,048 output-token bound gives 0.088576 ILS reserved
per call, or 2.125824 ILS for 24 calls. A separate 2.50 ILS evaluation allocation
would provide limited headroom. Fresh pricing, full serialized-input bounds and
owner approval are mandatory before any future call; this is not an invoice or
permission to spend. Physical Round 5 spending must first be reconciled under the
owner's 4.50 ILS cumulative ceiling. Existing ledger reservations remain 3.438792
ILS; no reset, refund or additional reservation occurred during this work.

Ready for focused local owner/reviewer review and independent held-out design,
not claimed physically accepted or approved for publication. Any push, CI,
Development deployment or paid acceptance remains a separate owner decision.


## Remediation phases 1–3: offline completion (2026-12-02)

Phase 1 maps only MAINTENANCE_FORBIDDEN/403 after transaction rollback,
keeps infrastructure failures on the recovery path, gives fixed routes precedence
over question, rejects malformed calendar payloads before saving context, and
explicitly rejects reservation date filters outside period=range.
Phase 2 supplies descriptions for all 20 functions, differentiates read/mutation
and support/unsupported, and exposes only read_state.action/has_more, never cursors.

Owner-approved deferral: CalendarInput's JSON Schema does NOT structurally encode
all Pydantic cross-field rules. Do not claim equivalence. Three date forms and
forbidden combinations are documented in field descriptions/system instructions;
Pydantic shape(), resolve_date(), range/weekday/DST checks remain authoritative
and unchanged. Explicit null versus omitted fields also remains a known schema
compaction difference. Structural changes are deferred pending a new live trial.
No NLP, grounding, coercion or repair loop was added.

Offline verification includes the 324-case omission/null/valid-value calendar
shape matrix plus invalid types/bounds, blocked SDK transport, full nested schema
preservation, pagination/filter changes, all seven business actions, structured
approval, ownership, isolation, rollback and lost-ack recovery. Historical captured
arguments are replayed unchanged through Pydantic; this is NOT end-to-end replay
of their original database fixtures and NOT evidence of better model interpretation.
Existing historical evidence and evaluation ledgers are preserved.

Proposed live follow-up (NOT authorized/executed): gemini-3.1-flash-lite MINIMAL,
original 26-scenario functional suite, actual runtime and verified disposable PG17,
no proposal approval/execution. Skip dependent selection/continuation calls if
prerequisites fail; never fabricate handles. Include positive read/availability/
analytics/selection controls, not only the nine failed scenarios. Maximum 26 calls,
2048 combined output/thinking tokens, no retries/fallback, 30-second timeout.
Reserve before each call using final serialized input size, FX=4 and margin=2,
no cache discount. At a 24000-byte bound and $0.25/$1.50 per million tokens,
maximum reservation is 0.072576 ILS/call, 1.886976 ILS total.
Current ledger: 12.484391 ILS; ceiling 13.06; remaining 0.575609.
The full plan needs a separately approved ceiling of at least 14.371367 ILS.
No ceiling change or new reservation has been made. Reverify prices, actual wire
size, fixture clocks, request hashes and budget before any live execution.

Final local results: 82 selected offline tests ran (76 passed, six PG concurrency
checks initially skipped); those six then passed separately on verified local
PostgreSQL 17.11/test_gemini. The agent PostgreSQL suite passed 42/42, giving
124 distinct passing tests and no remaining skipped test in these selected suites.
A first runner invocation had an import-path error, corrected in the runner only.
Final nine-case request sizes: compact 22550–22632 bytes; actual SDK HTTP bodies
23772–23854 bytes. Both fit 24000; the remaining wire margin is small, so live
preflight must recheck every final body, particularly continuation histories.
Contract replay: 54 captured function argument sets inspected unchanged, 39 accepted
and 15 rejected by current Pydantic. This intentionally does not repair historical
model output. Five Gemini 3.8 replies are included; both F20 timeouts have no
arguments and are excluded, not counted as semantic failures.
Local logs: .venv/phase3-final.log, phase3-postgres.log,
phase3-capacity-postgres.log and phase3-replay.log (ignored, not release artifacts).
The earlier replay log contains intermediate size measurements; final sizes above
and phase3-final.log supersede those measurements, not any provider evidence.
