# Environment-specific Shortcut templates

Links are selected by the existing validated runtime AppEnvironment. Missing runtime
environment, method or authorization returns no link. There is no cross-environment
fallback. Intent types, queries and execution are unchanged.

## Published metadata inspection (2026-11-27)

All eight owner-supplied Apple iCloud signed assets were downloaded read-only,
LZFSE-decoded and their embedded property lists inspected. Each has one action,
with consistent action identifier, descriptor bundle and intent identifier:
Development = com.familycaragent.app.dev; Production = com.familycaragent.app.
No XTL descriptor or preselected vehicle parameter appears. Action parameters are
only AppIntentDescriptor and the action UUID (not a vehicle identifier).

The current public template links are owned by the runtime environment definitions; do not maintain a duplicate identifier inventory here.

All templates ask for the vehicle at action index 0 and trigger enablement.
CarPlay also asks about notification settings; Bluetooth asks for the selected
Bluetooth device. These are metadata observations, not proof that iOS presents or
applies every import question. Cryptographic signature trust was not independently
verified. Published content inspection is a snapshot, not a future immutability guarantee.

## Existing installations and physical acceptance

Updating these links does NOT repair stored action associations in already installed
shortcuts. Owners must manually replace the old templates/actions and update each
automation to reference the correct new shortcut, avoiding duplicate triggers.
Do not reset accounts, device identity or offline queues.

With both apps installed, import each environment's templates and verify its vehicle
picker shows that environment only. Re-export to confirm action association. Check
CarPlay/Bluetooth trigger, TAKE/RETURN direction, vehicle selection and import prompts.
Actual automation execution and environment-correct Backend routing require a separate
owner-controlled physical acceptance cycle. No templates were imported or executed
by this implementation task.
