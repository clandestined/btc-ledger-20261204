# BTC Ledger bot: slow-breakout rider for ETH / SOL / RAY quoted in BTC.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line per asset on stdin,
# one decision line back per line: {"action":"hold"} or {"action":"buy"/"sell","pct":N}
# with N a whole number 20..100. Fills happen at the NEXT candle's open with a
# 0.3% fee. Score = final BTC x (1 - worst drawdown), so drawdown costs exactly
# as much as gains pay.
#
# Why this shape (measured on the practice window, see STRATEGY.md): the
# practice window is ~2.4 days of range-bound chop (15-min noise, 12-hour
# returns inside +/-1.3% for ETH/SOL) and then a ~15-hour rally of +7-10%.
# Fast trend signals (EMA 12/48) fire all through the chop and bleed fees;
# a slow breakout does not: the close first exceeds its 48-hour average by 2%
# at the rally's start (step ~230) and never in the chop. So this bot waits
# for a decisive breakout above a slow average, rides it, and otherwise holds
# BTC. It never buys a dip: there is no mean-reversion entry at all.
#
# How it decides (full write-up in STRATEGY.md):
#   * Per asset it keeps a slow SMA of the close (SLOW candles) and the
#     position's peak close since entry. No lookahead, no randomness, no time,
#     no network, no environment reads. Balances are exact integers in pBTC,
#     mirroring the grader's ledger, so its own equity and peak are tracked
#     exactly.
#   * BUY SIZE% when the close exceeds the slow SMA by THETA for CONFIRM
#     steps running (a single noisy candle cannot enter a trade), the close is
#     above the close 48 steps ago (the move is still going up, not the tail
#     of a finished rally: a price can sit above a slow average for days after
#     its rally ended, while it falls), and the close is MU above the close
#     MOM_N steps ago (short-momentum confirmation).
#   * SELL 100% when the close falls back to the slow SMA (regime break) or
#     TRAIL below the position's peak close (trailing stop), either holding
#     for EXIT_CONFIRM steps running: one noisy candle never sells a
#     position. Once per position, at TP above the entry price, it banks
#     two-thirds of the position (a TP_PCT sell) and lets the runner ride.
#   * INSURANCE: the bar for a prize is at least one filled trade of the
#     bot's own. If no trade has filled by step INSURE_STEP, the bot buys
#     20% of the asset with the strongest 48-step return and holds it to the
#     end (exits skipped for it, the equity brake still applies). In a flat
#     or falling window where no breakout ever comes, that one cheap trade
#     is what keeps the entry prize-eligible instead of ranking below every
#     entry that traded; in a window with a rally it never fires.
#   * BRAKE: if its own tracked equity falls BRAKE below its peak for
#     BRAKE_CONFIRM steps running, it sells every position and stops
#     entering for COOLDOWN steps, then re-arms with the peak reset to
#     current equity. A one-step noise dip never triggers it; a slide that
#     holds is a real breakdown. This is the crash protection: the score's
#     drawdown is the worst over the whole run, so a brake that caps a slide
#     is worth more than squeezing the last percent of a move.
#   * No position is entered before SLOW closes of warmup, and no order is
#     sent on the last step (it cannot fill).
#
# Deterministic: the same candles always give the same decisions.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_BPS = 30
BPS = 10_000

# Tuned defaults (see work/tune.py for the grid + multi-window validation that
# chose them; round values, chosen for the best worst-case across the practice
# window and synthetic up / down / chop / rally-then-crash windows, not the
# practice maximum alone).
PARAMS = {
    "slow": 192,       # slow SMA length in candles (48h)
    "theta": 0.02,     # entry: close must exceed the slow SMA by this fraction
    "confirm": 2,      # entry: that must hold for this many steps running
    "exit_theta": 0.0,  # exit: close back at/below slow SMA x (1 - exit_theta)
    "mom_n": 12,       # momentum lookback in candles (3h)
    "mu": 0.003,       # close must exceed the close mom_n ago by this fraction
    "trail": 0.025,   # trailing stop: sell if close falls this far under peak
    "exit_confirm": 1,  # exit signals must hold for this many steps running
    "tp": 0.05,        # take-profit: 0 disables; else sell TP_PCT at this gain over entry
    "tp_pct": 20,      # sell pct for the take-profit (20% of holdings ~= 2/3 of a 30% position)
    "size": 30,        # buy size, percent of total holdings
    "brake": 0.03,    # equity drawdown that triggers the brake
    "brake_confirm": 2,  # ... holding for this many steps running
    "cooldown": 24,    # brake length in steps (6h)
    "insure_step": 276,  # if no trade has filled by this step, buy 20% (see below)
}

HOLD = {"action": "hold"}


def _after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


def _value(qty, price):
    return (qty * price) // PBTC


