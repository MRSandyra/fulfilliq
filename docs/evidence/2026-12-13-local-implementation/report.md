# FulfillIQ operational implementation and re-audit

Date: 13 December 2026 (Asia/Jakarta). Baseline: 55ff56b222fdcca6b19bb44361adbe59f78c3307. Target repository: D:/My Life/Projects/portfolio/fulfilliq. HEAD matched the audit and the checkout was initially clean. Implementation was developed and tested in an isolated archive copy, then source/docs/tests were copied back only after baseline-content checks. Historical evidence files are retained unchanged.

**Product for real-store pilot: NOT_READY. Operational ML: NOT_READY / OFF.** Local implementation is available for internal UAT preparation. This is neither READY_FOR_CONTROLLED_PILOT nor a production/security sign-off.

## Available behavior and architecture

The new /ops workflow imports a bounded generic order CSV, reconciles its input records, explains attention priority, opens order/source history, and persists registered assignment, handling status, notes, actor and time. Refresh/restart retains actions. Concurrent stale handling/source revisions produce409; no email, chat or automated external action exists.

The minimum architecture is built React + a standard-library Python loopback HTTP service + SQLite on one local machine. FULL-synchronous WAL transactions commit input bytes, receipt, versions/current state and audit together. One server lease protects a workspace; at most five HTTP workers operate concurrently. Random bearer keys resolve to registered operators. Host/Origin checks and a narrow static route prevent arbitrary public/private file exposure. This local capability design is not LAN/internet authentication, an encrypted transport or proof of Windows ACL isolation.

The generic CSV adapter is explicitly provisional. Olist retains its historical Brazilian checkout/event/BRL semantics on its own preparation/replay/analytics path. Historical prepared, curated, export and aggregate-publication outputs now use content-verified immutable snapshots and an atomic pointer. New cloud source uses conditional S3 creation; no cloud request was made.

See [contract](../../operational-csv-contract.md), [runbook](../../local-operations-runbook.md), and the complete [F01–F16 matrix](acceptance-matrix.md).

## Before/after evidence

The recreated baseline probes in before-probes.json demonstrated silent omission of missing purchase/promise rows, unknown money changing to zero, duplicate items multiplying value, malformed JSON roots escaping controlled validation, ambiguous event selection and stale bundled code. These were reproduced from the audit on a disposable synthetic fixture before changes.

Post-change historical CLI regression reconciles nine source orders as seven placements and two explicitly rejected itemless orders. Seven delivered outcomes yield six late deliveries and BRL280.00, matching the independent fixture reference. Missing historical required fields get rejection reasons rather than disappearing. The generic operational contract separately accepts canceled/shipped/itemless records and marks missing money/promise/ordered time incomplete.

Maximum operational runs contain10,000 orders ×5 revisions =50,000 records in exactly52,428,800 bytes. Every sample independently checks the complete identity set, latest revision5,5,000 eligible delivered outcomes,2,500 late, late rate0.5 and12,340,000 minor units. The API's exact money string is "12340000"; configured example precision2 means123400.00 currency units, not12340000 whole units. This is synthetic IDR configuration, not a user-agreed amount convention.

## Concurrency, atomicity and recovery

- Five simultaneous writers starting at the same handling revision produce exactly one committed action and four detected conflicts. Restart retains that single audit entry. Source correction also invalidates a stale detail even when handling revision has not changed.
- Concurrent identical imports share one durable input/receipt; exclusive immutable writes accept one payload and reject a contradictory competitor. SHA checks catch renamed/tampered content. S3 tests enforce conditional first create and distinguish412/403; these are realistic doubles, not AWS verification.
- Failure injection after input persistence, during order writes and before commit leaves prior orders/revision/inputs unchanged. Failed actions leave no half audit entry. Failed multi-file snapshot publication leaves the former current pointer readable and hash-valid.
- The isolated restore drill restores10,000 current orders, durable original input, configuration, versions and100 prior actions. A deliberate action after the backup is absent from restore, proving rollback scope. Restore elapsed0.603s and sampled RPO3.203s meet the local4h/1h thresholds. Keys are revoked on restore.
- Synthetic canary data remains on approved private paths and is absent from logs/quarantine/sink/public endpoints. Logical erasure removes the tested workspace and catalogued backups and refuses live/unknown targets. It does not certify media sanitization or independent copies.

