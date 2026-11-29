"""Weekly QQQ put credit spread: entry selection, percentage sizing and the
end-of-week buyback rule.

Base campaign (OptionsClass/SMB example): every week sell a ~14-delta put that
expires in 7 days and buy a further-OTM put. Here the size is set as a
percentage of the account instead of a fixed 10 contracts.

Buyback rule: on expiration day, shortly before the close, if QQQ is trading
below the short strike (plus an optional safety buffer), buy the spread back
instead of letting the short put be exercised. The long put is sold if it has
a bid, otherwise it is left to expire.
"""
from dataclasses import dataclass, field
from math import floor
from typing import Optional

from .pricing import MINUTES_PER_YEAR, put_delta, put_price, skewed_vol

MULT = 100  # shares per option contract


@dataclass
class Rules:
    target_delta: float = 0.14          # |delta| of the short put at entry
    width: float = 5.0                  # points between short and long strike
    risk_pct: float = 0.10              # max loss per week as a fraction of the account
    strike_step: float = 1.0            # QQQ weeklies list $1 strikes
    slippage: float = 0.05              # per spread, per fill (entry and exit)
    commission: float = 0.65            # per contract, per leg
    # --- end-of-week buyback ---
    buyback_buffer: float = 0.0         # buy back if spot < short strike + buffer
    buyback_minutes_before_close: int = 30
    min_long_bid: float = 0.01          # sell the long put only if it bids at least this
    # --- optional mid-week management (off by default: base plan is end-of-week only) ---
    take_profit_pct: Optional[float] = None   # e.g. 0.5 closes at 50% of the credit kept
    stop_loss_mult: Optional[float] = None    # e.g. 2.0 closes when loss = 2x credit
    # --- optional entry filter ---
    max_rv_over_iv: Optional[float] = None    # skip if realized vol / implied vol > this


@dataclass
class Position:
    short_strike: float
    long_strike: float
    contracts: int
    credit: float                       # net credit per spread actually received

    @property
    def width(self):
        return self.short_strike - self.long_strike

    @property
    def max_loss(self):
        return (self.width - self.credit) * MULT * self.contracts

    @property
    def cash_received(self):
        return self.credit * MULT * self.contracts

    @property
    def breakeven(self):
        return self.short_strike - self.credit


@dataclass
class Decision:
    action: str                         # LET_EXPIRE | BUYBACK | HOLD | TAKE_PROFIT | STOP_LOSS
    reason: str
    pnl: Optional[float] = None         # realised P&L in dollars if the action closes the trade
    detail: dict = field(default_factory=dict)


# ---------------------------------------------------------------- sizing / entry

def size_contracts(account_value, max_loss_per_contract, rules: Rules):
    """Contracts so that total max loss <= risk_pct of the account (0 = skip week)."""
    if max_loss_per_contract <= 0:
        return 0
    return int(floor(account_value * rules.risk_pct / max_loss_per_contract))


def _commissions(contracts, legs, rules):
    return rules.commission * contracts * legs


def plan_from_chain(chain, account_value, rules: Rules):
    """Pick a spread from live quotes.

    chain: {strike: {"bid": float, "ask": float, "delta": float (optional)}}
    The short put is the strike whose |delta| is closest to target_delta (or, with
    no deltas, the caller should pass deltas computed elsewhere). The long put is
    `width` points lower; if that strike is missing the nearest lower listed strike
    is used. Credit assumes a fill at mid minus `slippage`.
    """
    strikes = sorted(float(k) for k in chain)
    q = {float(k): v for k, v in chain.items()}
    with_delta = [k for k in strikes if q[k].get("delta") is not None]
    if not with_delta:
        raise ValueError("chain needs a delta for at least one strike")
    short = min(with_delta, key=lambda k: abs(abs(q[k]["delta"]) - rules.target_delta))
    lower = [k for k in strikes if k <= short - rules.width]
    if not lower:
        raise ValueError("no long strike far enough below the short strike")
    long_ = max(lower)
    mid = lambda k: (q[k]["bid"] + q[k]["ask"]) / 2
    credit = round(mid(short) - mid(long_) - rules.slippage, 2)
    if credit <= 0:
        raise ValueError("spread does not pay a credit")
    per_contract_loss = (short - long_ - credit) * MULT
    n = size_contracts(account_value, per_contract_loss, rules)
    pos = Position(short, long_, n, credit)
    return pos, {
        "short_delta": q[short].get("delta"),
        "cash_received": pos.cash_received,
        "max_loss": pos.max_loss,
        "breakeven": pos.breakeven,
        "income_pct_of_account": pos.cash_received / account_value if n else 0.0,
        "risk_pct_of_account": pos.max_loss / account_value if n else 0.0,
        "entry_commissions": _commissions(n, 2, rules),
    }


