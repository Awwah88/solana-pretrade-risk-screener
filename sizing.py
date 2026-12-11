"""Position-sizing math and execution-risk checks.

Price impact uses the constant-product approximation (x * y = k) that
underlies most Solana AMM pools (Raydium, Orca, Meteora, PumpSwap):

  Rq   = quote-side reserve in USD, estimated as reserve_in_usd / 2
         (a balanced pool holds roughly half its USD value per side)
  S    = intended buy size in USD (quote in)
  average execution price vs spot  = 1 + S / Rq
      -> average price impact      = S / Rq
  end-of-trade spot price vs spot  = (1 + S / Rq)^2
      -> marginal price impact     = (1 + S / Rq)^2 - 1
  max size at an average-impact cap c:  S_max = c * Rq

Concentrated-liquidity pools (Orca Whirlpools, Meteora DLMM) can be
deeper or shallower than this approximation near the current price;
the screener labels every impact figure as an estimate and shows the
formula so a trader can sanity-check it.
"""
from __future__ import annotations

from datetime import datetime, timezone

IMPACT_CAPS = (0.005, 0.01, 0.02, 0.05)
DEFAULT_FEE_BPS = 25  # assumed LP fee; actual tier varies by pool
DEPTH_SIZES_USD = (100, 500, 1_000, 5_000, 10_000, 50_000)


def quote_reserve_usd(pool):
    """Estimated quote-side reserve: half of total pool reserve USD."""
    reserve = pool.get("reserve_in_usd")
    if reserve is None:
        return None
    return reserve / 2.0


def avg_impact(size_usd, quote_reserve, fee_bps=0):
    """Average execution price vs mid, LP fee included.

    With fee fraction f taken from the input, tokens out shrink by
    (1 - f), so avg price / mid = (1 + (S/Rq)(1 - f)) / (1 - f).
    This is the average price you actually pay, not the final pool
    price after your trade (that is marginal_impact)."""
    if not quote_reserve:
        return None
    f = fee_bps / 10_000.0
    a = size_usd / quote_reserve
    return (1.0 + a * (1.0 - f)) / (1.0 - f) - 1.0


def marginal_impact(size_usd, quote_reserve):
    """End-of-trade pool price vs mid (before fee): (1 + S/Rq)^2 - 1."""
    if not quote_reserve:
        return None
    a = size_usd / quote_reserve
    return (1.0 + a) ** 2 - 1.0


def max_size_at_cap(cap, quote_reserve, fee_bps=0):
    """Largest buy whose fee-inclusive average impact stays at cap.

    Inverts avg_impact: a = ((1 + cap)(1 - f) - 1) / (1 - f).
    If the cap is below the fee itself, no positive size qualifies."""
    if quote_reserve is None:
        return None
    f = fee_bps / 10_000.0
    a = ((1.0 + cap) * (1.0 - f) - 1.0) / (1.0 - f)
    return max(0.0, a) * quote_reserve


def impact_cost_usd(size_usd, avg_impact_value):
    """USD value given up vs mid price: S - S/(1+impact)."""
    if avg_impact_value is None:
        return None
    return size_usd - size_usd / (1.0 + avg_impact_value)


def round_trip_cost(size_usd, quote_reserve, fee_bps=DEFAULT_FEE_BPS):
    """Simulate buy then immediate sell-back into the same pool.

    Constant-product pool, quote reserve Rq (USD), base reserve set so
    mid price = 1 unit for the simulation (scale-free). LP fee is
    taken from the input on both legs and retained by the pool.
    Returns (cost_usd, cost_fraction) or (None, None)."""
    if not quote_reserve or size_usd <= 0:
        return None, None
    f = fee_bps / 10_000.0
    x = y = float(quote_reserve)  # base (USD-valued at mid), quote
    dy_eff = size_usd * (1.0 - f)
    dx = x * dy_eff / (y + dy_eff)
    x1, y1 = x - dx, y + size_usd
    dx_eff = dx * (1.0 - f)
    dy_out = y1 * dx_eff / (x1 + dx_eff)
    cost = size_usd - dy_out
    return cost, cost / size_usd


