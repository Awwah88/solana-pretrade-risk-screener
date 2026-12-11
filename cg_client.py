"""CoinGecko API client for the Solana Pre-Trade Risk Screener.

Live mode:
  - Analyst / paid plans: https://pro-api.coingecko.com/api/v3
    with header ``x-cg-pro-api-key``
  - Demo plan:            https://api.coingecko.com/api/v3
    with header ``x-cg-demo-api-key``

Key comes from COINGECKO_API_KEY env, never printed or written to disk.

Demo mode (FixtureClient) serves saved sample responses from ./fixtures
captured 2026-12-11 from the GeckoTerminal public API (CoinGecko's
onchain data layer, same schema as the CoinGecko onchain endpoints).
See fixtures/CAPTURED.md.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

NETWORK = "solana"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Demo fixtures keyed by the token they describe.
DEMO_TOKENS = {
    "jup": "jup",
    "jupyiwryjfskupiha7hkeR8vutaefosybkedznsdvcn".lower(): "jup",
    "clark": "thin",
    "asf7fczvhd5rsdci3dzqsnnhrlxuxi2mzeWrgY9vpump".lower(): "thin",
}


class CoinGeckoError(RuntimeError):
    pass


class CoinGeckoClient:
    """Live client for the CoinGecko onchain endpoints."""

    def __init__(self, api_key=None, plan=None):
        self.api_key = api_key if api_key is not None else os.environ.get("COINGECKO_API_KEY", "")
        self.plan = (plan or os.environ.get("COINGECKO_PLAN", "analyst")).lower()
        if self.plan in ("analyst", "lite", "pro", "enterprise"):
            self.base_url = "https://pro-api.coingecko.com/api/v3"
            self._header = "x-cg-pro-api-key"
        else:
            self.base_url = "https://api.coingecko.com/api/v3"
            self._header = "x-cg-demo-api-key"
        self.mode = f"live ({self.plan} plan)"

    def _get(self, path, params=None):
        if not self.api_key:
            raise CoinGeckoError(
                "COINGECKO_API_KEY is not set. Export it, or run with --demo "
                "to use the saved sample responses.")
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", self._header: self.api_key})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            raise CoinGeckoError(f"CoinGecko API HTTP {e.code} for {path}") from e
        except urllib.error.URLError as e:
            raise CoinGeckoError(f"CoinGecko API unreachable: {e.reason}") from e

    def search_pools(self, query):
        return self._get("/onchain/search/pools",
                         {"query": query, "network": NETWORK, "page": 1})

    def token(self, mint):
        return self._get(f"/onchain/networks/{NETWORK}/tokens/{mint}",
                         {"include": "top_pools"})

    def token_info(self, mint):
        return self._get(f"/onchain/networks/{NETWORK}/tokens/{mint}/info")

    def token_pools(self, mint):
        return self._get(f"/onchain/networks/{NETWORK}/tokens/{mint}/pools",
                         {"page": 1})


class FixtureClient:
    """Demo client serving the saved sample responses in ./fixtures."""

    mode = "demo (saved sample responses, 2026-12-11)"

    def __init__(self, token_key):
        self.key = token_key

    def _load(self, name):
        path = FIXTURES / name
        if not path.exists():
            raise CoinGeckoError(f"demo fixture missing: {name}")
        return json.loads(path.read_text())

    def search_pools(self, query):
        return self._load("search_jup.json")

    def token(self, mint):
        return self._load(f"{self.key}_token.json")

    def token_info(self, mint):
        return self._load(f"{self.key}_info.json")

    def token_pools(self, mint):
        return self._load(f"{self.key}_pools.json")


def demo_key_for(query):
    return DEMO_TOKENS.get(query.strip().lower())
