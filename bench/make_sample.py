"""Regenerates sample_data/portfolio.json (illustrative, synthetic data)."""

import json

curve = {"as_of": "2026-12-04", "par": [[0.5, 0.0655], [1, 0.0660], [2, 0.0668], [3, 0.0675],
                                        [5, 0.0690], [7, 0.0702], [10, 0.0715]]}


def bond(**kw):
    base = {"issue_date": "2024-03-15", "maturity": "2031-03-15", "coupon": 0.08,
            "frequency": 2, "day_count": "30/360"}
    base.update(kw)
    return base


def req(name, b, **kw):
    out = {"id": name, "settlement": "2026-12-07", "curve": curve, "bond": b}
    out.update(kw)
    return out


portfolio = [
    req("fixed-semi-30360", bond(), price=102.5, key_rates=True),
    req("fixed-annual-actact-icma", bond(frequency=1, day_count="ACT/ACT.ICMA"), spread=0.012),
    req("monthly-act365-mod-following",
        bond(frequency=12, day_count="ACT/365F", business_day="modified_following",
             holidays=["2027-01-26", "2027-08-15", "2027-10-02"]), price=101.0),
    req("short-first-stub", bond(issue_date="2026-10-20", maturity="2029-06-30"), spread=0.01),
    req("long-first-coupon",
        bond(issue_date="2026-11-01", first_coupon="2027-09-15", maturity="2030-03-15"), price=99.2),
    req("step-up", bond(step_ups=[["2028-03-15", 0.085], ["2029-03-15", 0.09]]), price=103.0),
    req("amortizing", bond(amortization=[["2028-03-15", 25], ["2029-03-15", 25], ["2030-03-15", 25]]),
        price=101.5),
    req("floating-rate", bond(coupon=0.066, floating_spread=0.015, frequency=4, day_count="ACT/365F")),
    req("callable", bond(coupon=0.09, calls=[["2028-03-15", 102], ["2029-03-15", 101],
                                             ["2030-03-15", 100]]), price=104.0, volatility=0.01),
    req("putable", bond(coupon=0.065, puts=[["2028-03-15", 100]]), price=99.5, volatility=0.01),
    req("with-demand-quote", bond(), price=102.5,
        demand={"observations": [[102.0, 950], [102.5, 610], [103.0, 380], [103.5, 235]]}),
    req("reject-settled-after-maturity", bond(maturity="2025-03-15")),
    req("reject-misspelt-field", {**bond(), "cupon": 0.08}),
    req("reject-negative-price", bond(), price=-5),
]

if __name__ == "__main__":
    with open("sample_data/portfolio.json", "w", encoding="utf-8") as fh:
        json.dump(portfolio, fh, indent=1)
        fh.write("\n")
