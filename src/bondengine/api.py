"""Strict JSON request -> response boundary. Everything untrusted enters here."""

from __future__ import annotations

from datetime import date
from functools import lru_cache

from . import __version__
from .analytics import curve_risk, dirty_value, implied_spread
from .cashflows import accrued_interest, build_schedule, future_flows
from .curve import Curve, bootstrap_par
from .demand import fit_demand, quote
from .errors import PricingError
from .instrument import Bond, require_finite
from .lattice import DEFAULT_STEPS, MAX_STEPS
from .yields import flow_set, price_from_yield, risk_measures, workout_yields, yield_from_price

REQUEST_FIELDS = {
    "id", "bond", "settlement", "price", "yield", "curve", "spread",
    "volatility", "steps", "key_rates", "demand", "cashflows",
}
BOND_FIELDS = set(Bond.__dataclass_fields__)
PAIR_FIELDS = ("step_ups", "amortization", "calls", "puts")
MAX_LIST = 2000
MAX_KEY_RATE_PILLARS = 60
# Bounds (revaluations x steps^2) so one request cannot stall the service.
MAX_LATTICE_WORK = 50_000_000


def _date(value, name: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise PricingError(f"{name} must be a YYYY-MM-DD string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise PricingError(f"{name} is not a valid date: {value!r}") from None
    if not 1900 <= parsed.year <= 2200:
        raise PricingError(f"{name} year out of range")
    return parsed


def _object(value, name: str, allowed: set[str]) -> dict:
    if not isinstance(value, dict):
        raise PricingError(f"{name} must be an object")
    unknown = set(value) - allowed
    if unknown:  # a misspelt field must never be silently ignored
        raise PricingError(f"unknown {name} field(s): {sorted(unknown)}")
    return value


def _pairs(value, name: str) -> list:
    if not isinstance(value, list) or len(value) > MAX_LIST:
        raise PricingError(f"{name} must be a list of at most {MAX_LIST} entries")
    for row in value:
        if not isinstance(row, list) or len(row) != 2:
            raise PricingError(f"each {name} entry must be a pair")
    return value


def parse_bond(raw) -> Bond:
    data = dict(_object(raw, "bond", BOND_FIELDS))
    for field in ("issue_date", "maturity", "coupon"):
        if field not in data:
            raise PricingError(f"bond.{field} is required")
    data["issue_date"] = _date(data["issue_date"], "issue_date")
    data["maturity"] = _date(data["maturity"], "maturity")
    if data.get("first_coupon") is not None:
        data["first_coupon"] = _date(data["first_coupon"], "first_coupon")
    for field in PAIR_FIELDS:
        if field in data:
            data[field] = tuple((_date(d, field), v) for d, v in _pairs(data[field], field))
    if "holidays" in data:
        if not isinstance(data["holidays"], list) or len(data["holidays"]) > 20_000:
            raise PricingError("holidays must be a list of dates")
        data["holidays"] = frozenset(_date(d, "holiday") for d in data["holidays"])
    for field in ("day_count", "business_day"):
        if field in data and not isinstance(data[field], str):
            raise PricingError(f"{field} must be a string")
    if "frequency" in data and type(data["frequency"]) is not int:
        raise PricingError("frequency must be an integer")
    if "end_of_month" in data and type(data["end_of_month"]) is not bool:
        raise PricingError("end_of_month must be true or false")
    return Bond(**data)


# Bootstrapping dominated request time. Safe to cache: arguments are the whole
# input and the resulting Curve is immutable.
_cached_bootstrap = lru_cache(maxsize=256)(bootstrap_par)


def parse_curve(raw) -> Curve:
    data = _object(raw, "curve", {"as_of", "zeros", "par", "frequency"})
    as_of = _date(data.get("as_of"), "curve.as_of")
    if ("zeros" in data) == ("par" in data):
        raise PricingError("curve needs exactly one of 'zeros' or 'par'")
    key = "zeros" if "zeros" in data else "par"
    points = _pairs(data[key], f"curve.{key}")
    for t, r in points:
        require_finite("curve tenor", t, 1e-6, 200.0)
        require_finite("curve rate", r, -0.5, 2.0)
    if key == "zeros":
        return Curve(as_of, tuple(float(t) for t, _ in points), tuple(float(r) for _, r in points))
    if len(points) > 60:
        raise PricingError("at most 60 par pillars")
    frequency = data.get("frequency", 2)
    if type(frequency) is not int:
        raise PricingError("curve.frequency must be an integer")
    return _cached_bootstrap(as_of, tuple((t, r) for t, r in points), frequency)


def price_request(request) -> dict:
    """Price one request. Same input always yields the same output."""
    data = _object(request, "request", REQUEST_FIELDS)
    bond = parse_bond(data.get("bond"))
    settlement = _date(data.get("settlement"), "settlement")
    curve = parse_curve(data["curve"]) if data.get("curve") is not None else None
    if "price" in data and "yield" in data:
        raise PricingError("give at most one of 'price' and 'yield'")
    spread = data.get("spread", 0.0)
    require_finite("spread", spread, -0.3, 3.0)
    volatility = data.get("volatility", 0.01)
    require_finite("volatility", volatility, 0.0, 0.2)
    steps = data.get("steps", DEFAULT_STEPS)
    if type(steps) is not int or not 2 <= steps <= MAX_STEPS:
        raise PricingError(f"steps must be an integer in [2, {MAX_STEPS}]")
    key_rates = data.get("key_rates", False)
    if type(key_rates) is not bool:
        raise PricingError("key_rates must be true or false")
    if curve is not None:
        pillars = len(curve.times) if key_rates else 0
        if pillars > MAX_KEY_RATE_PILLARS:
            raise PricingError(f"key rates support at most {MAX_KEY_RATE_PILLARS} curve pillars")
        if (bond.calls or bond.puts) and (2 * pillars + 20) * steps**2 > MAX_LATTICE_WORK:
            raise PricingError("steps and key rates together exceed the work budget")

    future_flows(bond, settlement, curve)  # rejects bad settlement early
    response: dict = {"engine_version": __version__}
    if "id" in data:
        response["id"] = data["id"]
    outstanding = next(p for p in build_schedule(bond) if p.end > settlement).outstanding
    accrued = accrued_interest(bond, settlement, curve) * 100.0 / outstanding
    response["accrued_interest"] = accrued

    clean = None
    if "price" in data:
        require_finite("price", data["price"], 1e-6, 1e5)
        clean = float(data["price"])
    elif "yield" in data:
        require_finite("yield", data["yield"], -0.5, 10.0)
        clean = price_from_yield(flow_set(bond, settlement, curve), data["yield"])

    if curve is not None:
        response["curve_id"] = curve.curve_id
        model_dirty = dirty_value(bond, settlement, curve, spread, volatility, steps)
        model_clean = model_dirty * 100.0 / outstanding - accrued
        response["model"] = {"clean_price": model_clean, "dirty_price": model_clean + accrued}
        # With a market price, curve risk is taken at the spread that matches it.
        risk_spread = spread
        if clean is None:
            clean = model_clean
        else:
            name = "oas" if bond.calls or bond.puts else "z_spread"
            risk_spread = implied_spread(bond, settlement, curve, clean, volatility, steps)
            response[name] = risk_spread
        response["curve_risk"] = curve_risk(
            bond, settlement, curve, risk_spread, volatility, steps, key_rates
        )
    if clean is None:
        raise PricingError("need 'price', 'yield' or 'curve'")

    response["clean_price"] = clean
    response["dirty_price"] = clean + accrued
    response["yields"] = workout_yields(bond, settlement, clean, curve)
    flows = flow_set(bond, settlement, curve)
    ytm = yield_from_price(flows, clean)
    response["risk"] = risk_measures(flows, ytm)

    if data.get("demand") is not None:
        demand = _object(data["demand"], "demand", {"observations", "half_spread_floor", "max_markup"})
        model = fit_demand([(p, q) for p, q in _pairs(demand.get("observations"), "observations")])
        options = {k: v for k, v in demand.items() if k != "observations"}
        response["quote"] = quote(clean, model, **options)

    if data.get("cashflows"):
        response["cashflows"] = [
            {"accrual_start": p.start.isoformat(), "accrual_end": p.end.isoformat(),
             "pay_date": p.pay_date.isoformat(), "coupon": c, "principal": r}
            for p, c, r in future_flows(bond, settlement, curve)
        ]
    return response
