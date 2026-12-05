# Deterministic Bond Pricing Engine (Problem 1)

Pure Python (3.11+), **no third-party packages**.

## Run

```bash
make run                                                    # tests, sample pricing, benchmark
docker build -t bond-engine . && docker run --rm bond-engine   # same, in a container
```

## Use

```bash
export PYTHONPATH=src
python -m bondengine price requests.jsonl --workers 4   # JSON lines in and out
python -m bondengine serve --port 8080                  # POST /price, GET /health
```

```bash
curl -s localhost:8080/price -d '{
  "settlement": "2026-12-07", "price": 104,
  "bond": {"issue_date": "2024-03-15", "maturity": "2031-03-15", "coupon": 0.09,
           "calls": [["2028-03-15", 102], ["2030-03-15", 100]]},
  "curve": {"as_of": "2026-12-04", "par": [[1, 0.066], [5, 0.069], [10, 0.0715]]}
}'
```

## Request fields

| Field | Meaning (rates are decimals; prices are clean, per 100 of outstanding principal) |
|---|---|
| `bond` | `issue_date`, `maturity`, `coupon` (required); `frequency` 1/2/4/12; `day_count` (`30/360`, `30E/360`, `ACT/360`, `ACT/365F`, `ACT/ACT.ISDA`, `ACT/ACT.ICMA`); `face`; `business_day`; `holidays`; `end_of_month`; `first_coupon`; `step_ups`, `amortization` (% of face), `calls`, `puts` as `[date, value]` pairs; `floating_spread` |
| `settlement` | required |
| `price` or `yield` | at most one; with neither, the curve model price is used |
| `curve` | `as_of` plus `par` or `zeros` (`[years, rate]`; zeros are continuous, ACT/365F) |
| `spread`, `volatility`, `steps` | model spread, absolute short-rate volatility (default 0.01), lattice steps (default 200) |
| `key_rates`, `cashflows` | add key-rate durations or the cash-flow list |
| `demand` | `observations` as `[price, quantity]`, optional `half_spread_floor`, `max_markup` |

Unknown fields are rejected. Response: accrued, clean and dirty price, YTM/YTC/YTP/YTW,
duration, convexity, DV01, and (with a curve) model price, z-spread or OAS, effective and
key-rate durations, `curve_id` and `engine_version` for audit.

## Flow

```
JSON -> api (strict validation) -> Bond (immutable)
     -> cashflows (schedule, day counts; cached)
     -> yields (street price/yield/risk)
     -> analytics -> curve (bootstrap; cached) / lattice (Ho-Lee, callable & putable)
     -> demand (elasticity quote) -> JSON
```

| Path | Role |
|---|---|
| `src/bondengine/` | engine, CLI, HTTP service |
| `tests/` | reference values, invariants, brute-force cross-check, adversarial input |
| `bench/` | benchmark and sample-data generator |
| `sample_data/` | synthetic, illustrative portfolio, including requests that must be rejected |

## Conventions and limits

- Yields compound at the coupon frequency, including in the final period.
- Business-day rules move payment dates, not accrual. Weekends are built in; holidays come with the request.
- A coupon whose accrual end is on or before settlement belongs to the seller. Ex-coupon periods are not modelled.
- YTW covers calls and maturity; yields to put are listed separately.
- Callable or putable floaters are not supported.
- `float64` arithmetic: byte-identical on the same platform and Python build, not guaranteed across different maths libraries.
- The HTTP server has no authentication or TLS and is for local evaluation.
