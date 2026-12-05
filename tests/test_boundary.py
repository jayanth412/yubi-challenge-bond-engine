"""Adversarial input, determinism, demand model and the HTTP surface."""

import copy
import json
import random
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from bondengine.demand import fit_demand, quote
from bondengine.errors import PricingError
from bondengine.service import Handler, handle_json, price_lines

SAMPLES = json.loads((Path(__file__).parent.parent / "sample_data" / "portfolio.json").read_text())
GOOD = SAMPLES[0]


def status_of(request):
    return handle_json(json.dumps(request))[0]


def mutate(**changes):
    request = copy.deepcopy(GOOD)
    for path, value in changes.items():
        *parents, key = path.split("__")
        node = request
        for parent in parents:
            node = node[parent]
        node[key] = value
    return request


class AdversarialInput(unittest.TestCase):
    def test_bad_requests_are_refused(self):
        bad = [
            [], None, 5, "x", {},
            mutate(price=0), mutate(price=-1), mutate(price="100"), mutate(price=True),
            mutate(price=1e308), mutate(volatility=-0.1), mutate(steps=10**9), mutate(steps=2.5),
            mutate(settlement="2026-02-30"), mutate(settlement="2040-01-01"),
            mutate(settlement="2000-01-01"), mutate(bond__frequency=3),
            mutate(bond__maturity="2024-03-15"), mutate(bond__coupon=8.0),
            mutate(bond__day_count="30/365"), mutate(bond__business_day="sideways"),
            mutate(bond__calls=[["2029-03-15", 100], ["2028-03-15", 100]]),
            mutate(bond__amortization=[["2028-03-15", 60], ["2029-03-15", 60]]),
            mutate(bond__amortization=[["2028-04-01", 10]]),
            mutate(bond__face="100"), mutate(curve__par=[[1, 0.05], [1, 0.06]]),
            mutate(curve__par=[[1.3, 0.05]]), mutate(curve__par=[]), {**GOOD, "yeild": 0.1},
            {**GOOD, "yield": 0.07},
        ]
        for request in bad:
            status, body = handle_json(json.dumps(request))
            self.assertIn(status, (400, 422), msg=request)
            self.assertIn("error", json.loads(body))

    def test_out_of_range_settings_refused_even_when_unused(self):
        # Regression: `steps` used to be checked only when a lattice was built.
        for request in (mutate(steps=1), mutate(steps=-5), mutate(key_rates="yes")):
            self.assertEqual(status_of(request), 400)
        callable_request = next(r for r in SAMPLES if r["id"] == "callable")
        self.assertEqual(status_of({**callable_request, "steps": 2000, "key_rates": True}), 400)

    def test_non_finite_and_malformed_json(self):
        for text in ('{"price": NaN}', '{"price": Infinity}', "{", "", "[" * 100000, '{"a":' + "9" * 5000 + "}"):
            self.assertIn(handle_json(text)[0], (400, 422))

    def test_oversized_work_is_refused(self):
        calls = [[f"{2027 + i // 12}-{i % 12 + 1:02d}-01", 100] for i in range(48)] * 10
        self.assertNotEqual(status_of(mutate(bond__calls=calls)), 200)

    def test_fuzzed_fields_never_crash(self):
        rng = random.Random(99)
        junk = [None, True, -1, 0, 1, 3.5, 1e300, -1e300, "", "2026-13-01", "2027-03-15", [], {},
                [[1, 2]], [["2028-03-15", -5]], [[None, None]], "ACT/360"]
        for _ in range(600):
            request = copy.deepcopy(SAMPLES[rng.randrange(11)])
            request.pop("key_rates", None)
            target = request if rng.random() < 0.4 else request["bond"]
            for _ in range(rng.randrange(1, 3)):
                target[rng.choice(sorted(target))] = rng.choice(junk)
            status, body = handle_json(json.dumps(request))
            self.assertIn(status, (200, 400, 422))
            json.loads(body)


class Determinism(unittest.TestCase):
    def test_bytes_identical_across_runs_and_worker_counts(self):
        lines = [json.dumps(r) for r in SAMPLES] * 3
        serial = price_lines(lines, 1)
        self.assertEqual(serial, price_lines(lines, 1))
        self.assertEqual(serial, price_lines(lines, 3))


class Demand(unittest.TestCase):
    def test_recovers_known_elasticity(self):
        import math
        data = [(p, 500 * math.exp(-0.8 * (p - 100))) for p in (99, 100, 101, 102)]
        model = fit_demand(data)
        self.assertAlmostEqual(model.k, 0.8, places=10)
        self.assertAlmostEqual(model.elasticity(100), -80.0, places=8)
        self.assertAlmostEqual(quote(100, model, max_markup=5)["markup"], 1.25, places=9)

    def test_quote_is_never_crossed_and_markup_is_clamped(self):
        model = fit_demand([(99, 1000), (100, 999), (101, 998)])
        q = quote(100, model, half_spread_floor=0.1, max_markup=0.5)
        self.assertLessEqual(q["bid"], q["ask"])
        self.assertLessEqual(q["markup"], 0.5)

    def test_unusable_data_is_refused(self):
        for data in ([(1, 1), (2, 2), (3, 3)], [(1, 5), (1, 4), (1, 3)], [(1, 1)], [(1, 0), (2, 1), (3, 1)]):
            with self.assertRaises(PricingError):
                fit_demand(data)


class Http(unittest.TestCase):
    def test_round_trip_and_errors(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            self.assertEqual(opener.open(url + "/health").status, 200)
            body = json.dumps(GOOD).encode()
            reply = opener.open(url + "/price", data=body).read().decode()
            self.assertEqual(reply, handle_json(json.dumps(GOOD))[1])
            with self.assertRaises(urllib.error.HTTPError) as caught:
                opener.open(url + "/price", data=b"not json")
            self.assertEqual(caught.exception.code, 400)
            caught.exception.close()
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
