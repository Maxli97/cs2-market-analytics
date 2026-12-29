# Ubuntu host bootstrap

Render the combined CloudFormation template with `python -m infra.build_host`.
It includes the bounded host schedules in `infra/ec2-hours.json`. Supply the
ingestion stack's bucket and alarm topic, a reviewed Git commit, the digest
of its GitHub tarball, and the first excluded local date. A new instance
launches immediately. With schedules enabled the next local 19:00 triggers
the first stop. Launch within the approved daytime window. Review the region, instance
eligibility and gross cost before enabling the schedules. Use default VPC
subnets with an internet route for package installation. The security group
has no inbound rules. The encrypted root disk persists across stops and is
deleted at termination. Preserve any required backups before replacement.

Cloud-init verifies the archive before extraction. For a manual rerun on the
authorized host with the same environment, the core setup command is

```bash
BRONZE_BUCKET=approved-bucket AWS_DEFAULT_REGION=us-east-1 \
  bash /opt/cs2/app/infra/host/setup.sh
```

`BEDROCK_MODEL_ID` is optional. The dashboard counts at most 300 model
attempts per UTC calendar month per persistent dashboard home, including
explicit probes. Startup checks do not invoke either model. The optional
dashboard provider uses project-scoped OpenAI access. Bedrock is isolated
to explicit diagnostics. Market evidence is displayed directly from SQL.
Unix peer authentication maps `cs2_loader` and `cs2_dashboard` OS identities to
the matching PostgreSQL roles. PostgreSQL listens locally. The loader owns the
analytics and Airflow metadata databases. The dashboard role receives SELECT,
read-only transaction defaults and five-second statement timeout. Defaults and
grants cover subsequent dbt views. No public dashboard or Airflow webserver is
started. From an already authorized AWS CLI with Session Manager support,
forward the dashboard for the lifetime of the session with

```bash
aws ssm start-session --region us-east-1 --target "$INSTANCE_ID" \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8501"],"localPortNumber":["8501"]}'
```

Open `http://127.0.0.1:8501` while the instance is running.

### Windows desktop shortcut

The owner's **CS2 Dashboard** shortcut starts the [Windows launcher](../desktop/Open-CS2Dashboard.ps1).
It checks the fixed UTC−07:00 07:00–19:00 window, verifies the local listener
and the selected instance, then checks Streamlit health. A working connection
opens immediately. If the tunnel has ended, complete the AWS CLI browser
sign-in. The launcher only requests port forwarding to 8501 and signs out of
its dedicated CLI profile after connecting. It never starts the instance,
changes the schedule, approves AI access or publishes the dashboard.

Keep the local installation outside the repository. The launcher directory
contains a private `target.json` with `instance` and `account` strings,
`tools/cli/aws.exe` with the complete portable AWS CLI v2 distribution, and
`tools/session-manager-plugin.exe`. Use signed AWS binaries and Windows
PowerShell 5.1. Use `-CheckOnly` to test an active tunnel without signing in
or opening another tab. Run `test/desktop_launcher.ps1` in a separate
PowerShell process for offline branch tests. Recheck the target after any
host replacement. A browser tab closing does not itself close SSM.

## Private dashboard sessions

The sidebar language selector is available to every visitor. Simplified
Chinese is the default. **English** switches the same session to English.
The item name used for queries stays in its canonical market form.

The pilot uses a private connection. Anyone who reaches the app can search
and view quotes, daily statistics, history and local answers immediately.
In **Research assistant**, select **Request AI access** to generate a
request for this tab. A code alone grants no model access.
Verify the requester independently before approving.
As the host owner in Session Manager, from `/opt/cs2/app`, use

```bash
sudo /opt/cs2/venv/bin/python -m dashboard.access approve REQUEST_CODE --hours 2
sudo /opt/cs2/venv/bin/python -m dashboard.access list
sudo /opt/cs2/venv/bin/python -m dashboard.access revoke REQUEST_CODE
```

Replace REQUEST_CODE with the code from that browser. Approve it within
ten minutes and click **Check AI approval** in the same tab. Grants last
two hours by default, up to twelve. The AI checkbox defaults off. Reloading
the browser may generate a new session. Choose **End AI access** before
leaving a shared computer. Revocation blocks subsequent model calls without
interrupting local queries. It cannot recall an already submitted request.

The host directory `/etc/cs2/dashboard-access` is root-owned with group
`cs2_dashboard` and mode 2750. The dashboard can read approvals but cannot
create them. A missing directory or a damaged grant disables inference.
This is an AI gate on the existing private listener. It creates
no external invitation channel and grants no AWS access. Do not share
AWS credentials, a shell, the database port, or an already approved session
with testers. Host administrators retain direct operational access.

Main environment: `/etc/cs2/loader.env`, main venv `/opt/cs2/venv`. Run Python and
dbt commands as `cs2_loader` from `/opt/cs2/app`. `/opt/cs2/run-etl.sh` imports the
environment, calls `python -m src.sync_bronze` and then `dbt build`. Additional
arguments are passed to the sync CLI. Its failures stop the wrapper before dbt.
The first setup runs one sync/build and starts Streamlit. The script sets
`tested_at` only after a successful build. Dashboard reads fail closed while
a new publication awaits validation. Review `/cs2/<stack>/host` in CloudWatch
for the deployment result. A successful stack alone does not imply a ready app.

