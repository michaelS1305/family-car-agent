# Owner-only AI budget reconciliation

Local CLI only. No endpoint, worker, provider request, schema migration or automatic
release. The owner must verify evidence before using this tool. A hash proves file
identity, not that a document proves the claim. HTTP 400, expired permits, elapsed
time and rounded Usage screenshots alone are insufficient evidence.

## Evidence and destination checks

Use a provider statement/support confirmation specific to the request, or a final,
exact and complete cost reconciliation of a known project/time interval accounting
for every call. Never allocate an unexplained aggregate difference arbitrarily.
Retain the evidence securely outside Git. Do not put personal data, keys or request
content into the decision JSON. Use an operator alias and opaque evidence reference.

Manually verify the selected database belongs to the intended environment. A database
may contain both environment policies, so neither the policy row nor its name proves
which external project the DSN targets. Use the existing owner database access; no new
credentials or grants are created. The tool deliberately ignores `.env` and `DATABASE_URL`.
It uses `FCA_RECONCILIATION_DSN` exclusively and validates `FCA_ENVIRONMENT` with the
existing central resolver (including any configured Push/Apple identity consistency).

Read-only discovery in the owner's database console, before creating a decision:

```sql
SELECT call_id, environment, chat_request_id, state, reserved_nano,
       settled_nano, budget_month, created_at, finished_at
FROM public.ai_provider_calls
WHERE environment = 'development' AND chat_request_id IN (144,145)
ORDER BY created_at, call_id;
```

Do not assume one chat request equals one provider call. Review each exact `call_id`.
This document does not authorize reconciliation of these two calls.

## Decision file

Prepare one JSON file per call under the ignored `.venv` directory (or other secure,
untracked location). Example template, not a verified decision:

```json
{
  "operation_id": "REPLACE-WITH-NEW-UUID",
  "environment": "development",
  "call_id": "REPLACE-WITH-VERIFIED-CALL-UUID",
  "expected_reserved_nano": 180160000,
  "amount_nano": 0,
  "decision": "verified_no_charge",
  "reason": "VERIFIED_PROVIDER_NO_CHARGE",
  "operator": "owner",
  "evidence_type": "provider_support_confirmation",
  "evidence_ref": "REPLACE-WITH-OPAQUE-REFERENCE",
  "evidence_sha256": "REPLACE-WITH-LOWERCASE-SHA256"
}
```

For a positive verified amount use `verified_charge` and `VERIFIED_PROVIDER_CHARGE`.
Amounts are integer nano-USD: one USD is 1,000,000,000 units; floats are rejected.
Evidence types: `provider_statement`, `provider_support_confirmation`,
`complete_cost_reconciliation`. Do not invent tokens when usage was unavailable.

## PowerShell commands (owner, after separate execution approval)

```powershell
Set-Location C:\Projects\family-bot-agent
$env:FCA_ENVIRONMENT = 'development'
$secureDsn = Read-Host 'Verified Development reconciliation DSN' -AsSecureString
$env:FCA_RECONCILIATION_DSN = [System.Net.NetworkCredential]::new('', $secureDsn).Password
$secureDsn.Dispose()

# Use these outputs to prepare the reviewed decision file; neither is evidence of billing.
[guid]::NewGuid().ToString()
(Get-FileHash -LiteralPath '.venv\ai-reconciliation-evidence.pdf' -Algorithm SHA256).Hash.ToLowerInvariant()

# Default is a READ ONLY transaction. Review every field of the returned preview.
.venv\Scripts\python.exe backend\tools\reconcile_ai_budget.py `
  --decision-file .venv\ai-reconciliation-decision.json `
  --evidence-file .venv\ai-reconciliation-evidence.pdf

# Only after owner review: paste the exact 64-character confirmation from that preview.
.venv\Scripts\python.exe backend\tools\reconcile_ai_budget.py `
  --decision-file .venv\ai-reconciliation-decision.json `
  --evidence-file .venv\ai-reconciliation-evidence.pdf `
  --execute --confirm 'PASTE-EXACT-PREVIEW-CONFIRMATION'

Remove-Item Env:FCA_RECONCILIATION_DSN
```

Remove the DSN variable also after an interrupted/failed session. Never paste it into
chat or commit it. Use a new decision file for another call. Preserve the original
operation UUID and identical decision for retries after a lost response; an already
committed identical decision returns `already_settled` without another increment.
Conflicting decisions are rejected. Do not run an UPDATE manually to bypass a guard.

## Transaction and retention semantics

Execution locks the environment policy then the call, checks terminal chat state and
absence of active permits, locks the original budget period, and commits the receipt,
call settlement and period increment atomically. A processing request is blocked even
when its lease expired. Missing periods, environment/reservation mismatch, conflicting
settlement or overflow fail closed. Lock/statement timeouts cause rollback; the CLI
prints fixed errors, never raw exceptions/DSNs/SQL. Re-preview after any rejection.

The original reservation, pricing and timestamps are preserved. Only `unknown` becomes
`settled`; zero is a settlement, not `cancelled`, so quota accounting remains intact.
The settled amount is added to the original `budget_month`. All open reservations are
already counted across months by admission. Verified cost above the original reservation
disables that environment's inference policy, preserving the existing overrun safeguard.

`usage.reconciliation` contains version, the exact validated decision, currency USD,
and server-generated `decided_at`. `finished_at` uses that same instant. Existing cleanup
therefore retains manual settlements for 12 months from decision time, not call creation.
Unresolved calls remain retained; normal account-link anonymization and other retention
rules are unchanged. No permanent exemption is added. Receipts are auditable data, not
tamper-proof against the database owner. Evidence files require their own secure retention.

The tool checks evidence hashes and audit structure; the owner establishes correctness
and completeness of evidence. It never contacts OpenAI to verify charges. A correction
to an already settled decision requires separate review; this tool never overwrites it.
