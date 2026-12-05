"""Command line: python -m bondengine {price|serve|demo}."""

from __future__ import annotations

import argparse
import json
import sys

from .service import handle_json, price_lines, serve


def demo(path: str) -> int:
    with open(path, encoding="utf-8") as fh:
        requests = json.load(fh)
    failures = 0
    print(f"{'case':<34}{'clean':>10}{'accrued':>9}{'YTM %':>8}{'YTW %':>8}{'effDur':>8}")
    for request in requests:
        status, body = handle_json(json.dumps(request))
        out = json.loads(body)
        name = request.get("id", "?")
        if status != 200:
            expected = name.startswith("reject")
            failures += not expected
            print(f"{name:<34}  rejected: {out['error']}")
            continue
        failures += name.startswith("reject")
        duration = out.get("curve_risk", {}).get("effective_duration", out["risk"]["modified_duration"])
        print(
            f"{name:<34}{out['clean_price']:>10.4f}{out['accrued_interest']:>9.4f}"
            f"{100 * out['yields']['ytm']:>8.3f}{100 * out['yields']['ytw']:>8.3f}{duration:>8.3f}"
        )
        for key in ("z_spread", "oas"):
            if key in out:
                print(f"{'':<4}{key} = {1e4 * out[key]:.2f} bp")
        if "quote" in out:
            q = out["quote"]
            print(f"    quote {q['bid']:.4f} / {q['ask']:.4f}  elasticity {q['elasticity_at_ask']:.1f}")
    print(f"unexpected outcomes: {failures}")
    return 1 if failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bondengine")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("price", help="price JSON-lines requests from a file or stdin")
    p.add_argument("file", nargs="?", default="-")
    p.add_argument("--workers", type=int, default=1)
    s = sub.add_parser("serve", help="HTTP service: POST /price, GET /health")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    d = sub.add_parser("demo", help="price the sample portfolio")
    d.add_argument("file", nargs="?", default="sample_data/portfolio.json")
    args = parser.parse_args(argv)

    if args.command == "serve":
        serve(args.host, args.port)
        return 0
    if args.command == "demo":
        return demo(args.file)
    source = sys.stdin if args.file == "-" else open(args.file, encoding="utf-8")
    with source:
        lines = [x for x in source if x.strip()]
    for line in price_lines(lines, args.workers):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
