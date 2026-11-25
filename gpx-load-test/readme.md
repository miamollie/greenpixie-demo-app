# Load testing

In the course of building this demo app I ran into some `Too many requests` (429) errors from the Greenpixie API. To understand the API's constraints, I added this test script powered by Grafana's [k6](https://k6.io/) to sense check what kind of limit the API might have on concurrent requests/requests fire in rapid succession.

## Check the API response

Before running a load test, use the Node check to make the Lambda's exact request. If it returns no usable rate rows, the check makes one limited, unfiltered comparison request. It does not retry or generate load.

```bash
(
  read -s "GREENPIXIE_API_KEY?Greenpixie API key: "
  printf '\n'
  export GREENPIXIE_API_KEY
  node ./api-check.js
)
```

To run the script

1. install k6
2. follow the prompt to set the API key
3. run the load test

```bash
# Install k6  (MacOs - check k6 site for other install instructions)
brew install k6

# securely read the API key from the terminal without storing it
read -s "GREENPIXIE_API_KEY?Greenpixie API key: "
  printf '\n'
  export GREENPIXIE_API_KEY

# Run the load test from this directory
k6 run ./test.js
```

## Outcome

| Run     | Request rate (req/s)                                                                | Parallel VUs            | Period | Outcome                        |
| ------- | ----------------------------------------------------------------------------------- | ----------------------- | ------ | ------------------------------ |
| 1       | 1 for 30s, then ramp from 1 to 2                                                    | 2 max                   | 60s    | 65 requests; 8 dropped; no 429 |
| 2       | 1 for 20s, then ramp 1 to 2, 2 to 3, and 3 to 5                                     | 10 max                  | 80s    | 4 interrupted; no 429          |
| Current | 1 for 10s; ramp 1 to 3; hold 3; ramp 3 to 5; hold 5; ramp 5 to 8; hold 8 (10s each) | 10 preallocated, 12 max | 70s    | Not yet run                    |

As I was running these tests, and looking at the doc site, the Greenpixie documentation site responded with an error that included the message

> Too many requests. This API allows up to 300 requests per 5 minutes per IP. Please slow down and retry after the period in the Retry-After header. For bulk data access, contact your account manager.

So that answered that question!
