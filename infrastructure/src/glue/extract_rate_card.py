import json
import math
import shutil
import sys
import tempfile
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


def normalize_rate_record(values):
    rate_code = str(values.get("rate_code") or "").strip()
    pricing_unit = str(values.get("pricing_unit") or "").strip()
    if not rate_code or not pricing_unit:
        return None
    factor = values.get("total_tonnes_co2e_per_pricing_unit")
    try:
        factor_number = float(factor) if factor is not None else None
    except (TypeError, ValueError):
        factor_number = None
    if factor_number is not None and not math.isfinite(factor_number):
        factor_number = None
    return {
        "rate_code": rate_code,
        "pricing_unit": pricing_unit,
        "total_tonnes_co2e_per_pricing_unit": (
            str(factor_number) if factor_number is not None else None
        ),
    }, (rate_code, pricing_unit), values.get("version")


def normalize_rate_records(records):
    normalized = []
    seen = set()
    versions = set()
    for record in records:
        values = record.asDict(recursive=True) if hasattr(record, "asDict") else record
        result = normalize_rate_record(values)
        if result is None:
            continue
        normalized_record, key, version = result
        if key in seen:
            raise ValueError("Duplicate Greenpixie rate card key: %s/%s" % key)
        seen.add(key)
        if version:
            versions.add(str(version))
        normalized.append(normalized_record)
    if not normalized:
        raise ValueError("Greenpixie returned no rate-code rows")
    if len(versions) > 1:
        raise ValueError("Greenpixie rate-card pages returned mixed versions")
    return normalized, next(iter(versions), "unknown")


def page_records(page):
    columns = page.get("columns") or []
    for row in page.get("records") or []:
        if isinstance(row, dict):
            record = row.copy()
        elif isinstance(row, list):
            record = dict(zip(columns, row))
        else:
            continue
        if page.get("version") and not record.get("version"):
            record["version"] = page["version"]
        yield record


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
                return json.loads(response.read().decode("utf-8"))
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


def fetch_rate_card(token, rows_file, max_records=750_000, allow_incomplete=False):
    if max_records < 1:
        raise ValueError("Maximum Greenpixie rate-card records must be positive")
    query = urlencode({"limit": "1000", "line_item_product_code": "AmazonEC2"})
    next_url = "%s/v1/ratecards/cloud/aws/full?%s" % (API_ROOT, query)
    seen = set()
    versions = set()
    record_count = 0
    fetched_record_count = 0
    complete = True
    rows_file.write(b"[")
    last_request_at = 0.0
    page_count = 0
    while next_url:
        parsed = urlparse(next_url)
        if parsed.scheme != "https" or parsed.hostname != "api.greenpixie.com":
            raise ValueError("Greenpixie pagination returned an unexpected URL")
        wait_seconds = last_request_at + API_INTERVAL_SECONDS - time.monotonic()
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        page = request_json(next_url, token)
        last_request_at = time.monotonic()
        page_count += 1
        page_record_count = 0
        for values in page_records(page):
            if fetched_record_count >= max_records:
                if not allow_incomplete:
                    raise RuntimeError(
                        "Greenpixie rate card exceeded the configured limit of %d records; "
                        "no snapshot was published"
                        % max_records
                    )
                complete = False
                break
            fetched_record_count += 1
            result = normalize_rate_record(values)
            if result is None:
                continue
            record, key, version = result
            if key in seen:
                raise ValueError("Duplicate Greenpixie rate card key: %s/%s" % key)
            seen.add(key)
            if version:
                versions.add(str(version))
            if record_count:
                rows_file.write(b",")
            rows_file.write(json.dumps(record, separators=(",", ":")).encode("utf-8"))
            record_count += 1
            page_record_count += 1
        next_link = (page.get("links") or {}).get("next")
        if complete and fetched_record_count >= max_records and next_link:
            if not allow_incomplete:
                raise RuntimeError(
                    "Greenpixie rate card exceeded the configured limit of %d records; "
                    "no snapshot was published"
                    % max_records
                )
            complete = False
        next_url = urljoin(API_ROOT, next_link) if next_link and complete else None
        print(json.dumps({
            "event": "greenpixie_rate_card_page_processed",
            "page": page_count,
            "page_record_count": page_record_count,
            "total_record_count": fetched_record_count,
            "has_next_page": bool(next_link),
            "complete": complete,
        }))
    if not record_count:
        raise ValueError("Greenpixie returned no rate-code rows")
    if len(versions) > 1:
        raise ValueError("Greenpixie rate-card pages returned mixed versions")
    rows_file.write(b"]")
    rows_file.flush()
    return record_count, next(iter(versions), "unknown"), complete


def write_snapshot(
    rate_rows_file,
    snapshot_file,
    period,
    captured_at,
    version,
    complete=True,
    rate_count=None,
    max_records=None,
):
    header = json.dumps({
        "period": period,
        "captured_at": captured_at,
        "version": version,
        "complete": complete,
        "rate_count": rate_count,
        "record_limit": max_records,
    }, separators=(",", ":")).encode("utf-8")
    snapshot_file.write(header[:-1] + b',"rates":')
    rate_rows_file.seek(0)
    shutil.copyfileobj(rate_rows_file, snapshot_file, 1024 * 1024)
    snapshot_file.write(b"}")
    snapshot_file.flush()
    snapshot_file.seek(0)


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
        "MAX_RATE_CARD_RECORDS",
        "ALLOW_INCOMPLETE_RATE_CARD",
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
    max_records = int(args["MAX_RATE_CARD_RECORDS"])
    allow_incomplete = args["ALLOW_INCOMPLETE_RATE_CARD"].lower() == "true"
    period = previous_month()
    captured_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    snapshot_time = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    key = "%s/period=%s/snapshot-%s.json" % (
        args["RATE_CARD_PREFIX"].strip("/"), period, snapshot_time
    )
    with tempfile.TemporaryFile(mode="w+b") as rate_rows_file:
        rate_count, version, complete = fetch_rate_card(
            token, rate_rows_file, max_records, allow_incomplete
        )
        with tempfile.TemporaryFile(mode="w+b") as snapshot_file:
            write_snapshot(
                rate_rows_file,
                snapshot_file,
                period,
                captured_at,
                version,
                complete,
                rate_count,
                max_records,
            )
            boto3.client("s3").put_object(
                Bucket=args["RATE_CARD_BUCKET"],
                Key=key,
                Body=snapshot_file,
                ContentType="application/json",
            )
    print(json.dumps({
        "period": period,
        "rate_card_version": version,
        "rate_count": rate_count,
        "max_rate_card_records": max_records,
        "complete": complete,
        "snapshot_key": key,
    }))


if __name__ == "__main__":
    main()