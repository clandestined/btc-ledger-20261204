# STRATEGY.md — BTC Ledger bot: slow-breakout rider

## The score this bot is built for

Score = final BTC × (1 − worst drawdown), computed from exact integers. A
drawdown costs exactly as much as a gain pays, so this bot is built to lose
little first and gain second. It never buys a dip: there is no mean-reversion
entry anywhere in it.

## What the practice window showed (measured, not assumed)

The practice window (1–4 Dec 2026, 288 fifteen-minute candles) is ~2.4 days of
range-bound chop and then a ~15-hour rally of +7–10% in ETH/SOL/RAY quoted in
BTC:

- 12-hour returns in the chop stay inside ±1.3% for ETH/SOL (RAY reaches
  +4.6% once). 15-minute noise is ~0.31% (ETH), 0.37% (SOL), 0.46% (RAY).
- The close first exceeds its 48-hour average (SMA-192) by 2% at step ~230 —
  the rally's start — and never in the chop (at a 1% threshold it fires in the
  chop at steps 207–210; at 0.5% it fires repeatedly).
- A naive one-candle momentum bot scores 0.621 on the practice window (440
  trades, 21% drawdown): it churns itself to death in the chop.

So the discriminating signal is a **slow breakout**: a close 2% above its
48-hour average, held for two steps, while the 12-hour return is still
positive. Fast signals (EMA 12/48) were tried first and discarded: they scored
0.985 on practice with 17 trades and bled in every synthetic chop window.

## How it decides

Per asset it keeps closes indexed by step (the step is derived from the
candle timestamp — absolute in the final window, whose first close is
2026-12-11T12:15Z, relative to the first timestamp otherwise — so a wholly
missing step cannot shift the count), the slow SMA of the close, and the
position's peak since entry (initialised to the fill open, then tracked on closes). It mirrors the grader's ledger in exact
integer pBTC.

**One unresolved order, ever.** The grader fills every due order before the
next step's first line, but the bot only learns a fill price when that
asset's own line arrives. While an order is pending, every other line holds,
so no decision is ever sized off balances that a not-yet-seen fill has
already changed. A pending order whose due step passes with no candle for
its asset is expired as rejected, freeing the bot to act (and to retry the
insurance trade) instead of reserving against a dead order forever. Lines
arrive ETH, SOL, RAY each step, so if a later asset's line arrives at the
due step the missing candle is already proven and the order expires in
that same step, letting the remaining lines act — at step 286 that is the
difference between a fillable insurance retry and none.

- **BUY 20%** of total holdings when, for two steps running, the close beats
  the slow SMA by 2%, the close is above the close 48 steps ago (the move is
  still going up — a price can sit above a slow average for days after its
  rally ended, while it falls), and the close is 0.3% above the close 12
  steps ago. The size is trimmed so **aggregate exposure across all three
  assets never exceeds 41% of equity at entry** (and never below the legal
  20% minimum order): the assets are correlated, so three 30% positions are
  one ~90% bet. No position is entered before step 191 (48h warmup, see
  below), and no order is sent at step 287 or later (it cannot fill). The
  slow SMA tolerates up to 16 missing closes inside its 192-step window:
  warmup timing and hole tolerance are separate checks, because requiring
  a full unbroken 192 closes meant one missing candle blinded the bot for
  up to 192 steps while the hole rolled through the window (dropping one
  practice candle cut the score to 1.001 with zero normal buys; with the
  tolerance, dropped-candle practice still scores 1.026 with 4 buys).
- **SELL 100%** when the close falls back to the slow SMA (regime break) or
  2.5% below the position's peak (trailing stop; the peak starts at the fill
  open, so a gap-down entry cannot trail-stop against the pre-entry close).
  Once per position, at +5% above the entry price, it banks most of the
  position: the take-profit sell is 20% **of total equity** — the protocol's
  pct is always of equity, never of the position — which against a 20%
  position that has risen 5% is roughly 96% of that position, leaving a
  small runner. (20 is also the legal minimum pct, so it cannot bank less.) The take-profit is marked done only when its sell
  actually fills; if the sell is rejected for a missing candle, it retries
  on the next line instead of being lost.
