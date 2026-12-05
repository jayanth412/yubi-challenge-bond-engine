"""External reference values and term-sheet edge cases."""

import unittest
from datetime import date

from bondengine.cashflows import accrued_interest, build_schedule
from bondengine.curve import Curve, bootstrap_par
from bondengine.dates import Calendar, add_months
from bondengine.daycount import year_fraction
from bondengine.errors import PricingError
from bondengine.instrument import Bond
from bondengine.yields import flow_set, price_from_yield, workout_yields, yield_from_price

D = date


class DayCountReference(unittest.TestCase):
    def test_isda_act_act_published_example(self):
        # ISDA memo on EMU and market conventions: 1 Nov 2003 to 1 May 2004.
        self.assertAlmostEqual(year_fraction(D(2003, 11, 1), D(2004, 5, 1), "ACT/ACT.ISDA"),
                               0.497724380567, places=12)
        self.assertAlmostEqual(year_fraction(D(2003, 11, 1), D(2004, 5, 1), "ACT/ACT.ICMA",
                                             D(2003, 11, 1), D(2004, 5, 1), 2), 0.5, places=12)

    def test_isda_short_first_period_icma(self):
        # Same memo: 1 Feb 1999 to 1 Jul 1999, annual, reference 1 Jul 1998-1999.
        got = year_fraction(D(1999, 2, 1), D(1999, 7, 1), "ACT/ACT.ICMA",
                            D(1998, 7, 1), D(1999, 7, 1), 1)
        self.assertAlmostEqual(got, 150 / 365, places=12)

    def test_isda_long_first_period_icma(self):
        # Same memo: 15 Aug 2002 to 15 Jul 2003, semi-annual long first coupon.
        got = year_fraction(D(2002, 8, 15), D(2003, 7, 15), "ACT/ACT.ICMA",
                            D(2003, 1, 15), D(2003, 7, 15), 2)
        self.assertAlmostEqual(got, 181 / 362 + 153 / 368, places=12)

    def test_30_360_variants_differ_on_31st(self):
        self.assertEqual(year_fraction(D(2026, 1, 15), D(2026, 3, 31), "30/360"), 76 / 360)
        self.assertEqual(year_fraction(D(2026, 1, 15), D(2026, 3, 31), "30E/360"), 75 / 360)


class SpreadsheetReference(unittest.TestCase):
    """Worked examples from Microsoft's documentation of PRICE and YIELD."""

    def test_price(self):
        bond = Bond(D(2007, 11, 15), D(2017, 11, 15), 0.0575, 2, "30/360")
        flows = flow_set(bond, D(2008, 2, 15))
        self.assertAlmostEqual(price_from_yield(flows, 0.065), 94.63436162, places=8)

    def test_yield(self):
        bond = Bond(D(2007, 11, 15), D(2016, 11, 15), 0.0575, 2, "30/360")
        flows = flow_set(bond, D(2008, 2, 15))
        self.assertAlmostEqual(yield_from_price(flows, 95.04287), 0.065, places=7)


