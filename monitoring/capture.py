"""Capture health, revision and selected Prometheus values via loopback."""

import argparse
import json
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

QUERIES = {
    "node": 'up{job="node"}',
    "reporting": 'count(campus_ready{job="campus"})',
    "ready": 'sum(campus_ready{job="campus"})',
    "scrape": 'sum(up{job="campus"})',
    "rooms": 'max(campus_rooms{job="campus"})',
    "errors_per_second": 'sum(rate(campus_http_requests_total{status="5xx"}[5m]))',
    "database_alert": 'ALERTS{alertname="CampusDatabaseUnavailable",alertstate="firing"}',
}


def get(opener, port, path):
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
            status = response.status
            headers = response.headers
            content = json.loads(response.read())
    except HTTPError as error:
        return {"status": error.code, "request_id": error.headers.get("X-Request-ID")}
    except (URLError, TimeoutError, ValueError):
        return {"status": "unavailable"}
    if path.startswith("/api/v1/query"):
        value = [item["value"][1] for item in content["data"]["result"]]
    else:
        value = content
    return {"status": status, "request_id": headers.get("X-Request-ID"), "value": value}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-port", type=int, default=18080)
    parser.add_argument("--prometheus-port", type=int, default=19090)
    args = parser.parse_args()
    opener = build_opener(ProxyHandler({}))
    result = {
        "time": datetime.now(timezone.utc).isoformat(),
        "health": get(opener, args.app_port, "/health"),
        "version": get(opener, args.app_port, "/version"),
        "metrics": {
            name: get(opener, args.prometheus_port, "/api/v1/query?" + urlencode({"query": query}))
            for name, query in QUERIES.items()
        },
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