- **BRAKE:** if tracked equity at *completed steps* falls 3% below its peak
  for two completed steps running, it sells every position (one order at a
  time) and stops entering for 24 steps (6h), then re-arms with the peak
  reset to current equity. The streak counts completed steps once each,
  never asset lines: two lines inside one timestamp are one step of
  evidence, not two. **The brake is a slide limiter, not a drawdown cap.**
  It can only react after a fall has printed, so a one-candle −40% gap
  through it still costs roughly exposure × gap. What bounds that cost is
  the 41% exposure cap committed before the gap, not the brake.
- **INSURANCE:** a prize needs at least one filled trade of the bot's own;
  forced final liquidation does not count. If no trade has filled by step
  276, the bot buys 20% of the asset with the strongest 48-step return and
  holds it to the end (exits skipped for it, the equity brake still
  applies). The winner is chosen from the previous **completed step's
  snapshot** — all three closes aligned to the same step — persisted for the
  whole next step, and bought on that asset's line. Choosing afresh on each
  line from mixed-time closes never buys in a falling market: the asset
  whose line has not arrived yet always looks strongest, so the "winner"
  rotates away from every line that could act on it, and the entry finishes
  with zero trades and no prize. If the planned asset has no candle that
  step, or the order is rejected for a missing next candle, the bot replans
  from the next completed snapshot and retries (same-step, when a later
  asset's line proves the fill candle missing, and the replan excludes
  assets whose line already passed that step); from step 283 it buys the
  first asset line it sees. That gives 11 attempt steps (276–286). The
  later 276/283 timing beats the earlier 272/276 on calibration (1,100
  windows: prior-weighted 0.9930 vs 0.9927, equal-weight 0.9798 vs
  0.9796, zero-fill 0 for both) because a normal breakout entry gets
  longer to fire first and a falling market is held for fewer steps;
  280/284 measured a further +0.0002 prior but halves the retry room, so
  it was rejected on robustness. **It is not an absolute guarantee:** an
  order fills only if its asset also prints the next candle, so if no
  asset prints two consecutive candles inside steps 276–287 (one isolated
  candle, then blackout), nothing can fill — for this bot or any other.
  In a window with a rally the insurance never fires.

## Warmup: 192 closes, kept on evidence

Nothing trades before step 191 (48h). A warm-started SMA — averaging the
closes available from step 96, 128, 160 or 176 — was compared on the
calibration set in `validate.py` (30 seeds × 10 regimes, at the shipped
size/cap) and lost everywhere that matters: practice
1.017/1.015/1.017/1.026 vs 1.026 for the full 192, prior-weighted
calibration mean 0.989/0.990/0.992/0.993 vs 0.994, and even the
early-rally regime it was meant to help (0.975/0.982/0.984/0.987 vs
0.990). A shorter average is a noisier breakout line; the chop entries it
admits cost more than the early rallies it catches. The blindness is
deliberate and now measured, not assumed. Warmup timing is separate from
missing-candle tolerance: from step 191 the SMA averages the closes
present in the last 192 steps provided at least 176 are present, so holes
in the feed do not extend the blindness (see the dropped-candle checks in
`validate.py`).

## Exposure cap: size 20 / cap 41, chosen under a stated objective

Objective: **maximise prior-weighted mean score on the calibration set**
(30 seeds × 10 regimes), where the regime prior weights a −40% one-candle
gap in all three assets at 2% of 3-day windows, missing-candle holes at 5%,
and the other eight regimes equally — among configs that keep at least two
legal (≥20%) positions reliably possible. "Keep the most" with an unknown
final regime means the tail counts, but a −40%/15min gap is a tail event,
not a tenth of all windows; equal-weight and worst-regime means are reported
alongside so the weighting is not hiding anything.

