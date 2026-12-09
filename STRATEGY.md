# STRATEGY.md — BTC Ledger bot: slow-breakout rider

## The score this bot is built for

Score = final BTC × (1 − worst drawdown), computed from exact integers. A
drawdown costs exactly as much as a gain pays, so this bot is built to lose
little first and gain second. It never buys a dip: there is no mean-reversion
entry anywhere in it.

Every measured number below is reproduced by `validate.py` in this repo:
`python3 validate.py checks --kit <kit-dir>` for the hard checks and
practice replay, `python3 validate.py calibration --kit <kit-dir>` for
variant comparisons (calibration window seeds 20000–49333, 30 seeds × 10
regimes = 300 windows), and `python3 validate.py holdout --kit <kit-dir>`
for the holdout (window seeds 200000–229333, 30 seeds × 10 regimes = 300
windows). Calibration, holdout, robustness, legal-pattern and determinism seed
ranges are pairwise disjoint and `checks` asserts every range it uses. An earlier sweep overlapped the old holdout seeds; all numbers
here were recomputed on the disjoint ranges above.

## What the practice window showed

The practice window (288 fifteen-minute candles) is mostly range-bound chop
followed by a late rally in ETH/SOL/RAY quoted in BTC. Fast trend signals
fire through the chop and bleed fees; a slow breakout does not. So the
discriminating signal is a **slow breakout**: a close 2% above its 48-hour
average, held for two steps, while the 12-hour return is still positive.

## How it decides

Per asset it keeps closes indexed by step (the step is derived from the
candle timestamp — absolute in the final window, whose first close is
2026-12-11T12:15Z, relative to the first timestamp otherwise — so a wholly
missing step cannot shift the count), the slow SMA of the close, and the
position's peak since entry (initialised to the fill open, then tracked on
closes). It mirrors the grader's ledger in exact integer pBTC.

**One unresolved order, ever** (with same-step expiry/replan when a later
asset's line proves the pending asset's candle missing). The grader fills
every due order before the next step's first line, but the bot only learns
a fill price when that asset's own line arrives. While an order is pending,
every other line holds, so no decision is ever sized off balances that a
not-yet-seen fill has already changed. Lines arrive ETH, SOL, RAY each
step, so if a later asset's line arrives at the due step the missing candle
is already proven and the order expires in that same step, letting the
remaining lines act.

- **BUY 20%** of total holdings when, for two steps running, the close beats
  the slow SMA by 2%, the close is above the close 48 steps ago (the move is
  still going up), and the close is 0.3% above the close 12 steps ago. The
  size is trimmed so **aggregate exposure across all three assets never
  exceeds 41% of equity at entry** (and never below the legal 20% minimum
  order): the assets are correlated, so three large positions are one large
  bet. No position is entered before step 191 (48h warmup, see below), and
  no order is sent at step 287 or later (it cannot fill). The slow SMA
  tolerates up to 16 missing closes inside its 192-step window: warmup
  timing and hole tolerance are separate checks, because requiring a full
  unbroken 192 closes meant one missing candle blinded the bot while the
  hole rolled through the window. Lookbacks tolerate a 5-step contiguous
  outage (searching up to 8 steps behind the target close).
- **SELL 100%** when the close falls back to the slow SMA (regime break) or
  2.5% below the position's peak (trailing stop; the peak starts at the fill
  open, so a gap-down entry cannot trail-stop against the pre-entry close).
  Once per position, at +5% above the entry price, it banks most of the
  position: the take-profit sell is 20% **of total equity** — the protocol's
  pct is always of equity, never of the position — which against a 20%
  position that has risen 5% is roughly 96% of that position, leaving a
  small runner. (20 is also the legal minimum pct, so it cannot bank less.)
  The take-profit is marked done only when its sell actually fills; if the
  sell is rejected for a missing candle, it retries instead of being lost.
  The entry streak resets when a position closes, so a full exit cannot
  re-enter on the same line the sell filled.
