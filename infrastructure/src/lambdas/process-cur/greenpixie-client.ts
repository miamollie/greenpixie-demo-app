import {
  GetSecretValueCommand,
  SecretsManagerClient,
} from "@aws-sdk/client-secrets-manager";
import { setTimeout as delay } from "node:timers/promises";
import { joinKey } from "./emissions";

const MIN_REQUEST_INTERVAL_MS = 1_050;

interface RateCardRecord {
  rate_code?: string;
  pricing_unit?: string;
  total_tonnes_co2e_per_pricing_unit?: number | string | null;
  version?: string;
}

interface RateCardPage {
  columns?: string[];
  records?: Array<RateCardRecord | unknown[]>;
  links?: { next?: string | null };
}

export class GreenpixieClient {
  private readonly apiRoot = "https://api.greenpixie.com";
  private lastRequestAt = 0;
  private requestCount = 0;

  constructor(
    private readonly secrets: SecretsManagerClient,
    private readonly secretArn: string,
  ) {}

  async fetchRateCard() {
    const token = await this.getApiKey();
    // Search params limited to what is available in the free tier (EC2 only)
    const query = new URLSearchParams({
      limit: "1000",
      line_item_product_code: "AmazonEC2",
    });
    let nextUrl: string | null =
      `${this.apiRoot}/v1/ratecards/cloud/aws/full?${query}`;
    let version = "unknown";
    let pageCount = 0;
    let recordCount = 0;
    const requestCountAtStart = this.requestCount;
    const rates = new Map<string, number | null>();

    while (nextUrl) {
      const url: URL = new URL(nextUrl);
      if (url.protocol !== "https:" || url.hostname !== "api.greenpixie.com") {
        throw new Error("Greenpixie pagination returned an unexpected URL");
      }
      pageCount += 1;
      const page = await this.getJson<RateCardPage>(
        url.toString(),
        token,
        pageCount,
      );
      const records = this.objectRecords(page);
      recordCount += records.length;
      for (const item of records) {
        if (!item.rate_code || !item.pricing_unit) {
          console.log("Skipping item: missing rate code / pricing unit");
          continue;
        }
        const code = String(item.rate_code);
        const unit = String(item.pricing_unit);
        const key = joinKey(code, unit);
        if (rates.has(key)) {
          throw new Error(
            `Duplicate Greenpixie rate card key: ${code}/${unit}`,
          );
        }

        const rowVersion = String(item.version ?? version);
        if (rowVersion !== "unknown") version = rowVersion;
        const rawFactor = item.total_tonnes_co2e_per_pricing_unit;
        const factor = rawFactor == null ? null : Number(rawFactor);
        rates.set(
          key,
          factor !== null && Number.isFinite(factor) ? factor : null,
        );
      }
      console.info(
        JSON.stringify({
          event: "greenpixie_rate_card_page_processed",
          page: pageCount,
          pageRecordCount: records.length,
          totalRecordCount: recordCount,
          rateCount: rates.size,
          hasNextPage: Boolean(page.links?.next),
          nextUrl: page.links?.next,
        }),
      );
      nextUrl = page.links?.next
        ? new URL(page.links.next, this.apiRoot).toString()
        : null;
    }

    if (!rates.size) throw new Error("Greenpixie returned no rate-code rows");
    console.info(
      JSON.stringify({
        event: "greenpixie_rate_card_fetched",
        pageCount,
        requestCount: this.requestCount - requestCountAtStart,
        recordCount,
        rateCount: rates.size,
      }),
    );
    return { rates, version };
  }

  private async getApiKey(): Promise<string> {
    const result = await this.secrets.send(
      new GetSecretValueCommand({ SecretId: this.secretArn }),
    );
    if (!result.SecretString) {
      throw new Error("Greenpixie secret has no SecretString");
    }
    try {
      return JSON.parse(result.SecretString).api_key ?? result.SecretString;
    } catch {
      return result.SecretString;
    }
  }

  private async getJson<T>(
    url: string,
    token: string,
    pageNumber: number,
  ): Promise<T> {
    await this.waitForRequestSlot();
    const requestNumber = ++this.requestCount;
    const startedAt = Date.now();
    console.info(
      JSON.stringify({
        event: "greenpixie_request_started",
        requestNumber,
        pageNumber,
        endpoint: new URL(url).pathname,
      }),
    );

    let responseStatus: number | undefined;
    try {
      const response = await fetch(url, {
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/json",
        },
        signal: AbortSignal.timeout(30_000),
      });
      responseStatus = response.status;
      if (response.status === 429) {
        const rateLimitHeaders = Object.fromEntries(
          [...response.headers].filter(([name]) =>
            /^(retry-after|ratelimit.*|x-ratelimit.*|x-rate-limit.*)$/i.test(
              name,
            ),
          ),
        );
        console.warn(
          JSON.stringify({
            event: "greenpixie_rate_limited",
            requestNumber,
            pageNumber,
            status: response.status,
            rateLimitHeaders,
          }),
        );
      }
      if (!response.ok) {
        throw new Error(`Greenpixie API returned HTTP ${response.status}`);
      }
      const data = (await response.json()) as T;
      console.info(
        JSON.stringify({
          event: "greenpixie_request_completed",
          requestNumber,
          pageNumber,
          status: response.status,
          durationMs: Date.now() - startedAt,
        }),
      );
      return data;
    } catch (error) {
      console.error(
        JSON.stringify({
          event: "greenpixie_request_failed",
          requestNumber,
          pageNumber,
          status: responseStatus,
          durationMs: Date.now() - startedAt,
          error: error instanceof Error ? error.message : String(error),
        }),
      );
      throw error;
    }
  }

  private async waitForRequestSlot(): Promise<void> {
    const waitMs = this.lastRequestAt + MIN_REQUEST_INTERVAL_MS - Date.now();
    if (waitMs > 0) await delay(waitMs);
    this.lastRequestAt = Date.now();
  }

  private objectRecords(page: RateCardPage): RateCardRecord[] {
    return (page.records ?? []).map((row) => {
      if (!Array.isArray(row)) return row as RateCardRecord;
      return Object.fromEntries(
        (page.columns ?? []).map((column, index) => [column, row[index]]),
      ) as RateCardRecord;
    });
  }
}
