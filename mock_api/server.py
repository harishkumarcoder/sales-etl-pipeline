"""A tiny stand-in for an upstream sales/catalog REST API (stdlib only).

Endpoints
    GET /health
    GET /api/v1/products?page=1&page_size=50   -> paginated product catalog
    GET /api/v1/exchange-rates?base=USD        -> FX rates (units of currency per 1 base)

Env vars
    HOST, PORT                 bind address (default 127.0.0.1:8000)
    MOCK_API_KEY               if set, requests must send header `X-API-Key`
    MOCK_API_FAILURE_RATE      0..1, fraction of requests answered with 503 (to exercise retries)
"""

from __future__ import annotations

import json
import os
import random
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PRODUCTS_FILE = Path(__file__).parent / "data" / "products.json"
FAILURE_RATE = float(os.getenv("MOCK_API_FAILURE_RATE", "0"))
API_KEY = os.getenv("MOCK_API_KEY") or None

# Units of currency per 1 USD.
USD_RATES = {"USD": 1.0, "EUR": 0.92, "GBP": 0.79, "INR": 83.2, "JPY": 151.4}


def load_products() -> list[dict]:
    # Re-read on every request so regenerating sample data needs no restart.
    if not PRODUCTS_FILE.exists():
        return []
    return json.loads(PRODUCTS_FILE.read_text(encoding="utf-8"))


class Handler(BaseHTTPRequestHandler):
    server_version = "MockSalesAPI/1.0"

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        query = parse_qs(url.query)

        if url.path == "/health":
            return self._send(200, {"status": "ok"})

        if API_KEY and self.headers.get("X-API-Key") != API_KEY:
            return self._send(401, {"error": "invalid or missing API key"})

        if FAILURE_RATE and random.random() < FAILURE_RATE:  # failure injection, not crypto  # nosec B311
            return self._send(503, {"error": "service temporarily unavailable"})

        if url.path == "/api/v1/products":
            try:
                page = max(1, int(query.get("page", ["1"])[0]))
                page_size = min(100, max(1, int(query.get("page_size", ["50"])[0])))
            except ValueError:
                return self._send(400, {"error": "page and page_size must be integers"})
            products = load_products()
            total_pages = max(1, -(-len(products) // page_size))
            start = (page - 1) * page_size
            return self._send(
                200,
                {
                    "data": products[start : start + page_size],
                    "page": page,
                    "page_size": page_size,
                    "total_pages": total_pages,
                    "total_items": len(products),
                },
            )

        if url.path == "/api/v1/exchange-rates":
            base = query.get("base", ["USD"])[0].upper()
            if base not in USD_RATES:
                return self._send(400, {"error": f"unsupported base currency {base}"})
            rates = {cur: round(rate / USD_RATES[base], 6) for cur, rate in USD_RATES.items()}
            return self._send(200, {"base": base, "date": date.today().isoformat(), "rates": rates})

        return self._send(404, {"error": "not found"})

    def log_message(self, fmt: str, *args) -> None:
        print(f"[mock-api] {self.address_string()} {fmt % args}", flush=True)


def main() -> None:
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print(f"[mock-api] serving on http://{host}:{port} (failure_rate={FAILURE_RATE})", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
