import json
import math
import re
import sys
from datetime import datetime, timezone


def previous_month(now=None):
    current = now or datetime.now(timezone.utc)
    year = current.year if current.month > 1 else current.year - 1
    month = current.month - 1 if current.month > 1 else 12
    return "%04d-%02d" % (year, month)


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
    for values in records:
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


def latest_successful_fetch(keys):
    markers = [key for key in keys if key.endswith("/_SUCCESS.json")]
    if not markers:
        return None
    month_markers = [
        marker for marker in markers
        if marker.rsplit("/", 2)[-2].startswith("period=")
    ]
    if month_markers:
        return max(marker.rsplit("/", 1)[0] for marker in month_markers)
    return max(marker.rsplit("/", 1)[0] for marker in markers)


def calculate_rows(cur_rows, gpx_rate_cards):
    totals = {}
    unmatched = set()
    matched_rows = 0
    unmatched_rows = 0
    for cur_row in cur_rows:
        rate_code = (cur_row.get("pricing_rate_code") or "").strip()
        if not rate_code:
            print("No rate code in CUR row: %s" % json.dumps(cur_row))
            continue
        unit = (cur_row.get("pricing_unit") or "").strip() or "unspecified"
        factor = gpx_rate_cards.get((rate_code, unit))
        print("Factor for %s/%s: %s" % (rate_code, unit, factor))
        try:
            usage = float(cur_row.get("line_item_usage_amount") or 0)
        except (TypeError, ValueError):
            usage = float("nan")
        if factor is None or not math.isfinite(usage):
            unmatched.add("%s/%s" % (rate_code, unit))
            unmatched_rows += 1
            continue
        service = (cur_row.get("line_item_product_code") or "").strip() or "Unknown"
        totals[service] = totals.get(service, 0.0) + usage * factor * 1000
        print(json.dumps({"totals": totals}))
        matched_rows += 1
    if unmatched:
        print(json.dumps({
            "event": "unmatched_cur_rows",
            "count": unmatched_rows,
            "sample": sorted(unmatched)[:5],
        }))
    if not matched_rows:
        raise ValueError("No CUR rows matched Greenpixie factors")
    return totals, matched_rows


def merge_history(existing, period, totals, version, rate_card_complete=True, unmatched_cur_rows=0):
    old_periods = [] if not existing or existing.get("dataset") == "demo" else existing.get("periods", [])
    old_series = [] if not existing or existing.get("dataset") == "demo" else existing.get("series", [])
    periods = sorted(set(old_periods + [period]))
    services = {}
    for item in old_series:
        old_values = item.get("values", [])
        services[item["label"]] = {
            "id": item["id"],
            "label": item["label"],
            "values": [
                old_values[old_periods.index(month)]
                if month in old_periods and old_periods.index(month) < len(old_values)
                else 0
                for month in periods
            ],
        }
    for label, value in totals.items():
        series = services.get(label) or {
            "id": re.sub(r"^-|-$", "", re.sub(r"[^a-z0-9]+", "-", label.lower())),
            "label": label,
            "values": [0] * len(periods),
        }
        series["values"][periods.index(period)] = round(value, 6)
        services[label] = series
    if not services:
        raise ValueError("Refusing to publish emissions data with an empty series")
    methodology = "Estimated from AWS CUR usage and Greenpixie rate-card factors for %s (methodology %s); not a direct energy measurement." % (period, version)
    if not rate_card_complete or unmatched_cur_rows:
        partial_reasons = []
        if not rate_card_complete:
            partial_reasons.append("rate-card snapshot was truncated")
        if unmatched_cur_rows:
            partial_reasons.append(
                "%d CUR rows without factors were excluded" % unmatched_cur_rows
            )
        methodology += " Partial result: %s." % "; ".join(partial_reasons)
    return {
        "schema_version": 1,
        "dataset": "greenpixie",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "unit": "kgCO2e",
        "period": "month",
        "periods": periods,
        "series": sorted(services.values(), key=lambda item: item["label"]),
        "methodology": methodology,
        "methodology_version": version,
        "data_quality": {
            "complete": rate_card_complete and unmatched_cur_rows == 0,
            "rate_card_complete": rate_card_complete,
            "unmatched_cur_rows": unmatched_cur_rows,
        },
    }


