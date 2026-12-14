# Local provisional operations

For one computer only, Python 3.12, Node 26+, local NTFS (the tested filesystem). The Python service binds 127.0.0.1 and serves a built React UI. Vite is a development tool, not the operations deployment. LAN/internet hosting, TLS, shared-device identity, Windows ACLs and real operators have not been verified. Do not use customer data until the gates in the new evidence report are met.

## Start a disposable synthetic workspace (PowerShell)

Run from the FulfillIQ repository:

    py -3.12 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
    .\.venv\Scripts\python.exe -m pip install -e . --no-deps
    Push-Location web
    npm ci
    npm run build
    Pop-Location
    $demoRoot = Join-Path $env:LOCALAPPDATA 'FulfillIQ-synthetic-demo'
    .\.venv\Scripts\python.exe scripts/generate_operational_fixture.py --output "$demoRoot\fixtures"
    .\.venv\Scripts\python.exe -m fulfilliq.ops_server init --state "$demoRoot\private" --config "$demoRoot\fixtures\demo-config.json"
    .\.venv\Scripts\python.exe -m fulfilliq.ops_server serve --state "$demoRoot\private" --web web/dist --port 8765

Open http://127.0.0.1:8765/ops. The init output identifies the private local-access-keys.json file. Read one generated demo operator's key locally and enter it on the login screen. Keep this file outside the repository and browser public roots. Do not paste keys into tickets, URLs or screenshots. Rotate all keys using the keys command if a key is exposed; logout revokes the current operator's key, so that operator needs a fresh key to return.

Choose fixtures/demo-orders.csv, inspect the quality receipt, open an order from the queue, set registered assignment/handling status and note, then save. Refresh and restart the process to check persistence. A second operator using a stale detail gets a conflict and must reopen it. The generated data, currency/timezone, operator names and notes are synthetic. Two browser tabs or automated clients are not real two-operator UAT.

CLI multi-file alternative:

    .\.venv\Scripts\python.exe -m fulfilliq.ops_server import --state "$demoRoot\private" --input "$demoRoot\fixtures\demo-orders.csv"

This returns the full private ledger. See [CSV contract](operational-csv-contract.md) before adapting any real source.

## Ownership, monitoring and backup

All three owners are unset. Configuring an owner records a name only; no email/chat transport exists. The service checks every 30 seconds while it runs. Rejected imports, server/maintenance failures and missing/stale data create redacted local alerts. monitor delivers pending alerts to local-alert-sink.jsonl, with test-sink identity and owner_verified=false. A crash/restart around sink/DB commit may repeat the same alert_id; consumers must deduplicate. This is not an acknowledged real-owner notification service.

    .\.venv\Scripts\python.exe -m fulfilliq.ops_server monitor --state "$demoRoot\private"
    .\.venv\Scripts\python.exe -m fulfilliq.ops_server backup --state "$demoRoot\private" --backup "$demoRoot\recovery\manual-001.sqlite3"

Automatic SQLite online backups run at most every five minutes when the operational revision changes. Unchanged revisions do not create redundant backups. Manual backup/monitor also works with the UI stopped. A successful import durably stores original bytes, config, orders, source revisions and action audit in one FULL-synchronous SQLite transaction before acknowledgment.

Backup includes configuration, original input BLOBs, receipts, versions, current state, actions and alert state. Its JSON sidecar contains schema version/revision/time/SHA-256. The plaintext access-key file is intentionally excluded; restored authentication hashes are revoked. Backup catalog tracks exact paths/hashes for controlled erasure.

Backups are local copies on the same machine, so disk/device loss is **not covered**. No retention pruning runs automatically. An owner must agree off-device encrypted backup, free-space monitoring and retention before pilot; an indefinitely running large workspace will grow and requires disk capacity management. Copy each SQLite backup together with its JSON sidecar; do not live-copy WAL files as a backup.

## Restore and rollback

Stop the service if changing which state directory it uses. Restore always requires a new target and matching schema version; it never overwrites an existing database:

    .\.venv\Scripts\python.exe -m fulfilliq.ops_server restore --state "$demoRoot\restored-001" --backup "$demoRoot\recovery\manual-001.sqlite3"
    .\.venv\Scripts\python.exe -m fulfilliq.ops_server keys --state "$demoRoot\restored-001"
    .\.venv\Scripts\python.exe -m fulfilliq.ops_server serve --state "$demoRoot\restored-001" --web web/dist --port 8765

Validate order/receipt/action counts and business totals before resuming. Transactions after the chosen backup are absent by design; replay acknowledged source inputs and review post-backup operator work explicitly. Preserve the former workspace for rollback. There is no automatic cross-version migration: keep matching code + lockfiles + schema-1 backups together. Invalid hash/schema/integrity fails closed.

The measured local restore/RPO drills are in [evidence](evidence/2026-12-13-local-implementation/report.md); their seconds-scale results are not promises for hardware failure or another deployment.

## Scoped erasure

Only for an explicitly disposable synthetic workspace, after stopping its server, use erase with its exact configured store ID:

    .\.venv\Scripts\python.exe -m fulfilliq.ops_server erase --state "$demoRoot\private" --confirm-store demo

The command removes known workspace files and hash-matching catalogued backups, refuses unknown/changed files, and refuses outside-workspace backups unless --include-external-backups is explicitly supplied. A live server lease blocks erasure. Retained original fixture files, downloaded ledgers, independent copied backups, screenshots and other state directories are separate copies that the owner must account for. A canary drill proves logical removal from the tested paths; physical media sanitization is NOT_VERIFIED.

## Historical analytics remains separate

make demo-local or the README historical CLI sequence still prepares Olist-contract fixtures, replays events, queries DuckDB and publishes approved aggregates. Prepared/curated/export/public outputs use immutable snapshots plus current.json; resolve the pointer rather than editing snapshot JSON. Synthetic historical fixtures retain BRL and historical semantics. Generic operational inputs are never converted from Olist.

Public publishing fails on unknown files/schema fields. Use a new clean aggregate output directory when legacy flat exports already exist; do not delete unrelated files to bypass the guard. Operational order IDs and notes are served only through the authenticated loopback API. Historical ML research can be installed separately, but scoring always refuses untrusted joblib/pickle loading and is not needed for the operator workflow.

## Verification commands

    python -m pytest tests/unit tests/contract tests/integration tests/ml
    python -m ruff check src tests lambda scripts
    python -m ruff format --check src tests lambda scripts
    python -m mypy src/fulfilliq
    cd web
    npm run test
    npm run lint
    npm run build

scripts/verify_local_operations.py --output NEW_DIRECTORY performs the expensive 20-sample maximum-import/recovery protocol. Install psutil==7.2.2 for its resource sampler (a verification-only tool). scripts/verify_operator_capacity.py --state SYNTHETIC_CAPACITY_STATE --output NEW_JSON repeats only 100 operator tasks after an HTTP change. Both mutate disposable synthetic state and must never target customer data.
