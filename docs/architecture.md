# Architecture and design decisions 🏗️

This document explains how Carbon Visualiser is put together, why the current implementation is deliberately small, and how the architecture could evolve beyond a demonstration.

For instructions on deploying and trying the application, see the [Getting started guide](../README.md).

## The design goal

The central question this project explores is:

> Can we combine AWS usage data with Greenpixie's emissions data and turn it into a useful visualisation?

The initial scope is intentionally narrow:

- one AWS account;
- monthly billing data;
- Greenpixie rate-card enrichment;
- emissions aggregated by month and service;
- one simple dashboard.

This is enough to demonstrate the integration and explore the resulting data without first building a full data platform.

## Architecture overview

The app is split into two independently deployable AWS CDK stacks. The visualisation stack remains in `eu-north-1`. The processing stack runs in `us-east-1` because the AWS Glue features used by this pipeline were not available in `eu-north-1`. This regional split is driven by service availability, not by a sustainability optimization.

```mermaid
flowchart LR

  subgraph Processing["CarbonProcessingStack (us-east-1)"]
    Schedule[Optional monthly Glue trigger] -. when enabled .-> Snapshot[Rate-card page fetch job]
    Manual[Manual workflow start] --> Snapshot
    Greenpixie[Greenpixie REST API] -->|HTTPS via Python Shell| Snapshot
    Snapshot -->|Raw API page objects| RawRates[(Private versioned raw-data S3 bucket)]
    RawRates --> Transform[CUR transform job]
    CUR[(Configured CUR S3 bucket)] -->|Glue S3 source| Transform
    Transform -->|data/emissions.json| EmissionsBucket[(Private emissions S3 bucket)]
  end

  subgraph Visualisation["CarbonVisualiserStack (eu-north-1)"]
    Deploy[CDK site deployment] --> SiteBucket[(Private site S3 bucket)]
    Viewer[Website visitor] --> CloudFront[CloudFront distribution]
    CloudFront -->|Default behavior| SiteBucket
    CloudFront -->|data/emissions.json| EmissionsBucket[(Private emissions S3 bucket)]
    Headers[Security headers policy] -. applied to .-> CloudFront
  end

  Secret[Secrets Manager] -->|Bearer API key| Snapshot
  Certificate[Optional ACM certificate in us-east-1] -. custom domain .-> CloudFront
```

### `CarbonProcessingStack`

The MVP uses two serverless Glue jobs coordinated by a Glue workflow. The rate-card page fetch job is Python Shell; the CUR transform is Spark. The processing stack creates a private, versioned S3 bucket for raw Greenpixie API pages. The CUR bucket and prefix are configured through `CUR_BUCKET_NAME` and `CUR_DATA_PREFIX`; the input bucket is selected and managed outside the processing stack.

The rate-card fetch job calls Greenpixie's REST API over HTTPS using Python's standard library and reads its bearer token from Secrets Manager. It stores each unmodified response body as a separate JSON object under `raw/greenpixie/rate-cards/period=YYYY-MM/page-NNNNNN.json`. Retries for the same billing month overwrite the current page keys; each month has its own prefix. A success marker is written only after every page is stored. This avoids relying on Glue's Spark `rest` provider, which is not present in the deployed runtime.

After the fetch succeeds, the transform job reads the completed page set for the previous billing month, normalizes and validates its rate records, and reads that month's CUR CSV/GZIP objects through Glue's S3 source. It joins Greenpixie's `rate_code` and `pricing_unit` to CUR's `pricing_rate_code` and `pricing_unit`. The `total_tonnes_co2e_per_pricing_unit` field supplies the factor value; the job converts tonnes CO₂e to kg CO₂e, aggregates by service, merges the result into the existing monthly history, and publishes `data/emissions.json` for the dashboard. CUR rows without a matching factor are logged to the Glue job console and excluded from the estimate; the output records the count and marks the result incomplete. The job still fails if no CUR rows can be matched, so it does not publish an empty estimate.

When `ENABLE_MONTHLY_SCHEDULE=true`, a Glue scheduled trigger starts the workflow at 08:00 UTC on the fourth of each month, after Greenpixie's previous-month rate-card refresh. The schedule trigger is omitted when this setting is false. A manual on-demand trigger is always available and runs both jobs in order.

Both jobs derive the previous UTC calendar month and use it to identify CUR input and raw-page paths. The current workflow does not accept a billing period override.

