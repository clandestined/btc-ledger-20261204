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
#     disjoint calibration set in validate.py (see STRATEGY.md for the
#     table): the extra 1% of cap over 40 is the slack that keeps the
#     second entry's room at or above the legal 20% minimum as the
#     first position appreciates (the buy fee itself helps room
#     slightly: it is taken out of the quantity received, so a 20% buy
#     marks at ~19.94% of equity).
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
#     filled by step INSURE_STEP (272), the bot buys 20% of ETH -- the
#     first line of every step -- on every ETH line in steps 272-286
#     until one fills, and holds it to the end (exits skipped, the
#     equity brake still applies). Locking to the first-line asset is
#     the hardening: an ETH order rejected for a missing fill candle is
#     proven missing by the very next line (SOL) in that same step, so
#     no attempt ever blocks a later ETH line, and every ETH print in
#     the window is an attempt. Normal SOL/RAY breakout entries are
#     also held from step INSURE_STEP-1 while no trade has filled: a
#     pending SOL/RAY order decided at step 271+ would block the next
#     step's ETH line, and alternating SOL/RAY entries rejected for
#     missing fill candles can block every ETH print in the window
#     (legal patterns, five missing candles per asset, no BTC step
#     missing, ETH printing consecutive pairs, still zero trades;
#     regression tests in validate.py). Guarding only the insurance
#     path itself was not enough; every entry path that can block the
#     guarantee is guarded. The previous design (strongest ETH/SOL
#     from the previous completed step's snapshot, first line seen from
#     step 276; kept behind insure_eth_lock=False for the calibration
#     comparison in validate.py) had blind spots: a SOL/RAY attempt
#     rejected at its fill step could block the remaining lines of that
#     step, and an adversarial legal pattern (11 missing candles, at
#     most 5 per asset, no BTC candle missing) finished with zero
#     trades. With the lock the guarantee is exact and provable: the
#     insurance trade fills iff ETH prints two consecutive candles with
#     the first in steps 272-286. In a graded window ETH and BTC each
#     miss at most 5 of 288 steps (RULES.txt), so with no BTC candle
#     missing in steps 272-287 ETH prints at least 11 of those 16
#     steps, which forces a consecutive pair: fill guaranteed. With
#     BTC candles missing in the window the guarantee holds while ETH
#     prints a consecutive pair, which the budgets still force when at
#     most 2 BTC steps are missing there; beyond that an adversarial
#     pattern can isolate every ETH print (ETH absent on every odd
#     step, split between ETH-missing and BTC-missing) and no ETH
#     order can fill. That remainder is characterised exactly in
#     STRATEGY.md, not claimed away. 15 attempt steps (272-286):
#     earlier than the previous 276/283 timing, which measured a hair
#     better on calibration mean but more than double the zero-trade
#     rate under missing candles. Robustness wins that trade: a
#     zero-trade window scores no prize.
#   * BRAKE: if tracked equity at completed steps falls BRAKE below its
#     peak for BRAKE_CONFIRM completed steps running, it sells every
#     position (one order at a time) and stops entering for the trigger
#     step plus COOLDOWN following steps (25 decision steps at the
#     shipped COOLDOWN=24; the brake lifts at the transition into the
#     step after braking_until),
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
UNIVERSE = ("ETH", "SOL", "RAY")  # line order each step (RULES.txt)
FIRST_ASSET = UNIVERSE[0]  # ETH: first line, insurance lock target
LAST_ASSET = UNIVERSE[-1]  # RAY: last line, rejection blind spot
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
    "cooldown": 24,     # brake spans trigger step + this many following
                        # steps (25 decision steps), then lifts
    "insure_step": 272,  # if no trade has filled by this step, plan insurance
    "insure_urgent": 276,  # ablation path only: first line seen from here;
                        # shipped ETH-lock attempts every ETH line 272-286
    "insure_eth_lock": True,  # insurance buys FIRST_ASSET only (see header)
    "insure_entry_guard": True,  # hold normal non-ETH entries from
                        # insure_step-1 while unfilled, so a pending
                        # SOL/RAY order cannot block ETH attempts;
                        # False is the sensitivity-control ablation
    "insure_avoid_ray": True,  # ablation path only (eth_lock off): planned
                        # winner is ETH/SOL; last-line asset only urgent
    "close_ago_max_back": 8,  # lookback hole tolerance (see _close_ago);
                        # ablation value 4 fails the outage regression
    "ignore_dust_cap": False,  # ablation: exclude dust from cap accounting
    "tp_no_reentry_until_reset": False,  # ablation: full-exit TP, no
                        # re-entry until the entry streak resets
    "dust_pct": 2,      # position <= this % of equity counts as dust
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
        self.insurance_plan = None  # (asset, step) persisted insurance plan
        self.tp_blocked = set()  # ablation: assets barred from re-entry
                                 # after a full-exit TP until streak reset
        self.origin_t = None
        self.prev_completed_step = -1  # last step before the current one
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

    def _close_ago(self, asset, steps_ago, max_back=None):
        """Close `steps_ago` steps before the current step, tolerating a
        missing candle by looking further back. max_back=8 (the shipped
        close_ago_max_back) covers a legal 5-step contiguous outage
        covering the target and the four steps behind it (max_back=4
        returned None there and delayed the entry a step; the outage
        regression in validate.py asserts the on-time entry step and
        fails at max_back=4). None if absent."""
        if max_back is None:
            max_back = self.p["close_ago_max_back"]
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
            was_insurance = pend.get("insurance")
            self.pending = None
            # An insurance buy rejected this way must not waste the
            # step. On the ablation path, replan onto this very line
            # so the insurance branch below retries at once (fill next
            # candle) instead of waiting for the next snapshot. On the
            # shipped ETH-lock path decide() never reads the plan (the
            # attempt rule is asset-based), so writing it would be a
            # dead write; the same ETH line retries via that rule.
            self.insurance_plan = (asset, self.step) \
                if was_insurance and not self.p["insure_eth_lock"] else None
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
                # Entry streak resets too: otherwise a full exit (incl.
                # a full-exit take-profit) re-enters on the same line
                # the sell filled, on a signal from before the exit.
                self.streak[asset] = 0
                if pend.get("tp") and self.p["tp_no_reentry_until_reset"]:
                    self.tp_blocked.add(asset)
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

    def _exposure(self, for_cap=False):
        total = 0
        equity = self._equity() if for_cap and self.p["ignore_dust_cap"] else 0
        for a, q in self.qty.items():
            if q <= 0:
                continue
            val = _value(q, self.latest[a])
            if equity and val * 100 <= equity * self.p["dust_pct"]:
                continue  # dust runner ignored for cap room (ablation)
            total += val
        return total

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
            self.prev_completed_step = prev_step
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
            self.brake_streak += max(0, step - prev_step)  # never negative
        else:
            self.brake_streak = 0
        if self.brake_streak >= p["brake_confirm"]:
            self.braking_until = step + p["cooldown"]
            self.brake_streak = 0

    def _plan_insurance(self, step, prev_step, min_index=0):
        """Plan this step's insurance attempt. Shipped path: ETH-lock;
        decide() attempts on every FIRST_ASSET line by asset alone and
        never reads a plan, so this writes nothing there (a persisted
        plan would be dead state). Ablation path: strongest asset
        from the previous completed
        step's snapshot (closes aligned to prev_step), persisted for
        this step, never re-picked mid-step from mixed-time closes.
        On a same-step replan, min_index is the current line's position
        in UNIVERSE order: assets whose line already passed this step
        are excluded, or the replan can re-pick an asset that cannot
        act until next step and waste the attempt. prev_step is the
        previous completed step, which may be earlier than step-1 when
        whole steps are missing."""
        p = self.p
        if step < p["insure_step"] or step >= LAST_STEP:
            return
        if self.filled_trades > 0 or self.pending is not None:
            return
        if self.insurance_plan is not None:
            return
        if p["insure_eth_lock"]:
            # Locked to the first-line asset; the attempt rule in
            # decide() is asset-based and reads no plan, at any
            # min_index. The next ETH line is the attempt.
            return
        # Planned winner avoids RAY when ETH/SOL are candidates: RAY is
        # the last line of the step, so a pending RAY order rejected for
        # a missing fill candle cannot be detected same-step and blocks
        # ETH/SOL for that whole step (the RAY blind spot). RAY is still
        # bought in the urgent phase if it is the first line seen.
        candidates = [a for a in UNIVERSE[min_index:]
                      if not (p["insure_avoid_ray"] and a == LAST_ASSET)]
        best, best_roc = None, None
        for a in candidates:
            cs = self.closes.get(a, {})
            # Prefer assets actually present at the completed step; their
            # 48-step return is aligned to the same snapshot for all three.
            if prev_step not in cs:
                continue
            base = None
            for s in range(prev_step - 48, prev_step - 57, -1):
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
            for a in candidates:
                if a in self.latest:
                    cs = self.closes.get(a, {})
                    ls = self.latest_step.get(a, prev_step)
                    base = None
                    for s in range(ls - 48, ls - 57, -1):
                        if s in cs:
                            base = cs[s]
                            break
                    if not base or base <= 0:
                        continue  # no base: unknown roc, never default 0.0
                        # (0.0 would beat every falling asset's real roc)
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
        if self.last_t is not None and t < self.last_t:
            return HOLD  # out-of-order line: ignore, never rewind state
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
        # the rest of the step (a buy decided at step 285 whose asset
        # vanished at 286 used to block SOL/RAY at 286 and leave no
        # fillable step). Replan insurance from the previous completed
        # step so this step can still act on the ablation path; under
        # ETH-lock the next ETH line is the attempt.
        if (self.pending is not None
                and t == self.pending["t"] + STEP_MS
                and UNIVERSE.index(asset)
                > UNIVERSE.index(self.pending["asset"])):
            self.pending = None
            self.insurance_plan = None
            self._plan_insurance(step, self.prev_completed_step,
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
            self.tp_blocked.discard(asset)  # fresh breakout may re-enter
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

        # Ablation path only: planned insurance asset missing this
        # step, proven by a later
        # asset's line (ETH, SOL, RAY order): replan same-step from the
        # completed snapshot among assets whose line is still ahead, or
        # fall back to this line (ETH/SOL only; a planned-phase RAY buy
        # would reintroduce the RAY blind spot). Without this the whole
        # step was wasted waiting for a candle that never came.
        if (not p["insure_eth_lock"]
                and self.filled_trades == 0 and self.step >= p["insure_step"]
                and self.step < p["insure_urgent"]
                and self.insurance_plan is not None
                and self.insurance_plan[1] == self.step
                and UNIVERSE.index(asset)
                > UNIVERSE.index(self.insurance_plan[0])):
            self.insurance_plan = None
            self._plan_insurance(self.step, self.prev_completed_step,
                                 min_index=UNIVERSE.index(asset))
            if self.insurance_plan is None and asset != LAST_ASSET:
                self.insurance_plan = (asset, self.step)

        # Insurance trade (see header). Shipped path (eth_lock): every
        # FIRST_ASSET line in the window is an attempt, so a rejection
        # (proven same-step by the next line) never blocks a later
        # attempt. Ablation path: persisted winner on its line, any
        # line once urgent, or an ETH/SOL line as fallback when no plan
        # exists.
        if self.filled_trades == 0 and self.step >= p["insure_step"]:
            if p["insure_eth_lock"]:
                attempt = asset == FIRST_ASSET
            else:
                planned = (self.insurance_plan is not None
                           and self.insurance_plan == (asset, self.step))
                urgent = self.step >= p["insure_urgent"]
                fallback = (self.insurance_plan is None
                            and asset != LAST_ASSET)
                attempt = planned or urgent or fallback
            if attempt and not in_position:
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

        # Insurance entry guard: while no trade has filled, a normal
        # SOL/RAY entry decided at step insure_step-1 or later leaves a
        # pending order blocking the next step's ETH insurance attempt,
        # and alternating rejected SOL/RAY entries can block every ETH
        # print in the window (legal counterexamples in validate.py).
        # Hold non-ETH entries there; ETH entries are themselves
        # attempts and cannot block a later ETH line. Once any trade
        # fills the guard lifts. Zero measured score cost on practice,
        # calibration and holdout (validate.py).
        if (p["insure_eth_lock"] and p["insure_entry_guard"]
                and self.filled_trades == 0
                and self.step >= p["insure_step"] - 1
                and asset != FIRST_ASSET):
            return HOLD

        # Entries: decisive breakout above the slow average, still rising.
        if asset in self.tp_blocked:
            return HOLD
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
        room = (equity * p["max_exposure_pct"]) // 100 - self._exposure(for_cap=True)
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
            if not isinstance(asset, str):
                raise ValueError("asset")
            # t must be a JSON integer: bool is an int subclass and a
            # float would silently truncate, so both hold, as do
            # strings/null; a bad t must never crash or shift decide().
            if type(c["t"]) is not int:
                raise ValueError("t")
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
