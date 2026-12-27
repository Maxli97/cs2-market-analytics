# V1 hosting costs on AWS

Estimate dated 2026-12-27 for US East (N. Virginia). All figures are USD,
before promotional credits and tax. The selected pilot keeps hourly collection
running around the clock and schedules the analytics host for 12 hours daily.
Assess 31 and 62 days of operation. Keep $50 as a monthly cost review point.
The budget, AWS ingest and analytics stacks are active. See [status](../STATUS.md)
for the deployed components. Review any increase over the baseline before launch.

## Selected pilot for 07:00–19:00 daily

Use an on-demand Linux `t4g.large` with 2 vCPUs, 8 GiB RAM, 100 GB of
gp3 storage and an auto-assigned public IPv4 address. At 372 active hours
the host costs $25.00, IPv4 costs $1.86 and the full month of disk costs
$8.00. The $3–6 allowance below includes continuous collection, backups,
monitoring and limited inference. The 12-hour host schedule does not reduce
the hourly data volume. A fixed public address retained overnight adds
about $1.86 per 31 days.

| Period | Planned collections | Host hours | Estimated cost | High estimate plus $5 per month |
|---|---:|---:|---:|---:|
| 30 days | 720 | 360 | $36.99–39.99 | $44.99 |
| 31 days | 744 | 372 | $37.86–40.86 | $45.86 |
| 62 days | 1,488 | 744 | $75.72–81.72 | $91.72 |

The initial deployment uses a 95 GiB disk target to leave room for the partial
setup day. At the same rates this lowers a 31-day estimate by $0.40 to
$37.46–40.46. The host sends a low-space signal below 12 GiB free. Verify
the actual disk growth before extending the run. A different instance type
requires a fresh estimate. Do not automatically select a higher-cost fallback.

### First live capacity check

The first PostgreSQL batch produced 235,020 rows per fact, latest and daily
table. `pg_total_relation_size` including indexes returned 66,387,968 bytes
for history, 41,213,952 for latest and 40,689,664 for the daily table.
After startup the filesystem reported 88,638 MiB free (86.56 GiB).

| Linear projection | History | Daily | Three tables including latest |
|---|---:|---:|---:|
| 31 days | 46.00 GiB | 1.17 GiB | 47.21 GiB |
| 62 days | 92.00 GiB | 2.35 GiB | 94.39 GiB |

These are total relation sizes, using one history batch per hour, one daily
cohort per UTC date and one latest cohort. They omit index expansion,
dead tuples from updates, WAL, temporary space, packages and other tables.
The first month looks feasible at that rate. Full 62-day history is unsafe
to assume on this volume. Measure after 24 distinct batches and review the
cost of retention or extra disk before extending. Never discard raw or
curated history automatically. The first run also incurs a partial setup
day, including a short rollback. Actual charges may be delayed.

