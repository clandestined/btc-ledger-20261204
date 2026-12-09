"""Deterministic validation harness for the BTC Ledger bot (not run by the
entry; main.py never imports this).

Why it exists: the original validation was one real practice window plus
3-5 synthetic seeds per regime, which cannot distinguish a robust bot from
a lucky one. This harness runs many seeded synthetic windows across
regimes (chop, up, down, flat, rally-then-crash, crash-then-rally, early
rally, gap crash, missing candles) through an exact-integer port of the
grader's ledger, plus hard checks for the failure modes that matter:

  * insurance: uniform -10% / -28.7% / flat windows must still produce at
    least one filled own trade (the prize bar). Insurance is locked to
    ETH, the first line of each step, so it fills iff ETH prints two
    consecutive candles with the first in steps 272-286: guaranteed in
    legal windows (ETH and BTC each miss at most 5 of 288 steps) with at
    most 2 BTC steps missing in 272-287, with the exact remainder
    (ETH prints isolated by ETH/BTC missing steps) characterised and
    tested, including an adversarial 11-drop legal pattern that beat
    the previous strongest-asset design, legal counterexamples where
    alternating normal SOL/RAY breakout entries (rejected for missing
    fill candles) block every ETH print until the entry guard holds
    them from step 271 while unfilled, and 5,000 random legal patterns
    including BTC-missing steps (with the lock-off design run on the
    same sweeps for comparison, and per-trial equivalence between
    zero-fill and the no-consecutive-ETH-print remainder asserted);
  * take-profit: a TP sell rejected for a missing candle must retry and
    fill (tp_done is marked on fill, not on decision);
  * stale pending: an order whose asset vanishes at its due step must
    expire in that same step once a later asset's line (ETH, SOL, RAY
    order) proves the candle missing, so the other assets can still act
    that step (asserted by exact buy step, so delayed expiry fails);
  * peak init: a position's peak starts at the fill open, not the
    pre-entry close, so a gap-down entry does not instantly trail-stop;
  * dropped candles: one missing candle (whole step or single asset)
    must not blind the slow SMA for the 192 steps the hole rolls
    through its window (warmup timing and hole tolerance are separate
    checks); practice with dropped candles still buys normally;
  * insurance plan: ETH-lock plans ETH only, and a same-step replan
    after ETH's line passed plans nothing that step (min_index);
  * defensive guards: unknown asset and non-positive open/close hold
    instead of raising; exit streaks reset when a position closes;
  * determinism: two runs over the same window, byte-identical decisions;
  * gap: a -40% one-candle gap after a rally (drawdown is bounded by the
    exposure cap, not by the brake, which can only react afterwards).

Seed discipline: calibration window seeds (base 20000, 30/regime, seeds
20000-49333) are for choosing between parameter variants (ablations run
on the same calibration windows); holdout window seeds (base 200000,
30/regime, seeds 200000-229333) are reported only, never tuned on. The
ranges are provably disjoint and checks() asserts it for EVERY seed
range used in this file: calibration, holdout, insurance robustness
(300000-300499), legal missing patterns (310000-310999 no-BTC,
320000-324999 including BTC-missing, 330000-330999 exactly-2-BTC), and the determinism window
(424242); the gap-crash config rows reuse calibration seed values.
An earlier 1,100-window sweep at seed_base=20000 with 110/regime reached
seed 129333 and silently overlapped the old 90000s holdout 300/300, so
every number in STRATEGY.md/README.md is now reproduced by a command in
this file on disjoint seeds. Practice-window replay needs the kit
dataset: pass --kit <kit-dir>.

Usage:
  python3 validate.py checks
  python3 validate.py calibration [--kit <kit-dir>]
  python3 validate.py holdout [--kit <kit-dir>]
  python3 validate.py all --kit <kit-dir>
"""
import gzip
import hashlib
import json
import random
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import main as botmod  # noqa: E402

UNIVERSE = ["ETH", "SOL", "RAY"]
PBTC = 10 ** 12
STEP_MS = 15 * 60_000
BASE_T = 1796084100000  # practice first close; synthetic windows reuse it
VOLS = {"ETH": 0.0031, "SOL": 0.0037, "RAY": 0.0046}  # practice-measured
SCALE = {"ETH": 0.028, "SOL": 0.0012, "RAY": 0.000023}
CALIBRATION_SEED_BASE = 20000
CALIBRATION_SEEDS = 30
HOLDOUT_SEED_BASE = 200000
HOLDOUT_SEEDS = 30
ROBUSTNESS_SEED_BASE = 300000
ROBUSTNESS_PATTERNS = 500
LEGAL_SEED_BASE = 310000        # random legal patterns, no BTC missing
LEGAL_PATTERNS = 1000
LEGAL_BTC_SEED_BASE = 320000    # random legal patterns incl. BTC missing
LEGAL_BTC_PATTERNS = 5000
LEGAL_BTC2_SEED_BASE = 330000   # random legal patterns, exactly 2 BTC missing
LEGAL_BTC2_PATTERNS = 1000
DETERMINISM_SEED = 424242


def seed_set(seed_base, seeds_per_regime):
    """Every window seed evaluate() will use at this base/size."""
    return {seed_base + 1000 * s + 37 * i
            for s in range(seeds_per_regime) for i in range(10)}


def assert_seed_disjointness():
    """Every seed range used anywhere in this file, pairwise disjoint:
    calibration and holdout evaluate() windows, insurance-robustness
    patterns, legal missing patterns (no-BTC and BTC-including), and
    the determinism window. Ablation variants run on the calibration
    windows; the gap-crash config rows at the end of checks() reuse
    calibration seed values (20000 + 1000*s), asserted as a subset.
    synth_missing's internal seed+777 is a hole-placement RNG derived
    from its window seed, not a separate window range."""
    calib = seed_set(CALIBRATION_SEED_BASE, CALIBRATION_SEEDS)
    hold = seed_set(HOLDOUT_SEED_BASE, HOLDOUT_SEEDS)
    ranges = {
        "calibration": calib,
        "holdout": hold,
        "robustness": set(range(ROBUSTNESS_SEED_BASE,
                                ROBUSTNESS_SEED_BASE + ROBUSTNESS_PATTERNS)),
        "legal": set(range(LEGAL_SEED_BASE,
                           LEGAL_SEED_BASE + LEGAL_PATTERNS)),
        "legal_btc": set(range(LEGAL_BTC_SEED_BASE,
                               LEGAL_BTC_SEED_BASE + LEGAL_BTC_PATTERNS)),
        "legal_btc2": set(range(LEGAL_BTC2_SEED_BASE,
                                LEGAL_BTC2_SEED_BASE + LEGAL_BTC2_PATTERNS)),
        "determinism": {DETERMINISM_SEED},
    }
    names = sorted(ranges)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert not (ranges[a] & ranges[b]), f"seed overlap {a}/{b}"
    gap_config = {CALIBRATION_SEED_BASE + 1000 * s for s in range(10)}
    assert gap_config <= calib, "gap config seeds outside calibration"
    return calib, hold


# ---------------------------------------------------------------- engine
def _value(qty, price):
    return (qty * price) // PBTC


def _after_fee(x):
    return (x * 9970) // 10000


