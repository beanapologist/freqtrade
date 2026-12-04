# Simple dry-run trading bot (money-flow demo)

A small, safe way to watch how money moves through an automated trading bot, built on freqtrade.

**This is dry-run only.** No real or testnet funds are used. Freqtrade simulates orders against live
exchange prices with a pretend wallet, so you can see fills, fees and balances without risk.

## Why dry-run and not Sepolia

Freqtrade trades on centralised exchanges (OKX, Kraken, ...) through their APIs. It cannot place
swaps on an Ethereum testnet such as Sepolia, which would need a different, on-chain bot. Dry-run
gives the same "watch the money flow" view with real market prices.

## The strategy loses money on purpose

`strategies/SimpleEmaCross.py` buys when the 9-period EMA crosses above the 21-period EMA and sells on
the opposite cross. It is a teaching example, not an edge. A 30-day backtest on real OKX 5m data
(BTC, ETH, SOL) gave 639 trades, a 12.5% win rate and about -23% total, mostly from fees and noise.
Do not take it live.

## Setup

```bash
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e . -r silentverify_bot/requirements.txt

cp silentverify_bot/bot_config.example.json config.bot.json   # gitignored
# edit config.bot.json: set api_server.jwt_secret_key, ws_token and password to your own values
```

## Run

```bash
freqtrade trade -c config.bot.json --strategy SimpleEmaCross \
  --strategy-path silentverify_bot/strategies \
  --db-url sqlite:///user_data/tradesv3.dryrun.sqlite
```

Optional backtest first:

```bash
freqtrade download-data -c config.bot.json --days 30 -t 5m
freqtrade backtesting -c config.bot.json --strategy SimpleEmaCross --strategy-path silentverify_bot/strategies --timerange 20261101-
```

## Watching the money

- **Ledger (terminal):** shows cash out, cash back, fees, realized P&L, open exposure and free cash,
  and it reconciles with the trade table.

  ```bash
  python silentverify_bot/ledger.py --db user_data/tradesv3.dryrun.sqlite --wallet 1000
  ```

- **FreqUI (browser):** run `freqtrade install-ui`, start the bot, and open http://127.0.0.1:8080
  (login with the `api_server` username and password from your config).
- **Force a trade to see a full cycle** (set `"force_entry_enable": true` in your local config only):

  ```bash
  freqtrade-client --config config.bot.json forceenter BTC/USDT long
  freqtrade-client --config config.bot.json forceexit <trade_id>
  ```

  Dry-run limit orders fill only when the live order book reaches the price, so a fill can take a
  minute or more.

## Optional: wallet-signed audit trail (SilentVerify Agent Passport)

Set these and every filled order is also recorded as a post-quantum-signed, hash-chained
certificate, bound to a wallet that signs each entry (EIP-191):

| Variable | Meaning |
| --- | --- |
| `PASSPORT_PRIVATE_KEY` | Hex key of the signing wallet. Enables the trail. |
| `PASSPORT_API_URL` | Default `https://silentverify.up.railway.app` |
| `PASSPORT_API_KEY` | SilentVerify key. If unset, a free key is requested. |
| `PASSPORT_OUT` | Bundle path, default `user_data/passport-trail.json` |
| `PASSPORT_AGENT_NAME` | Default `freqtrade-simple-ema` |

Import the bundle at https://silentverify.vercel.app/passport (Import) and press Verify to re-check
every signature, chain link and wallet signature in your browser.

Important:

- **Use a throwaway key.** The key only signs messages and never holds or moves funds. Never use a
  key that controls real assets, and never paste one into chat or commit it.
- **Free-tier quota:** the free key allows 100 certificate issuances per month. Each fill is one
  issuance (plus one for the genesis entry), so a busy 5m bot can use it up in a few days. When the
  quota is exhausted, recording fails quietly, trading continues, and the trail gets a gap. Use a
  longer `timeframe`, fewer pairs, or your own key.
- Failures in the trail never block trading.

## Tests

```bash
python -m pytest silentverify_bot/tests -n0
```

They cover chain linking, wallet signature recovery, float rejection, resume after restart, failure
isolation and ledger arithmetic, with the issuer stubbed. The Python-produced bundle was also verified
end to end with the SilentVerify TypeScript verifier against a local API (all six checks passed on
the genesis, entry and exit certificates).