## Capacity measurements

Raw results: capacity-initial.json, operator-capacity-fixed.json, operator-capacity-before-preview.json and operator-capacity-final.json. Initial p95 action latency3.205s failed; the first shared-snapshot fix reached1.980s but current-source validation regressed to2.102s. All attempts are retained. Profiling found repeated full-ledger decoding; a bounded cached receipt preview and immutable event decode cache remove that work without truncating the durable/downloadable ledger. Regression tests prove preview isolation and cache-copy safety. The HTTP server shares encoded snapshots for identical committed state, invalidating on action/import/alert changes and at least once per second for calculation time.

The import sample size is20, nearest-rank p95 =5.581s (target≤300s), median5.497s. Each run uses a fresh SQLite workspace; Python libraries and OS cache are warm, OS caches are not flushed. Timing includes domain import, SQLite durability and snapshot validation; browser upload/network/render is excluded.

Operator measurements use five concurrent registered clients ×20 tasks each. A task includes HTTP action + full10,000-order state + detail roundtrip and verifies actor/revision/unchanged money. **Final p95 is0.733s** (target≤2s),100 additional actions verified (301→401 total). Final current-source samples are in operator-capacity-final.json and verification-summary.json; all previous failures are preserved. Results must be requalified on the intended hardware.

Hardware: Windows11 build26300; Intel Family6 Model183;14 physical/20 logical CPUs;34,028,838,912 bytes RAM. Import harness peak process RSS553,541,632 bytes; CPU user151.734s/system43.547s across the combined initial import/action/recovery run. Client/server share a Python process in the benchmark; real browser rendering and transport to another computer are excluded. Bound+1 byte/order/line cases are rejected without replacing valid orders. Cumulative datasets beyond the measured10,000 current orders are not qualified.

## Monitoring, backup and privacy limits

An HTTP rejected import was detected and delivered by the running service's automatic30s maintenance scheduler to its local test sink in18.58s (≤15min). automatic-alert-drill.json records this actual scheduled path. A separate direct signal→monitor test took0.363s. These are local test-sink results; no real recipient was contacted and no operational owner is invented.

Automatic backups run every five minutes when state revision changes. They are same-machine copies with no automatic pruning; owner, retention, disk-space/process-down monitoring and an off-device recovery plan are still required. The local restore drill does not simulate a dead disk, power loss, inaccessible workstation or human response delay.

No customer data was used. The fixed browser-test key existed only in an external disposable fixture harness, never application defaults or committed source. Screenshots and receipts are explicitly synthetic. A final boundary probe exposed an arbitrary CSV under /assets; it was corrected before completion. The local service now serves only index-referenced JS/CSS assets and denies unreferenced JS as well as CSV, /data, database and access-key paths. Historical publishing/build checks allow only approved aggregate files/schemas, and forbid additional CSV/private fields and public symlinks.

## Validation and failures retained

Local regression:63 Python tests;19 frontend tests; Ruff check/format; Mypy21 source files; frontend ESLint, TypeScript and production build; Actionlint for both workflows; Terraform fmt, init -backend=false and validate. Machine-readable run/manifest summaries accompany this report. No plan/apply/destroy was run.

The first action capacity result failed and led to a measured optimization. Initial development lint/type/schema errors were fixed and the final checks rerun; assertions for money, identities, conflicts and previous-snapshot survival were not weakened. No tests were removed. Historical dedup SQL was additionally exercised locally in DuckDB; actual Athena dialect/schema migration and outputs are BLOCKED.

Rendered browser checks cover registered synthetic login, empty state, attention queue, incomplete money, Enter focus into detail, persistent save/refresh/restart, restored quality receipt/assignment history and mobile/desktop focus. The browser's file-chooser and download-event automation stalled, so actual browser file-selection→upload and ledger download are NOT_VERIFIED. Actual authenticated HTTP CSV import/full receipt retrieval and selected-file/download React component tests pass; they are not mislabeled as completed browser file transfers.