The MVP supports CSV and CSV/GZIP CUR data. It does not use a Glue Data Catalog, Athena, or Step Functions.

Current processing boundaries:

| Setting                                 |             Value |
| --------------------------------------- | ----------------: |
| Rate-card fetch capacity                |             1 DPU |
| Rate-card fetch timeout                 |        90 minutes |
| CUR transform capacity                  |  4 `G.1X` workers |
| CUR transform timeout                   |        30 minutes |
| Default combined compressed-input limit |            64 MiB |
| Processing unit                         | One billing month |

`CUR_MAX_BYTES` can be used to change the input-size limit. Raw API pages are retained independently from the emissions output so transform runs can be replayed against the same source data. The rate-card fetch follows all API pages and does not discard rows at a fixed record count. Only the join uses Spark; the API fetch stays on the lower-capacity Python Shell runtime.

The raw bucket is versioned, so a same-month retry replaces the current objects while retaining prior S3 versions. For deployments beyond a demo, configure lifecycle rules to expire raw data and noncurrent versions or transition them to a lower-cost storage class after the required retention period.

Lines without a rate code are skipped. Coded lines without a matching Greenpixie factor are logged to the Glue job console and skipped. If other rows match, the job publishes their partial estimate and records the unmatched-row count in the output's data-quality metadata. If no rows match, the job fails rather than publishing an empty estimate.

### `CarbonVisualiserStack`

The visualisation stack deploys:

- the static HTML/CSS/JavaScript site;
- locally vendored uPlot assets;
- a private site-assets S3 bucket;
- a separate private emissions-data S3 bucket;
- a CloudFront distribution;
- Origin Access Control;
- HTTPS redirects;
- a security headers policy.

CloudFront serves the site from the site bucket and routes requests for `/data/emissions.json` to the emissions bucket.

The site deployment manages only the site-assets bucket. The processing stack writes to the separate emissions bucket.

This separation means the browser can retrieve the generated dataset without either S3 bucket being public. The Greenpixie API key remains in Secrets Manager and is read only by the rate-card fetch job. Raw rate-card pages are stored in a separate private bucket, outside the CloudFront data path.

## Why Two Glue Jobs?

The dedicated fetch job stores each Greenpixie response page in S3; a dependent transform job combines the completed page set with CUR through Glue's S3 source. This separates API failures from CUR processing and makes the exact rate-card input auditable and reusable.

The trade-off is a small custom API client in the fetch script. The direct HTTPS call makes pagination and retry behavior explicit, while the bearer token remains in Secrets Manager.

## What would change for production?

The natural next step is to move the data processing into services designed for larger datasets and longer-running workflows.

One possible AWS-native architecture:

```text
                    ┌── AWS Glue Data Catalog
CUR files ── S3 ────┤
                    └── Athena SQL
                           │
Greenpixie API ──> rate-card page fetch ──> raw page objects in S3
                           │
                    Step Functions
                           │
                    validation / publish
                           │
                       S3 output
```

### Glue Data Catalog + Athena

AWS Glue would catalogue the CUR data, allowing Athena to query the files directly in S3.

Athena could perform the rate-code join and aggregation using SQL rather than loading and parsing CUR rows in the Glue job.

This would be a better fit for larger CUR exports and make the transformation easier to inspect and modify.

The trade-offs are additional configuration, IAM permissions, catalog management and Athena query costs.

