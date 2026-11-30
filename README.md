# Carbon Visualiser 🌱

A little experiment in making cloud carbon emissions more visible.

This project uses the [Greenpixie API](https://greenpixie.com/) to enrich AWS Cost and Usage Report (CUR) data with emissions factors, then turns the results into a simple dashboard.

The idea is straightforward: **make cloud-carbon data visible, understand what glues the data together, and give people something concrete to start a GreenOps conversation with.**

It's a demonstration project, not a production-ready carbon-accounting pipeline. If you'd like to give it a try, you can run it with the supplied sample data (curtesy of Greenpixie) or connect it to your own AWS usage data if you have access to that.

Have a look at what you'll be building 👉  [Carbon Visualisation Demo](https://emissions.miamollie.dev).

![img](./docs/screenshot-live-site.png)

## 👋 Who's this for?

This is for the **eco-curious engineer*! Someone interested in cloud sustainability who might not work in GreenOps or FinOps day to day.

Perhaps you:

- are curious about what cloud emissions data actually looks like
- would like to show your team what cloud-carbon visibility could look like
- are looking for a small, tangible way to advocate for GreenOps in your organisation

Some familiarity with the following will help, but aren't required:

- AWS accounts, and AWS CLI;
- S3 and basic AWS billing concepts;
- Node.js/npm and TypeScript if you want to explore or modify the code;
- AWS CDK if you want to deploy or change the infrastructure.


## ⚡ Quickstart

Want see what you'll be doing? Here's the journey:

1. Fork the repo — get the project onto your machine.
2. Get a Greenpixie API key — you'll need this to retrieve emissions data.
3. Choose your data source — use the supplied demo data or configure your own AWS CUR export.
4. Configure your environment — set up your AWS credentials and project configuration.
5. Deploy the stacks — get the website and processing pipeline running.
6. Run a processing job — manually trigger the pipeline for a billing period to generate emissions data.
7. Explore your dashboard — check out the live site and see what your cloud emissions look like.

The [detailed instructions](#-try-it-out) are below. If you're interested in the implementation choices, see [Architecture and design decisions](./docs/architecture.md).


## 🔍 What does it do?

The application brings together two data sources:

1. **AWS CUR data** — what services and resources your account has been using.
2. **Greenpixie rate-card data** — emissions factors associated with that cloud usage.

A small processing pipeline joins the two datasets, calculates emissions and produces a JSON file for the dashboard. The pipeline is triggered by a CRON that runs monthly*.  The output JSON file grows over time as new emissions data are generated. This data is displayed in the demo site, so you can see the changes over time.

#### *Why monthly?
Greenpixie API data is updated monthly so it serves accurate emissions data, factoring in variations in carbon intensity during that time period. 

CUR data exports can be configured to run hourly, daily or monthly, but whatever choice you make there's no guarantee that the report will be output as a single file, so all files in that period need to be read and processed. 


```text
AWS CUR ──────────────┐
                      ├──> Processing Lambda ──> emissions.json ──> Dashboard
Greenpixie Rate Card ─┘
```

The dashboard currently shows emissions trends over time, broken down by service.

#### One important caveat
A change in emissions isn't necessarily a change in usage. It could also reflect changes in the underlying emissions factors. The current visualisation shows the trend but doesn't attempt to attribute the cause (usage/carbon intensity).

## Try it out

### Step 1: 🍴 Fork the repo

Fork this repo via the Github UI, or from the CLI.

<!-- TODO add more instructions -->


### Step 2: 🔑 Get your Greenpixie API key

The processing pipeline calls the Greenpixie API to retrieve the rate card used to enrich the AWS usage data.

You'll need a Greenpixie account and an API key before deploying the processing stack.

Follow Greenpixie's [guide](https://greenpixie.com/docs/guides/getting-started-api#generate-your-api-key) to get your API key.

Keep your API key secret. This application stores it in AWS Secrets Manager and uses it server-side; it is never included in the browser application. If you've cloned this repo, don't commit the API key. 

### Step 3: 🌏 Set up your environment
Before deploying the stack, you'll need to set up some environment variables. Create a `.env` file, with the keys specified in [.env.dev](./infrastructure/.env.dev). You can populate some values straight awa, others you'll need to come back and add once the AWS stacks have been deployed.

_Note: This file should be .gitignored, don't commit it as it contains secrets._

#### Configure your AWS credentials
I set this app up using `eu-north-1` AWS region due to it's lower carbon intensity - you can view the AWS region emissions breakdown in the Greenpixie  [region scorecard](https://app.greenpixie.com/grid/region-scorecard) explorer. 

Set up your AWS profile and log in. 

The examples below use `eu-north-1`. Replace `PROFILE` with your AWS CLI profile, or omit `--profile PROFILE` if you're using your default credentials.

#### Bootstrap the app & install dependencies

```sh
cd infrastructure
npm install

npx cdk bootstrap aws://ACCOUNT_ID/eu-north-1 --profile PROFILE
```
From the infrastructure folder, run AWS cdk bootstrap to... reasons. this is a prerequisite to deploying a CDK stack. Make sure to be logged in to the same region where you intend to deploy your stack.
#### Store your Greenpixie API 

Create a secret in AWS Secrets Manager:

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

Copy the returned ARN into `GREENPIXIE_SECRET_ARN` in `infrastructure/.env`.

If the secret already exists, update it with `put-secret-value` rather than creating it again.
### Step 4: 💽 Choose your data source

Choose a source of data, make the data available in S3, and capture that location in S3 in the CUR_BUCKET env variable. 

Make some note of the Prefix and what that means too.


**For your own AWS data:** configure AWS Data Export / CUR 2.0 to export CSV with GZIP compression. Set `CUR_DATA_PREFIX` in your environment configuration to the path immediately before:

```text
/data/BILLING_PERIOD=YYYY-MM/
```

For example:

```text
billing/greenpixie-cur2
```

**For the supplied demo data:** set `IS_DEMO=true` in your environment configuration. You'll upload the sample data to the demo bucket in step 7.


There are two ways to experiment with the project.  

#### Option 1: Use the supplied demo data

The quickest route. You can deploy the application and run the processing pipeline with sample AWS usage data, without having to configure a real CUR export.

This is a good starting point if you don't have access to real AWS billing data, or you want to play around in the lightest touch way.

Create an S3 bucket (via the CLI or AWS console). Capturethen copy the demo data into it

If you're using the supplied demo data, upload it to the demo bucket created by the processing stack:

```sh
aws s3 cp ../dummy-data/sample_aws_usage_data.csv.gz \
  "s3://<DEMO_BUCKET_NAME>/<CUR_DATA_PREFIX>/data/BILLING_PERIOD=<YYYY-MM>/sample_aws_usage_data.csv.gz" \
  --region eu-north-1
```

Replace the placeholders with the bucket name, CUR prefix and billing period you are using.

The billing period in the S3 path must match the period you ask the Lambda to process.

#### Option 2: Use your own AWS data

If you already have an AWS CUR export, you can point the processing pipeline at your own data. If you have AWS billing permissions you can follow [Greenpixie's AWS CUR export guide](https://greenpixie.com/docs/guides/cloud-usage-data/aws) to set up an export in a format this pipeline will expect. 

The MVP expects CUR 2.0 exported as CSV with GZIP compression. It processes one billing month at a time.

For larger-scale use, Greenpixie recommends Parquet in its CUR export guidance. This project deliberately uses CSV/GZIP to keep the demonstration infrastructure simple.


### Step 5: 🚀 Deploy the stacks
There are two stacks, one for the website that shows the data, the other a processing pipeline. 
Deploy the site first.

(Optional) Set a domain anme
You can pick a domain name that you own, generate an ACM certificate, validate that certificate, then set both those values in  env variables. Or for simplicity just use the cloudfront distribution to access your site instead. It is safe to leave those values out of the env variables and the site will still deploy. 


```sh
npm run deploy:site -- --profile PROFILE
```

The deployment creates the static site and its separate emissions-data bucket.


You'll see an emissions bucket name in the output if the deploy was successful.  Put that in your env variable, you'll need it to deploy the processing stack so it knows where to put the generated emissions data




#### Deploy the processing stack

```sh
npm run deploy:processing -- --profile PROFILE
```

### Step 6: (Optional) Manually generate emissions data
AN optional but recommended step. Do a manually lambda invocation if you want to test right away to see if all the plumbing is working together, and get to see your demo site populated with data. If you don't do this, you'll just have to wait until the next time the eventbridge cron runs.

Once the data is in place, manually invoke the processing Lambda for a completed billing period:

You can get PROCESSING_LAMBDA_NAME from...

Note you can only run this for the last completed month, because GPX won't have a complete data set available for the current month. At the same time, you can't run this against periods further in the past as the GPX free tier is limited to the current data, not historic data. 

```sh
aws lambda invoke \
  --function-name PROCESSING_LAMBDA_NAME \
  --region eu-north-1 \
  --profile PROFILE \
  --cli-binary-format raw-in-base64-out \
  --payload '{"gridPeriod":"2026-10"}' \
  /tmp/carbon-processing-result.json

cat /tmp/carbon-processing-result.json
```

Replace `PROCESSING_LAMBDA_NAME` with the deployed function name.

If processing succeeds, the Lambda writes the generated `emissions.json` to the emissions bucket. The website retrieves that file through CloudFront.

The scheduled job runs on the 4th of each month, after Greenpixie's previous-month rate-card refresh. Manual invocation is useful for testing and rerunning a period.

### Step 7: Enjoy your lovely website!
Check out the live site and see what your cloud emissions look like.  Add some notes about what you could start asking about.  TODO

Have a play, see what you discover, and use it to start a conversation about making cloud sustainability a little more visible. 🌱


## 🌍 A note on the website's own footprint

The demo site was created as a static html site, with minimal JavScript, in an effort to keep the storage and serving footprint light.

The carbon footprint of the site itself was estimated using [Website Carbon](https://www.websitecarbon.com/), which provides estimated values for the emissions produced by  _viewing_ the website. 


## 📚 Further reading

- [Greenpixie](https://greenpixie.com/)
- [Greenpixie AWS CUR export guide](https://greenpixie.com/docs/guides/cloud-usage-data/aws)
- [Greenpixie CUR enrichment guide](https://greenpixie.com/docs/guides/enrich-cur-api)
- [Architecture and design decisions](docs/architecture.md)