| config | prior | equal | gap mean | gap DD | practice |
|---|---|---|---|---|---|
| size 30 cap 60 | 0.9903 | 0.9645 | 0.676 | 19.2% | 1.0290 |
| size 30 cap 50 | 0.9905 | 0.9680 | 0.715 | 16.5% | 1.0188 |
| size 30 cap 45 | 0.9909 | 0.9688 | 0.722 | 16.0% | 1.0077 |
| size 22 cap 45 | 0.9929 | 0.9775 | 0.806 | 11.3% | 1.0274 |
| **size 20 cap 41** | **0.9935** | **0.9803** | **0.834** | **9.7%** | **1.0259** |
| size 20 cap 40 | 0.9936 | 0.9817 | 0.849 | 8.6% | 1.0169 |

Two traps hide in this table. Cap 45 at size 30 is a single-asset bot in
disguise: the second entry's room (45 − 30 = 15%) is below the legal 20%
minimum (practice trades drop 8 → 3). Cap 40 at size 20 has the same flaw
one notch subtler: it scores near-highest on prior and equal-weight, but
leaves zero slack, so any rise in the first position pushes the second
entry's room below 20% and blocks it — practice trades drop 8 → 6
and the share of calibration windows ever holding two positions falls from
155/300 to 137/300. It fails the objective's two-legal-positions constraint
in practice, whatever it does on paper. (The buy fee is not what eats the
slack: it is taken out of the quantity received, so a 20% buy marks at
~19.94% of equity and slightly *helps* room; appreciation of the first
position is what consumes it.) Size 20 / cap 41 is the smallest cap with
the 1% of slack that keeps the second entry legal (two-position rate
155/300, same as size 22 / cap 45), and among configs meeting the
constraint it maximises the objective: prior 0.9938 vs 0.9932 and
equal-weight 0.9806 vs 0.9778 against 22/45, gap-crash mean 0.834 vs
0.806, at a practice cost of 0.0015 (1.0259 vs 1.0274, both 8 trades).
Neighbouring configs (20/42, 21/42) measure just below it on prior, so
this is a plateau edge, not a spike. An earlier revision shipped 22/45
under this same objective without searching the size-20 boundary; review
caught that it did not maximise its own stated objective, and the config
was changed rather than the objective rewritten to fit it.

The cap also has an explicit upper bound, and it is a risk constraint, not
a prior maximum: size 20 / cap 61 scores higher on prior (0.9941) because
it admits a third correlated 20% position, but on 110 gap-crash windows
its worst-seed drawdown is 24.6% against 16.9% at cap 41 (worst seed score
0.578 vs 0.701). The objective's 2% gap prior underweights that tail by
construction, and score multiplies final BTC by (1 − drawdown), so the
shipped cap is the smallest that keeps two legal positions reliably
possible; a third position is a tail bet the prior is not trusted to
price. The take-profit dust (~0.7% of equity residual runner) can likewise
block a second entry when the other position has appreciated; a full-exit
TP (sell 21% of equity, closing the position) and cap accounting that
ignores dust were both evaluated on calibration and rejected — prior
0.9921 and 0.9933 against 0.9938 shipped, practice 1.011 and 1.019 against
1.026 — so the dust runner stays.

## Validation (`validate.py`, shipped in this repo)

`validate.py` is a deterministic harness: an exact-integer port of the
grader ledger, seeded synthetic windows across ten regimes (chop, flat, up,
down, rally-late, rally-then-crash, crash-then-rally, early rally, −40%
gap crash, missing candles), hard checks for the insurance/brake/expiry/
step-index failure modes, and practice replay from the kit dataset
(`--kit`). Calibration seeds (20000s) chose between variants; holdout seeds
(90000s) were reported only, never tuned on.

