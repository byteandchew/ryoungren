"""Weekly QQQ premium-selling combos and their backtest.

Structures
- put_spread     : short ~delta put, long put `width` lower          (base campaign)
- iron_condor    : put_spread + short ~delta call, long call `width` higher
                   (a "short strangle with wings")
- iron_butterfly : short ATM put + short ATM call (a short straddle) with long
                   wings `width` away on each side

Exit rules (all optional except the expiration buyback)
- take_profit_pct : close everything once the open profit >= this share of the
                    credit (0.75 = keep 75% of the premium), checked at each close
- stop_loss_mult  : close everything once the loss >= this multiple of the credit
- expiration buyback: on expiration day, any side whose short strike is in the
                    money is bought back (short leg at the ask, long leg sold if it
                    bids >= $0.01); out-of-the-money sides expire worthless
"""
import math
from dataclasses import dataclass, field
from typing import Optional

from .pricing import MINUTES_PER_YEAR, call_delta, call_price, put_delta, put_price, smile_vol

MULT = 100


@dataclass
class ComboRules:
    structure: str = "iron_condor"          # put_spread | iron_condor | iron_butterfly
    target_delta: float = 0.14              # short strikes (ignored for the butterfly)
    call_target_delta: Optional[float] = None  # call side; None = same as target_delta
    width: float = 5.0                      # wing width on each side
    risk_pct: float = 0.10                  # max loss per week, share of the account
    take_profit_pct: Optional[float] = 0.75
    stop_loss_mult: Optional[float] = None
    max_rv_over_iv: Optional[float] = None
    slippage: float = 0.05                  # per two-leg spread, per fill
    commission: float = 0.65                # per contract per leg
    min_long_bid: float = 0.01
    buyback_minutes_before_close: int = 30
    put_skew: float = 1.0
    call_skew: float = 0.5
    fly_wing_moves: float = 1.0             # butterfly wing distance in expected moves


@dataclass
class Leg:
    kind: str        # "P" or "C"
    strike: float
    qty: int         # -1 short, +1 long (per combo unit)


@dataclass
class Combo:
    legs: list
    contracts: int
    credit: float                           # net per combo unit, after slippage

    @property
    def n_spreads(self):
        return sum(1 for l in self.legs if l.qty < 0)

    @property
    def max_loss(self):
        widths = []
        for kind in ("P", "C"):
            s = [l.strike for l in self.legs if l.kind == kind and l.qty < 0]
            g = [l.strike for l in self.legs if l.kind == kind and l.qty > 0]
            if s and g:
                widths.append(abs(s[0] - g[0]))
        return (max(widths) - self.credit) * MULT * self.contracts

    def describe(self):
        return " ".join(f"{'+' if l.qty > 0 else '-'}{l.strike:g}{l.kind}" for l in
                        sorted(self.legs, key=lambda l: (l.strike, l.kind)))


def _px(leg, spot, t, atm_vol, r: ComboRules):
    vol = smile_vol(atm_vol, spot, leg.strike, r.put_skew, r.call_skew)
    f = put_price if leg.kind == "P" else call_price
    return f(spot, leg.strike, t, vol)


def _delta(kind, spot, k, t, atm_vol, r):
    vol = smile_vol(atm_vol, spot, k, r.put_skew, r.call_skew)
    return abs((put_delta if kind == "P" else call_delta)(spot, k, t, vol))


def _strike_for_delta(kind, spot, t, atm_vol, r: ComboRules):
    step = 1.0 if kind == "P" else -1.0
    k = math.floor(spot) if kind == "P" else math.ceil(spot)
    best = None
    for _ in range(int(spot * 0.3)):
        d = _delta(kind, spot, k, t, atm_vol, r)
        target = r.target_delta if kind == "P" or r.call_target_delta is None else r.call_target_delta
        if best is None or abs(d - target) < abs(best[1] - target):
            best = (k, d)
        if d < target / 2:
            break
        k -= step
    return best[0]


