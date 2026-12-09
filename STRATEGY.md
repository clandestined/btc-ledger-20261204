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
windows). Calibration and holdout seed ranges are disjoint and `checks`
asserts it. An earlier sweep overlapped the old holdout seeds; all numbers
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
  time) and stops entering for 24 steps (6h), then re-arms with the peak
  reset to current equity. The streak counts completed steps once each,
  never asset lines. **The brake is a slide limiter, not a drawdown cap.**
  It can only react after a fall has printed, so a one-candle −40% gap
  through it still costs roughly exposure × gap. What bounds that cost is
  the 41% exposure cap committed before the gap, not the brake.
- **INSURANCE:** a prize needs at least one filled trade of the bot's own;
  forced final liquidation does not count. If no trade has filled by step
  272, the bot buys 20% of the ETH/SOL asset with the strongest 48-step
  return and holds it to the end (exits skipped for it, the equity brake
  still applies). The winner is chosen from the previous **completed
  step's snapshot** — closes aligned to the same step — persisted for the
  whole next step, and bought on that asset's line. Choosing afresh on each
  line from mixed-time closes never buys in a falling market: the asset
  whose line has not arrived yet always looks strongest, so the "winner"
  rotates away from every line that could act on it. RAY is avoided as the
  planned winner: it is the last line of the step, so a pending RAY order
  rejected for a missing fill candle cannot be detected same-step and
  blocks ETH/SOL for that whole step (the RAY blind spot); RAY is still
  bought from step 276 if it is the first line seen. If the planned asset
  has no candle that step, a later asset's line proves it missing and the
  bot replans same-step among assets whose line is still ahead (falling
  back to that line if it is ETH/SOL); if the order is rejected for a
  missing next candle, it replans and retries; from step 276 it buys the
  first asset line it sees. That gives 15 attempt steps (272–286).

  Timing was chosen on disjoint calibration (300 windows) plus missing-
  candle robustness (uniform −10% window, whole steps missing i.i.d. at
  p=0.40, 500 patterns, seeds 300000+; `validate.py calibration`):

  | insure/urgent | prior | equal | zero-trade at p=0.40 |
  |---|---|---|---|
  | **272/276** | 0.9936 | 0.9805 | **8/500 = 1.60%** |
  | 274/278 | 0.9937 | 0.9806 | 11/500 = 2.20% |
  | 276/279 | 0.9938 | 0.9806 | 21/500 = 4.20% |
  | 276/283 | 0.9938 | 0.9806 | 21/500 = 4.20% |

  Later timing gains 0.0002 of prior-weighted calibration mean and more
  than doubles the zero-trade rate under missing candles; robustness wins
  that trade, because a zero-trade window scores no prize at all. In
  **legal windows (at most 5 missing candles per asset)** the checks in
  `validate.py` cover fill-step rotation holes, the planned winner missing
  its whole planned phase, ETH+SOL missing with RAY present, the RAY blind
  spot, and whole-tail blackouts within budget, plus 1,000 random legal
  patterns (exactly 5 missing per asset in steps 272–287, uniform −10%):
  zero-fill **0/1,000**. **It is still not an absolute guarantee** outside
  the legal bound: an order fills only if its asset also prints the next
  candle, so if no asset prints two consecutive candles inside steps
  272–287 (one isolated candle, then blackout), nothing can fill — for
  this bot or any other. That limit is tested as such. Avoiding RAY as
  planned winner also measured better on calibration (prior 0.9936 vs
  0.9935 with RAY allowed, same 300 windows).

## Warmup: 192 closes, kept on evidence

Nothing trades before step 191 (48h). A warm-started SMA — averaging the
closes available from step 96, 128, 160 or 176 — was compared on the
calibration set (300 windows, shipped size/cap/insurance):

