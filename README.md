# ryoungren
Personal Repository

## pcs — weekly QQQ put credit spread

Based on the OptionsClass/SMB "QQQ options income campaign": every week, sell a
~14-delta put expiring in 7 days and buy a lower put. This version sizes each trade
as a **percentage of the account** instead of using a fixed 10 contracts, and adds an
**end-of-week buyback**.

### Rules (defaults)
| Rule | Default | Flag |
|---|---|---|
| Short put | about 14 delta, next weekly expiry | `--delta` |
| Width | 5 points | `--width` |
| Size | max loss ≤ 10% of the account | `--risk-pct` |
| **Buyback** | on expiration day, ~30 min before the close, if QQQ < short strike: buy back the short put, sell the long if it bids ≥ $0.01, otherwise let it expire | `--buffer` adds points above the strike |
| Take profit (optional) | off | `--take-profit 0.5` |
| Mid-week stop (optional) | off | `--stop-loss 2` (loss = 2× credit) |
| Volatility filter (optional) | off | `--max-rv-iv 1.0` skips weeks when 20-day realized vol > VXN |

### Usage
```bash
# Pick this week's spread from a quote file (strike -> bid/ask/delta)
python3 -m pcs plan --chain examples/chain_2026-12-04.json --account 10000

# Expiration-day decision (reproduces the Aug 4 slide: -$470)
python3 -m pcs --commission 0 check --short 373 --long 348 --contracts 10 \
    --credit 0.54 --spot 372.10 --short-ask 1.02 --long-bid 0.01

# Weekly backtest on one year of daily QQQ + VXN closes
python3 -m pcs backtest --csv data/qqq_vxn_daily.csv --account 10000 --trades

python3 -m unittest discover -s tests -t .
```

### Combos: iron condor and iron butterfly (5-year backtest)
```bash
python3 -m pcs combo --structure put_spread       # puts only
python3 -m pcs combo --structure iron_condor      # + call credit spread
python3 -m pcs combo --structure iron_butterfly   # short straddle with wings
python3 -m pcs --stop-loss 2 combo --structure iron_condor --call-delta 0.05 --trades
```
Default exit: close the whole position once 75% of the credit is kept (`--tp 0.75`);
otherwise apply the expiration-day buyback to whichever side is in the money.
Data: `data/qqq_vxn_daily_5y.csv`, Nov 2021 – Nov 2026. Calls are priced with a
milder skew than puts (`call_skew`, an assumption, not calibrated).

### Backtest caveats
Option prices in the backtest are **modelled** (Black-Scholes with VXN plus a linear
put skew, minus 5¢ slippage per fill), not historical quotes. Exits use daily closes,
so intraday gaps and the real 3:30 pm price are not captured. One year of data covers
a single market regime. Use it to compare rules, not to forecast income.

The data in `data/` and `examples/` came from Interactive Brokers on 27 Nov 2026.
