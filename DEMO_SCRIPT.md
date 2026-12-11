# Demo script — Solana Pre-Trade Risk Screener (≤3 min)

Narration is English TTS in `demo-video.mp4` (generated). If Agus
re-records: screen-record the two commands below, read the English
lines, keep it under 3 minutes, upload unlisted.

## Lines

1. (Title) "Solana Pre-Trade Risk Screener. Size the trade before the
   pool sizes you."
2. "Give it a Solana token and your intended buy size. It finds the
   deepest pool from CoinGecko onchain data, estimates your price
   impact with the constant-product formula shown on screen, and tells
   you the maximum buy at zero point five, one, two, and five
   percent impact caps, plus the round-trip cost of exiting."
3. (JUP plan) "Jupiter, one thousand dollars. Deepest pool holds one
   point three million dollars. Estimated impact, fee included: zero point four
   percent, forty basis points. You could buy over eleven thousand
   dollars and stay under two percent impact. Verdict: proceed."
4. (clark plan) "Now a token launched minutes ago, five hundred
   dollars. The pool holds thirteen hundred dollars total. Estimated
   impact: seventy-eight percent. Top ten holders control one hundred
   percent of supply. Verdict: avoid. The maximum buy at two
   percent impact is about eleven dollars."
5. "Exit-blocker checks ask: can I sell this back? Honeypot, mint
   and freeze authority, holder concentration, pool age, volume churn. Every figure cites its
   CoinGecko endpoint, and every decision is written to a JSONL log
   you can audit later."
6. (Closing) "Zero dependencies, demo mode needs no API key. Market
   data by CoinGecko."

## Commands shown

```bash
python3 screener.py JUP --size 1000 --demo
python3 screener.py clark --size 500 --demo
```
