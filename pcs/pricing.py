"""Black-Scholes helpers for European puts (QQQ options are American, but for
short-dated OTM puts with no dividend before expiry the difference is negligible)."""
import math
from statistics import NormalDist

_N = NormalDist().cdf
MINUTES_PER_YEAR = 365 * 24 * 60


def _d1_d2(spot, strike, t, vol, rate):
    st = vol * math.sqrt(t)
    d1 = (math.log(spot / strike) + (rate + 0.5 * vol * vol) * t) / st
    return d1, d1 - st


def put_price(spot, strike, t, vol, rate=0.04):
    """Put value. t in years. Returns intrinsic value when t or vol is ~0."""
    if t <= 0 or vol <= 0:
        return max(strike - spot, 0.0)
    d1, d2 = _d1_d2(spot, strike, t, vol, rate)
    return strike * math.exp(-rate * t) * _N(-d2) - spot * _N(-d1)


def put_delta(spot, strike, t, vol, rate=0.04):
    """Put delta (negative number)."""
    if t <= 0 or vol <= 0:
        return -1.0 if spot < strike else 0.0
    d1, _ = _d1_d2(spot, strike, t, vol, rate)
    return _N(d1) - 1.0


def skewed_vol(atm_vol, spot, strike, skew_per_pct=1.0):
    """Simple put-skew model: add `skew_per_pct` vol points for every 1% the strike
    sits below spot. Calibrated from the 27 Nov 2026 QQQ Dec-11 chain (about 1.0)."""
    pct_otm = max((spot - strike) / spot * 100.0, 0.0)
    return atm_vol + skew_per_pct * pct_otm / 100.0


def call_price(spot, strike, t, vol, rate=0.04):
    """Call value via put-call parity."""
    return put_price(spot, strike, t, vol, rate) + spot - strike * math.exp(-rate * max(t, 0.0))


def call_delta(spot, strike, t, vol, rate=0.04):
    if t <= 0 or vol <= 0:
        return 1.0 if spot > strike else 0.0
    d1, _ = _d1_d2(spot, strike, t, vol, rate)
    return _N(d1)


def smile_vol(atm_vol, spot, strike, put_skew=1.0, call_skew=0.5, floor=0.6):
    """Put wing: +put_skew vol pts per 1% below spot. Call wing: -call_skew vol pts
    per 1% above spot (index calls trade at lower IV than ATM), floored at
    `floor` x ATM vol."""
    pct = (strike - spot) / spot * 100.0
    if pct <= 0:
        return atm_vol - put_skew * pct / 100.0
    return max(atm_vol - call_skew * pct / 100.0, atm_vol * floor)