**Practice window:** final **1.0311 BTC**, worst drawdown **0.51%**, score
**1.0259 BTC**, 8 trades, 0 rejected. (The pre-review version scored 1.0338
with 1.42% drawdown and 8 trades, but could finish a falling window with
zero filled trades and no prize, sized orders off a stale ledger mirror,
counted its brake streak per asset line, and allowed ~90% aggregate
exposure. The 0.008 of practice score buys those fixes and cuts the
practice drawdown to about a third.)

**Insurance checks:** uniform −10% window → 1 filled trade, score 0.9960;
uniform −28.7% → 1 trade, 0.9925; flat → 1 trade, 0.9976; planned asset
missing for three steps or for the whole window, urgent fill step holed,
no lines until urgent step 283 then blackout from 285 → replans/retries
and still fills. The two no-consecutive-candle patterns (one isolated
candle then blackout; every odd step missing) fill nothing, as they would
for any bot — that is the stated limit, tested as such.
**Dropped-candle checks:** practice with a whole step dropped at 50, 150
or 200, three whole steps dropped, or single ETH/SOL lines dropped still
scores 1.0259 with 4 buys and 8 trades (the pre-fix SMA scored 1.001 with
zero normal buys after one dropped candle).
**Take-profit check:** TP sell rejected for a missing candle retries and
fills (2 trades, 1 rejected, tp_done set only after the fill).
**Stale-pending check:** insurance buy decided at step 285, its asset
missing at 286 while SOL/RAY print at 286–287 → the dead order expires
same-step on the SOL line, SOL buys at 286 and fills at 287 (1 trade,
1 rejected; before the fix this window ended with zero trades).
**Peak check:** on a gap-down entry the position peak equals the fill open,
not the higher pre-entry close.

**Holdout** (30 seeds per regime, defaults, never tuned on; mean score,
worst seed, mean drawdown):

| regime | mean | worst | DD |
|---|---|---|---|
| chop | 0.991 | 0.973 | 0.7% |
| flat | 0.998 | 0.997 | 0.1% |
| up | 0.994 | 0.966 | 1.0% |
| down | 0.990 | 0.966 | 0.6% |
| rally late | 1.016 | 1.003 | 0.5% |
| rally then crash | 0.991 | 0.971 | 0.5% |
| crash then rally | 1.001 | 0.972 | 0.7% |
| early rally | 0.989 | 0.968 | 0.8% |
| gap crash (−40% one candle) | 0.828 | 0.704 | 10.0% |
| missing candles | 0.994 | 0.977 | 0.4% |

Zero-fill windows in holdout: **0 of 300**; overall holdout mean 0.9792.
The gap-crash regime is the honest tail: with up to 41% exposure
committed, a −40% gap costs about 10% drawdown on average there, and no
exit rule can prevent it — only a smaller cap would, at the cost of rally
participation (see the cap objective above).

## Known remaining flaws

- **Warmup blindness.** A rally that starts and ends inside the first 48
  hours is missed; the bot falls back to the insurance trade. Measured
  above; kept.
- **Entry lag.** Confirmation costs the first ~1–2% of a rally. A looser
  threshold (1%) was tested earlier: +0.006 practice, −0.004 worst case.
  The tighter setting was kept.
- **The take-profit caps rallies.** Banking ~96% of a position at +5%
  (a 20%-of-equity sell; the legal minimum pct) costs score when a rally
  runs to +10%; it is kept because it cuts drawdown in chop/down regimes.
- **One order at a time.** Liquidating two positions takes two steps, and
  entries stagger by a step. That is the price of an exact ledger mirror.
  (A missing-candle rejection no longer wastes the rest of its due step,
  except when the dead order was on RAY, the last line of the step.)
- **Gap tail.** See above: bounded by the exposure cap, not eliminated.
- **One 15-minute candle of fill lag** on every order, per the protocol.

## Determinism

No randomness, no wall time, no network, no environment reads. Two runs
over the practice window give byte-identical decision streams (SHA-1
`097566d07bf81afa63272542bb6083ae78f9e453`, 864 lines, 8 non-hold
decisions, matching the harness replay digest).