def build(spot, atm_vol, dte_days, account_value, r: ComboRules):
    t = dte_days / 365.0
    legs = []
    if r.structure == "iron_butterfly":
        k = round(spot)
        # wings at least one expected move away, otherwise the straddle credit
        # exceeds the wing width and the trade has no defined risk to size
        w = max(r.width, round(spot * atm_vol * math.sqrt(t) * r.fly_wing_moves))
        legs = [Leg("P", k, -1), Leg("P", k - w, 1), Leg("C", k, -1), Leg("C", k + w, 1)]
    else:
        ks = _strike_for_delta("P", spot, t, atm_vol, r)
        legs = [Leg("P", ks, -1), Leg("P", ks - r.width, 1)]
        if r.structure == "iron_condor":
            kc = _strike_for_delta("C", spot, t, atm_vol, r)
            legs += [Leg("C", kc, -1), Leg("C", kc + r.width, 1)]
    gross = -sum(l.qty * _px(l, spot, t, atm_vol, r) for l in legs)
    unit = Combo(legs, 1, round(gross - r.slippage * (len(legs) // 2), 2))
    if unit.credit <= 0:
        return None
    n = int(account_value * r.risk_pct // unit.max_loss) if unit.max_loss > 0 else 0
    return Combo(legs, n, unit.credit)


def close_cost(combo: Combo, spot, t, atm_vol, r: ComboRules):
    """Cost per unit to buy the whole combo back now (positive = pay)."""
    return sum(-l.qty * _px(l, spot, t, atm_vol, r) for l in combo.legs) + r.slippage * (len(combo.legs) // 2)


def _fees(combo, legs_traded, r):
    return r.commission * combo.contracts * legs_traded


def expiration_settle(combo: Combo, spot, atm_vol, r: ComboRules):
    """End-of-week rule: buy back any side whose short strike is in the money."""
    t = r.buyback_minutes_before_close / MINUTES_PER_YEAR
    pnl_unit = combo.credit
    legs_traded = 0
    actions = []
    for kind in ("P", "C"):
        side = [l for l in combo.legs if l.kind == kind]
        if not side:
            continue
        short = next(l for l in side if l.qty < 0)
        itm = spot < short.strike if kind == "P" else spot > short.strike
        if not itm:
            continue
        ask = _px(short, spot, t, atm_vol, r) + r.slippage / 2
        pnl_unit -= ask
        legs_traded += 1
        msg = f"buy back {short.strike:g}{kind} @ {ask:.2f}"
        for lg in (l for l in side if l.qty > 0):
            bid = max(_px(lg, spot, t, atm_vol, r) - r.slippage / 2, 0.0)
            if bid >= r.min_long_bid:
                pnl_unit += bid
                legs_traded += 1
                msg += f", sell {lg.strike:g}{kind} @ {bid:.2f}"
        actions.append(msg)
    pnl = pnl_unit * MULT * combo.contracts - _fees(combo, len(combo.legs) + legs_traded, r)
    pnl = max(pnl, -combo.max_loss - _fees(combo, 2 * len(combo.legs), r))
    return ("BUYBACK" if actions else "EXPIRE"), round(pnl, 2), "; ".join(actions)


def _realized_vol(closes, i, n=20):
    if i < n:
        return None
    rets = [math.log(closes[j] / closes[j - 1]) for j in range(i - n + 1, i + 1)]
    m = sum(rets) / n
    return math.sqrt(sum((x - m) ** 2 for x in rets) / (n - 1) * 252)


def backtest(rows, account, r: ComboRules, compound=True):
    """rows: dicts with date (datetime.date), close, vol (VXN as a fraction)."""
    ends = [i for i, x in enumerate(rows)
            if i + 1 == len(rows) or rows[i + 1]["date"].isocalendar()[:2] != x["date"].isocalendar()[:2]]
    closes = [x["close"] for x in rows]
    equity = peak = account
    max_dd = 0.0
    trades = []
    for a, b in zip(ends, ends[1:]):
        e, x = rows[a], rows[b]
        dte = (x["date"] - e["date"]).days
        rec = {"entry": e["date"], "expiry": x["date"], "spot_in": e["close"], "spot_out": x["close"]}
        rv = _realized_vol(closes, a)
        if r.max_rv_over_iv and rv and rv / e["vol"] > r.max_rv_over_iv:
            trades.append({**rec, "action": "SKIP", "pnl": 0.0, "equity": equity})
            continue
        combo = build(e["close"], e["vol"], dte, equity if compound else account, r)
        if combo is None or combo.contracts == 0:
            trades.append({**rec, "action": "SKIP", "pnl": 0.0, "equity": equity})
            continue
        rec.update(legs=combo.describe(), contracts=combo.contracts, credit=combo.credit)
        action = pnl = None
        for j in range(a + 1, b):
            d = rows[j]
            t = (x["date"] - d["date"]).days / 365.0
            cost = close_cost(combo, d["close"], t, d["vol"], r)
            open_pnl = combo.credit - cost
            hit_tp = r.take_profit_pct is not None and open_pnl >= r.take_profit_pct * combo.credit
            hit_sl = r.stop_loss_mult is not None and -open_pnl >= r.stop_loss_mult * combo.credit
            if hit_tp or hit_sl:
                action = "TAKE_PROFIT" if hit_tp else "STOP_LOSS"
                pnl = open_pnl * MULT * combo.contracts - _fees(combo, 2 * len(combo.legs), r)
                pnl = max(pnl, -combo.max_loss - _fees(combo, 2 * len(combo.legs), r))
                rec["closed"] = d["date"]
                break
        if action is None:
            action, pnl, note = expiration_settle(combo, x["close"], x["vol"], r)
            rec["note"] = note
        equity += pnl
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak)
        trades.append({**rec, "action": action, "pnl": round(pnl, 2), "equity": round(equity, 2)})
    return trades, {"start": account, "end": round(equity, 2), "max_drawdown": max_dd}


def summarize(trades, meta):
    taken = [t for t in trades if t["action"] != "SKIP"]
    pnls = [t["pnl"] for t in taken]
    by_year = {}
    for t in trades:
        by_year.setdefault(t["expiry"].year, []).append(t["pnl"])
    cnt = lambda a: sum(t["action"] == a for t in taken)
    return {
        "weeks": len(trades), "trades": len(taken), "skipped": len(trades) - len(taken),
        "win_rate": sum(p > 0 for p in pnls) / len(pnls) if pnls else 0.0,
        "take_profits": cnt("TAKE_PROFIT"), "expired": cnt("EXPIRE"),
        "buybacks": cnt("BUYBACK"), "stops": cnt("STOP_LOSS"),
        "avg_win": sum(p for p in pnls if p > 0) / max(1, sum(p > 0 for p in pnls)),
        "avg_loss": sum(p for p in pnls if p <= 0) / max(1, sum(p <= 0 for p in pnls)),
        "worst_week": min(pnls) if pnls else 0.0,
        "total_pnl": round(sum(pnls), 2),
        "return_pct": meta["end"] / meta["start"] - 1,
        "cagr": (meta["end"] / meta["start"]) ** (52 / max(1, len(trades))) - 1 if meta["end"] > 0 else -1,
        "max_drawdown": meta["max_drawdown"],
        "by_year": {y: round(sum(v), 2) for y, v in sorted(by_year.items())},
    }
