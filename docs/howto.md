# How to run this demo

This guide walks through deploying the app and generating emissions data.

Before you start, make one choice: do you want to process CUR data manually, or have the application process it on a monthly schedule?

- Manual — you provide CUR data for a billing month and start the Glue workflow yourself.
- Scheduled — AWS continuously exports CUR data to S3 and the application processes the previous month automatically.

The rest of the setup is the same for both paths. Where a step differs, the guide will tell you what to do.

> A note about the Greenpixie free tier: The API currently only exposes AmazonEC2 data as part of the free tier. If your CUR doesn't include EC2 usage, or EC2 makes up only a small part of your usage, your dashboard may contain little data.

There are three options:

### Manual

Use the supplied demo CUR data (or your own CUR export), and generate emissions once, manually.

This is the easiest way to try the application without setting up recurring exports or scheduled processing.

### Scheduled

Use your own recurring CUR export and enable the monthly processing schedule.

This gives you an ongoing view of emissions as new billing periods become available.

### Overview

Want see what you'll be doing? Here's the journey:

1. [Fork the repo](#step-1--fork-the-repo) -> get the project onto your machine.
1. [Choose the data processing mode](#step-2--choose-your-processing-mode) -> upload one month yourself or configure a recurring AWS CUR export.
1. [Get a Greenpixie API key](#step-3--get-your-greenpixie-api-key) -> you'll need this to retrieve emissions data.
1. [Configure your environment](#configure-your-environment) -> set up your AWS credentials and project configuration.
1. [Deploy the stacks](#step-6--deploy-the-application) -> get the website and processing pipeline running.
1. [Generate some data](#step-8--generate-emissions-data) -> manually trigger one-off processing or let the monthly schedule process recurring CUR data.
1. [Explore your dashboard](#step-9--open-the-dashboard) -> check out the live site and see what your cloud emissions look like.

```mermaid
flowchart TD
  A["Create or choose an S3 bucket"] --> B{"Choose CUR data source"}
  B -->|Use your own CUR| C["Upload the previous completed UTC month's CUR data"]
  B -->|Use supplied sample| C
  C --> D["Set ENABLE_MONTHLY_SCHEDULE=false"]
  D --> E["Start the Glue workflow manually"]
  B -->|Configure monthly export| F["Configure monthly delivery to the S3 bucket"]
  F --> G["Set ENABLE_MONTHLY_SCHEDULE=true"]
  G --> H["Glue workflow runs on the 4th and processes the previous month"]
  E --> I["Dashboard reads emissions and displays data as a chart"]
  H --> I
```

## Before you start

You'll need:

- An AWS account and permission to create the resources used by this project.
- AWS CLI configured with an AWS profile.
- Node.js and npm.
- A Greenpixie account and API key.
- Git, if you're cloning your fork locally.

The examples in this guide use the `eu-north-1` AWS region and an AWS CLI profile called `PROFILE`. Replace `PROFILE` with your own profile name, or omit `--profile PROFILE` if you're using your default credentials.

> **Note:** This project was set up in `eu-north-1` because of its lower carbon intensity. You can see the AWS region emissions breakdown in the Greenpixie [region scorecard](https://app.greenpixie.com/grid/region-scorecard).

---

## Step 1: 🍴 Fork the repo

You'll create your own copy of the repository and clone it locally.

### Do this

Fork this repository using the GitHub UI, then clone your fork:

```sh
git clone <YOUR_FORK_URL>
cd <REPOSITORY_NAME>
```

### You'll know it worked when

You can see the project files locally, including the `infrastructure` directory.

---

## Step 2: 🌏 Choose your processing mode

Choose how CUR data will get into the application. You can manually upload and start the Glue workflow yourself, or configure a scheduled CUR export and enable monthly processing.

### Manual processing

Choose this if you want to try the application with a single billing month.

**Do this:**

1. Create a new S3 bucket, or choose an existing bucket where you can store the CUR data.
1. Set `CUR_BUCKET_NAME` in the env variables to be the name of that bucket
1. Upload CUR data to that bucket, either your own or the supplied demo data. Make note of the destination path, it must match the following example:
1. Set:

```text
ENABLE_MONTHLY_SCHEDULE=false
```

You will manually start the Glue workflow later in the guide.

### Scheduled processing

Choose this if you want the application to process new billing periods automatically.

**Do this:**

1. Follow Greenpixie's [AWS CUR export guide](https://greenpixie.com/docs/guides/cloud-usage-data/aws) to configure an ongoing AWS CUR 2.0 export to S3.
2. Set `CUR_BUCKET_NAME` and `CUR_DATA_PREFIX` to match the export destination config you selected.
3. Set:

```text
ENABLE_MONTHLY_SCHEDULE=true
```

The Glue workflow runs on the **4th of each month** and processes the previous UTC calendar month. The CUR export therefore needs to have delivered that month's data before the scheduled run.

### CUR data expectations

Regardless of which mode you choose, the application expects **AWS CUR 2.0 as CSV with GZIP compression**.

The expected S3 path is:

```text
s3://<CUR_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=YYYY-MM/
```

For example:

```text
s3://my-cur-bucket/billing/greenpixie-cur2/data/BILLING_PERIOD=2026-10/
```

Configure these values in `infrastructure/.env`:

```text
CUR_BUCKET_NAME=my-cur-bucket
CUR_DATA_PREFIX=billing/greenpixie-cur2
```

For **manual processing**, you'll upload the files for the billing month you want to process to this location.

### You'll know you've got this right when

You have:

<!-- todo these aren't correct -->

- an S3 bucket containing your CUR data if you're using **manual processing**, or
- a recurring AWS CUR export configured to deliver data to S3 if you're using **scheduled processing**; and
- `ENABLE_MONTHLY_SCHEDULE` set to match your chosen processing mode.

---

## Step 3: 🔑 Get your Greenpixie API key

The processing pipeline calls the Greenpixie API to retrieve the rate card used to enrich the AWS usage data.

You'll need a Greenpixie account and API key before deploying the processing stack.

### Do this

Follow Greenpixie's [guide to generating an API key](https://greenpixie.com/docs/guides/getting-started-api#generate-your-api-key).

Keep the key secret. Do not put it directly into the application configuration or commit it to Git.

The next step stores it in AWS Secrets Manager so that the Glue snapshot job can access it server-side.

---

<a id="configure-your-environment"></a>

## Step 4: ⚙️ Configure your environment

You'll create the local environment configuration used by the CDK stacks.

The environment file contains values that are needed during deployment and by the deployed application.

### Do this

From the repository root, copy the development environment template:

```sh
cp infrastructure/.env.dev infrastructure/.env
```

Open `infrastructure/.env` and fill in the values you already know.

Some values depend on resources that don't exist yet, so you'll come back and update the file after the site stack is deployed.

> **Important:** `.env` should be gitignored. Do not commit it, particularly if it contains secrets or account-specific configuration.

---

## Step 5: ☁️ Prepare AWS

There are three things to do before deploying the stacks:

1. install the infrastructure dependencies
2. bootstrap CDK
3. store your Greenpixie API key in Secrets Manager

### 5.1 Install dependencies

From the infrastructure directory:

```sh
cd infrastructure
npm install
`npm install` completes successfully and the project's dependencies are available.

### 5.2 Bootstrap AWS CDK

CDK bootstrap creates the AWS resources needed for CDK deployments in your target environment.
npx cdk bootstrap aws://ACCOUNT_ID/eu-north-1 --profile PROFILE
```

Replace `ACCOUNT_ID` with your AWS account ID.

### You'll know it worked when

The bootstrap command completes successfully for `eu-north-1`.

> **Troubleshooting:** Make sure your AWS CLI profile is authenticated and that you're bootstrapping the same account and region you intend to deploy to.

### 5.3 Store the Greenpixie API key

Create the secret in AWS Secrets Manager as JSON. Glue's custom REST authentication maps the `api_key` field to the `Authorization` header, so include the `Bearer ` prefix:

```sh
printf 'Greenpixie API key: '
read -r -s GREENPIXIE_API_KEY
printf '\n'

printf '{"api_key":"Bearer %s"}' "$GREENPIXIE_API_KEY" | aws secretsmanager create-secret \
  --name greenpixie-api-key \
  --secret-string file:///dev/stdin \
  --region eu-north-1 \
  --query ARN \
  --output text

unset GREENPIXIE_API_KEY
```

If the secret already exists, update it using the same JSON format:

```sh
printf 'Greenpixie API key: '
read -r -s GREENPIXIE_API_KEY
printf '\n'

printf '{"api_key":"Bearer %s"}' "$GREENPIXIE_API_KEY" | aws secretsmanager put-secret-value \
  --secret-id greenpixie-api-key \
  --secret-string file:///dev/stdin \
  --region eu-north-1

unset GREENPIXIE_API_KEY
```

Copy the ARN returned by the command into:

```text
GREENPIXIE_SECRET_ARN
```

in `infrastructure/.env`.

### You'll know it worked when

`GREENPIXIE_SECRET_ARN` contains the ARN of the `greenpixie-api-key` secret in your target AWS account.

---

## Step 6: 🚀 Deploy the application

The application is deployed as two independent CDK stacks:

- **Site stack** — deploys the dashboard and creates the emissions-data bucket.
- **Processing stack** — deploys the rate-card page fetch job, CUR transform job, and workflow triggers.

Deploy the site first because the processing stack needs the emissions-data bucket created by the site stack.

### 6.1 Deploy the site

From the `infrastructure` directory:

```sh
npm run deploy:site -- --profile PROFILE
```

The site stack creates the static website and a separate bucket for the generated emissions data.

### You'll know it worked when

The CDK deployment completes successfully and the output includes the emissions bucket name.

Copy that bucket name into the appropriate environment variable in `infrastructure/.env`.

You'll also receive the CloudFront distribution information needed to access the site.

### Optional: use your own domain

You can configure a domain you own by providing the required domain and ACM certificate values in the environment configuration.

For a simpler setup, leave these values unset and use the CloudFront distribution instead.

### 6.2 Deploy the processing stack

After updating `infrastructure/.env` with the emissions bucket:

```sh
npm run deploy:processing -- --profile PROFILE
```

### You'll know it worked when

The CDK deployment completes successfully and outputs the workflow name, manual start trigger, and both Glue job names.

Make a note of the manual start trigger name. You'll use it to run both jobs in sequence.

---

## Step 7: 📦 Make your data available

For options 1a and 1b, manually upload the files for the previous completed UTC billing month to the configured CUR bucket. The Glue workflow processes the previous month; it does not accept a requested billing period.

### For option 1a: your own CUR files

Upload all files for the month you intend to process to:

```text
s3://<CUR_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=<YYYY-MM>/
```

For example, use the AWS CLI to upload a local directory of CUR files:

```sh
aws s3 sync <LOCAL_CUR_DIRECTORY> \
  "s3://<CUR_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=<YYYY-MM>/" \
  --region eu-north-1
```

### For option 1b: the supplied demo data

Upload the supplied sample file:

```sh
aws s3 cp ../demo-data/sample_aws_usage_data.csv.gz \
  "s3://<CUR_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=<YYYY-MM>/sample_aws_usage_data.csv.gz" \
  --region eu-north-1
```

Replace:

- `<CUR_BUCKET_NAME>` with the bucket configured in `infrastructure/.env`
- `<CUR_DATA_PREFIX>` with your configured prefix
- `<YYYY-MM>` with the previous completed UTC billing month

For example:

```text
s3://my-cur-bucket/billing/greenpixie-cur2/data/BILLING_PERIOD=2026-10/
```

### For option 2: recurring CUR export

Make sure the CUR files for the billing period you're going to process are available at:

```text
s3://<CUR_BUCKET>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=YYYY-MM/
```

### You'll know it worked when

You can see the expected CUR file or files in the S3 location for the previous completed UTC billing month.

> **Important:** The Glue workflow processes the previous UTC calendar month. The `BILLING_PERIOD` directory must match that month.

---

## Step 8: 🧪 Generate emissions data

For one-off uploads (options 1a and 1b), manually start the Glue workflow after uploading the previous completed UTC month. For a recurring CUR export, the monthly trigger starts it automatically when `ENABLE_MONTHLY_SCHEDULE=true`.

The workflow's jobs select the previous UTC calendar month automatically.

### Before you start

For the Greenpixie free tier used by this project, use the **last completed billing month**.

The current month does not have a complete dataset available, and older historical periods may not be available through the free-tier data used by this project.

### Do this

Start the workflow for the previous completed UTC month:

```sh
aws glue start-trigger \
  --name <PROCESSING_START_TRIGGER_NAME> \
  --region eu-north-1 \
  --profile PROFILE
```

Check the latest workflow status with:

```sh
aws glue get-workflow-runs \
  --name <PROCESSING_WORKFLOW_NAME> \
  --max-results 1 \
  --query 'Runs[0].Status' \
  --region eu-north-1 \
  --profile PROFILE
```

Replace the trigger and workflow placeholders with the outputs from the processing stack.

Make sure your S3 data is under the `BILLING_PERIOD` directory for the previous completed UTC month.

### You'll know it worked when

Both Glue jobs succeed and the generated `emissions.json` is written to the emissions-data bucket.

The website retrieves this file through CloudFront.

### If the dashboard is empty

Check these things in order:

1. **Is the CUR data in the expected S3 location?**
2. **Did both workflow jobs complete successfully?**
3. **Does `emissions.json` exist in the emissions-data bucket?**
4. **Is the website pointing at the same emissions-data bucket created during the site deployment?**

The rate-card fetch and transform jobs' CloudWatch logs are the next place to look if a workflow run fails.

---

## Step 9: 🌱 Open the dashboard

You're viewing the emissions data generated by the processing pipeline.

Open the CloudFront URL produced by the site deployment.

### You'll know it worked when

The dashboard loads and displays emissions data for the billing period you processed.

The visualisation shows emissions trends over time, broken down by service.

### What to look at

The dashboard is intended as a starting point for questions rather than a complete carbon-accounting system.

For example:

- Which services contribute most to the emissions shown?
- Are emissions changing over time?
- Is a change likely to come from usage, emissions factors, or both?
- What additional data would you need to understand the change?

---

## A note about interpreting the results

A change in emissions does **not necessarily mean a change in cloud usage**.

The emissions calculation also depends on the underlying emissions factors. If those factors change, reported emissions can change even when usage remains similar.

This project visualises the trend but does not attempt to attribute changes between usage and carbon intensity.

---

## What happens after deployment?

When `ENABLE_MONTHLY_SCHEDULE=true`, a Glue scheduled trigger starts the workflow monthly. With it set to `false`, the schedule trigger is absent and processing can be started using the on-demand trigger.

The scheduled job runs on the **4th of each month**, after Greenpixie's previous-month rate-card refresh.

Each workflow run:

1. fetches Greenpixie API pages over HTTPS in the Glue fetch job
2. stores each unmodified page in the processing stack's raw-data bucket
3. starts the transform job after all pages are stored
4. reads CUR files through Glue's S3 source
5. joins usage data with emissions factors and aggregates emissions
6. writes `data/emissions.json` to the emissions-data bucket

The dashboard then reads the generated JSON data.

For more detail on the architecture and the trade-offs behind this implementation, see [Architecture and design decisions](./architecture.md).

---

## Troubleshooting

### CDK deployment fails

Check that:

- your AWS CLI profile is authenticated
- you're deploying to the intended AWS account and region
- CDK has been bootstrapped in that account and region
- the values in `infrastructure/.env` are correct

### The transform job cannot find CUR data

Check that:

- `CUR_BUCKET_NAME` is the correct S3 bucket
- `CUR_DATA_PREFIX` is correct
- the files are under `/data/BILLING_PERIOD=YYYY-MM/`
- the `BILLING_PERIOD` directory matches the previous UTC calendar month

### The rate-card fetch job cannot access Greenpixie

Check that:

- the `greenpixie-api-key` secret exists
- `GREENPIXIE_SECRET_ARN` points to that secret
- the secret contains a valid Greenpixie key; JSON `{"api_key":"Bearer <API key>"}` and legacy plain-string values are both accepted
- the snapshot job role can read the secret
- the rate-card fetch job role can read the secret
- the API key itself is valid

### The workflow runs but no emissions data is produced

Check the rate-card fetch and transform jobs' CloudWatch logs.

In particular, verify that the CUR rows contain the pricing information required to match them to the Greenpixie rate card.

---

## Limitations of this demo

This project deliberately keeps the infrastructure small and simple. It is not intended to be a production carbon-accounting pipeline.

Some current limitations include:

- processing is designed around monthly data
- the MVP expects CSV/GZIP CUR data
- the Glue Spark jobs have finite runtime and worker limits
- the visualisation shows trends but does not attribute changes to usage versus emissions factors
- historical reproducibility would require versioned rate-card data and retained source data

See [Architecture and design decisions](./architecture.md) for discussion of how the processing pipeline could evolve for larger datasets.