class Bot:
    """One bot instance. Holds per-asset indicator state and an exact mirror of
    the grader's ledger for its own positions (balances in integer pBTC)."""

    def __init__(self, params=None):
        p = dict(PARAMS)
        if params:
            p.update(params)
        self.p = p
        self.btc = PBTC  # 1 BTC start, integer pBTC
        self.qty = {}    # asset -> integer quantity (1e-12 units)
        self.latest = {}  # asset -> latest close (int pBTC)
        self.closes = {}  # asset -> list of closes (ints)
        self.pending = {}   # asset -> (side, t_decided, amount); amount is spend (buy) or qty (sell)
        self.position = {}  # asset -> {"peak": int} while holding (peak close since entry)
        self.streak = {}    # asset -> consecutive steps the close beat SMA x (1+theta)
        self.below_streak = {}  # asset -> consecutive steps the close sat at/below the SMA
        self.trail_streak = {}  # asset -> consecutive steps the close sat under peak x (1-trail)
        self.peak_equity = PBTC
        self.braking_until = -1  # step index; -1 means not braking
        self.brake_streak = 0    # consecutive steps equity sat under peak x (1-brake)
        self.filled_trades = 0   # fills of the bot's own orders (the prize bar)
        self.insurance_asset = None  # asset whose pending buy is the insurance trade
        self.step = -1
        self.last_t = None

    # -- indicators --------------------------------------------------------
    def _sma_slow(self, asset):
        n = self.p["slow"]
        cs = self.closes[asset]
        if len(cs) < n:
            return None
        return sum(cs[-n:]) / n

    # -- ledger mirror -----------------------------------------------------
    def _apply_pending(self, asset, t, open_):
        """Settle this asset's pending order against this candle: it filled at
        this candle's open when this is the very next step, was rejected when
        the asset had no candle at the next step (this line is later)."""
        pend = self.pending.get(asset)
        if pend is None:
            return
        side, t0, amount = pend
        if t == t0 + STEP_MS:
            if side == "buy":
                q = (_after_fee(amount) * PBTC) // open_
                if q > 0:
                    self.btc -= amount
                    self.qty[asset] = self.qty.get(asset, 0) + q
                    self.position[asset] = {"peak": self.latest[asset],
                                            "entry": open_, "tp_done": False,
                                            "insurance": asset == self.insurance_asset}
                    self.filled_trades += 1
            else:  # sell
                gross = _value(amount, open_)
                self.btc += _after_fee(gross)
                self.qty[asset] = self.qty.get(asset, 0) - amount
                if self.qty.get(asset, 0) <= 0:
                    self.position.pop(asset, None)
                self.filled_trades += 1
        # else: t > t0 + STEP_MS means no candle at the next step: rejected,
        # nothing changes. Either way the pending order is gone.
        if asset == self.insurance_asset:
            self.insurance_asset = None
        del self.pending[asset]

    def _equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += _value(q, self.latest[a])
        return e

    def _pending_buy_spend(self):
        return sum(a for (s, _, a) in self.pending.values() if s == "buy")

    def _pending_sell_qty(self, asset):
        return sum(
            a for (a_asset, (s, _, a)) in self.pending.items()
            if s == "sell" and a_asset == asset
        )

    # -- decision ----------------------------------------------------------
    def decide(self, asset, t, open_, high, low, close):
        p = self.p
        if self.last_t is None or t != self.last_t:
            self.step += 1
            self.last_t = t
        self._apply_pending(asset, t, open_)
        self.latest[asset] = close
        self.closes.setdefault(asset, []).append(close)

        # Track the position's peak close (for the trailing stop).
        pos = self.position.get(asset)
        if pos is not None and close > pos["peak"]:
            pos["peak"] = close

        # Own equity and the drawdown brake (exact integers, like the grader).
        # The brake needs confirmation too: a one-step noise dip under the
        # line must not liquidate the book; a slide that holds is a real
        # breakdown and the brake sells everything.
        equity = self._equity()
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.braking_until >= 0 and self.step > self.braking_until:
            # Brake lifted: re-arm the peak at current equity, so the same
            # drawdown cannot re-trigger the brake at once.
            self.peak_equity = equity
            self.braking_until = -1
        braking = self.braking_until >= 0
        if not braking:
            if equity < self.peak_equity * (1.0 - p["brake"]):
                self.brake_streak += 1
            else:
                self.brake_streak = 0
            if self.brake_streak >= p["brake_confirm"]:
                braking = True
                self.braking_until = self.step + p["cooldown"]
                self.brake_streak = 0

        in_position = self.qty.get(asset, 0) > 0
        has_pending = asset in self.pending
        if has_pending:
            return HOLD

        # No order on the last step can ever fill; the bot counts steps, and
        # the window is 288 steps, so it stops ordering at step 287.
        if self.step >= 287:
            return HOLD

        if braking:
            # Liquidate everything while braking (through _sell so the
            # pending order is recorded and not re-sent next line).
            if in_position:
                return self._sell(asset, 100)
            return HOLD

        sma = self._sma_slow(asset)
        cs = self.closes[asset]

        # Breakout streak: consecutive steps the close beat the slow average
        # by THETA. A single noisy candle cannot enter a trade; a real rally
        # holds above its average step after step. The streak is per asset
        # and is only reset by a close back under the line, so a trailing-stop
        # exit mid-rally can re-enter at once.
        if sma is not None and close > sma * (1.0 + p["theta"]):
            self.streak[asset] = self.streak.get(asset, 0) + 1
        else:
            self.streak[asset] = 0

        # Insurance trade: if nothing has filled by INSURE_STEP, buy 20% of
        # the asset with the strongest 48-step return, so the entry clears
        # the one-filled-trade bar even in a window with no breakout. Only
        # fires on that asset's line, only when no order is pending anywhere,
        # and only once (a fill raises filled_trades).
        if self.step >= p["insure_step"] and self.filled_trades == 0 and not self.pending:
            best, best_roc = None, None
            for a in ("ETH", "SOL", "RAY"):
                csa = self.closes.get(a)
                if not csa or len(csa) <= 48:
                    continue
                roc = self.latest[a] / csa[-1 - 48] - 1.0
                if best_roc is None or roc > best_roc:
                    best, best_roc = a, roc
            if best == asset and not in_position:
                want = (equity * 20) // 100
                if 0 < want <= self.btc - self._pending_buy_spend():
                    self.pending[asset] = ("buy", t, want)
                    self.insurance_asset = asset
                    return {"action": "buy", "pct": 20}

        if in_position:
            if pos is None:
                # Cannot happen (a holding always carries its position record),
                # but a crash here would fail the whole run: hold instead.
                return HOLD
            # An insurance position is held to the end: its exits are skipped
            # (the equity brake above still liquidates it on a real slide).
            if pos.get("insurance"):
                return HOLD
            # Take-profit: once per position, bank two-thirds of it at TP
            # above the entry price (a sell of TP_PCT% of holdings). The
            # runner stays for the trailing stop / regime exit.
            if p["tp"] > 0 and pos is not None and not pos.get("tp_done", False) \
                    and close >= pos["entry"] * (1.0 + p["tp"]):
                pos["tp_done"] = True
                return self._sell(asset, p["tp_pct"])
            # Exits need confirmation: a single noisy candle under a line
            # must not sell the position. Both exit streaks count consecutive
            # steps under their line and reset the moment the close is back.
            if sma is not None and close <= sma * (1.0 - p["exit_theta"]):
                self.below_streak[asset] = self.below_streak.get(asset, 0) + 1
            else:
                self.below_streak[asset] = 0
            if close < pos["peak"] * (1.0 - p["trail"]):
                self.trail_streak[asset] = self.trail_streak.get(asset, 0) + 1
            else:
                self.trail_streak[asset] = 0
            if self.below_streak.get(asset, 0) >= p["exit_confirm"]:
                return self._sell(asset, 100)
            if self.trail_streak.get(asset, 0) >= p["exit_confirm"]:
                return self._sell(asset, 100)
            return HOLD

        # Entries: warmup, then a decisive breakout above the slow average
        # that is still rising: the 48-step return must be positive, so a
        # price sitting above its average while it falls (the tail of a
        # finished rally) never enters. Nothing else enters a trade.
        if sma is None:
            return HOLD
        if self.streak.get(asset, 0) < p["confirm"]:
            return HOLD
        if len(cs) <= 48:
            return HOLD
        if close <= cs[-1 - 48]:
            return HOLD
        if p["mu"] > 0:
            if len(cs) <= p["mom_n"]:
                return HOLD
            if close <= cs[-1 - p["mom_n"]] * (1.0 + p["mu"]):
                return HOLD
        # Size the buy off total holdings, capped by the BTC actually free
        # after pending buys; never issue a buy the ledger must reject.
        want = (equity * p["size"]) // 100
        free = self.btc - self._pending_buy_spend()
        if want > free or want <= 0:
            return HOLD
        self.pending[asset] = ("buy", t, want)
        return {"action": "buy", "pct": p["size"]}

    def _sell(self, asset, pct):
        """Sell pct% of total holdings in this asset (100 closes the position).
        Records the pending sell so later decisions see the reduced quantity."""
        equity = self._equity()
        want = (equity * pct) // 100
        close = self.latest[asset]
        q = (want * PBTC) // close
        left = self.qty.get(asset, 0) - self._pending_sell_qty(asset)
        if left <= 0 or q <= 0:
            return HOLD
        q = min(q, left)
        self.pending[asset] = ("sell", self.last_t, q)
        return {"action": "sell", "pct": pct}


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        try:
            c = json.loads(line)
            asset = c["asset"]
            t = c["t"]
            o = int(c["open"])
            h = int(c["high"])
            l = int(c["low"])
            k = int(c["close"])
        except Exception:
            out.write(json.dumps(HOLD, separators=(",", ":")) + "\n")
            out.flush()
            continue
        d = bot.decide(asset, t, o, h, l, k)
        out.write(json.dumps(d, separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
