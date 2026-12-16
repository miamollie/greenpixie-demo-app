A two-stage AWS Glue pipeline fetches the Greenpixie rate-card API pages into S3, then joins those raw pages with CUR data and produces a JSON file for the dashboard.

# Carbon Visualiser 🌱

A little experiment in making cloud carbon emissions more visible.

This project uses the [Greenpixie API](https://greenpixie.com/) to enrich AWS Cost and Usage Report (CUR) data with emissions factors, then turns the results into a simple dashboard.

The idea is straightforward: **make cloud-carbon data visible, understand what connects the data, and give people something concrete to start a GreenOps conversation with.**

It's a demonstration project, not a production-ready carbon-accounting pipeline. You can explore it using the supplied sample data or connect it to your own AWS usage data.

## 👀 Take a look

Have a look at the live demo:

**[Carbon Visualiser Demo](https://emissions.miamollie.dev/?demo)**

![Screenshot of the Carbon Visualiser dashboard](./docs/screenshot-live-site.png)

## 👋 Who's this for?

The eco-curious engineer! Someone interested in cloud sustainability who might not work in GreenOps or FinOps day to day.

Perhaps you:

- are curious about what cloud emissions data actually looks like
- want to experiment with the Greenpixie API
- would like to show your team what cloud-carbon visibility could look like
- are looking for a small, tangible way to advocate for GreenOps in your organisation

You don't need to be a carbon-accounting expert. Some familiarity with AWS, S3 and cloud billing concepts will help if you want to run the project yourself.

## 🔍 How does it work?

The application brings together two data sources:

1. **AWS Cost and Usage Report (CUR)** — information about the cloud services and resources your account uses.
2. **Greenpixie rate-card data** — emissions factors associated with that cloud usage.

A two-stage AWS Glue pipeline fetches Greenpixie rate-card API pages into S3, then joins those raw pages with CUR data and produces a JSON file for the dashboard.

```text
Greenpixie API ──> Glue Python Shell ──> Raw rate-card pages in S3 ──┐
                                                                     ├──> Glue Spark transform ──> emissions.json ──> Dashboard
AWS CUR ────────────────────────────────────────────────────────────┘
```

The dashboard currently shows emissions trends over time, broken down by service.

### A note about the data

Greenpixie emissions data is updated monthly, so this project processes usage data one billing month at a time.

An important distinction: **a change in emissions isn't necessarily a change in usage.** It could also reflect changes in the underlying emissions factors. The current visualisation shows the trend but doesn't attempt to attribute the cause.

## 🚀 Want to try it?

There are two ways to explore the project:

- **Use the supplied demo data** — the quickest way to get started, without needing access to real AWS billing data.
- **Use your own AWS data** — connect an AWS CUR export and explore emissions associated with your own cloud usage.

You'll need an AWS account, AWS CLI credentials, Node.js/npm and a Greenpixie API key.

**[Follow the How-To guide](./docs/how-to.md)** for prerequisites, configuration, deployment and running the processing pipeline.

## 🏗️ Under the hood

The project uses:

- **AWS CDK** to define and deploy the infrastructure.
- **AWS Glue** to fetch rate-card pages, join them with CUR data and calculate emissions.
- **Amazon S3** to store source data and generated emissions data.
- **Amazon CloudFront** to serve the dashboard.
- **HTML, CSS and JavaScript** for the visualisation, using [uPlot](https://github.com/leeoniya/uPlot).

The implementation is deliberately lightweight, with a couple of interesting trade-offs around data processing, scalability, and reproducibility.

AWS Glue is a managed serverless service: job compute starts when a run begins and stops when it finishes. For this monthly pipeline, that avoids keeping dedicated processing servers idle between runs, which is compatible with green software practices. Right-sizing jobs and running them only when needed still matter; serverless alone does not guarantee lower environmental impact.

Raw Greenpixie API pages are stored under month-specific S3 keys. Retrying a month overwrites the current page objects; a new month uses a separate prefix. The raw bucket is versioned, so overwritten objects retain their previous versions. Outside a demo, configure S3 lifecycle rules to expire raw data and noncurrent versions after the required retention period, or transition them to a lower-cost storage class, to keep storage costs down.

The processing stack is deployed in `us-east-1` because the AWS Glue features used by this pipeline were not available in `eu-north-1`. The visualisation stack remains deployed in `eu-north-1`; this regional split reflects service availability, not a sustainability optimization.

For the reasoning behind the architecture and what a more production-oriented implementation might look like, see [Architecture and design decisions](./docs/architecture.md).

## 🌍 A note on the website's own footprint

The demo site is a static HTML site with minimal JavaScript, keeping its storage and serving requirements relatively light.

The site's estimated viewing footprint was calculated using [Website Carbon](https://www.websitecarbon.com/). This is a separate estimate from the AWS account emissions visualised in the dashboard.

## 📚 Further reading

- [Greenpixie](https://greenpixie.com/)
- [Greenpixie AWS CUR export guide](https://greenpixie.com/docs/guides/cloud-usage-data/aws)
- [Greenpixie CUR enrichment guide](https://greenpixie.com/docs/guides/enrich-cur-api)
- [How to run the Carbon Visualiser](./docs/how-to.md)
- [Architecture and design decisions](./docs/architecture.md)
