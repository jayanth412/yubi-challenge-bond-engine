# Submission Header: Problem 1 – High-Precision Bond Pricing Engine
Candidate Name: Chamarthi Jayanth Yaswa Vardhan Varma
Institution & Roll Identifier: Vellore Institute of Technology | 23BCE1308
GitHub Repository Link: https://github.com/jayanth412/yubi-challenge-bond-engine
Target Commit Hash: 4b6bd499b7203e5fad50095b86cbc71f5350365e 

## 1. Problem Definition
Turn a term sheet and market data into price, yield and risk, reproducibly and fast. A wrong day count, stub or call rule gives a plausible but wrong number, so the engine must be verifiable and refuse what it cannot price.

## 2. Solution Approach with Use Case
A dealer has a callable bond quoted at 104:
1. Send terms, settlement, price and par curve as JSON.
2. Strict validation; misspelt fields are errors.
3. Get accrued interest and yields to maturity, call and worst.
4. Get option-adjusted spread (OAS) and duration at that spread.
5. Optionally, add demand data for a two-way quote.
6. Audit using `curve_id` and `engine_version`.

**Trade-offs.** Python with no dependencies: reproducible and easy to modify, at the cost of raw speed. Ho-Lee over Black-Derman-Toy or Hull-White: calibrates in closed form and is explainable, but allows negative rates and has no mean reversion.

## 3. User Interface
No GUI: batch CLI, HTTP `POST /price` and demo table.

## 4. System Architecture & Technical Approach
Street price: `P = Σ CF_i (1+y/f)^-(w+i)`, with `w` the unexpired fraction of the current period. Curve value: `Σ CF_i DF(t_i)/DF(t_s) · e^-s(t_i - t_s)`. Lattice: `r(i,j) = a_i + σ√dt (2j-i)`, with `a_i` fitted by Arrow-Debreu forward induction; backward induction applies `min` at calls and `max` at puts. Cash flows between nodes are moved to the earlier node using the curve forward, so option-free bonds reprice exactly at any step count.

**Demand.** `Q(p) = Q0 e^-k(p-p0)`, fitted by log-linear least squares; elasticity `-kp`. The markup `1/k` is clamped, and a poor fit falls back to the minimum spread.

**Algorithms.** Frozen dataclasses make schedules and curves hashable and cacheable. Yields use Newton inside a bisection bracket. Curves interpolate log discount factors linearly. Batches use a process pool with ordered output.

## 5. Invariants, Concurrency & Edge Conditions
Tested invariants:
- Excel `PRICE`/`YIELD` documentation examples and ISDA day-count examples match.
- Price↔yield and spread round-trips on random bonds.
- Price falls and is convex in yield; analytic risk matches finite differences.
- Callable ≤ straight ≤ putable, monotone in volatility.
- At zero volatility, the lattice matches a brute-force sum on 400+ random callables and putables each.
- Key-rate durations sum to effective duration.
- Identical bytes for any worker count.

Edge cases: month-end and leap dates, stubs, rolled coupons near calls, NaN/Infinity, wrong types, deeply nested JSON, random field corruption, oversized lattice requests.

Concurrency: pricing is pure; caches hold immutable results.

## 6. Empirical Benchmarks
Environment: Docker Desktop on a Windows laptop, Python 3.13.7, 4 CPUs; synthetic 7-year semi-annual bond, 7-pillar curve, warm caches. Run `make docker`.

| Operation | p50 | p99 |
|---|---|---|
| Price from yield (kernel) | 6.7 µs | 57 µs |
| Yield from price (kernel) | 33 µs | 209 µs |
| Request without curve | 0.25 ms | 0.93 ms |
| Full curve analytics | 0.99 ms | 4.3 ms |
| With key-rate durations | 2.5 ms | 18 ms |
| Callable, 200 steps + OAS | 233 ms | 642 ms |

Batch throughput (no curve): 2,761, 4,991 and 5,711 requests/s on 1, 2 and 4 workers. A Linux cloud VM was about 2–5× faster. There, curve-bootstrap caching cut full analytics from about 4–5 ms to under 0.4 ms. Timings are in-process, not HTTP load tests.

## 7. Trade-offs & Scalability Limits
Caches trade memory for latency. At 10× load:
- **Lattice** is O(steps²) per revaluation and OAS needs several. Remedy: vectorise or port this kernel to C++/Rust, and use fewer steps with convergence control.
- **HTTP service** is limited by the GIL. Remedy: several processes behind a load balancer.
- **Cold curves:** bootstrap once per market tick and publish by `curve_id`.

Not modelled: ex-coupon, volatility calibration, callable floaters, live feeds.

## 8. AI Assistance Audit Log
**Tool:** Claude (Anthropic; configured model `claude-sonnet-5-5`) The defects below were AI-written and AI-detected during that session.

1. **Earned coupon cancelled.** A weekend-rolled coupon paid after a call date was removed by the lattice's `min`, undervaluing a test bond by 5.9 per 100. Found in code review, reproduced by hand calculation; fixed by ordering the exercise after earned payments.
2. **Coupon counted twice.** A "preceding" roll paid a coupon before a call, and the strike added accrued interest again. Found by the brute-force cross-check; the strike now excludes it.
3. **Silent acceptance.** Invalid `steps` was ignored for option-free bonds. Found by the adversarial test; now validated for every request.