def main():
    import boto3
    from awsglue.context import GlueContext
    from awsglue.job import Job
    from awsglue.utils import getResolvedOptions
    from pyspark.context import SparkContext
    from pyspark.sql import functions as F
    from pyspark.sql.types import StringType, StructField, StructType

    args = getResolvedOptions(sys.argv, [
        "JOB_NAME",
        "CUR_BUCKET",
        "CUR_PREFIX",
        "MAX_CUR_BYTES",
        "EMISSIONS_BUCKET",
        "RATE_CARD_BUCKET",
        "RATE_CARD_PREFIX",
    ])
    context = GlueContext(SparkContext.getOrCreate())
    spark = context.spark_session
    job = Job(context)
    job.init(args["JOB_NAME"], args)
    period = previous_month()
    s3 = boto3.client("s3")

    rate_prefix = "%s/period=%s/" % (args["RATE_CARD_PREFIX"].strip("/"), period)
    rate_keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=args["RATE_CARD_BUCKET"], Prefix=rate_prefix
    ):
        rate_keys.extend(
            item["Key"]
            for item in page.get("Contents", [])
        )
    fetch_prefix = latest_successful_fetch(rate_keys)
    if not fetch_prefix:
        raise ValueError("No completed Greenpixie rate-card fetch found under %s" % rate_prefix)
    marker_key = "%s/_SUCCESS.json" % fetch_prefix
    marker = json.loads(
        s3.get_object(Bucket=args["RATE_CARD_BUCKET"], Key=marker_key)["Body"].read()
    )
    page_count = marker.get("page_count")
    if not isinstance(page_count, int) or page_count < 1:
        raise ValueError("Greenpixie rate-card success marker has an invalid page count")
    page_keys = [
        "%s/page-%06d.json" % (fetch_prefix, page_number)
        for page_number in range(1, page_count + 1)
    ]
    if not set(page_keys).issubset(rate_keys):
        raise ValueError("Greenpixie rate-card fetch is missing one or more page objects")
    raw_rate_records = []
    for page_key in page_keys:
        raw_page = json.loads(
            s3.get_object(Bucket=args["RATE_CARD_BUCKET"], Key=page_key)["Body"].read()
        )
        raw_rate_records.extend(page_records(raw_page))
    rate_rows, rate_version = normalize_rate_records(raw_rate_records)
    normalized_rate_card = {
        "version": rate_version,
        "complete": True,
        "rates": rate_rows,
    }
    schema = StructType([
        StructField("rate_code", StringType(), True),
        StructField("pricing_unit", StringType(), True),
        StructField("factor", StringType(), True),
    ])
    rate_rows = [
        (
            row.get("rate_code"),
            row.get("pricing_unit") or "unspecified",
            row.get("total_tonnes_co2e_per_pricing_unit"),
        )
        for row in normalized_rate_card["rates"]
    ]
    rates = spark.createDataFrame(rate_rows, schema).select(
        F.col("rate_code").alias("rate_code"),
        F.col("pricing_unit").alias("cur_unit"),
        F.col("factor").cast("double").alias("factor"),
    )
    if rates.groupBy("rate_code", "cur_unit").count().filter(F.col("count") > 1).limit(1).count():
        raise ValueError("Greenpixie rate-card snapshot contains duplicate keys")

    root = args["CUR_PREFIX"].strip("/")
    cur_prefix = "%sdata/BILLING_PERIOD=%s/" % (
        root + "/" if root else "", period
    )
    cur_objects = []
    compressed_bytes = 0
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=args["CUR_BUCKET"], Prefix=cur_prefix
    ):
        for item in page.get("Contents", []):
            key = item["Key"]
            if key.endswith(".csv") or key.endswith(".csv.gz"):
                cur_objects.append("s3://%s/%s" % (args["CUR_BUCKET"], key))
                compressed_bytes += item.get("Size", 0)
    if compressed_bytes > int(args["MAX_CUR_BYTES"]):
        raise ValueError(
            "CUR period is %d compressed bytes; configured limit is %s"
            % (compressed_bytes, args["MAX_CUR_BYTES"])
        )
    if not cur_objects:
        raise ValueError(
            "No CSV CUR objects found under s3://%s/%s"
            % (args["CUR_BUCKET"], cur_prefix)
        )

    cur_dynamic = context.create_dynamic_frame.from_options(
        connection_type="s3",
        connection_options={"paths": cur_objects},
        format="csv",
        format_options={"withHeader": True, "separator": ",", "quoteChar": '"'},
        transformation_ctx="cur_s3_source",
    )
    cur = cur_dynamic.toDF()
    required = {
        "pricing_rate_code",
        "pricing_unit",
        "line_item_usage_amount",
        "line_item_product_code",
    }
    missing = required.difference(cur.columns)
    if missing:
        raise ValueError("CUR files are missing columns: %s" % ", ".join(sorted(missing)))
    cur = cur.select(
        F.trim(F.col("pricing_rate_code")).alias("rate_code"),
        F.coalesce(F.trim(F.col("pricing_unit")), F.lit("unspecified")).alias("cur_unit"),
        F.col("line_item_usage_amount").cast("double").alias("usage"),
        F.coalesce(F.trim(F.col("line_item_product_code")), F.lit("Unknown")).alias("service"),
    ).filter(F.col("rate_code").isNotNull() & (F.col("rate_code") != ""))

    joined = cur.join(F.broadcast(rates), ["rate_code", "cur_unit"], "left")
    unmatched = joined.filter(
        F.col("factor").isNull()
        | F.col("usage").isNull()
        | F.isnan(F.col("usage"))
    )
    unmatched_count = unmatched.count()
    rate_card_complete = normalized_rate_card.get("complete", True)
    if unmatched_count:
        sample = unmatched.select("rate_code", "cur_unit").distinct().limit(5).collect()
        print(json.dumps({
            "event": "unmatched_cur_rows",
            "count": unmatched_count,
            "sample": ["%s/%s" % (row.rate_code, row.cur_unit) for row in sample],
        }))
    matched = joined.filter(
        F.col("factor").isNotNull()
        & F.col("usage").isNotNull()
        & ~F.isnan(F.col("usage"))
    )
    totals = {
        row.service: float(row.kg_co2e)
        for row in matched.groupBy("service").agg(
            F.sum(F.col("usage") * F.col("factor") * F.lit(1000)).alias("kg_co2e")
        ).collect()
    }
    if not totals and rate_card_complete:
        raise ValueError("No CUR rows matched Greenpixie factors")

    from botocore.exceptions import ClientError

    try:
        existing = json.loads(
            s3.get_object(
                Bucket=args["EMISSIONS_BUCKET"], Key="data/emissions.json"
            )["Body"].read()
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") not in ("NoSuchKey", "404"):
            raise
        existing = None
    history = merge_history(
        existing,
        period,
        totals,
        normalized_rate_card.get("version", "unknown"),
        rate_card_complete=rate_card_complete,
        unmatched_cur_rows=unmatched_count,
    )
    s3.put_object(
        Bucket=args["EMISSIONS_BUCKET"],
        Key="data/emissions.json",
        Body=json.dumps(history, separators=(",", ":")).encode("utf-8"),
        ContentType="application/json",
        CacheControl="no-store",
    )
    print(json.dumps({
        "period": period,
        "rate_card_fetch": fetch_prefix,
        "compressed_cur_bytes": compressed_bytes,
        "services": len(totals),
        "rate_card_complete": rate_card_complete,
        "unmatched_cur_rows": unmatched_count,
    }))
    job.commit()


if __name__ == "__main__":
    main()