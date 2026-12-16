import json
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen


API_ROOT = "https://api.greenpixie.com"
API_INTERVAL_SECONDS = 1.05
MAX_API_RETRIES = 5


def previous_month(now=None):
    current = now or datetime.now(timezone.utc)
    year = current.year if current.month > 1 else current.year - 1
    month = current.month - 1 if current.month > 1 else 12
    return "%04d-%02d" % (year, month)


# Only necessary right now because the secret is in a different region
def secret_region(secret_arn):
    arn_parts = secret_arn.split(":", 5)
    if (
        len(arn_parts) != 6
        or arn_parts[0] != "arn"
        or arn_parts[2] != "secretsmanager"
        or not arn_parts[3]
    ):
        raise ValueError("GREENPIXIE_SECRET_ARN must be a complete Secrets Manager ARN")
    return arn_parts[3]


def read_api_key(secrets_client, secret_arn):
    result = secrets_client.get_secret_value(SecretId=secret_arn)
    secret = result.get("SecretString")
    if not secret:
        raise ValueError("Greenpixie secret has no SecretString")
    try:
        parsed_secret = json.loads(secret)
        token = (
            parsed_secret.get("api_key") or secret
            if isinstance(parsed_secret, dict)
            else secret
        )
    except ValueError:
        token = secret
    token = str(token).strip()
    if not token:
        raise ValueError("Greenpixie API key is empty")
    return token if token.lower().startswith("bearer ") else "Bearer " + token


def request_json(url, token):
    request = Request(url, headers={
        "Authorization": token,
        "Accept": "application/json",
    })
    for attempt in range(MAX_API_RETRIES):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except HTTPError as error:
            if error.code != 429 and error.code < 500:
                raise RuntimeError("Greenpixie API returned HTTP %s" % error.code)
            if attempt == MAX_API_RETRIES - 1:
                raise RuntimeError(
                    "Greenpixie API remained unavailable after %d attempts (HTTP %s)"
                    % (MAX_API_RETRIES, error.code)
                )
            retry_after = error.headers.get("Retry-After")
            try:
                delay = min(float(retry_after), 60) if retry_after else 2 ** attempt
            except ValueError:
                delay = 2 ** attempt
            time.sleep(max(delay, 1))
        except URLError as error:
            if attempt == MAX_API_RETRIES - 1:
                raise RuntimeError("Greenpixie API request failed: %s" % error)
            time.sleep(2 ** attempt)


def fetch_rate_card(token, s3, bucket, prefix, period):
    query = urlencode({
        "limit": "1000",
        "region": "us-east-1",
        "line_item_product_code": "AmazonEC2",
    })
    next_url = "%s/v1/ratecards/cloud/aws/full?%s" % (API_ROOT, query)
    last_request_at = 0.0
    page_count = 0
    fetch_prefix = "%s/period=%s" % (prefix.strip("/"), period)
    while next_url:
        parsed = urlparse(next_url)
        if parsed.scheme != "https" or parsed.hostname != "api.greenpixie.com":
            raise ValueError("Greenpixie pagination returned an unexpected URL")
        wait_seconds = last_request_at + API_INTERVAL_SECONDS - time.monotonic()
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        page_body = request_json(next_url, token)
        page = json.loads(page_body.decode("utf-8"))
        last_request_at = time.monotonic()
        page_count += 1
        page_key = "%s/page-%06d.json" % (fetch_prefix, page_count)
        s3.put_object(
            Bucket=bucket,
            Key=page_key,
            Body=page_body,
            ContentType="application/json",
        )
        next_link = (page.get("links") or {}).get("next")
        next_url = urljoin(API_ROOT, next_link) if next_link else None
        print(json.dumps({
            "event": "greenpixie_rate_card_page_fetched",
            "page": page_count,
            "s3_key": page_key,
            "has_next_page": bool(next_link),
        }))
    marker_key = "%s/_SUCCESS.json" % fetch_prefix
    marker = json.dumps({
        "period": period,
        "page_count": page_count,
    }, separators=(",", ":")).encode("utf-8")
    s3.put_object(
        Bucket=bucket,
        Key=marker_key,
        Body=marker,
        ContentType="application/json",
    )
    return page_count, fetch_prefix


def job_arguments(argv):
    parsed = {}
    index = 0
    while index < len(argv):
        key = argv[index]
        if key.startswith("--") and index + 1 < len(argv):
            parsed[key[2:]] = argv[index + 1]
            index += 2
        else:
            index += 1
    return parsed


def main():
    import boto3

    args = job_arguments(sys.argv)
    required = {
        "GREENPIXIE_SECRET_ARN",
        "RATE_CARD_BUCKET",
        "RATE_CARD_PREFIX",
    }
    missing = required.difference(args)
    if missing:
        raise ValueError("Missing Glue job arguments: %s" % ", ".join(sorted(missing)))
    secret_arn = args["GREENPIXIE_SECRET_ARN"]
    secrets_client = boto3.client(
        "secretsmanager", region_name=secret_region(secret_arn)
    )
    token = read_api_key(secrets_client, secret_arn)
    period = previous_month()
    page_count, fetch_prefix = fetch_rate_card(
        token,
        boto3.client("s3"),
        args["RATE_CARD_BUCKET"],
        args["RATE_CARD_PREFIX"],
        period,
    )
    print(json.dumps({
        "period": period,
        "page_count": page_count,
        "fetch_prefix": fetch_prefix,
    }))


if __name__ == "__main__":
    main()