# FulfillIQ Cloud

**Understand delivery delays. Keep follow-up organized.**

A missed delivery promise creates two tasks: understand the delay and decide what to do next. FulfillIQ brings delivery analysis and a local follow-up workspace into one portfolio project, connecting order data with clear priorities, assigned responsibility, and a record of actions.

The work spans data preparation, business reporting, a web interface, and reliability checks. You can explore the screenshots, inspect the evidence, or run a demo with generated orders.

**Current stage:** the operator workspace is a local prototype awaiting real-store testing. Machine learning is disabled in that workflow.

![Historical dashboard showing order volume, late deliveries, and regional patterns](docs/assets/dashboard-overview.png)

*Archived view of the historical Olist dashboard. The figures describe Brazilian orders from 2016–2018.*

## Results you can inspect

| Result | What it means | Evidence |
|---|---|---|
| **98,665 historical orders** | The same order counts and delivery measures were confirmed locally and in an earlier AWS cloud run. | [Historical verification](docs/evidence/cloud-queries.md#full-olist-reconciliation-passed) |
| **6.7% delivered late** | 6,466 of 96,384 completed deliveries with the required dates arrived after the promised day. | [Calculation and recorded results](docs/evidence/cloud-queries.md#full-olist-reconciliation-passed) |
| **63 Python + 19 interface tests passed** | The restored implementation passed local checks for data handling, user actions, and recovery on 14 December 2026. | [Latest local verification](docs/evidence/2026-12-14-restoration/report.md) |
| **10,000 orders and five simulated operators** | The local workflow was exercised with large sample imports and concurrent activity. | [Test conditions and measurements](docs/evidence/2026-12-13-local-implementation/report.md#capacity-measurements) |

The historical analysis uses Olist data. The operator workflow and capacity tests use generated orders; real-store results and business impact remain unmeasured.

## My contribution and skills

I built the order-data workflow, delivery dashboard, and local follow-up tools, and documented the checks and limitations behind the results.

| Skill demonstrated | My contribution |
|---|---|
| Data engineering and analysis | Prepared order data and defined delivery measures that keep duplicate records and missing values from distorting results. |
| Product development | Built the dashboard and workflow for priorities, assignments, handling status, and notes. |
| Cloud engineering | Implemented the historical AWS data workflow and recorded how its results matched local calculations. |
| Reliability and communication | Tested competing edits, failed imports, and backup/restore; documented the evidence and what still needs validation. |

## What users can do

### Explore delivery performance

The historical dashboard shows how often deliveries missed their promised date, how patterns changed over time, and where delays were concentrated. Regional and product-category views help an analyst choose where to investigate.

The late rate includes completed deliveries with both a promised date and an actual delivery date. Orders without that information, and canceled orders, are excluded from that calculation.

### Organize the next action

The local workspace demonstrates a daily follow-up process:

1. **Import an order file** and review accepted, duplicate, or rejected rows.
2. **Open the attention queue** to see priorities explained by overdue promises, approaching deadlines, or missing information.
3. **Choose an order**, assign an operator, and record a handling status and note.
4. **Return later** to find the saved history, including who changed the record and when.

Updates from two operators are checked for conflicts before one can overwrite the other. Customer or carrier contact stays with the human operator; the app records the follow-up.

<details>
<summary>View the local follow-up workspace</summary>

![Local workspace showing an import-quality report, attention queue, and saved action history](docs/evidence/2026-12-13-local-implementation/ops-desktop.jpg)

*Generated sample orders. The rejected import leaves the previous valid orders available, while saved responsibility and notes remain visible.*

</details>

## Decisions that make the project useful

| Decision | Why it matters |
|---|---|
| Keep counts and money consistent | Repeated imports and duplicate source records must not inflate the reported totals. |
| Explain data problems | Users can inspect rejected rows and distinguish missing information from a genuine zero. |
| Preserve a shared history | Assignment changes, notes, and handling status remain available after a restart. |
| Test failure and recovery | Failed imports retain the previous valid state; backup and restore checks verify that saved work can be recovered locally. |

These decisions connect data engineering with product development: a useful report needs trustworthy numbers, and a useful workflow needs dependable records.

## Try it locally

The demo needs **Python 3.12 and Node.js 26+**. It runs on one computer with generated sample data and does not require an AWS account.

Follow the [local setup and demo guide](docs/local-operations-runbook.md). After starting the service, open **http://127.0.0.1:8765/ops**, sign in with a generated operator key, import the sample file, and save a follow-up note.

<details>
<summary>Run the historical analytics demo</summary>

After installing the dependencies in the setup guide, run these commands from the repository root:

```powershell
.\.venv\Scripts\python.exe scripts/generate_synthetic_fixtures.py --output data/synthetic
.\.venv\Scripts\python.exe -m fulfilliq.cli prepare --source data/synthetic --output data/prepared/synthetic
.\.venv\Scripts\python.exe -m fulfilliq.cli replay --input data/prepared/synthetic --output data/batches/synthetic
.\.venv\Scripts\python.exe -m fulfilliq.cli local-ingest --input data/batches/synthetic --output data/local-curated/synthetic
.\.venv\Scripts\python.exe -m fulfilliq.cli local-query --input data/local-curated/synthetic --output data/exports/synthetic --mode synthetic
.\.venv\Scripts\python.exe -m fulfilliq.cli build-dashboard-data --input data/exports/synthetic --output web/public/data --mode synthetic
npm --prefix web run dev
```

This preview uses generated historical-format records, so its figures differ from the full Olist results above. The development server is for local preview.

</details>

## Current scope

The operator prototype supports one configured store, one defined order-file format, and up to five operator identities on a single computer. Its generic file format is still provisional. The historical Brazilian dataset remains a separate analysis.

Before a real-store pilot, the project needs a representative merchant export, confirmed business rules and data permissions, an access plan, and people responsible for monitoring and backups. It also needs testing by real operators and a measured pilot. **The real-store pilot is not ready.**

Earlier machine-learning research is documented separately. It is not used to prioritize active orders, and operational ML remains disabled pending suitable evaluation.

See the [readiness assessment and remaining requirements](docs/evidence/2026-12-13-local-implementation/acceptance-matrix.md) for the full scope.

## Technical summary

| Area | Tools |
|---|---|
| Data and backend | Python, SQL, DuckDB, SQLite |
| Web interface | React, TypeScript, Vite |
| Historical cloud implementation | AWS S3, Lambda, Athena, Terraform |
| Testing and automation | pytest, Vitest, GitHub Actions workflow definitions |

For a closer review:

- [System design](docs/architecture.md) and [data flow](docs/data-lineage.md)
- [Local workflow guide](docs/local-operations-runbook.md) and [order-file rules](docs/operational-csv-contract.md)
- [Delivery-measure definitions](docs/metrics.md) and [data dictionary](docs/data-dictionary.md)
- [Implementation evidence](docs/evidence/2026-12-13-local-implementation/report.md) and [restoration verification](docs/evidence/2026-12-14-restoration/report.md)
- [Historical model research and limitations](docs/ml-model-card.md)
- [Security documentation](docs/security.md) and [cloud cost controls](docs/costs.md)

## Data and attribution

The historical analysis uses the Brazilian E-Commerce Public Dataset by Olist, licensed under CC BY-NC-SA 4.0. Source data is excluded from this repository. Review [DATA_LICENSE.md](DATA_LICENSE.md) before redistributing data or derived assets.