| min_sma | practice | prior | early-rally mean |
|---|---|---|---|
| 96 | 1.0165 | 0.9892 | 0.9750 |
| 128 | 1.0154 | 0.9901 | 0.9818 |
| 160 | 1.0166 | 0.9922 | 0.9844 |
| 176 | 1.0259 | 0.9932 | 0.9873 |
| **192** | **1.0259** | **0.9936** | **0.9894** |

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
| size 30 cap 60 | 0.9904 | 0.9646 | 0.6761 | 19.16% | 157/300 | 1.0280 |
| size 30 cap 50 | 0.9906 | 0.9680 | 0.7154 | 16.46% | 139/300 | 1.0188 |
| size 30 cap 45 | 0.9909 | 0.9689 | 0.7222 | 15.98% | 83/300 | 1.0077 |
| size 22 cap 45 | 0.9930 | 0.9776 | 0.8058 | 11.34% | 157/300 | 1.0274 |
| **size 20 cap 41** | **0.9936** | **0.9805** | **0.8340** | **9.71%** | **157/300** | **1.0259** |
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
constraint it maximises the objective: prior 0.9936 vs 0.9930 and
equal-weight 0.9805 vs 0.9776 against 22/45, gap-crash mean 0.8340 vs
0.8058, at a practice cost of 0.0015 (1.0259 vs 1.0274, both 8 trades).
Neighbouring configs measure just below it on prior (20/42: 0.9934,
21/42: 0.9931, same 300 windows), so this is a plateau edge, not a spike.

The cap also has an explicit upper bound, and it is a risk constraint, not
a prior maximum: size 20 / cap 61 scores higher on prior (0.9939) because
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
re-entries cannot confound the comparison): prior 0.9935, equal 0.9803,
practice 1.0202. Cap accounting that ignores dust (≤2% of equity) for
entry room: prior 0.9934, equal 0.9796, practice 1.0187. Shipped dust
runner: prior 0.9936, equal 0.9805, practice 1.0259. The margin is thin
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
asserts the ranges are disjoint.

**Practice window:** final **1.031103 BTC**, worst drawdown **0.5063%**,
score **1.025883 BTC**, 8 trades, 0 rejected.

**Insurance checks:** uniform −10% window → 1 filled trade, score 0.9954;
uniform −28.7% → 1 trade, 0.9907; flat → 1 trade, 0.9976; planned winner
missing its planned step → same-step replan fills; legal-window patterns
(≤5 missing per asset, including the RAY blind spot) and 1,000 random
legal patterns → zero-fill 0/1,000. The two no-consecutive-candle patterns
(one isolated candle then blackout; every odd step missing) fill nothing,
as they would for any bot — that is the stated limit, tested as such.
**Dropped-candle checks:** practice with a whole step dropped at 50, 150
or 200, three whole steps dropped, five contiguous whole steps dropped
(195–199), or single ETH/SOL lines dropped still scores 1.0259 with 4 buys
and 8 trades.
**Take-profit check:** TP sell rejected for a missing candle retries and
fills (2 trades, 1 rejected, tp_done set only after the fill).
**Stale-pending check:** insurance buy decided at step 285, its asset
missing at 286 while SOL/RAY print at 286–287 → the dead order expires
same-step on the SOL line, SOL buys at 286 and fills at 287 (1 trade,
1 rejected).
**Defensive checks:** non-integer timestamp on the CLI holds instead of
crashing; backward timestamps are ignored and the brake streak never goes
negative; entry streak resets on position close; a non-positive fill open
on an insurance buy replans onto the same line; the insurance fallback
never defaults an unknown 48-step return to 0.0; lookbacks cover a 5-step
contiguous outage.

**Holdout** (30 seeds per regime, seeds 200000–229333, defaults, never
tuned on; mean score, worst seed, mean drawdown):

| regime | mean | worst | DD |
|---|---|---|---|
| chop | 0.9895 | 0.9625 | 0.78% |
| flat | 0.9976 | 0.9965 | 0.12% |
| up | 0.9972 | 0.9652 | 0.88% |
| down | 0.9915 | 0.9491 | 0.51% |
| rally late | 1.0163 | 0.9929 | 0.40% |
| rally then crash | 0.9887 | 0.9636 | 0.68% |
| crash then rally | 1.0003 | 0.9761 | 0.72% |
| early rally | 0.9872 | 0.9508 | 0.88% |
| gap crash (−40% one candle) | 0.8453 | 0.7004 | 9.17% |
| missing candles | 0.9916 | 0.9753 | 0.54% |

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
  except when the dead order was on RAY, the last line of the step; the
  planned insurance winner avoids RAY for exactly that reason, but an
  urgent RAY buy can still hit it.
- **Gap tail.** See above: bounded by the exposure cap, not eliminated.
- **One 15-minute candle of fill lag** on every order, per the protocol.

## Determinism

No randomness, no wall time, no network, no environment reads. Two runs
over the practice window give byte-identical decision streams (SHA-1
`097566d07bf81afa63272542bb6083ae78f9e453`, 864 lines, 8 non-hold
decisions, matching the harness replay digest).