class Schedules(unittest.TestCase):
    def test_end_of_month_does_not_decay(self):
        bond = Bond(D(2025, 8, 31), D(2028, 8, 31), 0.05)
        ends = [p.end for p in build_schedule(bond)]
        self.assertEqual(ends[:3], [D(2026, 2, 28), D(2026, 8, 31), D(2027, 2, 28)])
        self.assertIn(D(2028, 2, 29), ends)

    def test_end_of_month_flag_off(self):
        self.assertEqual(add_months(D(2026, 4, 30), 1, end_of_month=False), D(2026, 5, 30))
        self.assertEqual(add_months(D(2026, 4, 30), 1, end_of_month=True), D(2026, 5, 31))

    def test_stubs(self):
        short = build_schedule(Bond(D(2026, 5, 10), D(2028, 3, 15), 0.06))
        self.assertEqual((short[0].start, short[0].end), (D(2026, 5, 10), D(2026, 9, 15)))
        self.assertLess(short[0].accrual, 0.5)
        long = build_schedule(Bond(D(2026, 5, 10), D(2028, 3, 15), 0.06, first_coupon=D(2027, 3, 15)))
        self.assertEqual(long[0].end, D(2027, 3, 15))
        self.assertGreater(long[0].accrual, 0.5)

    def test_off_cycle_first_coupon_rejected(self):
        with self.assertRaises(PricingError):
            build_schedule(Bond(D(2026, 1, 1), D(2028, 3, 15), 0.06, first_coupon=D(2026, 4, 1)))

    def test_business_day_rolling(self):
        cal = Calendar(frozenset({D(2026, 6, 1)}))
        self.assertEqual(cal.adjust(D(2026, 5, 30), "following"), D(2026, 6, 2))
        self.assertEqual(cal.adjust(D(2026, 5, 30), "modified_following"), D(2026, 5, 29))

    def test_amortization_accrues_on_outstanding(self):
        bond = Bond(D(2026, 1, 15), D(2028, 1, 15), 0.08, amortization=((D(2027, 1, 15), 40.0),))
        rows = build_schedule(bond)
        self.assertEqual([p.principal for p in rows], [0.0, 40.0, 0.0, 60.0])
        self.assertAlmostEqual(rows[2].outstanding * rows[2].rate * rows[2].accrual, 2.4)

    def test_step_up_applies_from_its_date(self):
        bond = Bond(D(2026, 1, 15), D(2028, 1, 15), 0.05, step_ups=((D(2027, 1, 15), 0.07),))
        self.assertEqual([p.rate for p in build_schedule(bond)], [0.05, 0.05, 0.07, 0.07])

    def test_accrued_zero_on_coupon_date(self):
        bond = Bond(D(2026, 1, 15), D(2028, 1, 15), 0.08)
        self.assertEqual(accrued_interest(bond, D(2026, 7, 15)), 0.0)


class Workouts(unittest.TestCase):
    bond = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.09, calls=((D(2028, 3, 15), 100.0),))

    def test_premium_callable_worst_is_the_call(self):
        y = workout_yields(self.bond, D(2026, 12, 7), 106.0)
        self.assertEqual(y["ytw_date"], "2028-03-15")
        self.assertLess(y["ytw"], y["ytm"])

    def test_discount_callable_worst_is_maturity(self):
        y = workout_yields(self.bond, D(2026, 12, 7), 95.0)
        self.assertEqual(y["ytw"], y["ytm"])

    def test_call_between_coupon_dates_at_par_yields_about_coupon(self):
        bond = Bond(D(2026, 1, 15), D(2031, 1, 15), 0.08, calls=((D(2028, 4, 15), 100.0),))
        y = workout_yields(bond, D(2026, 1, 15), 100.0)
        self.assertAlmostEqual(y["ytc"][0]["yield"], 0.08, delta=0.001)


class Curves(unittest.TestCase):
    def test_bootstrap_reprices_par_inputs(self):
        quotes = [(0.5, 0.05), (1, 0.055), (2, 0.06), (5, 0.066), (10, 0.07)]
        curve = bootstrap_par(D(2026, 1, 1), quotes)
        for tenor, par in quotes:
            n = int(tenor * 2)
            pv = sum(par / 2 * curve.discount_t(k / 2) for k in range(1, n + 1)) + curve.discount_t(tenor)
            self.assertAlmostEqual(pv, 1.0, places=12)

    def test_curve_id_changes_with_content(self):
        a = Curve(D(2026, 1, 1), (1.0,), (0.05,))
        b = Curve(D(2026, 1, 1), (1.0,), (0.0500001,))
        self.assertNotEqual(a.curve_id, b.curve_id)
        self.assertEqual(a.curve_id, Curve(D(2026, 1, 1), (1.0,), (0.05,)).curve_id)


if __name__ == "__main__":
    unittest.main()