- [Athena overview](https://docs.aws.amazon.com/athena/latest/ug/what-is.html)
- [Using the Glue Data Catalog with Athena](https://docs.aws.amazon.com/athena/latest/ug/data-sources-glue.html)

### Step Functions

Step Functions could coordinate the longer-running stages:

1. retrieve the Greenpixie rate card;
2. start the Athena query;
3. wait for query completion;
4. validate the results;
5. publish the new dataset.

This adds orchestration and retry visibility, but also introduces another service to configure and operate.

It is not needed while the monthly processing fits comfortably inside the two-job Glue workflow.

### Preserve source data and rate-card versions

A production implementation should preserve the inputs used to generate each result.

The fetch job retrieves the current Greenpixie rate card when it runs. Keeping each month's raw pages in private S3 makes it possible to replay calculations against retained source data.

Likewise, CUR data should be retained rather than overwritten as new exports arrive.

This is important for replayability, comparison and auditability.

## Other platform options

The processing and presentation layers are separate design decisions. A different visualisation tool does not remove the need to ingest and enrich the underlying data.

### Databricks

Databricks could handle both transformation and visualisation.

A larger implementation might use a scheduled Lakeflow Job to ingest CUR and Greenpixie data into Bronze/Silver/Gold Delta tables, perform the join and quality checks, and expose a Gold aggregate through Databricks SQL.

This is a good option for an organisation that already has a Databricks lakehouse or wants to combine the data with broader analytics.

It brings managed Spark/lakehouse capabilities and built-in job monitoring, but requires a Databricks workspace, platform spend and platform-specific operations.

Greenpixie uses Databricks internally, and its Data Explorer course demonstrates working with Greenpixie data in that environment. This project still consumes Greenpixie's API; it doesn't depend on Greenpixie's internal platform.

### Grafana

Grafana could query Athena or another suitable SQL source to provide dashboards and alerting.

It would replace the custom chart, not the CUR ingestion and rate-card enrichment pipeline.

It makes particular sense if an organisation already operates Grafana. For a single public chart, however, operating Grafana and managing public access would add unnecessary complexity.

### Looker

Looker is a BI and semantic layer over a SQL warehouse such as Databricks SQL.

It is useful for governed metrics and analyst-facing reports, but it is not an ingestion or ETL engine.

It is also a poor fit for this project's small anonymous public page. The documented Databricks connection requires Unity Catalog and configured credentials and permissions.

See the [Looker Databricks connection guide](https://docs.cloud.google.com/looker/docs/db-config-databricks).

## Why a static site and uPlot?

The dashboard currently needs one thing: a lightweight way to display emissions over time.

A static site with locally vendored [uPlot](https://github.com/leeoniya/uPlot) is enough to do that.

It provides:

- a small presentation layer;
- no dashboard service to operate;
- no runtime third-party calls from the browser;
- straightforward hosting through CloudFront;
- a simple way to share the result.

The trade-off is that it doesn't provide the richer filtering, exploration, alerting or governance features of a BI platform.

That is a reasonable compromise for this project's scope.

## Data and methodology considerations

There are some important limitations in what the current visualisation tells us.

### Emissions changes are not necessarily usage changes

The graph shows emissions over time, but it does not currently account for changes in service usage or attempt to attribute the cause of an emissions change.

A change could reflect:

- more or less resource usage;
- a different mix of services;
- changes in Greenpixie's emissions factors;
- changes in underlying grid or other data.

The visualisation should therefore be read as a trend, not as an explanation of what caused it.

### Monthly processing and changing data

When enabled, the processing schedule starts the Glue workflow on the 4th of each month, after Greenpixie's previous-month rate-card refresh. One-off manual-upload setups leave the schedule disabled and start the workflow manually for the previous UTC calendar month.

For scheduled processing to succeed, the CUR export must have delivered the previous month by then. The monthly cadence also means the dashboard does not currently explore finer-grained changes in carbon intensity, such as differences between running workloads at different times of day.

That would be a useful area to investigate in a more detailed implementation.

### Data completeness

The transform job skips CUR lines without a rate code. Coded lines without a corresponding Greenpixie factor are logged and excluded; the output is marked incomplete with the number of unmatched rows. The job still fails if it cannot produce an estimate from any matched CUR rows.

This is deliberate: publishing a partial result without making the data gap visible could be misleading.

A production pipeline would benefit from more comprehensive data-quality reporting and validation.

## Summary of the choices

| Area          | MVP choice                                      | Why                                                              | When to reconsider                                      |
| ------------- | ----------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------- |
| Processing    | Glue Python Shell fetch + Spark transform       | API extraction and replayable monthly source pages               | The workflow grows beyond two dependent jobs            |
| Data query    | In-memory CSV join                              | Simple to implement and reproduce                                | Larger datasets or more complex transformations         |
| Orchestration | Optional Glue scheduled trigger or manual start | Simple monthly processing when recurring CUR delivery is enabled | Multiple dependent or long-running stages               |
| Storage       | S3                                              | Simple, low-cost object storage                                  | More advanced data lifecycle or analytical requirements |
| Presentation  | Static site + uPlot                             | One lightweight public chart                                     | More complex dashboards, filtering or alerting          |
| Delivery      | CloudFront                                      | HTTPS delivery without public S3 buckets                         | Additional access-control or distribution needs         |

The guiding principle is to use the smallest architecture that demonstrates the idea, while being explicit about the point at which that architecture stops being appropriate.
