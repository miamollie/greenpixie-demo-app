import * as path from "node:path";
import * as cdk from "aws-cdk-lib";
import * as glue from "aws-cdk-lib/aws-glue";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3assets from "aws-cdk-lib/aws-s3-assets";
import { Construct } from "constructs";

export interface CarbonProcessingStackProps extends cdk.StackProps {
  emissionsBucketName: string;
  curBucketName: string;
  curDataPrefix: string;
  maxCurBytes: string;
  greenpixieSecretArn: string;
  enableMonthlySchedule: boolean;
}

const RATE_CARD_PREFIX = "raw/greenpixie/rate-cards";

export class CarbonProcessingStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: CarbonProcessingStackProps) {
    super(scope, id, props);

    const {
      emissionsBucketName,
      curBucketName,
      curDataPrefix,
      maxCurBytes,
      greenpixieSecretArn,
      enableMonthlySchedule,
    } = props;

    const rateCardBucket = new s3.Bucket(this, "GreenpixieRawDataBucket", {
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED,
      enforceSSL: true,
      versioned: true,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    const snapshotScript = new s3assets.Asset(this, "RateCardSnapshotScript", {
      path: path.resolve(__dirname, "../src/glue/extract_rate_card.py"),
    });
    const transformScript = new s3assets.Asset(this, "TransformScript", {
      path: path.resolve(__dirname, "../src/glue/transform_glue.py"),
    });

    const snapshotRole = this.createGlueRole("RateCardSnapshotRole");
    snapshotScript.grantRead(snapshotRole);
    snapshotRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["secretsmanager:GetSecretValue"],
        resources: [greenpixieSecretArn],
      }),
    );
    snapshotRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:PutObject"],
        resources: [`${rateCardBucket.bucketArn}/${RATE_CARD_PREFIX}/*`],
      }),
    );

    const transformRole = this.createGlueRole("TransformRole");
    transformScript.grantRead(transformRole);
    const curArn = `arn:${this.partition}:s3:::${curBucketName}`;
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:GetBucketLocation", "s3:ListBucket"],
        resources: [curArn],
      }),
    );
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:GetObject"],
        resources: [`${curArn}/${curDataPrefix}/data/BILLING_PERIOD=*/*`],
      }),
    );
    const emissionsArn = `arn:${this.partition}:s3:::${emissionsBucketName}`;
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:ListBucket"],
        resources: [rateCardBucket.bucketArn],
        conditions: {
          StringLike: { "s3:prefix": [`${RATE_CARD_PREFIX}/*`] },
        },
      }),
    );
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:GetObject"],
        resources: [`${rateCardBucket.bucketArn}/${RATE_CARD_PREFIX}/*`],
      }),
    );
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:GetObject"],
        resources: [`${emissionsArn}/data/emissions.json`],
      }),
    );
    transformRole.addToPolicy(
      new iam.PolicyStatement({
        actions: ["s3:PutObject"],
        resources: [`${emissionsArn}/data/emissions.json`],
      }),
    );

    const workflow = new glue.CfnWorkflow(this, "MonthlyProcessingWorkflow", {
      name: `${this.stackName}-monthly-processing`,
      description:
        "Fetch Greenpixie API pages to S3, then join them with monthly CUR data.",
      maxConcurrentRuns: 1,
    });

    const snapshotJob = new glue.CfnJob(this, "SnapshotGreenpixieRateCard", {
      name: `${this.stackName}-snapshot-greenpixie-rate-card`,
      role: snapshotRole.roleArn,
      command: {
        name: "pythonshell",
        pythonVersion: "3.9",
        scriptLocation: snapshotScript.s3ObjectUrl,
      },
      glueVersion: "3.0",
      maxCapacity: 1,
      timeout: 90,
      maxRetries: 1,
      defaultArguments: {
        "--job-language": "python",
        "--GREENPIXIE_SECRET_ARN": greenpixieSecretArn,
        "--RATE_CARD_BUCKET": rateCardBucket.bucketName,
        "--RATE_CARD_PREFIX": RATE_CARD_PREFIX,
      },
    });

    const transformJob = new glue.CfnJob(this, "TransformCurAndPublish", {
      name: `${this.stackName}-transform-cur-and-publish`,
      role: transformRole.roleArn,
      command: {
        name: "glueetl",
        scriptLocation: transformScript.s3ObjectUrl,
      },
      glueVersion: "6.0",
      workerType: "G.1X",
      numberOfWorkers: 4,
      timeout: 30,
      maxRetries: 1,
      defaultArguments: {
        "--job-language": "python",
        "--CUR_BUCKET": curBucketName,
        "--CUR_PREFIX": curDataPrefix,
        "--MAX_CUR_BYTES": maxCurBytes,
        "--EMISSIONS_BUCKET": emissionsBucketName,
        "--RATE_CARD_BUCKET": rateCardBucket.bucketName,
        "--RATE_CARD_PREFIX": RATE_CARD_PREFIX,
      },
    });

    new glue.CfnTrigger(this, "StartSnapshotManually", {
      name: `${this.stackName}-start-processing`,
      type: "ON_DEMAND",
      workflowName: workflow.ref,
      actions: [{ jobName: snapshotJob.ref }],
    });

    if (enableMonthlySchedule) {
      new glue.CfnTrigger(this, "MonthlyProcessingSchedule", {
        name: `${this.stackName}-monthly-schedule`,
        type: "SCHEDULED",
        schedule: "cron(0 8 4 * ? *)",
        startOnCreation: true,
        workflowName: workflow.ref,
        description:
          "Snapshot Greenpixie's rate card and process the previous CUR month.",
        actions: [{ jobName: snapshotJob.ref }],
      });
    }

    new glue.CfnTrigger(this, "TransformAfterSnapshot", {
      name: `${this.stackName}-transform-after-snapshot`,
      type: "CONDITIONAL",
      startOnCreation: true,
      workflowName: workflow.ref,
      predicate: {
        conditions: [
          {
            jobName: snapshotJob.ref,
            state: "SUCCEEDED",
            logicalOperator: "EQUALS",
          },
        ],
      },
      actions: [{ jobName: transformJob.ref }],
    });

    new cdk.CfnOutput(this, "ProcessingWorkflowName", {
      value: workflow.ref,
    });
    new cdk.CfnOutput(this, "RateCardRawBucketName", {
      value: rateCardBucket.bucketName,
    });
    new cdk.CfnOutput(this, "ProcessingStartTriggerName", {
      value: `${this.stackName}-start-processing`,
    });
    new cdk.CfnOutput(this, "RateCardSnapshotJobName", {
      value: snapshotJob.ref,
    });
    new cdk.CfnOutput(this, "TransformJobName", {
      value: transformJob.ref,
    });
  }

  private createGlueRole(id: string): iam.Role {
    return new iam.Role(this, id, {
      assumedBy: new iam.ServicePrincipal("glue.amazonaws.com"),
      managedPolicies: [
        iam.ManagedPolicy.fromAwsManagedPolicyName(
          "service-role/AWSGlueServiceRole",
        ),
      ],
    });
  }
}
