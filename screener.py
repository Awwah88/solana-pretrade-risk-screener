#!/usr/bin/env python3
"""Solana Pre-Trade Risk Screener.

Before you buy a Solana token, answer three execution questions:
  1. How deep is the deepest pool, really?
  2. What price impact will my size cause, and what is the max
     sensible position at 1% / 2% / 5% impact caps?
  3. Are there red flags that make any size a bad idea?

Every figure cites the CoinGecko endpoint it came from. Missing data
is shown as "no data", never invented. Each run appends a decision
log entry (JSONL) so a trader can audit past sizing decisions.

Usage:
  python3 screener.py JUP --size 1000 --demo
  python3 screener.py <mint-address> --size 5000
  COINGECKO_API_KEY=... COINGECKO_PLAN=analyst python3 screener.py JUP --size 1000

Market data by CoinGecko.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import sizing
from cg_client import CoinGeckoClient, CoinGeckoError, FixtureClient, demo_key_for

EP_TOKEN = "GET /onchain/networks/solana/tokens/{address}?include=top_pools"
EP_INFO = "GET /onchain/networks/solana/tokens/{address}/info"
EP_POOLS = "GET /onchain/networks/solana/tokens/{address}/pools"
EP_SEARCH = "GET /onchain/search/pools?query={ticker}&network=solana"


def fnum(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def money(value):
    if value is None:
        return "no data"
    if abs(value) >= 1_000_000_000:
        return f"${value / 1_000_000_000:,.2f}B"
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:,.2f}M"
    if abs(value) >= 1_000:
        return f"${value / 1_000:,.1f}K"
    return f"${value:,.2f}"


def pct(value, digits=2):
    return "no data" if value is None else f"{value * 100:.{digits}f}%"


def resolve_mint(client, query):
    """Ticker -> mint via pool search; a mint address passes through."""
    if len(query) >= 32 and query.isalnum():
        return query, None
    if isinstance(client, FixtureClient):
        addr = client.token("")["data"]["attributes"]["address"]
        return addr, EP_SEARCH
    data = client.search_pools(query)
    pools = data.get("data") or []
    if not pools:
        raise CoinGeckoError(f"no Solana pools found for '{query}'")
    # Deepest pool whose base token symbol matches the ticker wins.
    best, best_reserve = None, -1.0
    for pool in pools:
        name = pool["attributes"].get("name", "")
        base_symbol = name.split("/")[0].strip().lower()
        reserve = fnum(pool["attributes"].get("reserve_in_usd")) or 0.0
        if base_symbol == query.lower() and reserve > best_reserve:
            best, best_reserve = pool, reserve
    pool = best or pools[0]
    rel = pool["relationships"]["base_token"]["data"]["id"]
    return rel.split("_", 1)[1], EP_SEARCH


def parse_pool(raw):
    a = raw["attributes"]
    return {
        "id": raw["id"].split("_", 1)[-1],
        "name": a.get("name"),
        "dex": raw["relationships"]["dex"]["data"]["id"],
        "reserve_in_usd": fnum(a.get("reserve_in_usd")),
        "base_price_usd": fnum(a.get("base_token_price_usd")),
        "volume_h24_usd": fnum((a.get("volume_usd") or {}).get("h24")),
        "pool_created_at": a.get("pool_created_at"),
        "price_change_h24": fnum((a.get("price_change_percentage") or {}).get("h24")),
    }


def build_plan(client, query, size_usd, fee_bps=sizing.DEFAULT_FEE_BPS):
    mint, search_ep = resolve_mint(client, query)
    token_raw = client.token(mint)["data"]["attributes"]
    info_raw = client.token_info(mint)["data"]["attributes"]
    pools = [parse_pool(p) for p in client.token_pools(mint).get("data") or []]
    if not pools:
        raise CoinGeckoError("no pools returned for this token")
    pools.sort(key=lambda p: p["reserve_in_usd"] or 0, reverse=True)
    deepest = pools[0]
    quote_reserve = sizing.quote_reserve_usd(deepest)
    flags = sizing.red_flags(token_raw, info_raw, deepest)
    decision, reasons = sizing.verdict(size_usd, quote_reserve, flags, fee_bps)
    holders = info_raw.get("holders") or {}
    dist = holders.get("distribution_percentage") or {}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": client.mode,
        "query": query,
        "size_usd": size_usd,
        "token": {
            "name": token_raw.get("name"),
            "symbol": token_raw.get("symbol"),
            "mint": mint,
            "price_usd": fnum(token_raw.get("price_usd")),
            "fdv_usd": fnum(token_raw.get("fdv_usd")),
            "total_reserve_usd": fnum(token_raw.get("total_reserve_in_usd")),
            "holders": holders.get("count"),
            "top10_pct": fnum(dist.get("top_10")),
            "gt_score": fnum(info_raw.get("gt_score")),
            "mint_authority": info_raw.get("mint_authority"),
            "freeze_authority": info_raw.get("freeze_authority"),
            "is_honeypot": info_raw.get("is_honeypot"),
        },
        "deepest_pool": deepest,
        "pool_count": len(pools),
        "quote_reserve_usd": quote_reserve,
        "fee_bps_assumed": fee_bps,
        "impact_at_size": _impact_block(size_usd, quote_reserve, fee_bps,
                                        fnum(token_raw.get("price_usd"))),
        "max_size_at_caps": {
            f"{c * 100:g}%": sizing.max_size_at_cap(c, quote_reserve, fee_bps)
            for c in sizing.IMPACT_CAPS
        },
        "depth_table": sizing.depth_table(quote_reserve, fee_bps),
        "flags": flags,
        "verdict": decision,
        "reasons": reasons,
        "sources": [s for s in (search_ep, EP_TOKEN, EP_INFO, EP_POOLS) if s],
    }


def _impact_block(size_usd, quote_reserve, fee_bps, mid_price):
    avg = sizing.avg_impact(size_usd, quote_reserve, fee_bps)
    rt_cost, rt_frac = sizing.round_trip_cost(size_usd, quote_reserve, fee_bps)
    return {
        "avg": avg,
        "avg_bps": None if avg is None else avg * 10_000,
        "marginal": sizing.marginal_impact(size_usd, quote_reserve),
        "cost_usd": sizing.impact_cost_usd(size_usd, avg),
        "mid_price_usd": mid_price,
        "avg_exec_price_usd": None if (avg is None or not mid_price)
                              else mid_price * (1.0 + avg),
        "round_trip_cost_usd": rt_cost,
        "round_trip_cost_frac": rt_frac,
    }


def render(plan):
    t, p = plan["token"], plan["deepest_pool"]
    age = sizing.pool_age_days(p["pool_created_at"])
    lines = []
    add = lines.append
    add(f"PRE-TRADE PLAN — {t['symbol']} ({t['name']})  ·  intended buy {money(plan['size_usd'])}")
    add(f"mint {t['mint']}")
    add(f"mode: {plan['mode']}  ·  generated {plan['generated_at']}")
    add("")
    add("TOKEN")
    add(f"  price            ${t['price_usd']:,.6g}" if t["price_usd"] else "  price            no data")
    add(f"  FDV              {money(t['fdv_usd'])}")
    add(f"  total reserve    {money(t['total_reserve_usd'])} across pools   [{EP_TOKEN}]")
    add(f"  holders          {t['holders'] if t['holders'] is not None else 'no data'}"
        f"   top-10 {t['top10_pct']:.1f}%" if t["top10_pct"] is not None else
        f"  holders          {t['holders'] if t['holders'] is not None else 'no data'}   top-10 no data")
    add(f"  GT score         {t['gt_score']:.0f}/100   [{EP_INFO}]" if t["gt_score"] is not None
        else f"  GT score         no data   [{EP_INFO}]")
    add("")
    add(f"DEEPEST POOL ({plan['pool_count']} pools scanned)   [{EP_POOLS}]")
    add(f"  {p['name']} on {p['dex']}  ·  pool {p['id']}")
    add(f"  reserve          {money(p['reserve_in_usd'])}  (quote side est. {money(plan['quote_reserve_usd'])})")
    add(f"  24h volume       {money(p['volume_h24_usd'])}")
    add(f"  pool age         {age:,.0f} days" if age is not None and age >= 1 else
        f"  pool age         {age * 24:.1f} hours" if age is not None else "  pool age         no data")
    add("")
    imp = plan["impact_at_size"]
    add("PRICE IMPACT AT YOUR SIZE (constant-product estimate, LP fee included)")
    add(f"  assumed LP fee {plan['fee_bps_assumed']} bps (pool fee tier not exposed by the API;")
    add("  override with --fee-bps). avg impact = (1 + (size/quote_reserve)(1-fee))/(1-fee) - 1")
    add("  this is your average execution price vs mid, not the final pool price.")
    add(f"  buy {money(plan['size_usd'])}:  avg impact {pct(imp['avg'])} ({imp['avg_bps']:,.0f} bps)"
        f"  ·  cost vs mid {money(imp['cost_usd'])}"
        if imp["avg_bps"] is not None else "  buy: impact no data")
    if imp["mid_price_usd"] and imp["avg_exec_price_usd"]:
        add(f"  mid price ${imp['mid_price_usd']:,.6g}  ->  avg execution price ${imp['avg_exec_price_usd']:,.6g}")
    add(f"  marginal (end-of-trade pool price) {pct(imp['marginal'])}")
    add(f"  round-trip buy+sell-back cost: {money(imp['round_trip_cost_usd'])}"
        f" ({pct(imp['round_trip_cost_frac'])}) — what exiting immediately would cost")
    add("")
    add("MAX BUY BY IMPACT CAP (fee included; verdict uses the 2% cap)")
    for cap, size in plan["max_size_at_caps"].items():
        note = "  <- go/no-go line" if cap == "2%" else ""
        add(f"  {cap} avg impact cap  ->  max {money(size)}{note}")
    add("")
    add("LIQUIDITY DEPTH TABLE (computed per size — impact is non-linear)")
    add("  buy size   avg impact    bps    cost vs mid   round-trip cost")
    for row in plan["depth_table"]:
        bps = "no data" if row["avg_impact_bps"] is None else f"{row['avg_impact_bps']:,.0f}"
        add(f"  {money(row['size_usd']):>9}  {pct(row['avg_impact']):>9}  {bps:>7}  "
            f"{money(row['impact_cost_usd']):>11}  {money(row['round_trip_cost_usd']):>13}")
    add("")
    add("EXIT BLOCKERS — CAN I SELL THIS BACK?")
    if plan["flags"]:
        for flag in plan["flags"]:
            add(f"  [{flag['level']}] {flag['text']}   [{flag['source']}]")
    else:
        add("  none triggered")
    add("")
    add(f"VERDICT: {plan['verdict']}")
    for reason in plan["reasons"]:
        add(f"  - {reason}")
    add("")
    add("ASSUMPTIONS")
    add("  - Deepest-pool routing: assumes the whole order fills in the deepest pool;")
    add("    aggregator split-routing could do better, never assumed here.")
    add("  - Pool TVL is not usable depth: sizing uses the quote-side reserve")
    add("    (reserve_in_usd / 2), not total TVL.")
    add("  - Round-trip cost assumes an unchanged pool and no other traders;")
    add("    in a thin pool your own buy moves the price you sell back into.")
    add("  - Constant-product math: concentrated-liquidity pools (Orca Whirlpools,")
    add("    Meteora DLMM) can be deeper or shallower than this near current price.")
    add("Sources: " + "; ".join(plan["sources"]))
    add("Market data by CoinGecko. Estimates only — not financial advice.")
    return "\n".join(lines)


def append_log(plan, log_path):
    entry = {
        "ts": plan["generated_at"],
        "query": plan["query"],
        "mint": plan["token"]["mint"],
        "symbol": plan["token"]["symbol"],
        "size_usd": plan["size_usd"],
        "deepest_pool": plan["deepest_pool"]["id"],
        "pool_reserve_usd": plan["deepest_pool"]["reserve_in_usd"],
        "avg_impact": plan["impact_at_size"]["avg"],
        "max_size_2pct_usd": plan["max_size_at_caps"].get("2%"),
        "flags": [f"{f['level']}: {f['text']}" for f in plan["flags"]],
        "verdict": plan["verdict"],
        "mode": plan["mode"],
    }
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    return entry


def main(argv=None):
    ap = argparse.ArgumentParser(description="Solana Pre-Trade Risk Screener")
    ap.add_argument("token", help="ticker (e.g. JUP) or Solana mint address")
    ap.add_argument("--size", type=float, required=True,
                    help="intended buy size in USD")
    ap.add_argument("--demo", action="store_true",
                    help="use saved sample responses (JUP or clark), no API key")
    ap.add_argument("--json", action="store_true", help="print plan as JSON")
    ap.add_argument("--log", default="decision-log.jsonl",
                    help="decision log path (default decision-log.jsonl)")
    ap.add_argument("--no-log", action="store_true", help="do not append to decision log")
    ap.add_argument("--fee-bps", type=float, default=sizing.DEFAULT_FEE_BPS,
                    help="assumed LP fee in bps (default 25)")
    args = ap.parse_args(argv)
    if args.size <= 0:
        ap.error("--size must be positive")

    if args.demo:
        key = demo_key_for(args.token)
        if key is None:
            print("demo mode has saved responses for: JUP, clark", file=sys.stderr)
            return 2
        client = FixtureClient(key)
    else:
        client = CoinGeckoClient()

    try:
        plan = build_plan(client, args.token, args.size, args.fee_bps)
    except CoinGeckoError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(plan, indent=2))
    else:
        print(render(plan))
    if not args.no_log:
        append_log(plan, Path(args.log))
        print(f"\ndecision logged to {args.log}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
