# Business automation with Python

[![Business checks](https://github.com/PanDevWeb3/business-automation-lab/actions/workflows/checks.yml/badge.svg)](https://github.com/PanDevWeb3/business-automation-lab/actions/workflows/checks.yml) · [Interactive replay](https://pandevweb3.github.io/market-data-lab/automation.html) · [Python backend portfolio](https://pandevweb3.github.io/market-data-lab/) · [Contact PyFeed Lab](https://www.remote3.co/p/pyfeedlab)

A daily import arrives twice, a vendor limits API traffic, and a stock alert times out. What should happen on the next run? I built three small independent cases to make those decisions testable.

| Request | Acceptance check | Implementation |
| --- | --- | --- |
| Load a daily CSV into PostgreSQL | Seven rows produce two inserts, one repeat and four rejections. A replay inserts zero. | [Loader](import_daily.py) · [Synthetic sample](sample.csv) · [PostgreSQL check](check_postgres.py) |
| Recover a paginated order sync | Resume at page two after a restart. Wait on HTTP 429 and store four unique orders totalling $82.00. | [Sync](operations.py) · [Page fixtures](demo.py) |
| Alert a shop when inventory runs low | Five observations queue a low-stock warning and a recovery. An uncertain delivery stays in review. | [Queue and delivery](operations.py) · [Tests](test_operations.py) |

All business data is synthetic. I verified the CSV path with PostgreSQL 16 and SQLite. The order API and Telegram delivery responses are simulated. No external service receives messages.

## Reproduce the cases

Use Python 3.12 from the repository directory. The offline demo requires only the standard library.

```sh
python -m unittest -v
python demo.py
```

Compare the output with [report.json](report.json). One of the 20 offline tests checks the entire report. The script uses temporary SQLite storage and reopens the order database to exercise restart behavior.

## Check PostgreSQL

Use an isolated test database, a virtual environment and a connection string supplied through the environment variable `PG_DSN`. Keep credentials out of code and logs.

```sh
python -m pip install "psycopg[binary]==3.3.11"
python check_postgres.py
```

This check uses a session-local temporary table. It verifies the first run, repeat, conflicting stored key and unchanged total. CI uses a disposable PostgreSQL 16 service.

To keep local example data, run these commands twice against the same fresh demo file.

```sh
python import_daily.py sample.csv --demo-db example.db
python import_daily.py sample.csv --demo-db example.db
```

The alternative command `python import_daily.py sample.csv --postgres` **writes** to the configured database. It creates the example_events table if absent. Use only a dedicated sandbox.

## Decisions to agree before deployment

**Imports.** An event ID is immutable. The date must be ISO formatted and the amount is nonnegative integer cents. Conflicting versions of a valid key in one batch go to review together. A different value for a stored key cannot overwrite it. Bad headers abort the run. Database failures roll back the batch. A caller should inspect the rejected list even when insertion succeeds.

**Order sync.** A checkpoint and its page commit in the same SQLite transaction. This example assumes a stable snapshot with immutable orders. Retries are bounded at three attempts for selected transient responses. A malformed page, conflicting amount or cursor loop stops progress. A production adapter would supply authenticated reads, a timeout, cursor expiry handling and a new snapshot identifier for each export.

**Alerts.** The first observation sets a baseline. The threshold is five units. A transition to five or below queues one warning. A transition back above five queues one recovery. The worker reserves a notice in Review before it calls the adapter. A crash or ambiguous timeout therefore requires manual review. A confirmed rate limit can requeue a notice with a delay. The worker makes at most three delivery attempts. A real adapter must provide a chat destination and verify acknowledgement. Use one worker per database.

[Full test evidence](https://github.com/PanDevWeb3/business-automation-lab/actions/workflows/checks.yml) · [Docker API companion](https://github.com/PanDevWeb3/python-backend-casebook/blob/main/HANDOFF.md) · [Services and rates](https://pandevweb3.github.io/market-data-lab/#services)