def plan_from_model(spot, atm_vol, days_to_expiry, account_value, rules: Rules,
                    skew_per_pct=1.0, rate=0.04):
    """Same selection as plan_from_chain but with Black-Scholes prices (backtests)."""
    t = days_to_expiry / 365.0
    best = None
    k = floor(spot / rules.strike_step) * rules.strike_step
    while k > spot * 0.7:
        vol = skewed_vol(atm_vol, spot, k, skew_per_pct)
        d = abs(put_delta(spot, k, t, vol, rate))
        if best is None or abs(d - rules.target_delta) < abs(best[1] - rules.target_delta):
            best = (k, d, vol)
        if d < rules.target_delta / 2:
            break
        k -= rules.strike_step
    short, short_delta, short_vol = best
    long_ = short - rules.width
    long_vol = skewed_vol(atm_vol, spot, long_, skew_per_pct)
    credit = (put_price(spot, short, t, short_vol, rate)
              - put_price(spot, long_, t, long_vol, rate) - rules.slippage)
    credit = round(credit, 2)
    if credit <= 0:
        return None
    n = size_contracts(account_value, (rules.width - credit) * MULT, rules)
    return Position(short, long_, n, credit), short_delta


# ---------------------------------------------------------------- exits

def settle(position: Position, short_buyback, long_sale, rules: Rules, legs_traded=None):
    """Realised P&L when closing. Prices are per share (as quoted)."""
    n = position.contracts
    if legs_traded is None:
        legs_traded = 2 if long_sale > 0 else 1
    gross = (position.credit - short_buyback + long_sale) * MULT * n
    return round(gross - _commissions(n, 2 + legs_traded, rules), 2)


def expiration_check(position: Position, spot, short_ask=None, long_bid=None,
                     rules: Rules = Rules(), atm_vol=None, skew_per_pct=1.0):
    """The end-of-week rule. Call it on expiration day ~buyback_minutes_before_close.

    If spot is at/above short strike + buffer: let both legs expire worthless.
    Otherwise: buy back the short put (at its ask) and sell the long put (at its
    bid) if the bid is >= min_long_bid; else leave the long to expire.
    When live quotes are not supplied they are modelled (intrinsic + remaining
    time value with `atm_vol`, plus slippage).
    """
    trigger = position.short_strike + rules.buyback_buffer
    if spot >= trigger:
        pnl = round(position.cash_received - _commissions(position.contracts, 2, rules), 2)
        return Decision("LET_EXPIRE",
                        f"QQQ {spot:.2f} >= {trigger:.2f}: both puts expire worthless",
                        pnl, {"kept_pct_of_credit": 1.0})

    if short_ask is None or long_bid is None:
        t = rules.buyback_minutes_before_close / MINUTES_PER_YEAR
        vol = atm_vol if atm_vol else 0.25
        if short_ask is None:
            sv = skewed_vol(vol, spot, position.short_strike, skew_per_pct)
            short_ask = put_price(spot, position.short_strike, t, sv) + rules.slippage / 2
        if long_bid is None:
            lv = skewed_vol(vol, spot, position.long_strike, skew_per_pct)
            long_bid = max(put_price(spot, position.long_strike, t, lv) - rules.slippage / 2, 0.0)
    sell_long = long_bid >= rules.min_long_bid
    long_sale = long_bid if sell_long else 0.0
    pnl = settle(position, short_ask, long_sale, rules, legs_traded=2 if sell_long else 1)
    capped = -position.max_loss - _commissions(position.contracts, 4, rules)
    pnl = max(pnl, round(capped, 2))
    return Decision(
        "BUYBACK",
        f"QQQ {spot:.2f} < {trigger:.2f}: buy back {position.contracts}x "
        f"{position.short_strike:g} put at {short_ask:.2f}"
        + (f", sell {position.long_strike:g} put at {long_bid:.2f}" if sell_long
           else f", let {position.long_strike:g} put expire"),
        pnl,
        {"short_buyback": round(short_ask, 2), "long_sale": round(long_sale, 2)},
    )


def midweek_check(position: Position, spread_value, rules: Rules):
    """Optional take-profit / stop-loss on the current cost to close the spread."""
    n = position.contracts
    if rules.take_profit_pct is not None and spread_value <= position.credit * (1 - rules.take_profit_pct):
        return Decision("TAKE_PROFIT", f"spread at {spread_value:.2f} <= target",
                        round((position.credit - spread_value) * MULT * n - _commissions(n, 4, rules), 2))
    if rules.stop_loss_mult is not None and spread_value - position.credit >= rules.stop_loss_mult * position.credit:
        return Decision("STOP_LOSS", f"spread at {spread_value:.2f}: loss >= {rules.stop_loss_mult}x credit",
                        round((position.credit - spread_value) * MULT * n - _commissions(n, 4, rules), 2))
    return Decision("HOLD", "no mid-week exit triggered")
