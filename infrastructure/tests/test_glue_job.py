import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from extract_rate_card import (
    fetch_rate_card,
    read_api_key,
    secret_region,
)
from transform_glue import (
    calculate_rows,
    latest_successful_fetch,
    merge_history,
    normalize_rate_records,
    page_records,
    previous_month,
)


class GlueJobTests(unittest.TestCase):
    def test_previous_month_handles_year_boundary(self):
        self.assertEqual(
            previous_month(datetime(2027, 1, 4, tzinfo=timezone.utc)), "2026-12"
        )

    def test_rate_card_snapshot_normalizes_records_and_captures_version(self):
        records, version = normalize_rate_records([
            {
                "rate_code": " sku ",
                "pricing_unit": "Hrs",
                "total_tonnes_co2e_per_pricing_unit": 0.0002,
                "version": "meth-v5",
            },
        ])
        self.assertEqual(version, "meth-v5")
        self.assertEqual(records[0]["rate_code"], "sku")
        self.assertEqual(records[0]["total_tonnes_co2e_per_pricing_unit"], "0.0002")

    def test_rate_card_snapshot_rejects_duplicate_join_keys(self):
        with self.assertRaisesRegex(ValueError, "Duplicate Greenpixie rate card key"):
            normalize_rate_records([
                {
                    "rate_code": "sku",
                    "pricing_unit": "Hrs",
                    "line_item_product_code": "AmazonEC2",
                },
                {
                    "rate_code": "sku",
                    "pricing_unit": "Hrs",
                    "line_item_product_code": "AmazonS3",
                },
            ])

    def test_api_key_accepts_json_secret_and_adds_bearer_prefix(self):
        class SecretsClient:
            def get_secret_value(self, SecretId):
                return {"SecretString": '{"api_key":"test-token"}'}

        self.assertEqual(read_api_key(SecretsClient(), "secret-arn"), "Bearer test-token")

    def test_api_key_accepts_legacy_plain_secret(self):
        class SecretsClient:
            def get_secret_value(self, SecretId):
                return {"SecretString": "test-token"}

        self.assertEqual(read_api_key(SecretsClient(), "secret-arn"), "Bearer test-token")

    def test_secret_region_comes_from_complete_secret_arn(self):
        self.assertEqual(
            secret_region(
                "arn:aws:secretsmanager:eu-north-1:424795685451:secret:key-AbCdEf"
            ),
            "eu-north-1",
        )

    def test_secret_region_rejects_non_secret_arn(self):
        with self.assertRaisesRegex(ValueError, "complete Secrets Manager ARN"):
            secret_region("secret-name")

    def test_page_records_handles_object_and_column_array_rows(self):
        records = list(page_records({
            "columns": ["rate_code", "pricing_unit"],
            "version": "meth-v6",
            "records": [{"rate_code": "sku"}, ["other", "Hrs"]],
        }))
        self.assertEqual(records[0]["version"], "meth-v6")
        self.assertEqual(records[1], {
            "rate_code": "other",
            "pricing_unit": "Hrs",
            "version": "meth-v6",
        })

    def test_rate_card_fetch_follows_next_link_and_normalizes_pages(self):
        pages = [
            json.dumps({
                "version": "meth-v6",
                "records": [{
                    "rate_code": "first",
                    "pricing_unit": "Hrs",
                    "total_tonnes_co2e_per_pricing_unit": "0.1",
                }],
                "links": {"next": "/v1/ratecards/page/2"},
            }, separators=(",", ":")).encode("utf-8"),
            json.dumps({
                "columns": [
                    "rate_code",
                    "pricing_unit",
                    "total_tonnes_co2e_per_pricing_unit",
                ],
                "records": [["second", "Hrs", "0.2"]],
            }, separators=(",", ":")).encode("utf-8"),
        ]

        class S3Client:
            def __init__(self):
                self.objects = {}

            def put_object(self, Bucket, Key, Body, ContentType):
                self.objects[Key] = Body

        s3 = S3Client()
        with patch("extract_rate_card.request_json", side_effect=pages) as request:
            with patch("extract_rate_card.time.sleep"):
                page_count, fetch_prefix = fetch_rate_card(
                    "Bearer test-token",
                    s3,
                    "raw-bucket",
                    "raw/greenpixie/rate-cards",
                    "2026-11",
                )

        self.assertEqual(page_count, 2)
        self.assertEqual(fetch_prefix, "raw/greenpixie/rate-cards/period=2026-11")
        self.assertEqual(s3.objects[fetch_prefix + "/page-000001.json"], pages[0])
        self.assertEqual(s3.objects[fetch_prefix + "/page-000002.json"], pages[1])
        self.assertEqual(
            json.loads(s3.objects[fetch_prefix + "/_SUCCESS.json"])["page_count"],
            2,
        )
        initial_query = parse_qs(urlparse(request.call_args_list[0].args[0]).query)
        self.assertEqual(initial_query["region"], ["us-east-1"])
        self.assertEqual(initial_query["line_item_product_code"], ["AmazonEC2"])
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args_list[1].args[0].endswith("/v1/ratecards/page/2"))

    def test_rate_card_retry_overwrites_month_and_new_month_uses_new_keys(self):
        first_page = b'{"records":[{"rate_code":"old"}]}'
        retry_page = b'{"records":[{"rate_code":"new"}]}'
        next_month_page = b'{"records":[{"rate_code":"next-month"}]}'

        class S3Client:
            def __init__(self):
                self.objects = {}

            def put_object(self, Bucket, Key, Body, ContentType):
                self.objects[Key] = Body

        s3 = S3Client()
        with patch(
            "extract_rate_card.request_json",
            side_effect=[first_page, retry_page, next_month_page],
        ):
            with patch("extract_rate_card.time.sleep"):
                november_prefix = fetch_rate_card(
                    "Bearer test-token", s3, "raw-bucket", "raw/rates", "2026-11"
                )[1]
                retry_prefix = fetch_rate_card(
                    "Bearer test-token", s3, "raw-bucket", "raw/rates", "2026-11"
                )[1]
                december_prefix = fetch_rate_card(
                    "Bearer test-token", s3, "raw-bucket", "raw/rates", "2026-12"
                )[1]

        november_page = november_prefix + "/page-000001.json"
        december_page = december_prefix + "/page-000001.json"
        self.assertEqual(retry_prefix, november_prefix)
        self.assertNotEqual(december_prefix, november_prefix)
        self.assertEqual(s3.objects[november_page], retry_page)
        self.assertEqual(s3.objects[december_page], next_month_page)

    def test_latest_successful_fetch_ignores_partial_fetches(self):
        selected = latest_successful_fetch([
            "rate-cards/period=2026-11/fetch_id=20261208T000000000000Z/page-000001.json",
            "rate-cards/period=2026-11/fetch_id=20261208T000000000000Z/_SUCCESS.json",
            "rate-cards/period=2026-11/fetch_id=20261209T000000000000Z/page-000001.json",
            "rate-cards/period=2026-11/page-000001.json",
            "rate-cards/period=2026-11/_SUCCESS.json",
        ])
        self.assertEqual(
            selected,
            "rate-cards/period=2026-11",
        )

    def test_partial_history_marks_incomplete_data_quality(self):
        merged = merge_history(
            None,
            "2026-11",
            {"AmazonEC2": 1.25},
            "meth-v6",
            rate_card_complete=False,
            unmatched_cur_rows=3,
        )
        self.assertFalse(merged["data_quality"]["complete"])
        self.assertEqual(merged["data_quality"]["unmatched_cur_rows"], 3)
        self.assertIn("Partial result", merged["methodology"])

    def test_join_aggregates_usage_and_converts_tonnes_to_kilograms(self):
        rows = [
            {
                "pricing_rate_code": "sku",
                "line_item_product_code": "AmazonEC2",
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "2",
            },
            {
                "pricing_rate_code": "sku",
                "line_item_product_code": "AmazonEC2",
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "1",
            },
        ]
        totals, matched = calculate_rows(rows, {("sku", "Hrs"): 0.0002})
        self.assertEqual(matched, 2)
        self.assertAlmostEqual(totals["AmazonEC2"], 0.6)

    def test_join_skips_unmatched_rows_and_logs_warning(self):
        rows = [
            {
                "pricing_rate_code": "sku",
                "line_item_product_code": "AmazonEC2",
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "2",
            },
            {
                "pricing_rate_code": "unknown",
                "line_item_product_code": "AmazonS3",
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "3",
            },
        ]
        output = StringIO()
        with redirect_stdout(output):
            totals, matched = calculate_rows(rows, {("sku", "Hrs"): 0.0002})

        self.assertEqual(matched, 1)
        self.assertAlmostEqual(totals["AmazonEC2"], 0.4)
        self.assertNotIn("AmazonS3", totals)
        output_events = [
            json.loads(line)
            for line in output.getvalue().splitlines()
            if line.startswith("{")
        ]
        self.assertEqual(output_events[-1], {
            "event": "unmatched_cur_rows",
            "count": 1,
            "sample": ["unknown/Hrs"],
        })

    def test_merge_rejects_empty_series(self):
        with self.assertRaisesRegex(ValueError, "empty series"):
            merge_history(
                {"dataset": "demo", "periods": [], "series": []},
                "2026-11",
                {},
                "meth-v6",
                rate_card_complete=False,
            )

    def test_merge_preserves_other_months_and_replaces_target_month(self):
        existing = {
            "dataset": "greenpixie",
            "periods": ["2026-09", "2026-10"],
            "series": [{"id": "ec2", "label": "AmazonEC2", "values": [1.5, 2.0]}],
        }
        merged = merge_history(existing, "2026-10", {"AmazonEC2": 2.5}, "meth-v5")
        self.assertEqual(merged["periods"], ["2026-09", "2026-10"])
        self.assertEqual(merged["series"][0]["values"], [1.5, 2.5])


if __name__ == "__main__":
    unittest.main()