- **BRAKE:** if tracked equity at *completed steps* falls 3% below its peak
  for two completed steps running, it sells every position (one order at a
  time) and stops entering for the trigger step plus 24 following steps (25
  decision steps), then re-arms with the peak
  reset to current equity. The streak counts completed steps once each,
  never asset lines. **The brake is a slide limiter, not a drawdown cap.**
  It can only react after a fall has printed, so a one-candle −40% gap
  through it still costs roughly exposure × gap. What bounds that cost is
  the 41% exposure cap committed before the gap, not the brake.
- **INSURANCE:** a prize needs at least one filled trade of the bot's own;
  forced final liquidation does not count. If no trade has filled by step
  272, the bot buys 20% of **ETH, the first line of every step**, on every
  ETH line in steps 272–286 until one fills, and holds it to the end
  (exits skipped for it, the equity brake still applies). Locking to the
  first-line asset is the hardening: an ETH order rejected for a missing
  fill candle is proven missing by the very next line (SOL) in that same
  step, so no attempt ever blocks a later ETH line, and every ETH print
  in the window is an attempt. Normal SOL/RAY breakout entries are also
  held from step 271 while no trade has filled: a pending SOL/RAY order
  decided at step 271 or later blocks the next step's ETH line, and
  alternating SOL/RAY entries rejected for missing fill candles can
  block every ETH print in the window — legal patterns (exactly five
  missing candles per asset, no BTC step missing, ETH printing
  consecutive pairs) finished with zero trades and 11 rejections before
  the guard. Guarding only the insurance path itself was not enough;
  every entry path that can block the guarantee is guarded. The guard
  costs nothing measured: practice, calibration prior and holdout mean
  are identical with it on (see below). The previous design — strongest ETH/SOL
  asset from the previous completed step's snapshot, first line seen from
  step 276, kept behind `insure_eth_lock=False` for the calibration
  comparison — had blind spots: a SOL/RAY attempt rejected at its fill
  step could block the remaining lines of that step. An adversarial legal
  pattern (11 missing candles, ETH 4 / SOL 4 / RAY 3, no BTC step
  missing) finished it with zero trades and 11 rejections; ETH-lock buys
  ETH at step 272 on that pattern and fills at 273. That pattern and the
  lock-off sensitivity control are regression tests in `validate.py`.

  The guarantee is exact: **the insurance trade fills iff ETH prints two
  consecutive candles with the first in steps 272–286.** In a graded
  window ETH and BTC each miss at most 5 of 288 steps (RULES.txt), so:

  - no BTC step missing in 272–287: ETH prints at least 11 of those 16
    steps, forcing a consecutive pair — fill guaranteed;
  - at most 2 BTC steps missing in 272–287: ETH prints at least 9,
    still forcing a pair — fill guaranteed;
  - 3 or more BTC steps missing there: an adversarial pattern can
    isolate every ETH print within both budgets (e.g. BTC missing
    275/279/283/287 plus ETH missing 273/277/281/285 leaves ETH
    printing only even steps, so every ETH buy is rejected at the next
    step). That is the exact remainder, tested as such. No policy can
    guarantee a fill against an adaptive adversary once the BTC-missing
    budget in the window reaches 3; the lock at least makes the
    remainder a precise, checkable condition instead of a blind spot.

  Random legal-pattern sweeps on a uniform −10% window (insurance is the
  only trade; `validate.py checks`): no BTC missing, exactly 5 missing
  per asset in 272–287, 1,000 patterns → zero-fill **0/1,000**; exactly
  2 BTC steps missing plus 5 per asset, 1,000 patterns → **0/1,000**;
  exactly 5 BTC steps missing plus 5 per asset (full budget saturation
  in the last 16 steps), 5,000 patterns → zero-fill **61/5,000**,
  exactly equal to the independently counted patterns whose ETH prints
  contain no consecutive pair — per trial, not just in aggregate:
  `checks` asserts zero per-trial mismatches between zero-fill and the
  no-consecutive-pair condition on every sweep. For comparison the
  previous strongest-asset design, run on the same sweeps in
  `validate.py checks`, scored 0/1,000 on the no-BTC sweep but failed
  the adversarial legal pattern above, and 4/5,000 on the saturated
  BTC sweep: it trades a provable guarantee for better average luck
  under saturation. The lock is shipped because eligibility is binary
  and the adversarial case needs no BTC outage at all.

  Timing was chosen on disjoint calibration (300 windows) plus missing-
  candle robustness (uniform −10% window, whole steps missing i.i.d. at
  p=0.40, 500 patterns, seeds 300000+; `validate.py calibration`):

  (`insure_urgent` is not swept: it is a dead parameter on the shipped
  ETH-lock path, gating only the lock-off ablation, so sweeping it
  produced duplicate identical rows.)

  | insure_step | prior | equal | zero-trade at p=0.40 |
  |---|---|---|---|
  | **272** | 0.9935 | 0.9804 | **8/500 = 1.60%** |
  | 274 | 0.9937 | 0.9805 | 11/500 = 2.20% |
  | 276 | 0.9937 | 0.9806 | 21/500 = 4.20% |

  Later timing gains 0.0002 of prior-weighted calibration mean and more
  than doubles the zero-trade rate under missing candles; robustness wins
  that trade, because a zero-trade window scores no prize at all. The
  ETH-lock itself costs 0.0001 of prior against the strongest-asset
  ablation on the same 300 calibration windows (prior 0.9935 vs 0.9936,
  equal-weight 0.9804 vs 0.9805, practice unchanged at 1.0259, whole-step
  robustness unchanged at 8/500): that is the measured price of the
  guarantee above. Allowing RAY as planned winner on the ablation path
  measured prior 0.9935, equal 0.9803, same windows.

