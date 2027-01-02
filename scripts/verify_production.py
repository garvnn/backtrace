"""
After a deploy: is production working, and is every record from before still there?

    python -m scripts.reconcile_history export     # before the deploy
    python -m scripts.verify_production            # after it, and again after the next run

Read-only: GET requests to the public API, compared with the newest export. Exits 1 if
a check fails.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request

from scripts.reconcile_history import DEFAULT_API, fetch_execution_logs, latest_export, load_export
from scripts.rehearse_deploy import changed_values


def read(url):
    """(status, body). An error status is an answer here, not a failure."""
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        sys.exit(f"Not an https address: {url}")
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.load(error)
        except ValueError:
            return error.code, None


def verify(api, export):
    """[(passed, text)]"""
    _, before = load_export(export)
    results = []

    def check(passed, text):
        results.append((bool(passed), text))

    _, schema = read(f"{api}/openapi.json")
    methods = {m for path in (schema or {}).get("paths", {}).values() for m in path}
    check(methods == {"get"}, f"every route is read-only ({', '.join(sorted(methods)) or 'none found'})")

    started_by = (read(f"{api}/")[1] or {}).get("started_by")
    check(started_by == "start.sh", "the host runs start.sh, which restarts the scheduler and keeps the broker keys "
          "from the API" + ("" if started_by else ". Its start command has to be changed: docs/deployment.md"))

    status, health = read(f"{api}/health")
    check(status == 200 and health and health["status"] == "ok", f"/health answers {status}, "
          + ("; ".join(f"{c['name']} {c['status']}: {c['detail']}" for c in health["checks"])
             if health and "checks" in health else "no report"))

    for path in ("/account", "/divergence", "/orders", "/reconciliation", "/runs"):
        status, _ = read(f"{api}{path}")
        check(status == 200, f"{path} answers {status}")

    trades = read(f"{api}/trades")[1]["trades"]
    after = {"trades": trades, "portfolio_snapshots": read(f"{api}/portfolio-history")[1]["history"],
             "execution_logs": fetch_execution_logs(api, trades)}
    was = {"trades": before["railway_trades.json"], "portfolio_snapshots": before["railway_snapshots.json"],
           "execution_logs": before["railway_execution_logs.json"]}
    settled, changed = changed_values(was, after)
    check(not changed, f"every value recorded before is still there unchanged, across "
          f"{', '.join(f'{len(rows)} {name}' for name, rows in was.items())}"
          + (f". Changed: {changed[:5]}" if changed else ""))
    open_orders = [t["id"] for t in trades if t["filled_avg_price"] is None]
    results.append((None, f"{settled} orders settled and {len(trades) - len(was['trades'])} trades added since the "
                          f"export; {len(open_orders)} have no fill price yet"))
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api-url", default=DEFAULT_API)
    p.add_argument("--export", default=latest_export())
    args = p.parse_args()
    if not args.export:
        sys.exit("No export to compare with. Run: python -m scripts.reconcile_history export")
    results = verify(args.api_url.rstrip("/"), args.export)
    for passed, text in results:
        print(f"  [{'info' if passed is None else 'ok' if passed else 'FAILED'}] {text}")
    sys.exit(any(passed is False for passed, _ in results))


if __name__ == "__main__":
    main()
