## Example Rate Card

```json
{
      "version": "meth-v6.4.1",
      "sku": "10002415936120560697",
      "rate_code": "NYAM56BVS7KW9E4F.JRTCKXETXF.6YS6EN2CT7",
      "pricing_unit": "Hrs",
      "line_item_product_code": "AmazonEC2",
      "line_item_usage_type": "SpotUsage:m4.large",
      "region": "us-east-1",
      "location_independent": false,
      "instance_type": "m4.large",
      "estimate_category": "compute",
      "price_per_pricing_unit": null,
      "usage_electricity_consumption_kwh_per_pricing_unit": "OUTSIDE_OF_PLAN",
      "total_tonnes_co2e_per_pricing_unit": 0.000003181728311113,
      "scope1_tonnes_co2e_per_pricing_unit": "OUTSIDE_OF_PLAN",
      "scope2_tonnes_co2e_per_pricing_unit": "OUTSIDE_OF_PLAN",
      "scope3_tonnes_co2e_per_pricing_unit": "OUTSIDE_OF_PLAN",
      "total_water_litres_per_pricing_unit": "OUTSIDE_OF_PLAN"
    },

```

## Example CUR Row

```json
{
  "line_item_usage_start_date": "2026-05-04",
  "line_item_product_code": "AmazonEC2",
  "bill_payer_account_name": "Customer Operations",
  "pricing_rate_code": "HZC9FAP4F9Y8JW67.JRTCKXETXF.6YS6EN2CT7",
  "line_item_usage_type": "BoxUsage:t2.micro",
  "line_item_usage_amount": 6510.05565963846,
  "pricing_public_on_demand_cost": 75.51664565180614,
  "product_region_code": "us-east-1",
  "product_instance_type": "t2.micro",
  "pricing_unit": "Hrs"
}
```

## Join fields

Should perform a join on rate code and pricing unit
-> [GPX docs on enriching AWS CUR](https://greenpixie.com/docs/guides/enrich-cur-api#step-3-join-onto-your-aws-cur)


```
GPX.rate_code+line_item_product_code[CUR.pricing_rate_code+line_item_product_code] = emissions_factor

```