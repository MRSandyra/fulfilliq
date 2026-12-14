# Provisional operational CSV v1

This is a generic synthetic adapter, not verified compatibility with a merchant export. No merchant, agreed currency/timezone, access plan, data rights or operational owners have been supplied. Olist historical events use their existing separate contract.

## Configuration and identity

Initialize one private workspace with explicit store_id, source_id, currency (three uppercase letters), minor_units (0–4), IANA timezone, dataset_kind (synthetic or operational), and 1–5 unique registered operator IDs. The generated IDR / Asia/Jakarta / 2-decimal configuration is an example, not an agreed Indonesian business convention. Configuration is immutable for an existing workspace. ML is always false. Optional operational_owner, backup_owner and monitoring_owner remain null until known.

An order identity is (configured store_id, source_id, order_id). A workspace accepts exactly one store/source. Order IDs use letters, digits and _.:-, at most 128 characters. Operator names in a form are not authentication: generated random bearer keys are mapped to registered IDs server-side.

## Wire format and bounds

CSV is comma-delimited UTF-8, optional UTF-8 BOM, with one exact header and strict CSV quoting. Required columns:

    dataset_kind,store_id,source_id,order_id,revision,status,ordered_at,promised_date,delivered_date,amount,currency,updated_at,source_as_of

Optional columns: source_note (at most 8192 characters; durable original input only), shipment_count (blank or 1). Unknown/duplicate/missing columns fail the batch. UI uploads one file; CLI accepts 1–20 files. **Sum** limits across all files are 52,428,800 bytes, 50,000 logical records and 50,000 physical source lines excluding each header, and 10,000 distinct order IDs. A quoted multiline record counts as one ledger record and all its physical lines count toward the line bound. A blank source line is a rejected record, never silently ignored. Header-only input fails. Pre-parse encoding/header/size/line-limit failures have a batch error code rather than a fabricated per-row ledger.

The supported measured dataset is 10,000 current orders, not an unlimited accumulating archive. The per-import distinct-order bound does not cap cumulative workspace growth. Retention/archival and a larger cumulative dataset require a new capacity assessment.

Each acknowledged import stores the exact input BLOB and SHA-256 in the same SQLite transaction as its receipt, event versions and current orders. Filesystem names and payload text are not logged. Ledger identity is import ID → file_index (zero based) → physical line/end_line → validated order ID/revision when available. The private receipt reconciles accepted + duplicate + rejected + not_applied = input records. UI shows 50 entries and downloads the complete stored JSON ledger through authenticated HTTP.

## Business fields

| Field | Rule |
|---|---|
| revision | Positive integer, at most 999999999, scoped to order; supplied by source, not inferred from arrival |
| status | new, processing, shipped, delivered, canceled |
| ordered_at | ISO8601 timestamp with explicit offset; blank accepted as incomplete |
| promised_date | Strict YYYY-MM-DD calendar date in configured business timezone; blank accepted as incomplete |
| delivered_date | Same date form; blank delivered outcome is incomplete and outside eligible late-rate denominator |
| amount | Nonnegative decimal; blank is unknown, never zero; exact configured minor units, excess precision rejected |
| currency | Must equal configuration |
| updated_at | Required offset-aware event revision timestamp, normalized to UTC |
| source_as_of | Required export snapshot timestamp, same across files; at least updated_at, no more than five minutes in future |

NaN, Infinity, negative money, exponent notation, excessive precision or money above 999999999999 minor units are rejected. Per-order money uses integer minor units; aggregate API values use decimal integer strings to avoid JavaScript precision loss. A total with any missing amount is unknown; a separate known subtotal and missing count remain available.

Canceled, shipped and itemless generic order records remain orders. No line-item join is used for this adapter. Missing promise/ordered time/money is explicit incomplete data. Returned, lost, unknown statuses, split/partial shipments and multiple shipment_count are rejected; their semantics have not been agreed. promised_date means the source's order-level delivery promise, not a dispatch deadline. No carrier state is inferred.

## Version, retry and correction rules

Canonical event bytes are UTF-8 JSON with sorted keys, compact separators, Unicode preserved and non-finite numbers forbidden. Input SHA covers exact input bytes; canonical version comparison covers the normalized business event. The import fingerprint is SHA-256 of canonical JSON of the ordered list of input SHA-256 values.

Identical same-order/same-revision events are duplicates. Contradictory contents at the same revision reject the entire import. Highest numeric revision is current regardless of file/arrival order; older valid revisions remain in history without replacing current state. A later revision can correct a promise or shipping status, with old promises visible in source history. A changed export source_as_of can refresh an otherwise identical event without redefining its immutable content. Byte-identical retries reference the original durable import and return duplicate counts without another input copy.

If any row is rejected, accepted candidates become not_applied and no order/version state changes. The rejected receipt and original bounded input remain private for diagnosis. A storage exception before commit rolls back inputs, receipt and order writes. Limits or malformed framing fail before data mutation. No import implicitly deletes orders absent from the export.

## Operator lifecycle and priority

Shipping status remains separate from handling status: untouched, in_progress, done. An action stores registered actor, previous/current assignment, previous/current handling status, note (max 2000 characters), UTC time and monotonic handling revision. The HTTP action must match **both** handling revision and source revision; conflict returns 409 and requires reopening the latest detail. Import corrections retain operator history.

Rules use the configured business date: active overdue promise first, today/tomorrow promise second, incomplete data third, other active fourth, terminal last; order ID breaks ties. Completed/canceled shipping states are terminal regardless of handling status. Delivered-late means delivered with both dates and delivered_date > promised_date. No eligible outcomes means null late rate. Rules produce reasons, never an ML score or an external notification.

Source snapshot time, successful import time, calculation time and freshness limit are distinct. The default example freshness limit is 36 hours for a daily batch; an old or missing source/import is stale. The browser ages loaded snapshots without refetching. Stale data requires source inspection before human external action.
