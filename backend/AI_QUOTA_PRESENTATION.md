# Personal AI quota presentation

## Optional entitlement-aware limits

The server switch `FCA_BILLING_QUOTAS_ENABLED` defaults to off. Only the exact
string `1` opts in. Leave it off unless separately approved after schema and
role verification. With the switch off, admission and display never query
billing objects. The separate database policy controls benefits once the
integration is enabled. Its disabled state alone does not disable SQL reads.

Use the [central resolver](billing_entitlements.py) and existing personal usage
windows. Each dimension uses the greater of its Free limit and the one enabled,
verified Plus limit. There is no stacking, reset, family counter or temporary
quota grant. A paid period or verified grace can qualify. Neither a pending
purchase nor uncertainty qualifies on its own. Expiry immediately restores
Free limits on the next decision. Retries keep their original quota windows
and still pass the monetary budget gate.

Within Free limits admission requires no billing lookup. Beyond Free, reuse
the fenced identity, connection and budget transaction. Take nonwaiting shared
locks on the member and relevant ledger sources before the final statement.
A conflict blocks admission through the existing temporary failure path.
The conditional reservation INSERT evaluates current policy and entitlement
together, with a final UTC day and expiry check. Ledger writers must lock the
source before changing its receipts or allocations. The displayed snapshot
uses the existing repeatable-read transaction and never authorizes a later send.
With billing enabled, display reads the base policy and the shared entitlement
query in one statement. Missing policy or missing identity evidence makes the
display unavailable. Admission checks consent for the fenced principal and
compares that principal with the locked attempt owner even within Free limits.

[Integration tests](tests/test_billing_quota.py) require a fresh isolated
PostgreSQL 17 database named fca_quota_synthetic with the same opt-in as
[the billing fixture](BILLING_SCHEMA.md). Limits in tests are synthetic.

## Source and API
Authenticated `GET /api/chat/agent/usage`, Cache-Control: no-store. Identity/family deletion fences are reused. The canonical FCA_ENVIRONMENT resolves the DB policy. Missing policy or invalid environment returns 503 AI_USAGE_UNAVAILABLE, never another environment's data.

Response: daily/monthly objects with remaining_percentage (integer), exhausted (boolean), reset_at (UTC ISO timestamp); server_time (UTC). No counts, limits, financial information, model or token data are exposed.

The shared ai_budget.quota_usage query is also used by existing admission: DISTINCT chat_request_id, scoped by environment/user, excluding cancelled calls, with original quota_day/quota_month. Multiple provider attempts count once. No counter/table is added. This read does not reserve money, invoke inference or consume quota. System-policy enabled/financial-budget status is deliberately not translated into personal quota exhaustion.

Percentage = floor(clamp((limit-used)/limit*100,0,100)); positive remaining is at least 1%. Zero limit is exhausted/0%, without division. Exhaustion booleans, not the rounded display, gate new messages. UTC midnight and first-of-month resets are computed by the server from DB time.

## Clients
One owner-scoped ChatModel/ChatViewModel quota state feeds both dashboard and composer. Refresh on screen entry, foreground, account changes, request success/failure and return to dashboard. Single-flight fetch; a request completing during a fetch queues one fresh fetch. One-shot reset timer uses reset_at minus server_time (not the device wall clock), then fetches authoritative data. Background cancels timer; foreground refetches. No polling, local reset or parallel counter.

Unknown state displays an em dash, never fake 0/100. A failed refresh retains the same owner's last value and marks it stale. Account changes clear state and cancel previous work. New-send UI and model entry points gate exhausted quotas and preserve draft. Monthly hint takes precedence. Existing pending recovery, approval/cancellation, history and copying remain independent. Personal exhaustion is shown only from quota endpoint booleans; generic 429/provider/budget errors do not invent an exhaustion hint. If a quota rejection's refresh also fails, the existing pending request remains recoverable and the last quota value is marked stale; no unknown daily/monthly reason is fabricated.

## Assets and layout
The supplied Android monthly_usage.xml is renamed monthly_usage_icon.xml without changing its bytes. The current controls use the existing theme-aware icon filter.
iOS reuses the existing AppAssets PNG loader and SwiftPM resources (not the unused legacy catalog). Original RGBA PNGs are copied byte-for-byte with all transparent margins, colors and proportions. The images retain their source dimensions; the quota controls use theme-aware monochrome rendering. There is no checked-in automatic export pipeline; use the current iOS asset guide. Source/bundle integrity is tested.

The quota card sits below logout, above the existing bottom navigation. Two equal progress tracks; native RTL/accessibility labels. Existing wheel anchors and navigation are unchanged. Short Android viewports scroll; regular viewports do not. iOS uses its existing adaptive scroll layout with reserved quota height. Full Xcode compilation, device rendering, Dynamic Type/font scaling, dark mode and foreground reset on physical devices remain release acceptance checks.

## Files for this task
Backend: ai_budget.py, agent_api.py, tests/test_ai_quota.py, this report.
Android: net/ChatApi.kt, net/Http.kt; ui/ChatViewModel.kt, ChatUiState.kt, ChatScreen.kt, AuthenticatedAppShell.kt, DashboardScreen.kt; drawable/daily_usage_bar_icon.xml, monthly_usage_icon.xml; test/ChatQuotaTest.kt.
iOS: Chat/ChatCore.swift, ChatModel.swift, ChatScreen.swift; Auth/EntryModel.swift, AuthAPI.swift; AuthenticatedAppShell.swift; Dashboard/DashboardCore.swift, DashboardScreen.swift; two AppAssets/icons/archive PNGs; Checks/ChatChecks.swift, check-dashboard-resources.py.
Owner-provided assets/icons/archive PNGs and assets/icons/master SVGs remain preserved.

## Deployment preparation (not executed)
No new DB migration or environment setting. The license-plate and chat-recovery migrations are already applied in both live environments and must not be rerun. Live FCA_CHAT_RECOVERY_V2 enablement must be verified by the operator; eventual deployment must drain old Backend workers before serving with the new protocol. Coordinate Backend availability with matching mobile versions. Do not infer physical-device/Xcode readiness from offline checks. No commit, push or deployment authorized in this task.

## Historical implementation verification

The following totals/log references are from the original implementation, not a current CI run.
- Backend CI discovery: 1467 total, 860 passed, 607 opt-in database/environment skips; no failures. `.venv/quota-backend-ci.log`.
- Dedicated synthetic PostgreSQL 17 + quota unit run: 4/4 passed, session-local tables rolled back. Both temporary test containers stopped afterwards.
- Android full testDevDebugUnitTest: BUILD SUCCESSFUL. Final focused quota suite: 5/5 passed, zero skips/failures (includes the additional approve/cancel test). `.venv/quota-android.log`, `.venv/quota-android-focused.log`.
- Swift Chat 107 checks; Auth 316 and environment checks; Dashboard 413 checks passed in WSL. SwiftUI syntax parse passed; no Xcode SDK/typecheck/device claim.
- Dashboard PNG resource checks passed, including 2/2 original-byte integrity checks.
- git diff --check passed (existing line-ending normalization warnings only). Branch remains develop; no commits or staging.