## Warmup: 192 closes, kept on evidence

Nothing trades before step 191 (48h). A warm-started SMA — averaging the
closes available from step 96, 128, 160 or 176 — was compared on the
calibration set (300 windows, shipped size/cap/insurance):

| min_sma | practice | prior | early-rally mean |
|---|---|---|---|
| 96 | 1.0165 | 0.9891 | 0.9750 |
| 128 | 1.0154 | 0.9900 | 0.9817 |
| 160 | 1.0166 | 0.9921 | 0.9843 |
| 176 | 1.0259 | 0.9932 | 0.9872 |
| **192** | **1.0259** | **0.9935** | **0.9893** |

A shorter average is a noisier breakout line; the chop entries it admits
cost more than the early rallies it catches, including in the early-rally
regime it was meant to help. Warmup timing is separate from missing-candle
tolerance: from step 191 the SMA averages the closes present in the last
192 steps provided at least 176 are present, so holes in the feed do not
extend the blindness.

## Exposure cap: size 20 / cap 41, chosen under a stated objective

Objective: **maximise prior-weighted mean score on the calibration set**
(300 windows), where the regime prior weights a −40% one-candle gap in all
three assets at 2% of 3-day windows, missing-candle holes at 5%, and the
other eight regimes equally — among configs that keep at least two legal
(≥20%) positions reliably possible. Equal-weight mean, gap-crash mean/DD,
two-position rate (windows ever holding ≥2 positions, of 300) and practice
are reported alongside so the weighting is not hiding anything.

| config | prior | equal | gap mean | gap DD | two-pos | practice |
|---|---|---|---|---|---|---|
| size 30 cap 60 | 0.9903 | 0.9645 | 0.6761 | 19.16% | 157/300 | 1.0280 |
| size 30 cap 50 | 0.9906 | 0.9680 | 0.7154 | 16.46% | 139/300 | 1.0188 |
| size 30 cap 45 | 0.9909 | 0.9688 | 0.7222 | 15.98% | 83/300 | 1.0077 |
| size 22 cap 45 | 0.9929 | 0.9775 | 0.8058 | 11.34% | 157/300 | 1.0274 |
| **size 20 cap 41** | **0.9935** | **0.9804** | **0.8340** | **9.71%** | **157/300** | **1.0259** |
| size 20 cap 40 | 0.9937 | 0.9818 | 0.8492 | 8.55% | 138/300 | 1.0169 |

