import json
import unittest
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch

from extract_rate_card import (
    fetch_rate_card,
    normalize_rate_records,
    page_records,
    read_api_key,
    secret_region,
    write_snapshot,
)
from transform_glue import calculate_rows, merge_history, previous_month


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
                {"rate_code": "sku", "pricing_unit": "Hrs"},
                {"rate_code": "sku", "pricing_unit": "Hrs"},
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
            {
                "version": "meth-v6",
                "records": [{
                    "rate_code": "first",
                    "pricing_unit": "Hrs",
                    "total_tonnes_co2e_per_pricing_unit": "0.1",
                }],
                "links": {"next": "/v1/ratecards/page/2"},
            },
            {
                "columns": [
                    "rate_code",
                    "pricing_unit",
                    "total_tonnes_co2e_per_pricing_unit",
                ],
                "records": [["second", "Hrs", "0.2"]],
            },
        ]
        rate_rows_file = BytesIO()
        with patch("extract_rate_card.request_json", side_effect=pages) as request:
            with patch("extract_rate_card.time.sleep"):
                record_count, version, complete = fetch_rate_card(
                    "Bearer test-token", rate_rows_file
                )

        rate_rows_file.seek(0)
        records = json.loads(rate_rows_file.read())
        self.assertEqual(record_count, 2)
        self.assertEqual(version, "meth-v6")
        self.assertTrue(complete)
        self.assertEqual([row["rate_code"] for row in records], ["first", "second"])
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args_list[1].args[0].endswith("/v1/ratecards/page/2"))

    def test_rate_card_fetch_returns_partial_rows_when_enabled(self):
        page = {
            "records": [
                {"rate_code": "first", "pricing_unit": "Hrs"},
                {"rate_code": "second", "pricing_unit": "Hrs"},
            ],
        }
        rows_file = BytesIO()
        with patch("extract_rate_card.request_json", return_value=page):
            record_count, version, complete = fetch_rate_card(
                "Bearer test-token", rows_file, max_records=1, allow_incomplete=True
            )
        rows_file.seek(0)
        rows = json.loads(rows_file.read())
        self.assertEqual(record_count, 1)
        self.assertEqual(version, "unknown")
        self.assertFalse(complete)
        self.assertEqual([row["rate_code"] for row in rows], ["first"])

    def test_rate_card_fetch_still_fails_at_limit_when_disabled(self):
        page = {
            "records": [
                {"rate_code": "first", "pricing_unit": "Hrs"},
                {"rate_code": "second", "pricing_unit": "Hrs"},
            ],
        }
        with patch("extract_rate_card.request_json", return_value=page):
            with self.assertRaisesRegex(RuntimeError, "no snapshot was published"):
                fetch_rate_card("Bearer test-token", BytesIO(), max_records=1)

    def test_snapshot_stream_composes_valid_json(self):
        rates_file = BytesIO(b'[{"rate_code":"sku","pricing_unit":"Hrs"}]')
        snapshot_file = BytesIO()
        write_snapshot(
            rates_file,
            snapshot_file,
            "2026-11",
            "2026-12-08T00:00:00Z",
            "meth-v6",
            complete=False,
            rate_count=1,
            max_records=1,
        )
        snapshot = json.loads(snapshot_file.getvalue())
        self.assertEqual(snapshot["period"], "2026-11")
        self.assertEqual(snapshot["version"], "meth-v6")
        self.assertFalse(snapshot["complete"])
        self.assertEqual(snapshot["rates"][0]["rate_code"], "sku")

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
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "2",
                "line_item_product_code": "AmazonEC2",
            },
            {
                "pricing_rate_code": "sku",
                "pricing_unit": "Hrs",
                "line_item_usage_amount": "1",
                "line_item_product_code": "AmazonEC2",
            },
        ]
        totals, matched = calculate_rows(rows, {("sku", "Hrs"): 0.0002})
        self.assertEqual(matched, 2)
        self.assertAlmostEqual(totals["AmazonEC2"], 0.6)

    def test_join_fails_when_a_factor_is_missing(self):
        with self.assertRaisesRegex(ValueError, "did not match a Greenpixie factor"):
            calculate_rows(
                [{"pricing_rate_code": "unknown", "pricing_unit": "Hrs"}], {}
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