## Building Simplified Chinese display names

The [game file export](https://github.com/ByMykel/counter-strike-file-tracker/blob/0a234f78bb1c201aa8505222343f4320a9086216/download-files.ts)
contains Valve's English and Simplified Chinese resource tokens and item
definitions. The builder pins one export revision and verifies SHA-256
before parsing it. It joins by token identifier and applies the in-game
quality format, keeping the original variant as the price key. Official
tokens are distinct from independent translations of the interface.

After catalog publication run the following from the application root
as the loader with a fresh output path in a private staging directory.

```bash
/opt/cs2/venv/bin/python -m src.item_localization --output /var/lib/cs2_loader/catalog.zh.json
```

Review coverage and install the generated file as root-owned, read-only
to the dashboard group at `dashboard/catalog.zh.json`. Restart the dashboard
to load a new index. Never commit the index or the source data. If absent,
the application keeps English names. Repeat on a reviewed game-file or
catalog update after validating the hashes. Data imports need no changes.

## Project inference

The dashboard defaults to local queries. It can opt into a single project
provider after session approval. No automatic switch to another model or
paid credit source is implemented. Never add a payment method, purchased
balance or automatic recharge to a free-only deployment. Provider billing
may use purchased credits if an operator adds them. The local ledger covers
this app only and cannot see other applications using an organization grant.

1. Verify an active free-only grant, an unexpired restricted project key with
   Responses write permission and a key-level hard spend limit. Keep the
   key and all identifiers on the host. Use the private terminal installer
   `sudo /usr/bin/python3 infra/host/install_project_key.py` with echo
   disabled. Never pass a key in an argument or checked-in config.
2. Provision a root-owned `/etc/cs2/project-ai.json` and `project-ai.key`,
   mode 0640, group `cs2_dashboard`. The JSON fields are `enabled` and
   `verified_free_only` (booleans), `project_id`, `start` and `end`
   (UTC timestamps with whole seconds, end exclusive), and
   `allocation_microusd` (integer, one million per USD). Keep the interval
   inside the confirmed grant and key lifetime. Keep the original period
   and persistent ledger on restarts. Missing or expired settings disable AI.
3. Before activation initialize the dedicated persistent
   `/var/lib/cs2_dashboard/project-ai.sqlite` as the dashboard user by
   calling `dashboard.budget.Budget(path, start, end, allocation_microusd).remaining()`
   with the approved bounds. Never reset an existing ledger. Each attempt
   reserves a conservative maximum before sending data. The ledger retains
   10 percent, accounts conservatively for input, output and cache writes,
   and shares a monthly 300-attempt ceiling. Review model pricing before
   configuring another period. Grants never renew in the app automatically.
4. Use `python -m dashboard.smoke --project-ai` only with approval. It makes
   one synthetic tool-selection request then checks SQL without sending
   prices to the model. Default startup never runs this probe. A timeout,
   HTTP error or invalid usage leaves a period-specific pending marker.
   Investigate usage and provider status before any manual recovery. Do not
   discard the reservation for an uncertain request.

## Bedrock diagnostics

For the current deployment, Bedrock requires account eligibility verification.
The active dashboard has an empty `BEDROCK_MODEL_ID`. Keep the template's
`Model` parameter empty for new installations pending approval. The original
host launch template still records the attempted model. After AWS confirms
eligibility, use the dashboard identity, persistent HOME and approved model
`us.amazon.nova-2-lite-v1:0` for `python -m dashboard.smoke --bedrock`.
This opt-in check requires successful tool selection followed by an explanation
citing a supplied source. It consumes up to two attempts. A failure such as
`account_verification` leaves local SQL and retrieval available. Keep model
selection off until the probe succeeds. Never print secrets or prompts in logs.

Airflow 2.11.0 has a separate `/opt/cs2/airflow-venv` installed using its Python
3.12 constraints. Its metadata uses PostgreSQL database `airflow`. Migrations
run before enabling `cs2-airflow-scheduler.service`. LocalExecutor parallelism
is two. `cs2_hourly` reconciles up to 24 missing publications per run.
For `cs2_backfill` pass UTC hours such as `{"start":"2026-12-27T22:00:00Z",
"end":"2026-12-27T23:00:00Z"}`. The end is exclusive. Check the logged
missing hours and remaining batches. Replay reads saved S3 batches only.
Re-run to drain larger windows. The separate manual provider DAG,
checkpoint rules and non-destructive audit are in
[V1 operations](../../docs/V1_OPERATIONS.md).

Inspect `/var/log/cs2-bootstrap.log`, `journalctl -u cs2-dashboard`, and
`journalctl -u cs2-airflow-scheduler`. Pip freezes are saved under `/opt/cs2/`.
No shell tracing is enabled. Scripts are idempotent for initial roles/databases,
but package upgrades or permission changes still require a planned deployment.
Systemd requests a graceful scheduler stop on shutdown. Unfinished database
transactions roll back and verified batches can retry. If HTTP 429 stops the
collector, inspect `openskin/control/rate-limited.json` and the provider's
retry instructions before any manual resumption. Never overwrite a raw slot.

The scheduled stop and the collector deadline do not remove the disk, raw
objects, alarms, roles or budget. Check the last stop and plan an authorized
retention or cleanup decision. The no-success alarm can fire after the
planned collection deadline.