The Impeccable finish reviewer required persistent quality, full-ledger recovery and assignment audit visibility. These were implemented and reviewed in a correction pass. See ui-finish-review.md for its exact disposition/scope. Closed historical drawer is excluded from focus, opening focuses Overview, Escape returns to its toggle; mobile whole-page overflow was corrected.

## Dependencies, CI and artifact provenance

Targeted updates move Vite/Vitest/plugin/ESLint/jsdom to compatible current versions with Node26 and update affected Python development/tooling pins. npm-audit.json reports zero known vulnerabilities across installed packages, including production scope. pip-audit.json reports zero known vulnerabilities for the58 resolved Python pins. Scanners are point-in-time evidence; Python3.12/Windows is tested, Linux CI is NOT_VERIFIED.

Advisory triage: the old Vite origin/file-exposure path was relevant during development, so it was upgraded and explicitly bound to loopback with CORSfalse, allowedHosts and fs deny rules. The built operations UI uses the Python server, not Vite. Testing/build dependencies are not included in the Lambda minimal bundle. joblib/sklearn are optional historical research dependencies; no runtime scoring loads them. Scoring refuses before reading either a model or its supplied checksum.

requirements-lock.txt and package-lock.json pin resolved installs. The Python lock was resolved/tested on Windows; actual Linux GitHub Actions has not run. YAML/context local validation passes, and cloud reconciliation now requires explicit workflow dispatch approval plus repository opt-in, rather than running just because credentials are present.

scripts/build_lambda.py packages only the handler and required contract/config/transform modules plus constrained cp312-manylinux dependencies. lambda-build-manifest.json records base commit, dirty working tree, deployed-source SHA-256, source-file hashes, dependency versions and ZIP hash. Embedded normalized source bytes are compared with this checkout. A base commit with working_tree_modified=true is not an assertion that the changed code was committed. Terraform rejects stale ZIP/source/sidecar combinations through a precondition. Old tracked ZIP/vendor trees remain archival, never the default selected artifact; rebuild current artifacts after source/lock changes. No deployment or GitHub run is claimed.

## Gates still requiring the user or an external environment

Important changed files: src/fulfilliq/operations.py and ops_server.py implement the private workflow; storage.py supplies atomic publication; datasets.py, transform.py, local_pipeline.py, exports.py and metrics.py harden historical integrity. web/src/ops-app.tsx, ops-schema.ts and data.ts implement the UI/runtime boundaries. lambda/handler.py, scripts/build_lambda.py, workflow YAML, Terraform configuration and lockfiles cover conditional writes/build provenance. New contract/integration/frontend tests, fixture/capacity scripts and the runbook make the behavior reviewable. transfer-manifest.json lists copied paths and hashes, including generated build outputs; old evidence and tracked archival Lambda artifacts remain unchanged.

| Needed | Gate it opens |
|---|---|
| Actual merchant/export and sanitized representative fixture, including corrections/problem cases | Adapter compatibility and input reconciliation on real semantics |
| Agreed currency/precision/timezone/status/promise meaning, retention and source revision rules | Business contract sign-off; migrate synthetic configuration into a new agreed workspace |
| Rights/permission to process the intended data | Real-data use and privacy review |
| Chosen single-computer/LAN/internet deployment and appropriate access controls | Target security/deployment qualification; LAN/internet requires new architecture controls |
| Named operations, monitoring and backup owners; receiver/acknowledgment/escalation; off-device backups | Operational response, disaster recovery and sustainable retention |
| Two real operators, each completing at least five representative tasks | UAT; automated clients and agent browser actions do not count |
| Authorized staging if AWS is selected | First-write/IAM/SQL/reconciliation/restore verification on that path |
| Seven-day pilot and measured operational benefit;30-day availability for public production claims | Pilot and production readiness evidence |

No seven/30-day waiting, interviews, external UAT, merchant confirmation or operational benefit was fabricated. No push, publish, deploy, AWS account change, cloud-cost operation or notification to others occurred.
