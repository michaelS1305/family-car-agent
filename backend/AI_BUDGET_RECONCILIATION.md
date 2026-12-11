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

## Decision file

Use the CLI's validated decision schema in `tools/reconcile_ai_budget.py`. Prepare one
private decision per exact provider call, not per logical chat message. Never infer
billing from a status code, aggregate screenshot or elapsed time.

| Field | Required evidence |
|---|---|
| `operation_id` | New UUID for the decision; preserve it for identical retries |
| `environment`, `call_id` | Verified destination and exact provider-ledger call |
| `expected_reserved_nano` | Exact existing reservation; no guessed/default amount |
| `amount_nano` | Verified integer nano-USD settlement; no floating point |
| `decision`, `reason` | Matching `verified_no_charge` / `VERIFIED_PROVIDER_NO_CHARGE` or `verified_charge` / `VERIFIED_PROVIDER_CHARGE` |
| `operator` | Non-personal operator alias |
| `evidence_type` | `provider_statement`, `provider_support_confirmation` or `complete_cost_reconciliation` |
| `evidence_ref`, `evidence_sha256` | Opaque reference and lowercase SHA-256 of the private evidence file |

Keep both files outside version control. Do not invent token usage when unavailable.
The default preview is read-only; execution requires the exact preview confirmation
and separate owner authorization. A matching digest is not proof of valid billing.

## PowerShell commands (owner, after separate execution approval)

```powershell
# Start at the repository root.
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