Cap 45 at size 30 is a single-asset bot in disguise: the second entry's
room (45 − 30 = 15%) is below the legal 20% minimum (two-position rate
83/300, practice trades 3). Cap 40 at size 20 leaves zero slack, so any
rise in the first position pushes the second entry's room below 20% and
blocks it (two-position rate 138/300 vs 157/300, practice trades 6 vs 8);
it fails the objective's two-legal-positions constraint in practice. (The
buy fee helps room slightly: it is taken out of the quantity received, so
a 20% buy marks at ~19.94% of equity; appreciation of the first position
is what consumes slack.) Size 20 / cap 41 is the smallest cap with the 1%
of slack that keeps the second entry legal, and among configs meeting the
constraint it maximises the objective: prior 0.9935 vs 0.9929 and
equal-weight 0.9804 vs 0.9775 against 22/45, gap-crash mean 0.8340 vs
0.8058, at a practice cost of 0.0015 (1.0259 vs 1.0274, both 8 trades).
Neighbouring configs measure just below it on prior (20/42: 0.9933,
21/42: 0.9931, same 300 windows), so this is a plateau edge, not a spike.

The cap also has an explicit upper bound, and it is a risk constraint, not
a prior maximum: size 20 / cap 61 scores higher on prior (0.9938) because
it admits a third correlated 20% position, but on the 30 calibration
gap-crash windows its worst-seed drawdown is 24.41% against 16.89% at
cap 41 (worst seed score 0.5809 vs 0.7024). The objective's 2% gap prior
underweights that tail by construction, and score multiplies final BTC by
(1 − drawdown), so the shipped cap is the smallest that keeps two legal
positions reliably possible; a third position is a tail bet the prior is
not trusted to price.

The take-profit dust runner was re-evaluated with clean ablations on the
same 300 calibration windows. Full-exit TP (sell 21% of equity, closing
the position, re-entry barred until the entry streak resets so same-step
re-entries cannot confound the comparison): prior 0.9934, equal 0.9802,
practice 1.0202. Cap accounting that ignores dust (≤2% of equity) for
entry room: prior 0.9933, equal 0.9795, practice 1.0187. Shipped dust
runner: prior 0.9935, equal 0.9804, practice 1.0259. The margin is thin
(0.0001 of prior over full-exit) but the shipped form wins on prior, equal
weight and practice together, so the runner stays.

## Validation (`validate.py`, shipped in this repo)

`validate.py` is a deterministic harness: an exact-integer port of the
grader ledger, seeded synthetic windows across ten regimes (chop, flat, up,
down, rally-late, rally-then-crash, crash-then-rally, early rally, −40%
gap crash, missing candles), hard checks for the insurance/brake/expiry/
step-index/defensive failure modes, and practice replay from the kit
dataset (`--kit`). Calibration seeds (20000–49333) chose between variants;
holdout seeds (200000–229333) were reported only, never tuned on; `checks`
asserts every seed range in the file (calibration, holdout, robustness,
legal patterns, determinism) is pairwise disjoint.

**Practice window:** final **1.031103 BTC**, worst drawdown **0.5063%**,
score **1.025883 BTC**, 8 trades, 0 rejected.

