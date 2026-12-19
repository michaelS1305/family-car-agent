# Disabled Data API diagnostic

Optional hosted infrastructure operation, outside the product migration chain.
No change is authorized by this guide. Keep results outside Git.

## Development baseline

1. Confirm project and disabled Data API switch in Studio. Stop if enabled.
2. Run [preflight.sql](preflight.sql) in SQL Editor. Save the result privately.
   Review all role and database overrides, role memberships and DDL hooks before
   proceeding. This snapshot covers selected schema ACLs and effective privileges,
   not table grants, every connection, service defaults or the live PostgREST cache.
   Confirm direct clients do not log in as authenticator. Its role setting spans databases.
3. Run both [logs.sql](logs.sql) queries separately in Studio Explorer with a fixed
   retained UTC window. Record start, end, missing coverage and hourly exact errors by
   source. Do not add sources together as distinct incidents. Investigate REST and
   GraphQL traffic, including failed calls, against known clients and external jobs.
4. Record project-filtered Logs Ingest for a complete day from organization Usage,
   plus request volume, uptime and exceptional activity. Avoid partial buckets.
   Do not infer billed bytes from message length. Keep baseline and treatment separate.

## Future change and reversal, separate approval required

Stop on existing target, conflicting settings, unexpected access or unexplained consumers.
Development can test safety without reproducing the error. It cannot establish savings
without a comparable baseline. Run [checks.sql](checks.sql) alongside preflight.
Review the actual behavior of hooks matching CREATE/DROP SCHEMA, including grants
and external effects. Equal fingerprints alone do not establish safety. Confirm
the operator can manage the role. Preserve the previous
settings privately. With an absent override and absent target only, follow the
[provider procedure](https://supabase.com/kb/troubleshooting/schema-pg_pgrst_no_exposed_schemas-does-not-exist)
using [apply.sql](apply.sql) in one transaction. Verify the selected project manually.
The SQL cannot identify the environment. Create the empty reserved schema, set only the authenticator
schema list to it, notify PostgREST and commit. No grants or switch changes.
Roll back the transaction if any step fails before commit.

After commit, repeat preflight and checks. Record target_oid privately for cleanup.
Expect schema_settings 0 to 1, expected_override false to true, owner_matches true,
zero dependencies and non_owner_grants, unchanged existing_acl_fingerprint.
Verify the switch, effective API denial, empty target, trusted owner,
no client or PUBLIC creation rights and unchanged prior ACLs. Check Auth, Backend
reads and worker health. Repeat both log checks and Usage over a comparable full day
after reload. Watch for new cache, permission or service errors.

On unexpected changes, confirm the override still matches this operation. Restore
the recorded setting ([rollback.sql](rollback.sql) only when originally absent), notify and commit.
Verify reload and effective denial before dropping only the newly created empty
schema with RESTRICT using [cleanup.sql](cleanup.sql) with the saved OID.
Stop on dependencies or configuration drift. Never use CASCADE.
Repeat baseline checks. Original log noise can recur. Reverse the override before
any future Data API enablement. No automatic promotion or replay.