def depth_table(quote_reserve, fee_bps=DEFAULT_FEE_BPS):
    # Impact is non-linear: computed per size, never extrapolated.
    rows = []
    for size in DEPTH_SIZES_USD:
        impact = avg_impact(size, quote_reserve, fee_bps)
        rt_cost, rt_frac = round_trip_cost(size, quote_reserve, fee_bps)
        rows.append({
            "size_usd": size,
            "avg_impact": impact,
            "avg_impact_bps": None if impact is None else impact * 10_000,
            "impact_cost_usd": impact_cost_usd(size, impact),
            "marginal_impact": marginal_impact(size, quote_reserve),
            "round_trip_cost_usd": rt_cost,
            "round_trip_cost_frac": rt_frac,
        })
    return rows


def pool_age_days(created_at, now=None):
    if not created_at:
        return None
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0.0, (now - created).total_seconds() / 86400.0)


def red_flags(token, info, pool):
    """Exit/execution blockers: can I sell this back? Each cites its endpoint."""
    flags = []

    def add(level, text, source):
        flags.append({"level": level, "text": text, "source": source})

    info_src = "/onchain/networks/solana/tokens/{address}/info"
    pool_src = "/onchain/networks/solana/tokens/{address}/pools"

    honeypot = (info or {}).get("is_honeypot")
    if honeypot is True:
        add("critical", "honeypot flag is set — you may not be able to sell back at all", info_src)
    elif honeypot in (None, "unknown"):
        add("info", "honeypot status: no data", info_src)

    for field, label in (("mint_authority", "mint authority"),
                         ("freeze_authority", "freeze authority")):
        value = (info or {}).get(field)
        if value not in (None, "no", ""):
            add("warn", f"{label} still active ({value}) — supply/freeze can change under your position", info_src)

    holders = (info or {}).get("holders") or {}
    count = holders.get("count")
    dist = holders.get("distribution_percentage") or {}
    top10 = _f(dist.get("top_10"))
    if top10 is not None and top10 >= 90:
        add("critical", f"top-10 holders control {top10:.1f}% of supply", info_src)
    elif top10 is not None and top10 >= 70:
        add("warn", f"top-10 holders control {top10:.1f}% of supply", info_src)
    if count is not None and count < 100:
        add("warn", f"only {count} holders — exit liquidity is fragile", info_src)

    age = pool_age_days(pool.get("pool_created_at"))
    if age is not None and age < 1:
        add("warn", f"deepest pool is {age * 24:.1f} hours old", pool_src)
    elif age is not None and age < 7:
        add("info", f"deepest pool is {age:.1f} days old", pool_src)

    reserve = pool.get("reserve_in_usd")
    vol = pool.get("volume_h24_usd")
    if reserve and vol is not None:
        churn = vol / reserve
        if churn > 5:
            add("warn", f"24h volume is {churn:.1f}x pool reserve — churn/wash-trade risk", pool_src)
        elif churn < 0.01:
            add("warn", f"24h volume is only {churn:.3f}x pool reserve — near-zero trading activity", pool_src)

    gt = (info or {}).get("gt_score")
    if gt is not None and gt < 50:
        add("warn", f"GT score {gt:.0f}/100", info_src)

    return flags


def verdict(size_usd, quote_reserve, flags, fee_bps=DEFAULT_FEE_BPS):
    """PROCEED / REDUCE SIZE / AVOID with the reasons that decided it."""
    reasons = []
    impact = avg_impact(size_usd, quote_reserve, fee_bps)
    critical = [f for f in flags if f["level"] == "critical"]
    warns = [f for f in flags if f["level"] == "warn"]

    if critical:
        reasons += [f["text"] for f in critical]
        return "AVOID", reasons
    if impact is None:
        return "AVOID", ["pool reserve: no data — cannot size the trade safely"]
    if impact > 0.10:
        reasons.append(
            f"estimated average price impact {impact:.1%} at ${size_usd:,.0f} "
            "exceeds the 10% hard cap")
        return "AVOID", reasons
    if impact > 0.02:
        reasons.append(
            f"estimated average price impact {impact:.1%} at ${size_usd:,.0f} "
            "is above the 2% cap — cut to the 2% max size or below")
        return "REDUCE SIZE", reasons
    if len(warns) >= 2:
        reasons += [f["text"] for f in warns]
        return "REDUCE SIZE", reasons
    reasons.append(
        f"estimated average price impact {impact:.2%} at ${size_usd:,.0f} "
        "is within the 2% cap (0.5%/1% caps are stricter comfort levels)")
    if warns:
        reasons.append("one caution flag: " + warns[0]["text"])
    return "PROCEED", reasons


def _f(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
