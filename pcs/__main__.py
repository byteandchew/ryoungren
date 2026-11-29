"""Command line:

  python -m pcs plan   --chain examples/chain_2026-12-04.json --account 10000
  python -m pcs check  --short 373 --long 348 --contracts 10 --credit 0.54 \
                       --spot 372.1 --short-ask 1.02 --long-bid 0.01
  python -m pcs backtest --csv data/qqq_vxn_daily.csv --account 10000
"""
import argparse
import json

from . import backtest
from .strategy import Position, Rules, expiration_check, plan_from_chain


def _rules(a):
    return Rules(target_delta=a.delta, width=a.width, risk_pct=a.risk_pct,
                 buyback_buffer=a.buffer, take_profit_pct=a.take_profit,
                 stop_loss_mult=a.stop_loss, max_rv_over_iv=a.max_rv_iv,
                 commission=a.commission)


def main(argv=None):
    p = argparse.ArgumentParser(prog="pcs", description="Weekly QQQ put credit spread")
    p.add_argument("--delta", type=float, default=0.14)
    p.add_argument("--width", type=float, default=5.0)
    p.add_argument("--risk-pct", type=float, default=0.10)
    p.add_argument("--buffer", type=float, default=0.0, help="buy back if spot < short + buffer")
    p.add_argument("--take-profit", type=float, default=None)
    p.add_argument("--stop-loss", type=float, default=None)
    p.add_argument("--max-rv-iv", type=float, default=None)
    p.add_argument("--commission", type=float, default=0.65)
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("plan", help="pick this week's spread from a quote file")
    pl.add_argument("--chain", required=True)
    pl.add_argument("--account", type=float, required=True)

    ck = sub.add_parser("check", help="expiration-day buyback decision")
    ck.add_argument("--short", type=float, required=True)
    ck.add_argument("--long", type=float, required=True)
    ck.add_argument("--contracts", type=int, required=True)
    ck.add_argument("--credit", type=float, required=True)
    ck.add_argument("--spot", type=float, required=True)
    ck.add_argument("--short-ask", type=float)
    ck.add_argument("--long-bid", type=float)
    ck.add_argument("--vol", type=float, default=0.25)

    bt = sub.add_parser("backtest", help="weekly backtest on daily data")
    bt.add_argument("--csv", required=True)
    bt.add_argument("--account", type=float, required=True)
    bt.add_argument("--skew", type=float, default=1.0)
    bt.add_argument("--trades", action="store_true", help="print every week")

    a = p.parse_args(argv)
    rules = _rules(a)

    if a.cmd == "plan":
        with open(a.chain) as f:
            chain = json.load(f)["puts"]
        pos, info = plan_from_chain(chain, a.account, rules)
        print(f"Sell {pos.contracts}x {pos.short_strike:g} put / buy {pos.long_strike:g} put "
              f"for {pos.credit:.2f} credit")
        for k, v in info.items():
            print(f"  {k}: {v:.4f}" if isinstance(v, float) else f"  {k}: {v}")
    elif a.cmd == "check":
        pos = Position(a.short, a.long, a.contracts, a.credit)
        d = expiration_check(pos, a.spot, a.short_ask, a.long_bid, rules, atm_vol=a.vol)
        print(f"{d.action}: {d.reason}")
        print(f"  realised P&L: {d.pnl:+,.2f}")
    else:
        rows = backtest.load_csv(a.csv)
        res = backtest.run(rows, a.account, rules, skew_per_pct=a.skew)
        if a.trades:
            for t in res.trades:
                legs = f"{t.get('short', ''):>5}/{t.get('long', ''):<5} x{t.get('contracts', '')}"
                print(f"{t['entry']} -> {t['expiry']}  {t['spot_in']:7.2f} -> {t['spot_out']:7.2f}  "
                      f"{legs:16} {t['action']:12} {t['pnl']:+9.2f}")
        for k, v in res.summary().items():
            print(f"{k:18} {v:.2%}" if k.endswith("pct") or k == "win_rate" else f"{k:18} {v}")


if __name__ == "__main__":
    main()
