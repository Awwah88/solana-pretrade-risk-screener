# Solana Pre-Trade Risk Screener

**Size the trade before the pool sizes you.** Give the screener a Solana
token and your intended buy size in USD; it returns a trade plan:
deepest pool and its real depth, estimated price impact at your size,
the maximum buy at 0.5% / 1% / 2% / 5% impact caps, a liquidity
depth table, red-flag checks, and a verdict — **PROCEED / REDUCE SIZE /
AVOID** — with the reasons. Every run is appended to a decision log
(JSONL) so sizing decisions can be audited later.

Built for the CoinGecko Long Tail Hackathon (Trading & Financial
Markets track) on Superteam Earn. Market data by CoinGecko.

## Quick start

Zero dependencies — Python 3.10+ standard library only.

```bash
# Demo mode: saved real sample responses, no API key needed
python3 screener.py JUP --size 1000 --demo
python3 screener.py clark --size 500 --demo

# Live mode
cp .env.example .env   # fill in your key, then export it
export COINGECKO_API_KEY=CG-your-key-here
export COINGECKO_PLAN=analyst
python3 screener.py JUP --size 1000
python3 screener.py <mint-address> --size 5000 --json
```

Options: `--json` (machine-readable plan), `--log PATH` (decision log,
default `decision-log.jsonl`), `--no-log`.

Tests (demo mode, no key): `python3 tests/test_screener.py` — 19 tests.

## What the plan contains

- **Deepest pool** — DEX, reserve USD, 24h volume, pool age.
- **Price impact at your size** — in % and bps, with USD cost vs mid
  and mid vs average execution price. Constant-product estimate, LP
  fee included (assumed 25 bps, `--fee-bps` to override; the pool fee
  tier is not exposed by the API), formula printed:
  `avg impact = (1 + (size/quote_reserve)(1-fee))/(1-fee) - 1`. That
  is the average price you pay, not the final pool price (shown
  separately as marginal impact). `quote_reserve ≈ reserve_in_usd / 2`
  — pool TVL is not usable depth, so sizing uses the quote-side
  reserve. Deepest-pool routing is assumed; aggregator split-routing
  could do better and is never assumed. Concentrated-liquidity pools
  (Orca Whirlpools, Meteora DLMM) can be deeper or shallower than
  constant-product math near the current price; all assumptions are
  printed in the output.
- **Max buy** at 0.5% / 1% / 2% / 5% average-impact caps (fee
  included); the verdict's go/no-go line is the 2% cap.
- **Round-trip cost** — simulated buy + immediate sell-back into the
  same pool, in USD and %.
- **Liquidity depth table** — impact, bps, cost vs mid and round-trip
  cost at $100 … $50,000, computed per size (impact is non-linear,
  never extrapolated).
- **Exit blockers** ("can I sell this back?") — honeypot flag, active
  mint/freeze authority,
  holder concentration (top-10 %), holder count, pool age, volume
  churn vs reserve, GT score. Each flag cites its endpoint.
- **Verdict + reasons** — transparent rules: any critical flag or
  >10% impact → AVOID; >2% impact or ≥2 warnings → REDUCE SIZE;
  otherwise PROCEED.
- **Decision log** — one JSONL line per run: inputs, pool, impact,
  max size at 2%, flags, verdict, timestamp.

Every figure cites the endpoint it came from; missing data is shown
as "no data", never invented.

## Screenshots

JUP, $1,000 intended buy — deep pool, 0.40% estimated impact (40 bps, fee included), PROCEED:

![JUP trade plan](docs/screenshot-jup.png)

A minutes-old launch ("clark"), $500 intended buy — $1.3K pool, 78%
estimated impact (7,839 bps), top-10 holders 100%, AVOID:

![Thin pool trade plan](docs/screenshot-clark.png)

Sample outputs are in `samples/`.

## How CoinGecko API is used

CoinGecko onchain data is the entire input. Per run:

- `GET /onchain/search/pools?query={ticker}&network=solana` — resolve a
  ticker to its mint address via the deepest matching pool.
- `GET /onchain/networks/solana/tokens/{address}?include=top_pools` —
  price, FDV, total reserve across pools.
- `GET /onchain/networks/solana/tokens/{address}/pools` — every pool's
  reserve, 24h volume, creation time, DEX; the deepest pool drives
  the sizing math.
- `GET /onchain/networks/solana/tokens/{address}/info` — holder count
  and distribution, GT score, mint/freeze authority, honeypot flag
  for the red-flag checks.

Live mode uses the Analyst plan host `pro-api.coingecko.com` with the
`x-cg-pro-api-key` header (demo plan host/header also supported). The
key is read from the `COINGECKO_API_KEY` environment variable only —
never printed, logged, or committed. Demo mode serves saved real
responses captured 2026-12-11 (see `fixtures/CAPTURED.md`).

## How Solana is used

The screener is built for Solana execution reality: every query is
scoped to the `solana` network, pools are Solana DEX pools (Meteora,
Orca, Raydium, PumpSwap, pump.fun bonding curves), tokens are
identified by mint address, and the checks target Solana-specific
risks — mint/freeze authority on the mint account, holder
concentration in minutes-old launches, and SOL-quoted pool depth. The
long tail of Solana launches is exactly where a $500 buy can mean 78%
price impact; this tool makes that number visible before the swap.

## Attribution & disclaimer

Market data by CoinGecko (onchain data via GeckoTerminal). Impact
figures are constant-product estimates, not quotes. Not financial
advice.

## License

MIT — see `LICENSE`.