The [adopted retention policy](DATA_MODEL.md#retention-and-reconstruction)
would hold about 46.90 GiB for the three tables at day 62 with exactly
30 days of hourly rows, 62 daily cohorts and one latest cohort. Allow extra
space for the boundary day, pinned latest rows, exceptions and maintenance.
The policy is not yet enforced. A [standard PostgreSQL vacuum](https://www.postgresql.org/docs/16/routine-vacuuming.html)
generally makes space reusable within a table. The [EBS bill](https://aws.amazon.com/ebs/pricing/)
still depends on allocated storage. Retention helps avoid a larger volume.
Daily rows and the S3 archive continue to grow.

The 62-day projection uses two 31-day months at the same rate. At $100
of available, eligible credits this leaves about $8.28 beyond the reserve.
Revisit storage and snapshot growth, initial backfill and remaining credit
before extending the pilot. Allow for [account plan and instance type
limits](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html).
These figures assume normal on-demand pricing without an instance discount.

### Pilot controls

The [CloudFormation template](../infra/ec2-hours.json) defines two
[Scheduler targets](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-targets-universal.html)
for one existing EBS-backed instance. Its role can only start or stop the
specified instance. The trust policy restricts access to the stack account
and schedule group. It provisions no host, public endpoint or collector.
Both schedules default to `DISABLED`. The combined host template embeds these
schedules, so a separate start/stop stack is unnecessary for a new host.
The combined template omits the start bound to allow a same-day stop.
Scheduler rejects a start in the past by more than five minutes. Set the
exclusive end day to the local date after the final scheduled stop.

- `Etc/GMT+7` is the IANA fixed-offset zone for UTC−07:00. The requested
  local times map to 14:00 UTC for start and 02:00 UTC the next day for stop.
  [Scheduler has minute precision](https://docs.aws.amazon.com/scheduler/latest/UserGuide/schedule-types.html).
  Boot, service checks and catch-up take additional time. Display the last
  published time until new batches pass validation.
- For an existing host only, supply `InstanceId`, `FirstLocalDay` (inclusive)
  and `AfterLastLocalDay` (exclusive). Use dates 31 days apart for the first
  run. Both bounds fall at local midnight. Use a future first midnight.
  Check the final 19:00 stop falls
  inside the interval before enabling both schedules with `ScheduleState`.
- Confirm independent hourly collection and its no-success alert first.
  At startup process unpublished Bronze slots including earlier gaps. For a
  normal night this covers 19:00 through 06:00. The 07:00 batch proceeds
  independently. See the [offline staging check](LOCAL_INGESTION.md#overnight-catch-up).
- Before 19:00, drain writes and checkpoint unfinished tasks. Use independent
  monitoring for missed starts, failed stops and collector health. The
  template bounds retries. An unsuccessful stop or disabling schedules while
  running can leave the instance billable. Check the final state explicitly.
  Storage remains billable after shutdown. Confirm authorized cleanup and
  recovery before retiring resources.

## Alternative for a continuously available dashboard

The first candidate to test for a continuously available private demo is
one [Lightsail Linux general purpose instance](https://aws.amazon.com/lightsail/pricing/)
with 2 vCPUs, 8 GB of memory, 160 GB SSD, public IPv4 and 5 TB transfer.
Run PostgreSQL, Airflow, Python/dbt, Streamlit, the SQL tools and document
retrieval on this host. Keep EventBridge, Lambda and S3 collection independent
and hourly. Use metered inference and low traffic as detailed below.

The regional AWS price list entry `USE1-BundleUsage:8GB` is $0.05913 per
hour, about $44 for 744 hours with a $44 monthly bundle maximum. The
bundle already covers the host disk and IP. Add $3–6 per 31 days for the
other services, including an assumed 20–40 GB of Lightsail snapshots
at $0.05 per GB-month in place of EBS snapshots. For a sensitivity check,
reserve another $5 per 31 days above the rounded high estimate.

| Duration | Estimated recurring cost | With the extra reserve | Illustrative credits | Margin after reserve |
|---|---:|---:|---:|---:|
| 31 days | $47–50 | $55 | $100 | $45 |
| 62 days | $94–100 | $110 | $120 | $10 |
| 62 days | $94–100 | $110 | $200 | $90 |

These margins assume all modeled charges qualify and the credits remain
valid, available and unused by other workloads. Costs can exceed the
reserve. Subtract testing, activity charges and any historical imports
separately. Confirm account plan access through the
end of the run. The [Free account plan](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)
can end before a credit expires. A paid plan can incur out-of-pocket costs.

[Lightsail billing continues while stopped](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-frequently-asked-questions-faq-billing-and-account-management.html).
Daily shutdowns do not reduce the bundle bill. Plan a separate, authorized
teardown after verifying data recovery. Test access to S3 and Bedrock with
short-lived, least-privilege credentials before choosing this host. Verify
the account can launch the bundle. Service credit eligibility alone does
not establish access to every bundle.

## What changed since the first proposal

The [first V1 plan](https://github.com/Maxli97/cs2-market-analytics/blob/316bc17/README.md)
used S3, Parquet and Athena for historical queries. It avoided a dedicated
database server. The [revised plan](DECISIONS.md) includes PostgreSQL, dbt,
Airflow, a Streamlit dashboard and an AI agent in V1. No decision requires an
always-on 8 GiB host or a provisioned managed Airflow environment.

The original estimate used Oregon. The EC2 T4g Linux, gp3 storage and first
S3 Standard storage tier rates used here matched in Oregon and N. Virginia
at review time. The main difference is the number of paid compute hours.

## Workload

The [local acceptance run](LOCAL_INGESTION.md) measured 47,004 names, five
market states per name, 7,834,470 gzip bytes and 179,557,552 staging bytes.
Extrapolating one such batch per hour over an average 730-hour month gives
the following planning quantities.

| Measure | Per month |
|---|---:|
| Hourly batches | 730 |
| Raw compressed prices | 5.72 GB (5.33 GiB) |
| Item and market observations, including unavailable quotes | 171,564,600 |
| Uncompressed JSONL if every staging file is kept | 131.08 GB |

The JSONL size is an interchange measurement. PostgreSQL rows, indexes,
transaction logs and temporary space need separate measurements. The 100 GB
volume below is a sizing assumption. Loading all staging files onto it and
retaining them for a month would already exceed it.

At the same hourly volume, 31 days produce 174,854,880 observations,
5.83 GB of raw gzip and 133.59 GB of intermediate JSONL. At 62 days the
figures reach 349,709,760 observations, 11.66 GB and 267.18 GB respectively.
Keeping every JSONL file on the 160 GB host would leave little space in the
first month and exhaust the disk in the second. Plan bounded staging with
verified replay from immutable Bronze. Preserve existing local evidence.
If 100 GB (decimal) is available for history plus its indexes after allowing
for the system, other tables, WAL and working space, the average cost per
observation must stay below 572 bytes for 31 days and 286 bytes for 62 days.
Use measured database growth with a safety margin to decide capacity.

### Local repeatability check

On 2026-12-27, a single Windows Python process ran `stage_batch` on the
same verified snapshot 24 times with a fresh temporary output directory per
run. Each pass verified the source, wrote and verified 235,020 rows and
produced the same output digest. The 5,640,480 rows processed took 125.63
seconds summed over the calls, with a median of 5.18 seconds and a range of
5.08–5.60 seconds. The process peak working set observed during the run was
about 455 MiB. Temporary test output was discarded after each pass.

This tests repeatable local transformation for a day's equivalent input
volume. The source was one snapshot, so the run gives no evidence of
24 distinct observations, sustained API availability, database performance,
concurrent queries or the capacity of any AWS host.

## EC2 options for comparison

All options keep the hourly EventBridge Scheduler, Lambda and S3 collection
independent of the analytical host. The first four run PostgreSQL, Airflow,
Python/dbt, Streamlit and the read-only SQL tools on one Linux arm64
`t4g.large` host. They use local document retrieval and metered Bedrock
inference. Each has 100 GB of gp3 disk and one auto-assigned public IPv4
while running. The disk remains allocated while stopped.

| Service availability | Compute, IPv4 and disk | Other allowance | Project per 730 hours |
|---|---:|---:|---:|
| 2 hours daily, daily catch-up | $12.39 | $3–6 | $15.39–18.39 |
| 8 hours daily, catch-up then hourly ETL | $25.57 | $3–6 | $28.57–31.57 |
| 12 hours daily, catch-up then hourly ETL | $34.35 | $3–6 | $37.35–40.35 |
| 24 hours daily on the same host | $60.71 | $3–6 | $63.71–66.71 |
| 24-hour smaller host and separate processing every 6 hours | $39.23 including processing | $3–6 | $42.23–45.23 |

For the 8 GiB host, multiply the active hours by $0.0672 for compute and
$0.005 for public IPv4, then add $8 per month for gp3 at $0.08 per GB.
Active hours equal 730 times the daily operating window divided by 24.
For example, 730 hours of compute alone cost $49.06. A fixed public IP
retained during stops would cost extra. An automatically assigned address
can change after restart.

The two-hour option suits a scheduled personal demo. Outside
its operating window the dashboard, query tools, alerts that depend on
database processing and AI queries are unavailable. Collection monitoring
must run independently. Startup must process all uncommitted S3 batches in
order with their original observation times. A day's input is 5,640,480
observations. A two-hour window allows at most five minutes per batch on
average, including startup and checks. To leave an hour for a current demo,
the daily catch-up must finish in one hour. The eight-hour option gives more
processing and demo time.

The continuous alternative keeps PostgreSQL and Streamlit on a 4 GiB
`t4g.medium` at $0.0336/hour, plus IPv4 and the same disk ($36.18 total).
An MWAA Serverless DAG starts one ECS Fargate task to load and transform
six hourly batches at a time. The dashboard can be available continuously
while its data trails collection by roughly six hours plus processing time.
Always display the latest published timestamp. The estimate uses 730/6 runs,
12 billed Airflow task minutes per run at $0.08/hour, and 10 minutes per run
on Linux x86 Fargate with one vCPU and 2 GB of memory. CPU and memory cost
$0.000011244 and $0.000001235 per second per unit. This adds about $1.95
for orchestration, $1.00 for tasks and $0.10 for task IPv4. The task timing,
operator support for the final DAG, image size and database throughput still
need testing. Doubling both durations adds about $3.05 per month.

## Other costs and limits

The $3–6 allowance is a rounded planning range for a low-traffic demo.
It assumes the following usage and leaves limited headroom for retries.

| Component | Assumption |
|---|---|
| Collection | 730 Scheduler invocations, 2 GiB Lambda for 15 seconds per run. About $0.37 for Lambda before applicable free usage. |
| S3 | $0.023 per GB-month. One monthly cohort costs about $0.12 for a full month of storage. A full year's price snapshots cost about $1.47 per month at year end. Two PUTs and one GET per hourly batch cost under $0.01 per month. |
| Backups | 20–40 GB of billed EBS snapshot data at $0.05 per GB-month, or $1–2. Actual retained changed blocks can exceed this. |
| AI and retrieval | 300 Nova 2 Lite model calls per month with 2,000 input and 500 billed output tokens each, about $0.61 at $0.33 and $2.75 per million tokens. Count all tool rounds. Retrieval uses the existing documentation on the host. |
| Monitoring and operations | Allow roughly $1 for modest logs, alarms, SNS email, catalog traffic and small image storage, assuming available free usage. Keep raw responses out of logs. |

The estimates assume one region, a single availability zone, a private demo
with low traffic, no NAT gateway, no paid load balancer, no dedicated vector
cluster and no provisioned MWAA environment. They exclude initial historical
backfill, bulk reprocessing, exceptional egress, surplus CPU credits and
third-party subscriptions. The access design must keep PostgreSQL and the
Airflow admin interface private. One host provides no failover. In this
region a provisioned MWAA micro environment alone costs $0.29/hour, or
$211.70 per average month.

## Optional introductory credits

Keep promotional credits separate from the recurring cost estimate. For
eligible accounts, [AWS lists seven activities](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans-activities.html)
worth $20 each, capped at $100 total. Check the account's Explore AWS
activity dates and eligibility before starting. Some exercises consume
billable services. Only count awards after they appear in Billing.

| Activity | How it fits V1 |
|---|---|
| Cost budget | Create the project cost budget. [Monitoring and notifications](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/) are free. |
| Bedrock Playground | Test a small prompt with synthetic data in the playground. Production API traffic alone does not demonstrate this step. |
| EC2 | The exercise requires launching and terminating an instance. Use a disposable capacity test instance. Stopping the project host is insufficient. |
| Lambda web app | The exercise includes a function URL. Keep the scheduled collector isolated. A separate demo can use synthetic responses and [IAM authentication](https://docs.aws.amazon.com/lambda/latest/dg/urls-auth.html). |
| DynamoDB | A separate practice table can complete the fifth exercise. Keep V1 business tables in PostgreSQL. |

The two other options, Amplify and RDS or Aurora, would add services to the
single-host plan. Self-managed PostgreSQL on EC2 does not count as RDS.
There is no additional award for completing more than five eligible activities.
Account-specific awards are excluded from these cost estimates. Verify the
actual Billing credit ledger before budgeting against an award.

## Before committing to a configuration

1. Replay a day of batches locally. Measure peak memory, processing time,
   PostgreSQL table and index sizes, temporary space, backup growth and
   query latency while loading. Test catching up after a missed window.
2. Test the 30-day window, long-term daily summaries and recovery of an
   older hour from immutable Bronze before removing any data.
3. Price the historical endpoint workload independently once its response
   grain, volume and retry behavior are known. Include this in the first
   month's review along with a 31-day schedule, taxes and a margin for usage
   variance. The estimates above are illustrative run rates.
4. For a future deployment, track cost before credits. Plan alerts at
   $25, $40 and $50 plus a forecast alert. Budget data can lag. Use bounded
   jobs, model quotas and EC2 stop schedules where applicable.
   No alerts or schedules were created as part of this review.
5. Validate the complete stack over a sustained trial. Check that each
   hourly batch completes before the next arrives, measure resource growth
   and query latency, simulate downtime, replay missed batches exactly once
   and restore a backup. Verify the independent 90-minute no-collection alert.
   Confirm projected disk and backup usage for both horizons, including
   peak temporary space. A single host has no automatic failover.

## Price references

Published rates were checked through the [AWS Price List Bulk API](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-the-aws-price-list-bulk-api-fetching-price-list-files-manually.html).
For Linux shared tenancy use `BoxUsage:t4g.large` and `BoxUsage:t4g.medium`.
Other relevant entries include `EBS:VolumeUsage.gp3`, `EBS:SnapshotUsage`,
`TimedStorage-ByteHrs`, `USE1-Airflow-MicroEnvironment` and
`USE1-Nova2.0Lite-input-tokens` and its output equivalent. Prices can change.

- [EC2 T4g sizes](https://aws.amazon.com/ec2/instance-types/t4/), [EC2 on-demand rates](https://aws.amazon.com/ec2/pricing/on-demand/), [stop and start billing](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/how-ec2-instance-stop-start-works.html), [EBS](https://aws.amazon.com/ebs/pricing/) and [public IPv4](https://aws.amazon.com/vpc/pricing/)
- [Scheduler](https://aws.amazon.com/eventbridge/pricing/), [Lambda](https://aws.amazon.com/lambda/pricing/) and [S3](https://aws.amazon.com/s3/pricing/)
- [MWAA](https://aws.amazon.com/managed-workflows-for-apache-airflow/pricing/), [MWAA Serverless operators](https://docs.aws.amazon.com/mwaa/latest/mwaa-serverless-userguide/operators.html) and [Fargate](https://aws.amazon.com/fargate/pricing/)
- [Bedrock](https://aws.amazon.com/bedrock/pricing/), [CloudWatch](https://aws.amazon.com/cloudwatch/pricing/), [SNS](https://aws.amazon.com/sns/pricing/) and [AWS Budgets update frequency](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)