**Insurance checks:** uniform −10% window → 1 filled trade, score 0.9954;
uniform −28.7% → 1 trade, 0.9907; flat → 1 trade, 0.9976; ETH-lock
ignores a strong SOL and retries after a missing ETH fill candle;
adversarial 11-drop legal pattern → lock fills, previous design zero
trades; entry-guard counterexamples (alternating rejected SOL/RAY
breakout entries blocking every ETH print, shipped parameters) → guard
fills, guard-off zero trades with 11 rejections; legal random patterns
→ zero-fill 0/1,000 with no BTC missing and
0/1,000 with exactly 2 BTC steps missing, and 61/5,000 under full
5-BTC + 5-per-asset saturation, exactly the independently counted
no-consecutive-ETH-print remainder with zero per-trial mismatches;
lock-off design on the same sweeps → 0/1,000 and 4/5,000. Rotation and
RAY-blind-spot regressions assert exact rejection counts and buy
assets/steps, with lock-off sensitivity controls that must differ.
**Dropped-candle checks:** practice with a whole step dropped at 50, 150
or 200, three whole steps dropped, five contiguous whole steps dropped
(195–199), or single ETH/SOL lines dropped still scores 1.0259 with 4 buys
and 8 trades.
**Take-profit check:** TP sell rejected for a missing candle retries and
fills (2 trades, 1 rejected, tp_done set only after the fill).
**Stale-pending check:** ETH buy at step 206, ETH missing at 207 → the
dead order expires same-step on the SOL line and SOL buys at 207 itself
(exact buy steps asserted, so delayed expiry fails the test).
**Defensive checks:** non-integer timestamp on the CLI (string, null, bool, float)
holds instead of crashing or truncating; backward timestamps are ignored and the brake streak never goes
negative; entry streak resets on position close; a non-positive fill open
on an insurance buy replans onto the same line; the insurance fallback
never defaults an unknown 48-step return to 0.0; lookbacks cover a 5-step
contiguous outage with the entry on its exact step (the max_back=4
ablation delays it a step and fails that assertion).

**Holdout** (30 seeds per regime, seeds 200000–229333, defaults, never
tuned on; mean score, worst seed, mean drawdown):

| regime | mean | worst | DD |
|---|---|---|---|
| chop | 0.9893 | 0.9625 | 0.79% |
| flat | 0.9975 | 0.9965 | 0.12% |
| up | 0.9972 | 0.9652 | 0.88% |
| down | 0.9918 | 0.9491 | 0.49% |
| rally late | 1.0163 | 0.9929 | 0.40% |
| rally then crash | 0.9883 | 0.9636 | 0.68% |
| crash then rally | 1.0003 | 0.9761 | 0.72% |
| early rally | 0.9873 | 0.9508 | 0.87% |
| gap crash (−40% one candle) | 0.8453 | 0.7004 | 9.17% |
| missing candles | 0.9918 | 0.9753 | 0.52% |

Zero-fill windows in holdout: **0 of 300**; overall holdout mean 0.9805.
The gap-crash regime is the honest tail: with up to 41% exposure
committed, a −40% gap costs about 9% drawdown on average there, and no
exit rule can prevent it — only a smaller cap would, at the cost of rally
participation (see the cap objective above).

## Known remaining flaws

- **Warmup blindness.** A rally that starts and ends inside the first 48
  hours is missed; the bot falls back to the insurance trade. Measured
  above; kept.
- **Entry lag.** Confirmation costs the first part of a rally.
- **The take-profit caps rallies.** Banking ~96% of a position at +5%
  (a 20%-of-equity sell; the legal minimum pct) costs score when a rally
  runs further; it is kept on the ablation evidence above.
- **One order at a time.** Liquidating two positions takes two steps, and
  entries stagger by a step. That is the price of an exact ledger mirror.
  A missing-candle rejection no longer wastes the rest of its due step,
  except when the dead order was on RAY, the last line of the step.
  Insurance never buys RAY (ETH-lock), but a normal RAY entry/exit can
  still hit that blind spot for one step.
- **Gap tail.** See above: bounded by the exposure cap, not eliminated.
- **One 15-minute candle of fill lag** on every order, per the protocol.

## Determinism

No randomness, no wall time, no network, no environment reads. Two runs
over the practice window give byte-identical decision streams (SHA-1
`097566d07bf81afa63272542bb6083ae78f9e453`, 864 lines, 8 non-hold
decisions, matching the harness replay digest).
