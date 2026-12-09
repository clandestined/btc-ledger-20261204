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
#   * Per asset it keeps closes indexed by step (derived from the candle
#     timestamp, so a wholly missing step cannot shift the count), a slow
#     SMA of the close, and the position's peak since entry (initialised
#     to the fill open, then tracked on closes). No
#     lookahead, no randomness, no wall time, no network, no environment
#     reads. Balances are exact integers in pBTC, mirroring the grader's
#     ledger.
#   * At most ONE order is ever unresolved. The grader fills every due
#     order before the next step's first line, but this bot only learns a
#     fill price when that asset's own line arrives, so while an order is
#     pending every other line holds. That keeps the ledger mirror exact:
#     no decision is ever sized off balances that a not-yet-seen fill has
#     already changed. A pending order whose due step passes with no candle
#     for its asset is expired as rejected. Lines arrive ETH, SOL, RAY
#     each step (RULES.txt), so if a later asset's line arrives at the due
#     step, the pending asset's candle is known missing and the order is
#     expired in that same step, freeing the remaining lines to act;
#     otherwise it expires at the next timestamp.
#   * BUY when the close exceeds the slow SMA by THETA for CONFIRM steps
#     running, the close is above the close 48 steps ago (the move is still
#     going up, not the tail of a finished rally), and the close is MU above
#     the close MOM_N steps ago. Size is SIZE% of total holdings, trimmed
#     so aggregate exposure (all positions together) never exceeds
#     MAX_EXPOSURE_PCT of equity at entry: the three assets are correlated,
#     so three 30% positions are one ~90% bet, and a single gap candle
#     would take ~36% of equity. The cap is the pre-committed limit on
#     that damage; no exit rule can undo a gap that has already printed.
#     SIZE=20 with a 41% cap (two legal positions, ~41% worst-case
#     exposure) maximises the stated prior-weighted objective on the
#     calibration set in validate.py (see STRATEGY.md): the extra 1% of
#     cap over 40 is the slack that keeps the second entry's room at or
#     above the legal 20% minimum as the first position appreciates
#     (the buy fee itself helps room slightly: it is taken out of the
#     quantity received, so a 20% buy marks at ~19.94% of equity), and it
#     beats size 22 / cap 45 on prior-weighted and equal-weight mean at
#     a small practice-score cost.
#   * SELL 100% when the close falls back to the slow SMA (regime break) or
#     TRAIL below the position's peak (trailing stop). Once per position,
#     at TP above the entry price, it banks most of the position: the
#     TP_PCT sell is 20% of total equity (the protocol's pct is always of
#     equity, never of the position), which against a 20% position that
#     has risen 5% is roughly 96% of that position, leaving a small
#     runner. The take-profit is marked
#     done only when its sell actually fills: marking it at decision time
#     loses the exit forever if the sell is rejected for a missing candle.
#   * INSURANCE: the bar for a prize is at least one filled trade of the
#     bot's own; forced final liquidation does not count. If no trade has
#     filled by step INSURE_STEP, the bot buys 20% of the asset with the
#     strongest 48-step return and holds it to the end (exits skipped, the
#     equity brake still applies). The winner is chosen from the previous
#     COMPLETED step's snapshot and persisted for the whole next step, then
#     bought on that asset's line. (Choosing afresh on each line from
#     mixed-time closes never buys in a falling market: the asset whose
#     line has not arrived yet always looks strongest, so the "winner"
#     rotates away from every line that could act on it.) If the planned
#     asset has no candle that step, or the order is rejected for a missing
#     next candle, it replans from the next completed snapshot and retries
#     (same-step, when a later asset's line proves the candle missing);
#     from step INSURE_URGENT it buys the first asset line it sees. The
#     window opens at step 276 (planned winner) and turns urgent at 283,
#     giving 11 attempt steps: later than the earlier 272/276 timing,
#     which it beats on calibration (1,100 windows, prior-weighted
#     0.9930 vs 0.9927, zero-fill 0 for both) because a normal breakout
#     entry gets longer to fire first and a falling market is held for
#     fewer steps; still early enough that several consecutive missing
#     candles or repeated fill-step rejections leave a fill. It is not
#     an absolute guarantee: an order fills only if its asset prints
#     the next candle too, so if no asset prints two consecutive
#     candles inside steps 276-287 (e.g. one isolated candle then
#     blackout), no order can fill and no bot could trade; the claim
#     in the docs is stated with that limit.
#   * BRAKE: if tracked equity at completed steps falls BRAKE below its
#     peak for BRAKE_CONFIRM completed steps running, it sells every
#     position (one order at a time) and stops entering for COOLDOWN steps,
#     then re-arms with the peak reset to current equity. The streak counts
#     completed steps once each, never lines: two asset lines inside one
#     timestamp are one step of evidence, not two. The brake is a slide
#     limiter, NOT a drawdown cap: it can only react after a fall has
#     printed, so a one-candle gap through it still costs roughly
#     exposure x gap. The exposure cap above is what bounds that cost.
#   * No position is entered before step MIN_SMA-1 (= SLOW-1) of warmup.
#     Warmup timing and missing-candle tolerance are separate checks
#     (see _sma_slow): up to SMA_TOLERANCE holes inside the SMA window
#     are tolerated, so one missing candle cannot blind the bot for
#     the 192 steps the hole takes to roll out of the window.
#     A warm-started SMA (averaging the closes available from step 96/128/
#     160) was compared on the calibration set in validate.py and lost on
#     practice, on calibration mean, and even on the early-rally regime it
#     was meant to help: a shorter average is a noisier breakout line, and
#     the chop entries it admits cost more than the early rallies it
#     catches. The 48h blindness is kept, now as a measured choice.
#     No order is sent at step 287 or later (it cannot fill).
#
# Deterministic: the same candles always give the same decisions.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
FEE_BPS = 30
BPS = 10_000
UNIVERSE = ("ETH", "SOL", "RAY")
LAST_STEP = 287  # orders decided here cannot fill
# The final window's first candle closes 2026-12-11T12:15Z (RULES.txt).
# When input timestamps fall in that window the step index is absolute, so
# even missing opening steps cannot shift the count; any other window
# (e.g. practice) is indexed from its first timestamp, with gaps counted.
FINAL_FIRST_T = 1796991300000  # 2026-12-11T12:15:00Z in ms
FINAL_LAST_T = FINAL_FIRST_T + LAST_STEP * STEP_MS

