import http from "k6/http";
import { check } from "k6";
import { Counter } from "k6/metrics";
import { test } from "k6/execution";

const apiKey = __ENV.GREENPIXIE_API_KEY;
if (!apiKey) {
  throw new Error("Set GREENPIXIE_API_KEY before running this test");
}

const rateLimitResponses = new Counter("rate_limit_responses");
const testStartedAt = Date.now();
const url =
  "https://api.greenpixie.com/v1/ratecards/cloud/aws/usage?include_totals=true&limit=1000&line_item_product_code=AmazonEC2";

export const options = {
  scenarios: {
    rate_card: {
      executor: "ramping-arrival-rate",
      startRate: 1,
      timeUnit: "1s",
      preAllocatedVUs: 10,
      maxVUs: 12,
      stages: [
        { target: 1, duration: "10s" },
        { target: 3, duration: "10s" },
        { target: 3, duration: "10s" },
        { target: 5, duration: "10s" },
        { target: 5, duration: "10s" },
        { target: 8, duration: "10s" },
        { target: 8, duration: "10s" },
      ],
      gracefulStop: "30s",
    },
  },
  discardResponseBodies: true,
};

export default function () {
  const response = http.get(url, {
    headers: {
      Authorization: `Bearer ${apiKey}`,
      Accept: "application/json",
    },
    timeout: "30s",
    tags: { name: "GreenpixieRateCard" },
  });

  if (response.status === 429) {
    rateLimitResponses.add(1);
    const elapsedSeconds = (Date.now() - testStartedAt) / 1000;
    const estimatedRate =
      elapsedSeconds <= 10
        ? 1
        : elapsedSeconds <= 20
          ? 1 + (2 * (elapsedSeconds - 10)) / 10
          : elapsedSeconds <= 30
            ? 3
            : elapsedSeconds <= 40
              ? 3 + (2 * (elapsedSeconds - 30)) / 10
              : elapsedSeconds <= 50
                ? 5
                : elapsedSeconds <= 60
                  ? 5 + (3 * (elapsedSeconds - 50)) / 10
                  : 8;
    console.log(
      `Greenpixie returned 429 at approximately ${estimatedRate.toFixed(2)} requests/second`,
    );
    test.abort("Rate limit reached; stopping load test");
  }

  check(response, {
    "Greenpixie rate card returned HTTP 200": (res) => res.status === 200,
  });
}
