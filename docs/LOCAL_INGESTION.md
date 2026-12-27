# Local OpenSkin ingestion

## Implementation and operation

The missing handoff files were confirmed absent at base commit
`fbceb27b3b2d6957fba814a1e2ea7c7e386d0399`; the user authorized rebuilding them.
The new implementation uses Python 3.11 standard-library modules only. It does
not install dependencies, schedule jobs or deploy cloud resources.

`src/openskin_raw.py` makes one verified-TLS HTTPS GET with bounded wire and
decoded sizes, checks Content-Length when provided, validates gzip and rejects
duplicate JSON keys and non-finite numbers. It does not follow redirects or
retry HTTP failures. HTTP 429 stops the run and exposes Retry-After.

`src/openskin_bulk.py` checks the nonempty envelope/count, exact source names,
market object types, finite prices and timezone-aware source timestamps.
Unknown/nested source fields remain in raw storage; no individual float or
pattern analysis is performed. Missing, null, zero and negative prices are not
silently replaced.

`src/collect_openskin.py` saves exact received gzip, or deterministically gzip
compresses an uncompressed JSON response. A manifest records source URL, raw
digests, byte counts, source envelope timestamp and HTTP provenance. A sibling
temporary directory is validated and atomically renamed into the completed
batch directory. Repeated collection verifies the saved batch before skipping
the network; conflicting/corrupt batches are rejected without overwriting them.

The UTC request-start hour determines the live idempotency slot. New manifest
schema version 2 separates collection start, collection hour, completed response
receipt (`observed_at`) and manifest record time. Version 1 artifacts remain
readable for audit, but their live observation field represented request start,
not receipt. The first live acceptance artifact from this development session
is version 1 and was preserved unchanged; `bronze_verified/` contains the final
version 2 acceptance run.

Replay without trustworthy original observation metadata records
`observed_at=null`, retains replay time separately and uses wire SHA-256 as
directory identity. Never substitute source update time or replay time for
original collection time. `--observed-at` requires explicit original evidence.

`src/openskin_catalog.py` downloads every catalog page in sequence with a
two-second delay after each response before the next request. It checks page,
limit, stable total, expected page size, source booleans and globally unique
names. Complete batches contain raw page bodies and a manifest; failed runs
remain `.incomplete-*` and are never published as complete. `load_catalog`
checks hashes and page completeness again before replay. No snapshot token is
available, so pagination is a collection window rather than a guaranteed
point-in-time view.

## Verification boundaries

On 2026-12-27, all **52** offline tests passed, together with compileall and
Git whitespace checks. Final live acceptance saved 47,004 items in 7,834,470
gzip bytes; immediate repeat skipped the network. The full 95-page catalog,
collected 21:22:01–21:26:00 UTC, matched the bulk name set exactly.

| Variant | Source flag true | Name heuristic matches | Differences |
|---|---:|---:|---:|
| StatTrak | 5,096 | 5,097 | 1 |
| Souvenir | 7,732 | 7,732 | 0 |

The StatTrak mismatch is the literal source name `StatTrak™ Music Kit |`, with
`is_stattrak=false` and no type. This is a source metadata anomaly for review,
not permission to rewrite its identity. No current Souvenir differences were
observed. The old 2026-10-28 mismatch cannot be causally explained without a
complete historical catalog; changed current counts do not establish its cause.

The final live batch produced 235,020 staging rows (five markets per name),
179,557,552 bytes of JSONL; repeat execution verified and skipped the artifact.
These rows remain local and ignored by Git. Their size demonstrates that staging
retention and database row growth need measurement before cloud cost commitments.

Offline unit tests cover synthetic transport failures, compression, schema
validation, atomic failure handling, integrity checks, hourly idempotency,
UTC conversion, replay and catalog reconciliation. Executed counts and live
results are recorded in root STATUS.md.

Both historical raw bulk snapshots successfully replayed with 38,043 items each.
They were not fetched again. New live checks use the configurable
`https://api.openskin.dev` endpoint and save raw evidence only under Git-ignored
`data/raw/openskin/`.

Sandboxed Python requests reproduced Windows error 10013. The same standard
library HTTPS client succeeded outside the sandbox after execution approval.
This is evidence of a local execution restriction, not a requirement to disable
TLS or change the source host. Elevated-created raw directories may also require
approved execution for subsequent reads in this Windows sandbox.

This is a local acceptance run, not a sustained reliability or Lambda benchmark.
Historical API validation, rate-limit boundaries, production scheduling, S3,
PostgreSQL, dbt and Airflow remain separate work.

## Follow-on data model

[DATA_MODEL.md](DATA_MODEL.md) defines observation history keyed by batch/item/market,
ask and bid separation, explicit currency preservation, correction/late-data
behavior, latest-observation validity and UTC hourly-sample daily metrics.
Database implementation and provider freshness settings require further work.

Prepare local staging without a database or additional Python packages:

```powershell
python -m src.stage_openskin --batch data/raw/openskin/bronze_verified/prices/20261227T210000Z
```

The output is under `data/staging/openskin/v1/`, with a source-derived batch
identity, JSONL checksum and manifest. Amounts are decimal strings for future
PostgreSQL `numeric` loading. The converter does not discard missing markets,
carry old quotes forward, infer currency or analyze nested patterns. Batch
relocation does not change identity. It validates existing artifacts before
skipping and never replaces corrupt output silently.

## Overnight catch-up

`python -m src.catch_up_openskin` stages a range of completed local live
hours in UTC order. Supply a Bronze root containing `prices/` and two
timezone-aware timestamps on whole UTC hours. The start is included and
the end excluded. A 07:00 startup covers the previous 19:00 through 06:00.
For example, with a populated local root, a 12-hour check would use

```powershell
python -m src.catch_up_openskin --bronze-root data/raw/openskin/bronze_verified --start 2026-12-26T19:00:00-07:00 --end 2026-12-27T07:00:00-07:00
```

The example dates illustrate the window. The repository contains no raw
datasets. The command makes no HTTP requests. It checks schema version 2,
live provenance, the expected source URL, request hour and integrity before
staging. It preserves receipt times. Legacy and replay batches remain
available to the single-batch tool. `--base-url` specifies the expected
provider. `--output-root` selects a staging directory.

The JSON report counts newly staged batches and rows, verified skips and
missing UTC slots. Missing hours yield exit code 2 after processing the
available hours. A validation or I/O failure stops the run with exit code 1.
Rerun the same range after recovery. A missing observation cannot be
reconstructed by fetching today's price. Never mark partial output as a
fully published day.

An offline trial used a single verified payload with 12 simulated collection
times under a separate test URL in temporary storage. The initial run staged
2,820,240 rows in 66.22 seconds. A repeat verified and skipped all 12 batches
in 22.92 seconds. No fixture remained. Database writes, Airflow recovery,
S3 discovery and the duration until the dashboard is current need further
testing. The local tool retains its output for downstream loading. Before
deployment, bound staging retention using verified publication checkpoints.