PARAMS = {
    "slow": 192,        # slow SMA window in candles (48h)
    "min_sma": 192,     # warmup: SMA usable from step min_sma-1 (see below)
    "sma_tolerance": 16,  # missing closes tolerated inside the SMA window
    "theta": 0.02,      # entry: close must exceed the slow SMA by this fraction
    "confirm": 2,       # entry: that must hold for this many steps running
    "exit_theta": 0.0,  # exit: close back at/below slow SMA x (1 - exit_theta)
    "mom_n": 12,        # momentum lookback in candles (3h)
    "mu": 0.003,        # close must exceed the close mom_n ago by this fraction
    "trail": 0.025,     # trailing stop: sell if close falls this far under peak
    "exit_confirm": 1,  # exit signals must hold for this many steps running
    "tp": 0.05,         # take-profit: 0 disables; else sell TP_PCT at this gain
    "tp_pct": 20,       # TP sell pct OF EQUITY (protocol pct), ~96% of a
                        # 20% position up 5%; legal minimum, cannot be less
    "size": 20,         # buy size, percent of total holdings
    "max_exposure_pct": 41,  # aggregate position value cap, % of equity
    "brake": 0.03,      # completed-step equity drawdown that triggers brake
    "brake_confirm": 2,  # ... holding for this many completed steps running
    "cooldown": 24,     # brake length in steps (6h)
    "insure_step": 276,  # if no trade has filled by this step, plan insurance
    "insure_urgent": 283,  # from here, buy first asset line seen if unfilled
}

