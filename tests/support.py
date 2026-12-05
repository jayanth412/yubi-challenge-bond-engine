"""Seeded random term sheets, so property tests are reproducible."""

import random
from datetime import date, timedelta

from bondengine.curve import Curve
from bondengine.dates import add_months
from bondengine.instrument import Bond


def random_curve(rng, as_of):
    base = rng.uniform(0.0, 0.12)
    times = (0.25, 1.0, 2.0, 5.0, 10.0, 30.0)
    return Curve(as_of, times, tuple(base + rng.uniform(-0.005, 0.005) for _ in times))


def random_bond(rng):
    issue = date(2015, 1, 1) + timedelta(days=rng.randrange(3000))
    maturity = add_months(issue, rng.randrange(14, 240)) + timedelta(days=rng.randrange(0, 28))
    frequency = rng.choice((1, 2, 4, 12))
    bond = Bond(
        issue, maturity, coupon=rng.uniform(0.0, 0.15), frequency=frequency,
        day_count=rng.choice(("30/360", "30E/360", "ACT/360", "ACT/365F", "ACT/ACT.ISDA", "ACT/ACT.ICMA")),
        business_day=rng.choice(("unadjusted", "following", "modified_following", "preceding")),
    )
    settlement = issue + timedelta(days=rng.randrange((maturity - issue).days - 5))
    return bond, settlement


def cases(n, seed=1234):
    rng = random.Random(seed)
    for _ in range(n):
        bond, settlement = random_bond(rng)
        yield rng, bond, settlement
