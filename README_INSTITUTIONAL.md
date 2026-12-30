# NSE F&O Institutional-Style Swing Scanner

This is a research/screening tool, not an execution bot and not proof of institutional activity.

## Current implementation

- Builds an NSE stock-F&O universe from the Dhan instrument master (nearest unexpired FUTSTK contract matched to cash equity).
- Pulls daily cash OHLCV and futures OHLCV/open-interest history from DhanHQ API v2.
- Calculates monthly, weekly and daily EMA trend structure, 50/200 DMA, RSI, ATR, relative volume and 20-day breakout context.
- Scores bullish/bearish alignment and price + futures OI combinations (long/short build-up and unwinding candidates).
- Produces JSON and CSV reports with entry reference, ATR-based invalidation/stop and illustrative targets.
- Runs after market close on weekdays through GitHub Actions; report is downloadable from the workflow run's Artifacts.

## Important data limitations (do not ignore)

1. **Delivery is not automatically fetched from NSE in this first version.** To include delivery participation, supply `data/nse_delivery.csv` with columns `symbol,delivery_pct,delivery_pct_avg20`. Values must be percentage points (e.g. 48.5), not fractions. The template is in `data/delivery_template.csv`.
2. **Order flow is not automatically available from daily candles.** CVD, bid/ask delta and imbalance require a timestamped trade/depth feed and a defined aggregation interval. If your GoCharting/Dhan feed exports daily symbol aggregates, supply `data/orderflow.csv` with `symbol,cvd,delta,imbalance_ratio`. Template: `data/orderflow_template.csv`. Never treat these as official NSE institutional participant identifiers.
3. This version does **not** yet ingest NSE UDiFF/Bhavcopy files, compute options-chain Greeks, or provide tick-by-tick footprint/absorption. It is therefore an institutional-style multi-factor scanner, not a complete institutional order-flow system.
4. Dhan historical daily futures OI is used as a futures OI proxy. It is not participant-wise FII/DII data and does not reveal who traded.
5. The scanner is end-of-day, not real-time. Do not use its closing-price reference as an executable option entry. Validate current price, option liquidity, bid/ask spread, expiry, IV and Greeks in your broker terminal.

## Setup in GitHub

Dhan access tokens expire after 24 hours. For unattended weekday scans, the workflow generates a fresh token at the start of each run with Dhan's official PIN + TOTP endpoint:

`POST https://auth.dhan.co/app/generateAccessToken?dhanClientId=...&pin=...&totp=...`

The API key/secret consent flow is **not** used. Dhan documents that flow as requiring a browser login, so GitHub Actions cannot complete it unattended.

### One-time Dhan setup

1. Log in to [web.dhan.co](https://web.dhan.co).
2. Subscribe to **Data APIs**. Historical candles used by this scanner need that paid Data API plan. Trading APIs alone are not enough.
3. Open **Profile → Trading & Data APIs** (Dhan Support also calls this **Access DhanHQ APIs**).
4. Enable TOTP: choose **Setup TOTP** / **Add TOTP**, confirm the OTP sent to your mobile/email, then copy the **base32 setup code** shown with the QR code. That setup code is `DHAN_TOTP_SECRET`. It is not the 6-digit authenticator code. Scan the QR into an authenticator app as well, then confirm the first 6-digit code.
5. Note your **Dhan Client ID** from the profile / Trading & Data APIs page. That is `DHAN_CLIENT_ID`.
6. Note your **Dhan PIN**. That is `DHAN_PIN`.

Static IP whitelisting is **not** required for this scanner. Dhan documents static IP as required for order placement, modification and cancellation. This workflow only generates a token and reads historical data.

### Repository secrets

Open **Settings → Secrets and variables → Actions** and add these repository secrets. Never paste the values into source code, issues, or chat.

| Secret name | Required for unattended runs | Where to get it |
| --- | --- | --- |
| `DHAN_CLIENT_ID` | Yes | Dhan Client ID on web.dhan.co Profile / Trading & Data APIs |
| `DHAN_PIN` | Yes | Your Dhan account PIN |
| `DHAN_TOTP_SECRET` | Yes | Base32 setup code shown once when TOTP is enabled |
| `DHAN_ACCESS_TOKEN` | No, fallback only | A 24-hour token from **Generate Access Token / API Key**. Used only when `DHAN_PIN` and `DHAN_TOTP_SECRET` are not set |

If any automated secret is missing, the workflow fails and names the missing secret. If the TOTP secrets are present, the scanner generates a token in memory for that run, masks it in GitHub logs, and does not write it to disk or back into GitHub secrets.

Dhan allows token generation **once every 2 minutes**. The workflow generates one token per run. Do not re-run the workflow immediately after a successful token generation.

### Run the scan

1. Open **Actions → Institutional Swing Scanner → Run workflow** for a manual test, or wait for the weekday schedule (`45 12 * * 1-5`, 12:45 UTC / 18:15 IST).
2. For a short diagnostic, set `max_symbols` to `5`.
3. Open the completed run and download the `institutional-swing-report` artifact.

## Run locally (Mac)

Python 3.10+ recommended (3.11 tested in CI):
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Unattended-style local run:
export DHAN_CLIENT_ID="YOUR_CLIENT_ID"
export DHAN_PIN="YOUR_PIN"
export DHAN_TOTP_SECRET="YOUR_BASE32_TOTP_SETUP_CODE"
python institutional_scanner.py

# Or static fallback:
# export DHAN_ACCESS_TOKEN="YOUR_DHAN_ACCESS_TOKEN"
# python institutional_scanner.py
```

## Score interpretation

Scores are transparent rule-based points, not calibrated probabilities. Missing delivery/order-flow inputs are marked missing and do not earn points. A bullish/bearish score is a watchlist filter only. Backtest and paper-trade before risking capital.

## Next engineering stages

- NSE UDiFF CM + FO bhavcopy ingestion and delivery percentage validation.
- Dhan live WebSocket depth/trade adapter for CVD, delta, bid/ask imbalance and absorption proxies.
- Options-chain selection layer: ATM/ITM strike, expiry, IV, Greeks, spread and liquidity.
- Walk-forward backtesting, transaction-cost model, slippage and signal quality metrics.
- Dashboard and alert delivery (email/Telegram) with rate-limits and deduplication.