HOLD = {"action": "hold"}


def _after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


def _value(qty, price):
    return (qty * price) // PBTC


class Bot:
    """One bot instance. Holds per-asset indicator state and an exact mirror
    of the grader's ledger for its own positions (integer pBTC)."""

    def __init__(self, params=None):
        p = dict(PARAMS)
        if params:
            p.update(params)
        self.p = p
        self.btc = PBTC  # 1 BTC start, integer pBTC
        self.qty = {}    # asset -> integer quantity (1e-12 units)
        self.latest = {}  # asset -> latest close (int pBTC)
        self.latest_step = {}  # asset -> step of latest close
        self.closes = {}  # asset -> {step: close}
        # At most one unresolved order, ever:
        # {"asset","side","t","step","amount","insurance","tp"}; amount is
        # spend (buy) or quantity (sell), exactly as the grader settles it.
        # "tp" marks a take-profit sell so tp_done is set on fill, not on
        # decision (a rejected TP sell must retry, not vanish).
        self.pending = None
        self.position = {}  # asset -> {"peak","entry","tp_done","insurance"}
        self.streak = {}    # asset -> steps close beat SMA x (1+theta)
        self.below_streak = {}
        self.trail_streak = {}
        self.peak_equity = PBTC
        self.braking_until = -1  # step index; -1 means not braking
        self.brake_streak = 0    # completed steps equity sat under the line
        self.filled_trades = 0   # fills of the bot's own orders (prize bar)
        self.insurance_plan = None  # (asset, step) persisted winner
        self.origin_t = None
        self.step = -1
        self.last_t = None

    # -- step indexing ------------------------------------------------------
    def _step_of(self, t):
        if FINAL_FIRST_T <= t <= FINAL_LAST_T:
            return (t - FINAL_FIRST_T) // STEP_MS
        if self.origin_t is None:
            self.origin_t = t
        return (t - self.origin_t) // STEP_MS

    # -- indicators ---------------------------------------------------------
    def _sma_slow(self, asset):
        """Mean of closes present in the last SLOW steps. Warmup and
        missing-candle tolerance are separate checks: the SMA is usable
        from step MIN_SMA-1 (the warmup choice), provided at least
        MIN_SMA - SMA_TOLERANCE closes are present in the window.
        Requiring a full unbroken MIN_SMA closes (the old check, with
        SLOW == MIN_SMA == 192) meant ONE missing candle blinded the
        bot for up to 192 steps while the hole rolled through the
        window: dropping a single practice candle cut the score to
        ~1.001 with zero normal buys. None before warmup, if the
        current step is missing, or if holes exceed the tolerance."""
        n = self.p["slow"]
        cs = self.closes.get(asset, {})
        if self.step not in cs or self.step < self.p["min_sma"] - 1:
            return None
        vals = [cs[s] for s in range(max(0, self.step - n + 1), self.step + 1)
                if s in cs]
        if len(vals) < max(1, self.p["min_sma"] - self.p["sma_tolerance"]):
            return None
        return sum(vals) / len(vals)

    def _close_ago(self, asset, steps_ago, max_back=4):
        """Close `steps_ago` steps before the current step, tolerating a
        missing candle by looking a few steps further back. None if absent."""
        cs = self.closes.get(asset, {})
        target = self.step - steps_ago
        for s in range(target, target - max_back - 1, -1):
            if s in cs:
                return cs[s]
        return None

    # -- ledger mirror ------------------------------------------------------
    def _apply_pending_fill(self, open_):
        """Settle the pending order at this candle's open. Called only on
        the pending asset's line at its due step, which is exactly when the
        fill price becomes known to the bot."""
        pend = self.pending
        asset = pend["asset"]
        if open_ <= 0:
            # Defensive: a non-positive fill open cannot settle; treat
            # as rejected (no state marked done) instead of dividing
            # by it. The signal re-arms and retries on a later line.
            self.pending = None
            self.insurance_plan = None
            return
        if pend["side"] == "buy":
            q = (_after_fee(pend["amount"]) * PBTC) // open_
            if q > 0:
                self.btc -= pend["amount"]
                self.qty[asset] = self.qty.get(asset, 0) + q
                self.position[asset] = {
                    # Peak starts at the fill open, not the pre-entry
                    # close: on a gap-down entry the old close sits above
                    # the fill, and the trailing stop would fire at once
                    # on a position that has not fallen since entry.
                    "peak": open_,
                    "entry": open_,
                    "tp_done": False,
                    "insurance": pend["insurance"],
                }
                self.filled_trades += 1
            # q == 0: rejected at the fill, no BTC taken (grader rule).
        else:  # sell
            gross = _value(pend["amount"], open_)
            self.btc += _after_fee(gross)
            self.qty[asset] = self.qty.get(asset, 0) - pend["amount"]
            if self.qty.get(asset, 0) <= 0:
                self.position.pop(asset, None)
                # Exit streaks belong to the closed position; a fresh
                # position in this asset must not inherit them.
                self.below_streak[asset] = 0
                self.trail_streak[asset] = 0
            elif pend.get("tp") and asset in self.position:
                # Mark the take-profit done only now that it has filled.
                self.position[asset]["tp_done"] = True
            self.filled_trades += 1
        self.pending = None

    def _equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += _value(q, self.latest[a])
        return e

    def _exposure(self):
        return sum(_value(q, self.latest[a])
                   for a, q in self.qty.items() if q > 0)

    # -- completed-step bookkeeping -----------------------------------------
    def _on_new_step(self, step, t):
        """Runs once per new timestamp, before the current line is applied.
        At this point latest closes and balances describe the previous
        completed step exactly (a due fill at this step's opens has not
        been mirrored yet, and does not belong to that step's equity)."""
        prev_step = self.step
        # Expire a pending order whose due step has passed: its asset had
        # no candle at the due step, so the grader rejected it.
        if self.pending is not None and self.pending["t"] + STEP_MS < t:
            self.pending = None
            self.insurance_plan = None
        # A persisted insurance plan only lives for its planned step; if
        # that asset never got a line, replan below from the new snapshot.
        if self.insurance_plan is not None and self.insurance_plan[1] < step:
            self.insurance_plan = None

        if prev_step >= 0:
            self._evaluate_brake(step, prev_step)
            self._plan_insurance(step, prev_step)
        self.step = step
        self.last_t = t

    def _evaluate_brake(self, step, prev_step):
        """Update peak / brake streak once for the completed step(s).
        Wholly missing steps share the same latest closes, so they count
        as further completed steps at the same equity."""
        p = self.p
        equity = self._equity()
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.braking_until >= 0:
            if step > self.braking_until:
                # Brake lifted: re-arm peak at current equity so the same
                # drawdown cannot re-trigger it at once.
                self.peak_equity = equity
                self.braking_until = -1
                self.brake_streak = 0
            return
        if equity < self.peak_equity * (1.0 - p["brake"]):
            self.brake_streak += step - prev_step
        else:
            self.brake_streak = 0
        if self.brake_streak >= p["brake_confirm"]:
            self.braking_until = step + p["cooldown"]
            self.brake_streak = 0

    def _plan_insurance(self, step, prev_step, min_index=0):
        """Pick the insurance winner from the previous completed step's
        snapshot (all closes aligned to prev_step) and persist it for this
        step. Never re-picked mid-step from mixed-time closes. On a
        same-step replan, min_index is the current line's position in
        UNIVERSE order: assets whose line already passed this step are
        excluded, or the replan can re-pick an asset that cannot act
        until next step and waste the attempt."""
        p = self.p
        if step < p["insure_step"] or step >= LAST_STEP:
            return
        if self.filled_trades > 0 or self.pending is not None:
            return
        if self.insurance_plan is not None:
            return
        best, best_roc = None, None
        for a in UNIVERSE[min_index:]:
            cs = self.closes.get(a, {})
            # Prefer assets actually present at the completed step; their
            # 48-step return is aligned to the same snapshot for all three.
            if prev_step not in cs:
                continue
            base = None
            for s in range(prev_step - 48, prev_step - 53, -1):
                if s in cs:
                    base = cs[s]
                    break
            if base is None or base <= 0:
                continue
            roc = cs[prev_step] / base - 1.0
            if best_roc is None or roc > best_roc:
                best, best_roc = a, roc
        if best is None:
            # No aligned snapshot (e.g. every asset missing last step):
            # fall back to latest closes; the urgency rule still forces
            # an attempt on the first line seen from INSURE_URGENT.
            for a in UNIVERSE[min_index:]:
                if a in self.latest:
                    roc = 0.0
                    cs = self.closes.get(a, {})
                    ls = self.latest_step.get(a, prev_step)
                    base = cs.get(ls - 48)
                    if base:
                        roc = self.latest[a] / base - 1.0
                    if best_roc is None or roc > best_roc:
                        best, best_roc = a, roc
        if best is not None:
            self.insurance_plan = (best, step)

    # -- decision ------------------------------------------------------------
    def decide(self, asset, t, open_, high, low, close):
        if asset not in UNIVERSE:
            return HOLD  # defensive: unknown asset, ignore the line
        p = self.p
        step = self._step_of(t)
        if self.last_t is None:
            self.step = step
            self.last_t = t
            # First line already deep into the window (missing openings):
            # no completed snapshot exists, urgency rule covers the end.
        elif t != self.last_t:
            self._on_new_step(step, t)

        # Same-step expiry: lines arrive ETH, SOL, RAY each step
        # (RULES.txt), so a later asset's line at the pending order's due
        # step proves the pending asset's candle is missing and the
        # grader rejected the order. Expire it now instead of blocking
        # the rest of the step (an insurance buy decided at step 285
        # whose asset vanished at 286 used to block SOL/RAY at 286 and
        # leave no fillable step). Replan insurance from the completed
        # snapshot so this step can still act; in the urgent phase the
        # insurance branch buys the first line seen regardless of plan.
        if (self.pending is not None
                and t == self.pending["t"] + STEP_MS
                and UNIVERSE.index(asset)
                > UNIVERSE.index(self.pending["asset"])):
            self.pending = None
            self.insurance_plan = None
            self._plan_insurance(step, step - 1,
                                 min_index=UNIVERSE.index(asset))

        # Settle the pending order if this is its asset at its due step.
        if (self.pending is not None and self.pending["asset"] == asset
                and t == self.pending["t"] + STEP_MS):
            self._apply_pending_fill(open_)

        if close <= 0:
            return HOLD  # defensive: never mark equity/SMA off a bad close
        gap = step - self.latest_step.get(asset, step)
        self.latest[asset] = close
        self.latest_step[asset] = step
        self.closes.setdefault(asset, {})[step] = close
        if gap > 1:
            # Streaks are consecutive steps; a missing candle breaks them.
            self.streak[asset] = 0
            self.below_streak[asset] = 0
            self.trail_streak[asset] = 0

        pos = self.position.get(asset)
        if pos is not None and close > pos["peak"]:
            pos["peak"] = close

        # Indicator streaks update on every line of this asset, even when
        # the decision itself must hold (pending order elsewhere, brake),
        # so they stay truthful for the next actionable step.
        sma = self._sma_slow(asset)
        if sma is not None and close > sma * (1.0 + p["theta"]):
            self.streak[asset] = self.streak.get(asset, 0) + 1
        else:
            self.streak[asset] = 0
        if pos is not None:
            if sma is not None and close <= sma * (1.0 - p["exit_theta"]):
                self.below_streak[asset] = self.below_streak.get(asset, 0) + 1
            else:
                self.below_streak[asset] = 0
            if close < pos["peak"] * (1.0 - p["trail"]):
                self.trail_streak[asset] = self.trail_streak.get(asset, 0) + 1
            else:
                self.trail_streak[asset] = 0

        # One unresolved order blocks every other decision: balances a
        # not-yet-seen fill has changed must never size an order.
        if self.pending is not None:
            return HOLD
        # No order at the last step can ever fill.
        if self.step >= LAST_STEP:
            return HOLD

        equity = self._equity()
        in_position = self.qty.get(asset, 0) > 0
        braking = self.braking_until >= 0

        if braking:
            if in_position:
                return self._sell(asset, 100, t)
            return HOLD

        # Insurance trade (see header): persisted winner on its line, or
        # any line once urgent. Retries happen via replanning after a
        # missing-candle rejection expires the pending order.
        if self.filled_trades == 0 and self.step >= p["insure_step"]:
            planned = (self.insurance_plan is not None
                       and self.insurance_plan == (asset, self.step))
            urgent = self.step >= p["insure_urgent"]
            if (planned or urgent) and not in_position:
                want = (equity * 20) // 100
                if 0 < want <= self.btc:
                    self.pending = {"asset": asset, "side": "buy", "t": t,
                                    "step": self.step, "amount": want,
                                    "insurance": True, "tp": False}
                    self.insurance_plan = None
                    return {"action": "buy", "pct": 20}

        if in_position:
            if pos is None:
                return HOLD  # cannot happen; never crash the run
            if pos.get("insurance"):
                return HOLD  # held to the end; brake above still applies
            if p["tp"] > 0 and not pos.get("tp_done", False) \
                    and close >= pos["entry"] * (1.0 + p["tp"]):
                # tp_done is set in _apply_pending_fill when this sell
                # fills; if it is rejected (missing candle) the pending
                # order expires and this branch simply fires again.
                return self._sell(asset, p["tp_pct"], t, tp=True)
            if self.below_streak.get(asset, 0) >= p["exit_confirm"]:
                return self._sell(asset, 100, t)
            if self.trail_streak.get(asset, 0) >= p["exit_confirm"]:
                return self._sell(asset, 100, t)
            return HOLD

        # Entries: decisive breakout above the slow average, still rising.
        if sma is None or self.streak.get(asset, 0) < p["confirm"]:
            return HOLD
        base48 = self._close_ago(asset, 48)
        if base48 is None or close <= base48:
            return HOLD
        if p["mu"] > 0:
            base_mom = self._close_ago(asset, p["mom_n"])
            if base_mom is None or close <= base_mom * (1.0 + p["mu"]):
                return HOLD
        # Size off total holdings, trimmed by the aggregate exposure cap
        # and by BTC actually free; never issue a buy the ledger rejects,
        # and never a pct below the legal 20.
        room = (equity * p["max_exposure_pct"]) // 100 - self._exposure()
        pct = min(p["size"], (room * 100) // equity) if equity > 0 else 0
        if pct < 20:
            return HOLD
        want = (equity * pct) // 100
        if want <= 0 or want > self.btc:
            return HOLD
        self.pending = {"asset": asset, "side": "buy", "t": t,
                        "step": self.step, "amount": want,
                        "insurance": False, "tp": False}
        return {"action": "buy", "pct": pct}

    def _sell(self, asset, pct, t, tp=False):
        """Sell pct% of total holdings (100 closes the position in
        practice: the amount asked exceeds any single position). Records
        the single pending sell so no other order is sized meanwhile."""
        equity = self._equity()
        want = (equity * pct) // 100
        close = self.latest[asset]
        if close <= 0:
            return HOLD
        q = (want * PBTC) // close
        left = self.qty.get(asset, 0)
        if left <= 0 or q <= 0:
            return HOLD
        q = min(q, left)
        self.pending = {"asset": asset, "side": "sell", "t": t,
                        "step": self.step, "amount": q, "insurance": False,
                        "tp": tp}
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
