"""Weekly backtest of the put credit spread campaign on daily QQQ + VXN closes.

Assumptions (simulated, not real fills):
- Enter at the close of the last trading day of each week; expire at the close
  of the last trading day of the following week.
- Option prices are Black-Scholes using VXN as at-the-money vol plus a linear
  put skew (pricing.skewed_vol), minus `slippage` per fill.
- The expiration-day buyback uses the expiration-day close as the price 30
  minutes before the close (daily data has nothing finer).
"""
import csv
import datetime as dt
import math
from dataclasses import dataclass, field

from .pricing import put_price, skewed_vol
from .strategy import MULT, Position, Rules, expiration_check, midweek_check, plan_from_model


def load_csv(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            rows.append({
                "date": dt.date.fromisoformat(r["date"]),
                "close": float(r["qqq_close"]),
                "low": float(r["qqq_low"]),
                "vol": float(r["vxn_close"]) / 100.0,
            })
    return rows


def _week_ends(rows):
    """Indexes of the last trading day in each ISO week."""
    out = []
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["date"] if i + 1 < len(rows) else None
        if nxt is None or nxt.isocalendar()[:2] != r["date"].isocalendar()[:2]:
            out.append(i)
    return out


def _realized_vol(rows, i, lookback=20):
    if i < lookback:
        return None
    rets = [math.log(rows[j]["close"] / rows[j - 1]["close"]) for j in range(i - lookback + 1, i + 1)]
    m = sum(rets) / len(rets)
    return math.sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1) * 252)


@dataclass
class Result:
    trades: list = field(default_factory=list)
    start_equity: float = 0.0
    end_equity: float = 0.0
    max_drawdown: float = 0.0

    def summary(self):
        taken = [t for t in self.trades if t["action"] != "SKIP"]
        pnls = [t["pnl"] for t in taken]
        wins = [p for p in pnls if p > 0]
        return {
            "weeks": len(self.trades),
            "trades": len(taken),
            "skipped": len(self.trades) - len(taken),
            "win_rate": len(wins) / len(taken) if taken else 0.0,
            "buybacks": sum(t["action"] == "BUYBACK" for t in taken),
            "stops": sum(t["action"] == "STOP_LOSS" for t in taken),
            "take_profits": sum(t["action"] == "TAKE_PROFIT" for t in taken),
            "total_pnl": round(sum(pnls), 2),
            "avg_week": round(sum(pnls) / len(self.trades), 2) if self.trades else 0.0,
            "worst_week": round(min(pnls), 2) if pnls else 0.0,
            "return_pct": (self.end_equity / self.start_equity - 1) if self.start_equity else 0.0,
            "max_drawdown_pct": self.max_drawdown,
        }


def run(rows, account, rules: Rules, skew_per_pct=1.0, compound=True):
    ends = _week_ends(rows)
    equity = peak = account
    res = Result(start_equity=account)
    for a, b in zip(ends, ends[1:]):
        entry, expiry = rows[a], rows[b]
        dte = (expiry["date"] - entry["date"]).days
        base = equity if compound else account
        rec = {"entry": entry["date"].isoformat(), "expiry": expiry["date"].isoformat(),
               "spot_in": entry["close"], "spot_out": expiry["close"], "vxn": entry["vol"]}

        rv = _realized_vol(rows, a)
        if rules.max_rv_over_iv and rv and rv / entry["vol"] > rules.max_rv_over_iv:
            res.trades.append({**rec, "action": "SKIP", "pnl": 0.0,
                               "note": f"realized {rv:.0%} vs implied {entry['vol']:.0%}"})
            continue
        planned = plan_from_model(entry["close"], entry["vol"], dte, base, rules, skew_per_pct)
        if planned is None or planned[0].contracts == 0:
            res.trades.append({**rec, "action": "SKIP", "pnl": 0.0, "note": "too small / no credit"})
            continue
        pos, short_delta = planned
        rec.update(short=pos.short_strike, long=pos.long_strike, contracts=pos.contracts,
                   credit=pos.credit, delta=round(short_delta, 3))

        decision = None
        if rules.take_profit_pct is not None or rules.stop_loss_mult is not None:
            for j in range(a + 1, b):
                d = rows[j]
                t = (expiry["date"] - d["date"]).days / 365.0
                sv = skewed_vol(d["vol"], d["close"], pos.short_strike, skew_per_pct)
                lv = skewed_vol(d["vol"], d["close"], pos.long_strike, skew_per_pct)
                value = (put_price(d["close"], pos.short_strike, t, sv)
                         - put_price(d["close"], pos.long_strike, t, lv) + rules.slippage)
                dec = midweek_check(pos, value, rules)
                if dec.action != "HOLD":
                    decision, rec["closed"] = dec, d["date"].isoformat()
                    break
        if decision is None:
            decision = expiration_check(pos, expiry["close"], rules=rules,
                                        atm_vol=expiry["vol"], skew_per_pct=skew_per_pct)

        equity += decision.pnl
        peak = max(peak, equity)
        res.max_drawdown = max(res.max_drawdown, (peak - equity) / peak)
        res.trades.append({**rec, "action": decision.action, "pnl": decision.pnl,
                           "note": decision.reason})
    res.end_equity = equity
    return res