class Engine:
    """Exact-integer port of the grader ledger (RULES.txt): orders fill at
    the next step's opens before that step's first line, in decision
    order; missing next candle or last-step order is rejected; final
    liquidation at latest closes is not a trade."""

    def __init__(self, steps):
        self.steps = steps
        self.btc = PBTC
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {}
        self.curve = [PBTC]
        self.trades = 0
        self.rejected = 0
        self.pending = []
        self.max_positions = 0

    def equity(self):
        return self.btc + sum(_value(q, self.latest[a])
                               for a, q in self.qty.items() if q > 0)

    def run(self, decide):
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self._fill(step)
            for cd in step:
                self.latest[cd["asset"]] = cd["c"]
                self._decide(k, cd, decide(cd), k == last)
            self.max_positions = max(
                self.max_positions,
                sum(1 for q in self.qty.values() if q > 0))
            self.curve.append(self.equity())
        self.rejected += len(self.pending)
        self.pending = []
        for a in UNIVERSE:
            if self.qty[a]:
                self.btc += _after_fee(_value(self.qty[a], self.latest[a]))
                self.qty[a] = 0
        self.curve.append(self.btc)
        return self

    def _decide(self, k, cd, d, is_last):
        if not isinstance(d, dict) or d.get("action") == "hold":
            return
        pct = d.get("pct")
        if d.get("action") not in ("buy", "sell") or not isinstance(pct, int) \
                or pct < 20 or pct > 100 or is_last:
            self.rejected += 1
            return
        want = (self.equity() * pct) // 100
        if d["action"] == "buy":
            waiting = sum(p["amount"] for p in self.pending
                          if p["side"] == "buy")
            if want > self.btc - waiting:
                self.rejected += 1
                return
            self.pending.append({"asset": cd["asset"], "side": "buy",
                                 "amount": want})
            return
        selling = sum(p["amount"] for p in self.pending
                      if p["side"] == "sell" and p["asset"] == cd["asset"])
        left = self.qty[cd["asset"]] - selling
        q = (want * PBTC) // cd["c"] if cd["c"] > 0 else 0
        if left <= 0 or q == 0:
            self.rejected += 1
            return
        self.pending.append({"asset": cd["asset"], "side": "sell",
                             "amount": min(q, left)})

    def _fill(self, step):
        opens = {cd["asset"]: cd["o"] for cd in step}
        for p in self.pending:
            open_ = opens.get(p["asset"])
            if open_ is None or open_ <= 0:
                self.rejected += 1
                continue
            if p["side"] == "buy":
                q = (_after_fee(p["amount"]) * PBTC) // open_
                if q == 0:
                    self.rejected += 1
                    continue
                self.btc -= p["amount"]
                self.qty[p["asset"]] += q
            else:
                self.btc += _after_fee(_value(p["amount"], open_))
                self.qty[p["asset"]] -= p["amount"]
            self.trades += 1
        self.pending = []

    def score(self):
        peak, num, den = self.curve[0], 1, 1
        for e in self.curve:
            peak = max(peak, e)
            if e * den < num * peak:
                num, den = e, peak
        final = self.curve[-1]
        return {
            "final": final / PBTC,
            "score": (final * num // den) / PBTC,
            "dd": 1.0 - num / den,
            "trades": self.trades,
            "rejected": self.rejected,
        }


def run_bot(steps, params=None):
    bot = botmod.Bot(params)
    decisions = []

    def decide(cd):
        d = bot.decide(cd["asset"], cd["t"], cd["o"], cd["h"], cd["l"], cd["c"])
        decisions.append(json.dumps(d, separators=(",", ":")))
        return d

    eng = Engine(steps).run(decide)
    return eng.score(), decisions, eng


# ---------------------------------------------------------------- windows
def _steps_from_closes(closes, opens=None, drop=None):
    """closes: asset -> list of 288 ratio closes. drop: set of (step, asset)
    lines to omit (missing candles); a step may end up empty."""
    steps = []
    for k in range(288):
        step = []
        for a in UNIVERSE:
            if drop and (k, a) in drop:
                continue
            c = closes[a][k]
            o = opens[a][k] if opens else (closes[a][k - 1] if k else 1.0)
            ci, oi = int(c * SCALE[a] * PBTC), int(o * SCALE[a] * PBTC)
            step.append({"asset": a, "t": BASE_T + k * STEP_MS, "o": oi,
                         "h": max(ci, oi), "l": min(ci, oi), "c": ci})
        steps.append(step)
    return steps


def synth(seed, regime):
    """Seeded synthetic window. Shared factor (correlated assets) plus
    idiosyncratic noise at practice volatilities; drift schedule per
    regime with small per-seed jitter so seeds are not clones."""
    rng = random.Random(seed)
    segments = {
        "chop": [(288, 0.0)],
        "flat": [(288, 0.0)],
        "up": [(288, 0.00035)],
        "down": [(288, -0.00035)],
        "rally_late": [(228, 0.0), (60, 0.0016)],
        "rally_crash": [(144, 0.00055), (144, -0.00055)],
        "crash_rally": [(144, -0.00055), (144, 0.00055)],
        "early_rally": [(24, 0.0), (72, 0.0013), (192, -0.0001)],
        "gap_crash": [(228, 0.0), (36, 0.0022), (24, 0.0)],
    }[regime]
    drifts = []
    for n, d in segments:
        drifts += [d * rng.uniform(0.85, 1.15)] * n
    vol_scale = 0.15 if regime == "flat" else 1.0
    closes = {}
    common = [rng.gauss(0, 1) for _ in range(288)]
    for a in UNIVERSE:
        p, series = 1.0, []
        for k, d in enumerate(drifts):
            shock = (common[k] * 0.7 + rng.gauss(0, 1) * 0.7) \
                * VOLS[a] * vol_scale
            p *= max(0.5, 1.0 + d + shock)
            series.append(p)
        closes[a] = series
    opens = None
    drop = None
    if regime == "gap_crash":
        # One-candle -40% gap at step 264: open and close both gap, so no
        # exit rule can dodge it; only pre-committed exposure bounds it.
        opens = {a: [closes[a][k - 1] if k else 1.0 for k in range(288)]
                 for a in UNIVERSE}
        for a in UNIVERSE:
            for k in range(264, 288):
                closes[a][k] *= 0.6
            opens[a][264] = closes[a][263] * 0.6
            for k in range(265, 288):
                opens[a][k] = closes[a][k - 1]
    return _steps_from_closes(closes, opens, drop)


def synth_missing(seed):
    """Down/chop window with ~2% of asset lines and two whole steps
    missing: step counting, pending expiry and insurance retry under
    holes in the feed."""
    steps = synth(seed, "down")
    rng = random.Random(seed + 777)
    out = []
    for k, step in enumerate(steps):
        if k in (150, 277):
            out.append([])
            continue
        out.append([cd for cd in step if rng.random() > 0.02])
    return out


def uniform(total_return):
    """Noiseless uniform path for all assets (insurance worst case)."""
    factor = (1.0 + total_return) ** (1.0 / 288)
    closes = {a: [factor ** (k + 1) for k in range(288)] for a in UNIVERSE}
    return _steps_from_closes(closes)


def load_practice(kit_dir):
    """Kit practice dataset, BTC-quoted exactly as the grader does."""
    candles = Path(kit_dir) / "dataset" / "candles"

    def load(asset):
        with gzip.open(candles / f"{asset}.ndjson.gz", "rt") as f:
            return [json.loads(line) for line in f]

    btc = load("BTC")
    series = {a: load(a) for a in UNIVERSE}
    steps = []
    for k in range(288):
        step = []
        for a in UNIVERSE:
            x, b = series[a][k], btc[k]
            assert x["t"] == b["t"]
            o = int(x["o"]) * PBTC // int(b["o"])
            c = int(x["c"]) * PBTC // int(b["c"])
            h = max(o, c, int(x["h"]) * PBTC // int(b["l"]))
            l = min(o, c, int(x["l"]) * PBTC // int(b["h"]))
            step.append({"asset": a, "t": x["t"], "o": o, "h": h, "l": l,
                         "c": c})
        steps.append(step)
    return steps


REGIMES = ["chop", "flat", "up", "down", "rally_late", "rally_crash",
           "crash_rally", "early_rally", "gap_crash", "missing"]


def window_for(regime, seed):
    return synth_missing(seed) if regime == "missing" else synth(seed, regime)


def evaluate(params, seed_base, seeds_per_regime):
    rows = {}
    for i, regime in enumerate(REGIMES):
        scores, dds, trades, zero, two_pos = [], [], [], 0, 0
        for s in range(seeds_per_regime):
            steps = window_for(regime, seed_base + 1000 * s + 37 * i)
            r, _, eng = run_bot(steps, params)
            scores.append(r["score"])
            dds.append(r["dd"])
            trades.append(r["trades"])
            zero += 1 if r["trades"] == 0 else 0
            two_pos += 1 if eng.max_positions >= 2 else 0
        rows[regime] = {
            "mean": statistics.mean(scores),
            "worst": min(scores),
            "dd": statistics.mean(dds),
            "trades": statistics.mean(trades),
            "zero_fill": zero,
            "two_pos": two_pos,
            "worst_dd": max(dds),
        }
    rows["_overall"] = {
        "mean": statistics.mean(r["mean"] for r in rows.values()),
        "worst_regime_mean": min(r["mean"] for r in rows.values()),
        "worst_seed": min(r["worst"] for r in rows.values()),
        "zero_fill": sum(r["zero_fill"] for r in rows.values()),
        "two_pos": sum(r["two_pos"] for r in rows.values()),
        "worst_dd": max(r["worst_dd"] for r in rows.values()),
    }
    return rows


def print_rows(title, rows):
    print(title)
    for regime in REGIMES:
        r = rows[regime]
        print(f"  {regime:<12} mean={r['mean']:.4f} worst={r['worst']:.4f} "
              f"dd={r['dd']:.2%} trades={r['trades']:.1f} "
              f"zero_fill={r['zero_fill']}")
    o = rows["_overall"]
    print(f"  OVERALL mean={o['mean']:.4f} "
          f"worst_regime={o['worst_regime_mean']:.4f} "
          f"worst_seed={o['worst_seed']:.4f} zero_fill={o['zero_fill']}")


def insurance_robustness(params, p_missing=0.40, n=500):
    """Zero-trade rate on a uniform -10% window with whole steps missing
    i.i.d. at p_missing (missing-pattern seeds base 300000, disjoint from
    calibration/holdout). Whole-step holes are the harsh case: no line
    that step can attempt an insurance buy."""
    base = uniform(-0.10)
    zero = 0
    for s in range(n):
        rng = random.Random(ROBUSTNESS_SEED_BASE + s)
        steps = [[] if rng.random() < p_missing else step for step in base]
        r, _, _ = run_bot(steps, params)
        zero += 1 if r["trades"] == 0 else 0
    return zero, n


# ---------------------------------------------------------------- checks
def checks(kit_dir=None):
    ok = True
    calib, hold = assert_seed_disjointness()
    print(f"seed disjointness: calibration {min(calib)}-{max(calib)} "
          f"({len(calib)} windows) vs holdout {min(hold)}-{max(hold)} "
          f"({len(hold)} windows), overlap 0 OK")

    def buy_trace(steps, params=None):
        """(result, [(step, asset), ...] buy decisions) for sensitivity
        assertions that must see WHICH asset was bought at WHICH step,
        not just trade/rejection counts: a count-only assertion passes
        under designs that buy the wrong asset (see the ETH-lock test
        below, where lock-off buys SOL 272 with identical counts)."""
        bot = botmod.Bot(params)
        buys = []

        def decide(cd):
            d = bot.decide(cd["asset"], cd["t"], cd["o"], cd["h"],
                           cd["l"], cd["c"])
            if d.get("action") == "buy":
                buys.append(((cd["t"] - BASE_T) // STEP_MS, cd["asset"]))
            return d

        return Engine(steps).run(decide).score(), buys
    for name, steps in [("uniform -10%", uniform(-0.10)),
                        ("uniform -28.7%", uniform(-0.287)),
                        ("uniform flat", uniform(0.0)),
                        ("uniform +5%", uniform(0.05))]:
        r, _, _ = run_bot(steps)
        good = r["trades"] >= 1
        ok &= good
        print(f"insurance {name}: trades={r['trades']} "
              f"score={r['score']:.4f} {'OK' if good else 'FAIL'}")

    # ETH-lock: SOL/RAY strength is irrelevant, only ETH lines attempt.
    # ETH missing at 272 (SOL/RAY print) must NOT buy SOL; the ETH line
    # at 273 buys and fills at 274.
    closes = {"ETH": [1.0] * 288,
              "SOL": [1.0] * 224
              + [1.0 + 0.01 * (k - 223) / 48 for k in range(224, 288)],
              "RAY": [1.0] * 288}
    steps = _steps_from_closes(closes)
    steps = [[cd for cd in step
              if not (cd["asset"] == "ETH" and k == 272)]
             for k, step in enumerate(steps)]
    r, buys = buy_trace(steps)
    r_old, buys_old = buy_trace(steps, {"insure_eth_lock": False})
    # Identity asserted, not counts: lock-off buys SOL at 272 and fills
    # with the same trades=1/rejected=0, so a count-only version of
    # this test passed with the lock removed.
    good = buys == [(273, "ETH")] and r["trades"] == 1 \
        and r["rejected"] == 0 and buys_old == [(272, "SOL")]
    ok &= good
    print(f"insurance ETH-lock ignores strong SOL, ETH missing 272 "
          f"buys 273: buys={buys} trades={r['trades']} "
          f"rejected={r['rejected']} lock_off_buys={buys_old} "
          f"score={r['score']:.4f} {'OK' if good else 'FAIL'}")

    # End-of-window missing patterns (steps 272-287). ETH-lock fills iff
    # ETH prints two consecutive candles with the first in 272-286.
    # Patterns with such a pair must fill; the documented limits (no
    # ETH consecutive pair) must not. Several limits are outside the
    # legal bound (more than 5 missing per asset/BTC) and are labelled.
    def drop_pattern(drop):
        steps = uniform(-0.10)
        return [[cd for cd in step if (k, cd["asset"]) not in drop]
                for k, step in enumerate(steps)]

    patterns = [
        ("SOL missing 272-287, ETH fills",
         {(k, "SOL") for k in range(272, 288)}, True),
        # No lines until step 276, ETH buy 276 fills 277, then blackout.
        ("all missing 272-275 and 278-287",
         {(k, a) for k in list(range(272, 276)) + list(range(278, 288))
          for a in UNIVERSE}, True),
        # ETH buy 276 rejected (277 missing), retry 278 fills 279.
        ("all missing 272-275 and 277 (retry)",
         {(k, a) for k in list(range(272, 276)) + [277]
          for a in UNIVERSE}, True),
        # Documented limits: no ETH consecutive pair in 272-287, so the
        # locked insurance cannot fill. All are outside the legal bound
        # except the BTC-isolation pattern in the legal section below.
        ("LIMIT ETH+SOL missing 272-287 (RAY prints, never bought)",
         {(k, a) for k in range(272, 288) for a in ("ETH", "SOL")}, False),
        ("LIMIT all missing 272-286 (one isolated candle at 287)",
         {(k, a) for k in range(272, 287) for a in UNIVERSE}, False),
        ("LIMIT all missing every odd step 273-287",
         {(k, a) for k in range(273, 288, 2) for a in UNIVERSE}, False),
    ]
    for name, drop, should_fill in patterns:
        r, buys = buy_trace(drop_pattern(drop))
        good = (r["trades"] >= 1) == should_fill \
            and all(a == "ETH" for _, a in buys)
        ok &= good
        print(f"insurance pattern {name}: trades={r['trades']} "
              f"rejected={r['rejected']} buys={buys} "
              f"{'OK' if good else 'FAIL'}")

    # LEGAL windows: at most 5 missing candles per asset and at most 5
    # BTC-missing steps in the whole 288 (RULES.txt; the graded bound).
    # With no BTC step missing in 272-287, ETH prints at least 11 of
    # those 16 steps, forcing a consecutive pair: ETH-lock fill is
    # guaranteed, not just sampled. The same holds with at most 2 BTC
    # steps missing there (ETH prints at least 9). Beyond that the
    # exact remainder is: ETH prints in 272-287 contain no consecutive
    # pair. Every pattern below is legal; expected outcomes are exact.
    # Pattern sweeps use min_sma huge: on a uniform -10% window no
    # normal entry can fire either way, and insurance does not read
    # the SMA, so trades/rejected are identical to shipped params
    # (verified against shipped params on the adversarial pattern).
    FAST = {"min_sma": 10 ** 9}
    legal_patterns = [
        # Fill-step rotation, now actually touching the holes: ETH
        # missing every odd step 273-281, so ETH buys at 272/274/276/
        # 278/280 are each rejected at the missing fill step (5
        # rejections), then ETH prints 282+283 and the 282 buy fills.
        # SOL even-step holes are irrelevant under the lock. Asserting
        # rejected==5 makes this fail if retries stop or the lock is
        # removed (strongest-asset bought SOL at 272 and filled at 273
        # with zero rejections: the old test never touched a hole).
        ("legal rotation ETH odd holes reject 5x then fill 283",
         {(k, "ETH") for k in (273, 275, 277, 279, 281)}
         | {(k, "SOL") for k in (274, 276, 278, 280, 282)}, 1, 5),
        ("legal SOL missing 272-276, ETH fills 273",
         {(k, "SOL") for k in range(272, 277)}, 1, 0),
        # ETH+SOL missing 272-276 (5 each, legal); RAY prints but is
        # never bought under the lock; ETH buy 277 fills 278.
        ("legal ETH+SOL missing 272-276, RAY present not bought",
         {(k, a) for k in range(272, 277) for a in ("ETH", "SOL")}, 1, 0),
        # Former RAY blind-spot pattern, traced honestly under the
        # lock: all missing 272-275, ETH+SOL missing 276, RAY missing
        # 277. RAY prints at 276 but is never bought; ETH prints from
        # 277, buys 277, fills 278, zero rejections. (The old design
        # bought RAY at 276, was rejected at 277, and blocked 277.)
        ("legal former RAY blind spot, RAY 276 not bought, ETH fills",
         {(k, a) for k in range(272, 276) for a in UNIVERSE}
         | {(276, "ETH"), (276, "SOL"), (277, "RAY")}, 1, 0),
        ("legal all missing 272-276, ETH fills 278",
         {(k, a) for k in range(272, 277) for a in UNIVERSE}, 1, 0),
        ("legal all missing 283-287 (insurance already filled)",
         {(k, a) for k in range(283, 288) for a in UNIVERSE}, 1, 0),
    ]
    for name, drop, want_trades, want_rejected in legal_patterns:
        assert all(sum(1 for kk, aa in drop if aa == a) <= 5
                   for a in UNIVERSE), name
        r, buys = buy_trace(drop_pattern(drop), FAST)
        good = r["trades"] == want_trades \
            and r["rejected"] == want_rejected \
            and all(a == "ETH" for _, a in buys)
        ok &= good
        print(f"insurance {name}: trades={r['trades']} "
              f"rejected={r['rejected']} buys={len(buys)} "
              f"{'OK' if good else 'FAIL'}")
    # Sensitivity controls: the rotation and RAY patterns above must
    # FAIL their shipped assertions with the lock removed, proving the
    # tests exercise the lock and not just any insurance.
    for name, drop, want_rejected in [
            ("rotation", legal_patterns[0][1], 5),
            ("ray-blind-spot", legal_patterns[3][1], 0)]:
        r, buys = buy_trace(drop_pattern(drop),
                            dict(FAST, insure_eth_lock=False))
        sensitive = r["rejected"] != want_rejected \
            or any(a != "ETH" for _, a in buys)
        ok &= sensitive
        print(f"sensitivity {name} with eth_lock off differs: "
              f"trades={r['trades']} rejected={r['rejected']} "
              f"buys={buys} {'OK' if sensitive else 'FAIL'}")

    # Adversarial legal pattern that beat the previous design: 11
    # missing candles (ETH 4 / SOL 4 / RAY 3), no BTC step missing.
    # Strongest-asset insurance bought SOL 272 (rejected 273), ETH 274
    # (rejected 275), SOL 275 (rejected 276), RAY 276 (rejected 277,
    # blocking 277), and so on through ETH 286 rejected at 287: zero
    # trades, 11 rejections. ETH-lock buys ETH 272 and fills at 273.
    adversarial = {(273, "SOL"), (275, "ETH"), (276, "SOL"),
                   (277, "RAY"), (279, "ETH"), (280, "SOL"),
                   (281, "RAY"), (283, "ETH"), (284, "SOL"),
                   (285, "RAY"), (287, "ETH")}
    assert all(sum(1 for kk, aa in adversarial if aa == a) <= 5
               for a in UNIVERSE)
    r, buys = buy_trace(drop_pattern(adversarial))
    r_old, _ = buy_trace(drop_pattern(adversarial),
                         dict(FAST, insure_eth_lock=False))
    good = r["trades"] == 1 and r["rejected"] == 0 \
        and buys == [(272, "ETH")] \
        and r_old["trades"] == 0 and r_old["rejected"] == 11
    ok &= good
    print(f"insurance adversarial 11-drop legal (ETH4/SOL4/RAY3): "
          f"lock trades={r['trades']} rejected={r['rejected']} "
          f"old trades={r_old['trades']} rejected={r_old['rejected']} "
          f"{'OK' if good else 'FAIL'}")

    # Exact remainder, legal: BTC missing on odd steps 275/279/283/287
    # (4) plus ETH missing 273/277/281/285 (4) isolates every ETH print
    # (even steps only), so every ETH buy is rejected at the next step
    # and the lock cannot fill. This is the characterised remainder,
    # not a bug: with 3+ BTC steps missing in the window an adversary
    # can isolate ETH prints within both budgets.
    isolate = {(k, "ETH") for k in (273, 277, 281, 285)} \
        | {(k, a) for k in (275, 279, 283, 287) for a in UNIVERSE}
    r, buys = buy_trace(drop_pattern(isolate), FAST)
    good = r["trades"] == 0 and r["rejected"] == 8 \
        and all(a == "ETH" for _, a in buys)
    ok &= good
    print(f"insurance remainder BTC+ETH isolate ETH prints: "
          f"trades={r['trades']} rejected={r['rejected']} "
          f"{'OK' if good else 'FAIL'}")

    # Entry-guard counterexamples, SHIPPED params (not FAST: the normal
    # breakout entries are the mechanism, so the SMA must be live).
    # Alternating SOL/RAY breakout entries, each rejected for a missing
    # fill candle, leave a pending order blocking every ETH print in
    # 272-286. Both patterns are legal (exactly 5 missing per asset,
    # no BTC step missing) and ETH prints consecutive pairs, so the
    # exact-iff guarantee was false until normal non-ETH entries were
    # held from step 271 while unfilled. Guard off must reproduce
    # trades=0/rejected=11 (sensitivity control); guard on fills.
    def rally_closes(assets, start):
        closes = {}
        for a in UNIVERSE:
            if a in assets:
                series, price = [1.0] * start, 1.0
                for k in range(start, 288):
                    price *= 1.03 if k < start + 2 else 1.004
                    series.append(price)
                closes[a] = series
            else:
                closes[a] = [1.0] * 288
        return _steps_from_closes(closes)

    counterexamples = [
        # SOL/RAY break out at 272-273; ETH insurance buy 272 rejected
        # (ETH missing 273), then SOL 273 / RAY 274 / SOL 276 ... each
        # pending order blocks the next ETH print (274-275, 277-278,
        # ... are consecutive ETH pairs that never get an attempt).
        ("sol-ray entries block eth pairs",
         rally_closes({"SOL", "RAY"}, 272),
         {(k, "ETH") for k in (273, 276, 279, 282, 285)}
         | {(k, "SOL") for k in (274, 277, 280, 283, 286)}
         | {(k, "RAY") for k in (275, 278, 281, 284, 287)},
         [(272, "ETH"), (274, "ETH")]),
        # Phase-shifted: ETH itself breakouts first (normal entry 271,
        # rejected, ETH missing 272), then SOL 272 / RAY 273 / SOL 275
        # ... block ETH pairs 273-274, 276-277, ... through 286.
        ("eth entry then sol-ray entries block eth pairs",
         rally_closes({"ETH", "SOL", "RAY"}, 270),
         {(k, "ETH") for k in (272, 275, 278, 281, 284)}
         | {(k, "SOL") for k in (273, 276, 279, 282, 285)}
         | {(k, "RAY") for k in (274, 277, 280, 283, 286)},
         [(271, "ETH"), (273, "ETH")]),
    ]
    for name, base_steps, drop, want_first_buys in counterexamples:
        assert all(sum(1 for kk, aa in drop if aa == a) <= 5
                   for a in UNIVERSE), name
        eth_prints = {k for k in range(272, 288)
                      if (k, "ETH") not in drop}
        assert any(k + 1 in eth_prints for k in eth_prints if k <= 286), \
            name
        steps = [[cd for cd in step if (k, cd["asset"]) not in drop]
                 for k, step in enumerate(base_steps)]
        r, buys = buy_trace(steps)
        r_off, buys_off = buy_trace(steps,
                                    {"insure_entry_guard": False})
        good = r["trades"] >= 1 and buys[:2] == want_first_buys \
            and r_off["trades"] == 0 and r_off["rejected"] == 11
        ok &= good
        print(f"insurance entry-guard counterexample {name}: "
              f"guard trades={r['trades']} first_buys={buys[:2]} "
              f"guard_off trades={r_off['trades']} "
              f"rejected={r_off['rejected']} buys={len(buys_off)} "
              f"{'OK' if good else 'FAIL'}")

    # Random legal patterns, uniform -10% (insurance is the only trade):
    # (a) no BTC missing, exactly 5 missing per asset in 272-287:
    #     guaranteed fill, zero_fill must be 0;
    # (b) exactly 2 BTC steps missing plus 5 per asset: still forced
    #     ETH consecutive pair, zero_fill must be 0;
    # (c) exactly 5 BTC steps missing plus 5 per asset (budget
    #     saturation): zero_fill must equal exactly the number of
    #     patterns where ETH prints contain no consecutive pair,
    #     counted independently from the pattern, proving the
    #     remainder characterisation on the sweep.
    def legal_sweep(seed_base, trials, btc_missing, params=None):
        # Per-trial mismatch tracks the exact-iff claim trial by trial:
        # zero-fill must happen exactly on patterns with no consecutive
        # ETH print pair. Aggregate equality (zero == remainder) alone
        # would also pass if failures and lucky fills cancelled out.
        zero = remainder = mismatch = 0
        for trial in range(trials):
            rng = random.Random(seed_base + trial)
            btc = set(rng.sample(range(272, 288), btc_missing)) \
                if btc_missing else set()
            own = {a: set(rng.sample(range(272, 288), 5))
                   for a in UNIVERSE}
            drop = {(k, a) for k in btc for a in UNIVERSE} \
                | {(k, a) for a in UNIVERSE for k in own[a]}
            eth_prints = {k for k in range(272, 288)
                          if k not in btc and k not in own["ETH"]}
            no_pair = not any(k + 1 in eth_prints for k in eth_prints
                              if k <= 286)
            remainder += 1 if no_pair else 0
            r, _, _ = run_bot(drop_pattern(drop),
                              FAST if params is None else params)
            zero_fill = r["trades"] == 0
            zero += 1 if zero_fill else 0
            mismatch += 1 if zero_fill != no_pair else 0
        return zero, remainder, mismatch

    zero, remainder, mismatch = legal_sweep(LEGAL_SEED_BASE,
                                            LEGAL_PATTERNS, 0)
    good = zero == 0 and remainder == 0 and mismatch == 0
    ok &= good
    print(f"insurance legal random no-BTC (5/asset, {LEGAL_PATTERNS} "
          f"patterns): zero_fill={zero} remainder={remainder} "
          f"mismatch={mismatch} {'OK' if good else 'FAIL'}")
    zero, remainder, mismatch = legal_sweep(LEGAL_BTC2_SEED_BASE,
                                            LEGAL_BTC2_PATTERNS, 2)
    good = zero == 0 and remainder == 0 and mismatch == 0
    ok &= good
    print(f"insurance legal random 2-BTC-missing (5/asset, "
          f"{LEGAL_BTC2_PATTERNS} patterns): zero_fill={zero} "
          f"remainder={remainder} mismatch={mismatch} "
          f"{'OK' if good else 'FAIL'}")
    zero, remainder, mismatch = legal_sweep(LEGAL_BTC_SEED_BASE,
                                            LEGAL_BTC_PATTERNS, 5)
    good = zero == remainder and mismatch == 0
    ok &= good
    print(f"insurance legal random 5-BTC-missing (5/asset, "
          f"{LEGAL_BTC_PATTERNS} patterns): zero_fill={zero} "
          f"eth-no-consecutive remainder={remainder} "
          f"mismatch={mismatch} {'OK' if good else 'FAIL'}")
    # Lock-off comparison on the SAME sweeps, so the figures cited in
    # STRATEGY.md are reproduced here: strongest-asset design scores
    # 0/1,000 with no BTC missing (but fails the adversarial legal
    # pattern above) and 4/5,000 under saturation, trading the
    # provable guarantee for better average luck there. Its per-trial
    # mismatch against the ETH-pair remainder is nonzero by design.
    zero_off, _, _ = legal_sweep(LEGAL_SEED_BASE, LEGAL_PATTERNS, 0,
                                 dict(FAST, insure_eth_lock=False))
    good = zero_off == 0
    ok &= good
    print(f"insurance legal random no-BTC lock-off comparison "
          f"({LEGAL_PATTERNS} patterns): zero_fill={zero_off} "
          f"{'OK' if good else 'FAIL'}")
    zero_off, _, mismatch_off = legal_sweep(
        LEGAL_BTC_SEED_BASE, LEGAL_BTC_PATTERNS, 5,
        dict(FAST, insure_eth_lock=False))
    good = zero_off == 4 and mismatch_off > 0
    ok &= good
    print(f"insurance legal random 5-BTC-missing lock-off comparison "
          f"({LEGAL_BTC_PATTERNS} patterns): zero_fill={zero_off} "
          f"mismatch={mismatch_off} {'OK' if good else 'FAIL'}")

    # Take-profit rejection regression: ETH flat, then +0.4%/step from
    # step 200. Bot buys ETH (step 206), TP sell decided step 219; drop
    # ETH at the due step 220 so the sell is rejected. tp_done must not
    # be marked, the TP must retry next ETH line and fill.
    closes = {"ETH": [1.0] * 200
              + [1.004 ** (k - 199) for k in range(200, 288)],
              "SOL": [1.0] * 288, "RAY": [1.0] * 288}
    steps = _steps_from_closes(closes)
    steps = [[cd for cd in step
              if not (cd["asset"] == "ETH" and k == 220)]
             for k, step in enumerate(steps)]
    bot = botmod.Bot()
    eng = Engine(steps).run(
        lambda cd: bot.decide(cd["asset"], cd["t"], cd["o"], cd["h"],
                              cd["l"], cd["c"]))
    r = eng.score()
    tp_done = bot.position.get("ETH", {}).get("tp_done") is True
    good = r["trades"] == 2 and r["rejected"] == 1 and tp_done
    ok &= good
    print(f"tp sell rejected then retries and fills: trades={r['trades']} "
          f"rejected={r['rejected']} tp_done={tp_done} "
          f"{'OK' if good else 'FAIL'}")

    # Stale-pending same-step expiry regression, exact-step asserted:
    # ETH and SOL both rally +0.4%/step from step 200, so ETH buys at
    # step 206 (first line, pending blocks SOL that step). Drop ETH at
    # the due step 207: the SOL line at 207 proves ETH's candle
    # missing (ETH, SOL, RAY order), the dead order expires in-step,
    # and SOL must buy at 207 itself and fill at 208. If expiry waited
    # for the next timestamp, SOL would buy at 208 instead and this
    # exact-step assertion would fail.
    closes = {"ETH": [1.0] * 200
              + [1.004 ** (k - 199) for k in range(200, 288)],
              "SOL": [1.0] * 200
              + [1.004 ** (k - 199) for k in range(200, 288)],
              "RAY": [1.0] * 288}
    steps = _steps_from_closes(closes)
    steps = [[cd for cd in step
              if not (cd["asset"] == "ETH" and k == 207)]
             for k, step in enumerate(steps)]
    r, buys = buy_trace(steps)
    good = buys[:2] == [(206, "ETH"), (207, "SOL")] \
        and r["rejected"] == 1 and r["trades"] >= 1
    ok &= good
    print(f"stale pending expires same-step (ETH buy 206, missing 207, "
          f"SOL buys 207): buys={buys[:2]} trades={r['trades']} "
          f"rejected={r['rejected']} {'OK' if good else 'FAIL'}")

    # Peak initialisation: fill open below the pre-entry close (gap-down
    # entry). Peak must be the fill open; the old prev-close peak would
    # put the trailing-stop line above the entry price itself.
    bot = botmod.Bot()
    bot.latest["ETH"] = int(0.030 * PBTC)  # pre-entry close
    bot.pending = {"asset": "ETH", "side": "buy", "t": BASE_T, "step": 0,
                   "amount": PBTC // 5, "insurance": False, "tp": False}
    fill_open = int(0.027 * PBTC)
    bot._apply_pending_fill(fill_open)
    pos = bot.position.get("ETH", {})
    good = pos.get("peak") == fill_open and pos.get("entry") == fill_open
    ok &= good
    print(f"peak initialised to fill open on gap-down entry: "
          f"peak={pos.get('peak')} fill_open={fill_open} "
          f"{'OK' if good else 'FAIL'}")

    # Determinism on a noisy window.
    steps = synth(DETERMINISM_SEED, "rally_crash")
    _, d1, _ = run_bot(steps)
    _, d2, _ = run_bot(steps)
    digest = hashlib.sha1(("\n".join(d1) + "\n").encode()).hexdigest()
    good = d1 == d2
    ok &= good
    print(f"determinism: {len(d1)} decisions sha1={digest} "
          f"{'OK' if good else 'FAIL'}")

    # Brake streak counts completed steps, not lines: equity below the
    # brake line for ONE completed step (three asset lines) must not
    # trigger; a second completed step below must.
    bot = botmod.Bot()
    bot.qty["ETH"] = PBTC  # 1 ETH, marked via latest close
    bot.latest["ETH"] = int(0.5 * PBTC)
    bot.latest_step["ETH"] = 0
    bot.btc = int(0.4 * PBTC)  # equity 0.9, peak 1.0, brake line 0.97
    bot.step, bot.last_t = 10, BASE_T + 10 * STEP_MS
    bot.closes["ETH"] = {10: int(0.5 * PBTC)}
    bot._on_new_step(11, BASE_T + 11 * STEP_MS)
    one_step = bot.braking_until < 0 and bot.brake_streak == 1
    bot._on_new_step(12, BASE_T + 12 * STEP_MS)
    two_steps = bot.braking_until >= 0
    good = one_step and two_steps
    ok &= good
    print(f"brake streak per completed step: one_step_no_trigger={one_step} "
          f"two_steps_trigger={two_steps} {'OK' if good else 'FAIL'}")

    # Pending order expiry + ETH-lock retry, exact steps: ETH insurance
    # buy at 272, ETH missing at due step 273 (SOL line expires the
    # dead order same-step, no SOL buy under the lock), ETH buys again
    # at 274 and fills at 275.
    steps = uniform(-0.10)
    steps = [[cd for cd in step
              if not (cd["asset"] == "ETH" and k == 273)]
             for k, step in enumerate(steps)]
    r, buys = buy_trace(steps)
    good = buys == [(272, "ETH"), (274, "ETH")] \
        and r["trades"] == 1 and r["rejected"] == 1
    ok &= good
    print(f"pending expiry + insurance retry (ETH missing 273): "
          f"buys={buys} trades={r['trades']} rejected={r['rejected']} "
          f"{'OK' if good else 'FAIL'}")

    # Step index from timestamp: final-window timestamps are absolute
    # (first close 2026-12-11T12:15Z = step 0), gaps count, and no order
    # is decided at step 287.
    bot = botmod.Bot()
    s0 = bot._step_of(botmod.FINAL_FIRST_T)
    s_gap = bot._step_of(botmod.FINAL_FIRST_T + 5 * STEP_MS)
    steps = uniform(-0.10)
    for k, step in enumerate(steps):
        for cd in step:
            cd["t"] = botmod.FINAL_FIRST_T + k * STEP_MS
    r, decisions, _ = run_bot(steps)
    good = s0 == 0 and s_gap == 5 and r["trades"] >= 1
    ok &= good
    print(f"final-window step index: first={s0} after_gap={s_gap} "
          f"trades={r['trades']} {'OK' if good else 'FAIL'}")

    # Dropped-candle SMA regression: one missing candle must not blind
    # the bot. Synthetic ETH rally (flat, then +0.4%/step from 200)
    # with a whole step dropped before/inside the rally, and practice
    # (when --kit given) with whole steps / single lines dropped: the
    # old full-unbroken-192 check scored ~1.001 on practice with zero
    # normal buys after one dropped candle at step 150.
    closes = {"ETH": [1.0] * 200
              + [1.004 ** (k - 199) for k in range(200, 288)],
              "SOL": [1.0] * 288, "RAY": [1.0] * 288}
    for drop_step in (100, 150, 210):
        steps = _steps_from_closes(closes)
        steps = [[] if k == drop_step else step
                 for k, step in enumerate(steps)]
        r, decisions, _ = run_bot(steps)
        buys = sum(1 for d in decisions if '"buy"' in d)
        good = buys >= 1 and r["trades"] >= 2
        ok &= good
        print(f"dropped whole step {drop_step} synthetic rally: "
              f"buys={buys} trades={r['trades']} score={r['score']:.4f} "
              f"{'OK' if good else 'FAIL'}")
    if kit_dir:
        practice = load_practice(kit_dir)
        for name, drop in [("whole step 50", {(50, a) for a in UNIVERSE}),
                           ("whole step 150", {(150, a) for a in UNIVERSE}),
                           ("whole step 200", {(200, a) for a in UNIVERSE}),
                           ("whole steps 100/150/200",
                            {(k, a) for k in (100, 150, 200)
                             for a in UNIVERSE}),
                           ("ETH line 150", {(150, "ETH")}),
                           ("SOL line 200", {(200, "SOL")}),
                           ("whole steps 195-199 (5 contiguous)",
                            {(k, a) for k in range(195, 200)
                             for a in UNIVERSE})]:
            steps = [[cd for cd in step if (k, cd["asset"]) not in drop]
                     for k, step in enumerate(practice)]
            r, decisions, _ = run_bot(steps)
            buys = sum(1 for d in decisions if '"buy"' in d)
            good = buys >= 3 and r["score"] > 1.01
            ok &= good
            print(f"dropped practice {name}: buys={buys} "
                  f"trades={r['trades']} score={r['score']:.4f} "
                  f"dd={r['dd']:.2%} {'OK' if good else 'FAIL'}")

    # Insurance plan / min_index: shipped ETH-lock writes NO plan at
    # any min_index (decide() attempts by asset alone and never reads
    # one; a persisted plan was dead state). The ablation path (lock
    # off) still replans to SOL, whose line is still ahead.
    bot = botmod.Bot()
    for a, roc in (("ETH", 1.1), ("SOL", 2.0), ("RAY", 1.5)):
        bot.closes[a] = {227: PBTC, 275: int(roc * PBTC)}
        bot.latest[a] = int(roc * PBTC)
        bot.latest_step[a] = 275
    bot._plan_insurance(276, 275, min_index=0)
    lock_plan = bot.insurance_plan
    bot._plan_insurance(276, 275, min_index=1)
    lock_replan = bot.insurance_plan
    bot_old = botmod.Bot({"insure_eth_lock": False})
    bot_old.closes, bot_old.latest = bot.closes, bot.latest
    bot_old.latest_step = bot.latest_step
    bot_old._plan_insurance(276, 275, min_index=1)
    good = lock_plan is None and lock_replan is None \
        and bot_old.insurance_plan == ("SOL", 276)
    ok &= good
    print(f"insurance plan eth-lock/min_index: plan={lock_plan} "
          f"replan_after_eth={lock_replan} "
          f"ablation_replan={bot_old.insurance_plan} "
          f"{'OK' if good else 'FAIL'}")

    # Defensive guards: unknown asset holds (even with a pending order
    # due), non-positive open rejects instead of dividing by it,
    # non-positive close holds, exit streaks reset on position close.
    bot = botmod.Bot()
    bot.pending = {"asset": "ETH", "side": "buy", "t": BASE_T, "step": 0,
                   "amount": PBTC // 5, "insurance": False, "tp": False}
    d = bot.decide("DOGE", BASE_T + STEP_MS, PBTC, PBTC, PBTC, PBTC)
    good = d == {"action": "hold"} and bot.pending is not None
    d = bot.decide("ETH", BASE_T + STEP_MS, 0, PBTC, PBTC, PBTC)
    good = good and d == {"action": "hold"} and bot.pending is None \
        and bot.filled_trades == 0
    d = bot.decide("ETH", BASE_T + 2 * STEP_MS, PBTC, PBTC, PBTC, 0)
    good = good and d == {"action": "hold"}
    bot.qty["ETH"] = PBTC
    bot.latest["ETH"] = PBTC // 2
    bot.position["ETH"] = {"peak": PBTC, "entry": PBTC, "tp_done": True,
                           "insurance": False}
    bot.below_streak["ETH"] = 5
    bot.trail_streak["ETH"] = 5
    bot.pending = {"asset": "ETH", "side": "sell", "t": BASE_T, "step": 0,
                   "amount": PBTC, "insurance": False, "tp": False}
    bot._apply_pending_fill(PBTC // 2)
    good = good and "ETH" not in bot.position \
        and bot.below_streak["ETH"] == 0 and bot.trail_streak["ETH"] == 0
    ok &= good
    print(f"defensive guards (unknown asset / open<=0 / close<=0 / "
          f"streak cleanup): {'OK' if good else 'FAIL'}")

    # Defensive round-5 guards, one unit check each:
    # (a) CLI non-int t holds instead of crashing decide(): string,
    # null, bool (an int subclass) and float (would truncate) all
    # hold, and the stream stays aligned afterwards: a valid ETH line
    # at BASE_T holds (step 0), then a valid ETH line at step 272
    # buys insurance. Exact output asserted: counting holds alone
    # passed with the old int(c["t"]) truncation restored (the float
    # line truncated to BASE_T and still held, shifting nothing the
    # count could see; here it would add a sixth hold before the buy);
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).parent / "main.py")],
        input='{"asset":"ETH","t":"soon","open":1,"high":1,"low":1,'
              '"close":1}\n'
              '{"asset":"ETH","t":null,"open":1,"high":1,"low":1,'
              '"close":1}\n'
              '{"asset":"ETH","t":true,"open":1,"high":1,"low":1,'
              '"close":1}\n'
              f'{{"asset":"ETH","t":{BASE_T}.5,"open":1,"high":1,'
              '"low":1,"close":1}\n'
              f'{{"asset":"ETH","t":{BASE_T},"open":1,"high":1,'
              '"low":1,"close":1}\n'
              f'{{"asset":"ETH","t":{BASE_T + 272 * STEP_MS},'
              '"open":1,"high":1,"low":1,"close":1}\n',
        capture_output=True, text=True, timeout=30)
    cli_ok = proc.returncode == 0 and proc.stdout.splitlines() == \
        ['{"action":"hold"}'] * 5 + ['{"action":"buy","pct":20}']
    # (b) backward t ignored; brake streak never goes negative;
    bot = botmod.Bot()
    bot.decide("ETH", BASE_T + 10 * STEP_MS, PBTC, PBTC, PBTC, PBTC)
    d = bot.decide("ETH", BASE_T + 9 * STEP_MS, PBTC, PBTC, PBTC, PBTC)
    bot.qty["ETH"] = PBTC
    bot.latest["ETH"] = int(0.5 * PBTC)
    bot.btc = int(0.4 * PBTC)
    bot.brake_streak = 0
    bot._evaluate_brake(9, 10)
    back_ok = d == {"action": "hold"} and bot.brake_streak >= 0
    # (c) entry streak resets when a position closes (no same-step
    # re-entry on the fill line);
    bot = botmod.Bot()
    bot.qty["ETH"] = PBTC
    bot.latest["ETH"] = PBTC // 2
    bot.position["ETH"] = {"peak": PBTC, "entry": PBTC, "tp_done": False,
                           "insurance": False}
    bot.streak["ETH"] = 7
    bot.pending = {"asset": "ETH", "side": "sell", "t": BASE_T, "step": 0,
                   "amount": PBTC, "insurance": False, "tp": True}
    bot._apply_pending_fill(PBTC // 2)
    streak_ok = "ETH" not in bot.position and bot.streak["ETH"] == 0
    # (d) open<=0 insurance rejection retries on the same line,
    # tested through decide() (the shipped ETH-lock path reads no
    # insurance_plan, so asserting a plan write would test dead
    # state): ETH insurance buy pending from step 272, ETH line at
    # 273 with open 0 must answer buy 20 again at once;
    bot = botmod.Bot()
    bot.origin_t = BASE_T
    bot.step, bot.last_t = 272, BASE_T + 272 * STEP_MS
    bot.pending = {"asset": "ETH", "side": "buy",
                   "t": BASE_T + 272 * STEP_MS, "step": 272,
                   "amount": PBTC // 5, "insurance": True, "tp": False}
    d = bot.decide("ETH", BASE_T + 273 * STEP_MS, 0, PBTC, PBTC, PBTC)
    open_ok = d == {"action": "buy", "pct": 20} \
        and bot.pending is not None \
        and bot.pending["asset"] == "ETH" \
        and bot.pending["step"] == 273 and bot.filled_trades == 0
    # (e) ablation-path fallback roc: asset with no base is skipped,
    # never roc=0.0 beating a falling asset's real negative roc;
    bot = botmod.Bot({"insure_eth_lock": False})
    bot.closes["ETH"] = {200: PBTC}
    bot.latest["ETH"], bot.latest_step["ETH"] = PBTC, 200
    bot.closes["SOL"] = {152: PBTC, 200: int(0.9 * PBTC)}
    bot.latest["SOL"], bot.latest_step["SOL"] = int(0.9 * PBTC), 200
    bot._plan_insurance(272, 271)
    roc_ok = bot.insurance_plan == ("SOL", 272)
    # (f) _close_ago covers a legal 5-step contiguous outage, and the
    # max_back=4 ablation does not (sensitivity control).
    bot = botmod.Bot()
    bot.step = 206
    bot.closes["ETH"] = {153: 12345}
    ago_ok = bot._close_ago("ETH", 48) == 12345 \
        and bot._close_ago("ETH", 48, max_back=4) is None
    # (g) prev_completed_step across a whole-step gap: last completed
    # step 271, steps 272-273 wholly missing, next line at 274.
    # prev_completed_step must stay 271 (the last step that actually
    # printed), not step-1=273, and the ablation insurance plan must
    # read the 271 snapshot (SOL strongest there) rather than the
    # latest-close fallback (ETH strongest there, by construction).
    bot = botmod.Bot({"insure_eth_lock": False})
    bot.origin_t = BASE_T
    bot.step, bot.last_t = 271, BASE_T + 271 * STEP_MS
    bot.closes["ETH"] = {223: PBTC, 271: PBTC}
    bot.closes["SOL"] = {223: PBTC, 271: 2 * PBTC}
    bot.latest = {"ETH": 3 * PBTC, "SOL": 2 * PBTC}
    bot.latest_step = {"ETH": 271, "SOL": 271}
    # ETH line at 274: plan (SOL, from the 271 snapshot) survives it;
    # had prev_completed_step been 273, the fallback would plan ETH
    # and this line would buy instead of holding.
    bot.decide("ETH", BASE_T + 274 * STEP_MS, PBTC, PBTC, PBTC, PBTC)
    prev_ok = bot.prev_completed_step == 271 \
        and bot.insurance_plan == ("SOL", 274)
    good = cli_ok and back_ok and streak_ok and open_ok and roc_ok \
        and ago_ok and prev_ok
    ok &= good
    print(f"defensive round-5 (cli_t={cli_ok} backward_t={back_ok} "
          f"streak_reset={streak_ok} open0_replan={open_ok} "
          f"roc_fallback={roc_ok} close_ago_outage={ago_ok} "
          f"prev_completed_gap={prev_ok}): "
          f"{'OK' if good else 'FAIL'}")

    # 5-step contiguous outage synthetic rally, exact entry step
    # asserted: whole steps 154-158 dropped (the 48-ago base for a
    # step-206 entry, step 158, and the four steps behind it).
    # Shipped max_back=8 reaches step 153, so the first buy is at step
    # 206 exactly. The max_back=4 ablation returns None at 206 and
    # delays the first buy to 207: asserting the exact step (not just
    # buys>=1, which the delayed entry also satisfies) is what makes
    # this test fail when the fix is reverted.
    closes = {"ETH": [1.0] * 200
              + [1.004 ** (k - 199) for k in range(200, 288)],
              "SOL": [1.0] * 288, "RAY": [1.0] * 288}
    steps = _steps_from_closes(closes)
    steps = [[] if 154 <= k <= 158 else step
             for k, step in enumerate(steps)]
    r, buys = buy_trace(steps)
    r4, buys4 = buy_trace(steps, {"close_ago_max_back": 4})
    good = buys[:1] == [(206, "ETH")] and r["trades"] >= 2 \
        and buys4[:1] != [(206, "ETH")]
    ok &= good
    print(f"dropped 5 contiguous steps 154-158 synthetic rally: "
          f"first_buy={buys[:1]} trades={r['trades']} "
          f"score={r['score']:.4f} max_back4_first_buy={buys4[:1]} "
          f"{'OK' if good else 'FAIL'}")

    # Gap crash exposure bound, size/cap configs for the record.
    for size, cap in ((30, 60), (22, 45), (20, 41), (20, 61)):
        rows = [run_bot(synth(20000 + 1000 * s, "gap_crash"),
                        {"size": size, "max_exposure_pct": cap})[0]
                for s in range(10)]
        print(f"gap_crash size={size} cap={cap}: mean score="
              f"{statistics.mean(r['score'] for r in rows):.4f} "
              f"mean dd={statistics.mean(r['dd'] for r in rows):.2%} "
              f"worst dd={max(r['dd'] for r in rows):.2%}")
    print("checks", "OK" if ok else "FAILED")
    return ok


# Regime prior for the exposure-cap objective (see STRATEGY.md): a -40%
# one-candle gap in all three assets is a tail event (~2% of 3-day
# windows), missing-candle holes ~5%, the other eight regimes share the
# rest equally. Objective: maximise prior-weighted mean score among
# configs that keep at least two legal (>=20%) positions possible.
REGIME_WEIGHTS = {r: 0.93 / 8 for r in REGIMES}
REGIME_WEIGHTS["gap_crash"] = 0.02
REGIME_WEIGHTS["missing"] = 0.05


def calibration(kit_dir=None):
    practice = load_practice(kit_dir) if kit_dir else None
    variants = []
    for min_sma in (96, 128, 160, 176, 192):
        variants.append((f"min_sma={min_sma} size=20 cap=41",
                         {"min_sma": min_sma}))
    # Exposure-cap decision set (defaults are size=20 cap=41).
    for size, cap in ((30, 45), (30, 50), (30, 60), (22, 45), (20, 40),
                      (20, 41), (20, 42), (21, 42), (20, 61)):
        variants.append((f"size={size} cap={cap}",
                         {"size": size, "max_exposure_pct": cap}))
    # Insurance timing: sweep insure_step only. insure_urgent is a
    # dead parameter on the shipped ETH-lock path (attempts run every
    # ETH line from insure_step; urgent only gates the lock-off
    # ablation), so sweeping it produced duplicate identical rows.
    for ins in (272, 274, 276):
        variants.append((f"insure_step={ins}", {"insure_step": ins}))
    variants.append(("insure eth_lock=False (strongest ETH/SOL)",
                     {"insure_eth_lock": False}))
    variants.append(("insure eth_lock=False avoid_ray=False",
                     {"insure_eth_lock": False,
                      "insure_avoid_ray": False}))
    # TP-dust ablations, clean: full-exit TP sells 21% of equity and
    # closes the position, with re-entry barred until the entry streak
    # resets (the same-step/next-step re-entry confound, 179 confounded
    # re-entries before, is removed; only a fresh breakout re-enters).
    # Ignore-dust excludes <=2%-of-equity runners from cap room only.
    variants.append(("tp_pct=21 full-exit TP",
                     {"tp_pct": 21, "tp_no_reentry_until_reset": True}))
    variants.append(("ignore dust in cap", {"ignore_dust_cap": True}))
    assert_seed_disjointness()
    for name, params in variants:
        rows = evaluate(params, seed_base=CALIBRATION_SEED_BASE,
                        seeds_per_regime=CALIBRATION_SEEDS)
        prior = sum(REGIME_WEIGHTS[r] * rows[r]["mean"] for r in REGIMES)
        line = (f"{name:<28} prior={prior:.4f} "
                f"calib mean={rows['_overall']['mean']:.4f} "
                f"worst_regime={rows['_overall']['worst_regime_mean']:.4f} "
                f"worst_seed={rows['_overall']['worst_seed']:.4f} "
                f"zero_fill={rows['_overall']['zero_fill']} "
                f"two_pos={rows['_overall']['two_pos']}/300 "
                f"gap_worst_dd={rows['gap_crash']['worst_dd']:.2%} "
                f"gap_worst={rows['gap_crash']['worst']:.4f}")
        if practice:
            r, _, _ = run_bot(practice, params)
            line += (f" | practice score={r['score']:.4f} "
                     f"final={r['final']:.4f} dd={r['dd']:.2%} "
                     f"trades={r['trades']}")
        print(line)
        if name.startswith("insure_step="):
            merged = dict(botmod.PARAMS)
            merged.update(params)
            zero, n = insurance_robustness(merged, n=ROBUSTNESS_PATTERNS)
            print(f"    missing p=0.40 whole-step zero-trade: "
                  f"{zero}/{n} = {zero / n:.2%}")
        for regime in ("early_rally", "gap_crash", "down", "chop"):
            r = rows[regime]
            print(f"    {regime:<12} mean={r['mean']:.4f} "
                  f"worst={r['worst']:.4f} dd={r['dd']:.2%}")


def holdout(kit_dir=None):
    assert_seed_disjointness()
    rows = evaluate(None, seed_base=HOLDOUT_SEED_BASE,
                    seeds_per_regime=HOLDOUT_SEEDS)
    print_rows("holdout (seeds 200000-229333, 30/regime, defaults, "
               "never tuned on):", rows)
    if kit_dir:
        r, decisions, _ = run_bot(load_practice(kit_dir))
        digest = hashlib.sha1(("\n".join(decisions) + "\n").encode()).hexdigest()
        non_hold = sum(1 for d in decisions if '"hold"' not in d)
        print(f"practice: score={r['score']:.6f} final={r['final']:.6f} "
              f"dd={r['dd']:.4%} trades={r['trades']} "
              f"rejected={r['rejected']} decisions={len(decisions)} "
              f"non_hold={non_hold} sha1={digest}")


if __name__ == "__main__":
    args = sys.argv[1:]
    kit = None
    if "--kit" in args:
        kit = args[args.index("--kit") + 1]
    mode = args[0] if args and not args[0].startswith("--") else "all"
    if mode in ("checks", "all"):
        if not checks(kit):
            sys.exit(1)
    if mode in ("calibration", "all"):
        calibration(kit)
    if mode in ("holdout", "all"):
        holdout(kit)
