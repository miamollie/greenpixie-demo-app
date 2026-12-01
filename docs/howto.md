# How to run this demo

This guide walks through deploying the demo and generating emissions data using either the supplied demo data or your own AWS Cost and Usage Report (CUR).

The quickest path is to use the supplied demo data. You can switch to your own AWS data if you have access to a suitable CUR export.

### Overview

Want see what you'll be doing? Here's the journey:

1. [Fork the repo](#step-1--fork-the-repo) -> get the project onto your machine.
1. [Choose your data source](#step-2--choose-your-data-source) -> use the supplied demo data or configure your own AWS CUR export.
1. [Get a Greenpixie API key](#step-3--get-your-greenpixie-api-key) -> you'll need this to retrieve emissions data.
1. [Configure your environment](#configure-your-environment) -> set up your AWS credentials and project configuration.
1. [Deploy the stacks](#step-6--deploy-the-application) -> get the website and processing pipeline running.
1. [Generate some data](#step-8--generate-emissions-data) -> manually trigger the pipeline for a billing period to generate emissions data.
1. [Explore your dashboard](#step-9--open-the-dashboard) -> check out the live site and see what your cloud emissions look like.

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

### What you're doing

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

## Step 2: 🌏 Choose your data source

### What you're doing

The processing pipeline needs AWS usage data to enrich with Greenpixie's emissions factors.

You have two options:

1. **Use the supplied demo data** — recommended if you're trying the project for the first time.
2. **Use your own AWS CUR data** — useful if you want to see your own cloud emissions.

Make this choice before configuring the environment because it determines which S3 data source the processing pipeline will use.

### Option A: Use the supplied demo data

The demo data is a sample AWS CUR file supplied with this repository.

Set:

```text
IS_DEMO=true
```

You will upload the sample data to an S3 bucket after the processing stack has been deployed.

### Option B: Use your own AWS data

The MVP expects **AWS CUR 2.0 exported as CSV with GZIP compression**.

If you already have a suitable CUR export, you can use it directly.

If you need to create one, follow Greenpixie's [AWS CUR export guide](https://greenpixie.com/docs/guides/cloud-usage-data/aws).

Set `IS_DEMO=false` and identify:

- the S3 bucket containing your CUR data
- the prefix immediately before the billing-period directory

The processing pipeline expects the data to follow this structure:

```text
s3://<CUR_BUCKET>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=YYYY-MM/
```

For example:

```text
s3://my-cur-bucket/billing/greenpixie-cur2/data/BILLING_PERIOD=2026-10/
```

So in this example:

```text
CUR_BUCKET=my-cur-bucket
CUR_DATA_PREFIX=billing/greenpixie-cur2
```

### You'll know you've got this right when

You can describe the S3 location of the data as:

```text
s3://<CUR_BUCKET>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=YYYY-MM/
```

and you know which billing period you intend to process.

> **Important:** The MVP processes one billing month at a time. All files for that billing period need to be available under the expected prefix.

---

## Step 3: 🔑 Get your Greenpixie API key

### What you're doing

The processing pipeline calls the Greenpixie API to retrieve the rate card used to enrich the AWS usage data.

You'll need a Greenpixie account and API key before deploying the processing stack.

### Do this

Follow Greenpixie's [guide to generating an API key](https://greenpixie.com/docs/guides/getting-started-api#generate-your-api-key).

Keep the key secret. Do not put it directly into the application configuration or commit it to Git.

The next step stores it in AWS Secrets Manager so that the processing Lambda can access it server-side.

---

<a id="configure-your-environment"></a>

## Step 4: ⚙️ Configure your environment

### What you're doing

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
```

### You'll know it worked when

`npm install` completes successfully and the project's dependencies are available.

### 5.2 Bootstrap AWS CDK

CDK bootstrap creates the AWS resources needed for CDK deployments in your target environment.

Run:

```sh
npx cdk bootstrap aws://ACCOUNT_ID/eu-north-1 --profile PROFILE
```

Replace `ACCOUNT_ID` with your AWS account ID.

### You'll know it worked when

The bootstrap command completes successfully for `eu-north-1`.

> **Troubleshooting:** Make sure your AWS CLI profile is authenticated and that you're bootstrapping the same account and region you intend to deploy to.

### 5.3 Store the Greenpixie API key

Create the secret in AWS Secrets Manager:

```sh
printf 'Greenpixie API key: '
read -r -s GREENPIXIE_API_KEY
printf '\n'

printf '%s' "$GREENPIXIE_API_KEY" | aws secretsmanager create-secret \
  --name greenpixie-api-key \
  --secret-string file:///dev/stdin \
  --region eu-north-1 \
  --query ARN \
  --output text

unset GREENPIXIE_API_KEY
```

Copy the ARN returned by the command into:

```text
GREENPIXIE_SECRET_ARN
```

in `infrastructure/.env`.

If the secret already exists, update it with `put-secret-value` rather than creating it again.

### You'll know it worked when

`GREENPIXIE_SECRET_ARN` contains the ARN of the `greenpixie-api-key` secret in your target AWS account.

---

## Step 6: 🚀 Deploy the application

The application is deployed as two independent CDK stacks:

- **Site stack** — deploys the dashboard and creates the emissions-data bucket.
- **Processing stack** — deploys the Lambda and scheduled processing pipeline.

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

The CDK deployment completes successfully and the processing Lambda has been created.

Make a note of the Lambda function name. You'll need it when manually triggering a processing run.

---

## Step 7: 📦 Make your data available

The exact action here depends on the data source you chose in Step 2.

### If you're using the supplied demo data

The processing stack creates the S3 bucket used for the demo data.

Upload the supplied sample file:

```sh
aws s3 cp ../dummy-data/sample_aws_usage_data.csv.gz \
  "s3://<DEMO_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=<YYYY-MM>/sample_aws_usage_data.csv.gz" \
  --region eu-north-1
```

Replace:

- `<DEMO_BUCKET_NAME>` with your demo bucket
- `<CUR_DATA_PREFIX>` with your configured prefix
- `<YYYY-MM>` with the billing period you want to process

For example:

```text
s3://my-demo-bucket/billing/greenpixie-cur2/data/BILLING_PERIOD=2026-10/
```

### If you're using your own CUR

Make sure the CUR files for the billing period you're going to process are available at:

```text
s3://<CUR_BUCKET>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=YYYY-MM/
```

### You'll know it worked when

You can see the expected CUR file or files in the S3 location for the billing period you want to process.

> **Important:** The billing period in the S3 path must match the period you pass to the processing Lambda.

---

## Step 8: 🧪 Generate emissions data

### What you're doing

You'll manually invoke the processing Lambda for a completed billing period.

Normally, the Lambda runs automatically on the 4th of each month. Manual invocation lets you test the whole pipeline immediately instead of waiting for the scheduled run.

### Before you start

For the Greenpixie free tier used by this project, use the **last completed billing month**.

The current month does not have a complete dataset available, and older historical periods may not be available through the free-tier data used by this project.

### Do this

Invoke the Lambda with the billing period you want to process:

```sh
aws lambda invoke \
  --function-name <PROCESSING_LAMBDA_NAME> \
  --region eu-north-1 \
  --profile PROFILE \
  --cli-binary-format raw-in-base64-out \
  --payload '{"gridPeriod":"YYYY-MM"}' \
  /tmp/carbon-processing-result.json
```

Then inspect the result:

```sh
cat /tmp/carbon-processing-result.json
```

Replace `<PROCESSING_LAMBDA_NAME>` with the Lambda function created in Step 6.

Replace `YYYY-MM` with the billing period represented by your S3 data.

### You'll know it worked when

The Lambda invocation succeeds and the generated `emissions.json` is written to the emissions-data bucket.

The website retrieves this file through CloudFront.

### If the dashboard is empty

Check these things in order:

1. **Is the CUR data in the expected S3 location?**
2. **Does the S3 billing period match `gridPeriod`?**
3. **Did the Lambda invocation complete successfully?**
4. **Does `emissions.json` exist in the emissions-data bucket?**
5. **Is the website pointing at the same emissions-data bucket created during the site deployment?**

The Lambda logs in CloudWatch are the next place to look if the invocation itself fails.

---

## Step 9: 🌱 Open the dashboard

### What you're doing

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

Once deployed, the processing Lambda is scheduled to run monthly.

The scheduled job runs on the **4th of each month**, after Greenpixie's previous-month rate-card refresh.

Each run:

1. reads the relevant CUR data from S3
2. retrieves the Greenpixie rate card
3. joins usage data with emissions factors
4. calculates emissions
5. aggregates the results
6. writes `emissions.json` to the emissions-data bucket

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

### The processing Lambda cannot find CUR data

Check that:

- `CUR_BUCKET` is the correct S3 bucket
- `CUR_DATA_PREFIX` is correct
- the files are under `/data/BILLING_PERIOD=YYYY-MM/`
- the billing period matches the `gridPeriod` passed to Lambda

### The processing Lambda cannot access Greenpixie

Check that:

- the `greenpixie-api-key` secret exists
- `GREENPIXIE_SECRET_ARN` points to that secret
- the Lambda has permission to read the secret
- the API key itself is valid

### The Lambda runs but no emissions data is produced

Check the Lambda logs in CloudWatch.

In particular, verify that the CUR rows contain the pricing information required to match them to the Greenpixie rate card.

---

## Limitations of this demo

This project deliberately keeps the infrastructure small and simple. It is not intended to be a production carbon-accounting pipeline.

Some current limitations include:

- processing is designed around monthly data
- the MVP expects CSV/GZIP CUR data
- the processing Lambda has finite runtime and memory limits
- the visualisation shows trends but does not attribute changes to usage versus emissions factors
- historical reproducibility would require versioned rate-card data and retained source data

See [Architecture and design decisions](./architecture.md) for discussion of how the processing pipeline could evolve for larger datasets.
