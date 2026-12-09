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
position's peak close since entry. It mirrors the grader's ledger in exact
integer pBTC.

**One unresolved order, ever.** The grader fills every due order before the
next step's first line, but the bot only learns a fill price when that
asset's own line arrives. While an order is pending, every other line holds,
so no decision is ever sized off balances that a not-yet-seen fill has
already changed. A pending order whose due step passes with no candle for
its asset is expired as rejected at the next timestamp, freeing the bot to
act (and to retry the insurance trade) instead of reserving against a dead
order forever.

- **BUY 30%** of total holdings when, for two steps running, the close beats
  the slow SMA by 2%, the close is above the close 48 steps ago (the move is
  still going up — a price can sit above a slow average for days after its
  rally ended, while it falls), and the close is 0.3% above the close 12
  steps ago. The size is trimmed so **aggregate exposure across all three
  assets never exceeds 60% of equity at entry** (and never below the legal
  20% minimum order): the assets are correlated, so three 30% positions are
  one ~90% bet. No position is entered before 192 closes of warmup (see
  below), and no order is sent at step 287 or later (it cannot fill).
- **SELL 100%** when the close falls back to the slow SMA (regime break) or
  2.5% below the position's peak close (trailing stop). Once per position, at
  +5% above the entry price, it banks part of the position (a 20% sell) and
  lets the runner ride.
- **BRAKE:** if tracked equity at *completed steps* falls 3% below its peak
  for two completed steps running, it sells every position (one order at a
  time) and stops entering for 24 steps (6h), then re-arms with the peak
  reset to current equity. The streak counts completed steps once each,
  never asset lines: two lines inside one timestamp are one step of
  evidence, not two. **The brake is a slide limiter, not a drawdown cap.**
  It can only react after a fall has printed, so a one-candle −40% gap
  through it still costs roughly exposure × gap. What bounds that cost is
  the 60% exposure cap committed before the gap, not the brake.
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
  from the next completed snapshot and retries; from step 283 it buys the
  first asset line it sees, so a fill is secured while steps remain. In a
  window with a rally the insurance never fires.

## Warmup: 192 closes, kept on evidence

Nothing trades before step 192 (48h). A warm-started SMA — averaging the
closes available from step 96, 128 or 160 — was compared on the calibration
set in `validate.py` (12 seeds × 10 regimes) and lost everywhere that
matters: practice 1.015/1.013/1.015 vs 1.029 for the full 192, calibration
mean 0.961/0.961/0.963 vs 0.964, and even the early-rally regime it was
meant to help (0.961/0.968/0.975 vs 0.981). A shorter average is a noisier
breakout line; the chop entries it admits cost more than the early rallies
it catches. The blindness is deliberate and now measured, not assumed.

## Validation (`validate.py`, shipped in this repo)

`validate.py` is a deterministic harness: an exact-integer port of the
grader ledger, seeded synthetic windows across ten regimes (chop, flat, up,
down, rally-late, rally-then-crash, crash-then-rally, early rally, −40%
gap crash, missing candles), hard checks for the insurance/brake/expiry/
step-index failure modes, and practice replay from the kit dataset
(`--kit`). Calibration seeds (20000s) chose between variants; holdout seeds
(90000s) were reported only, never tuned on.

**Practice window:** final **1.0366 BTC**, worst drawdown **0.74%**, score
**1.0290 BTC**, 6 trades, 0 rejected. (The pre-review version scored 1.0338
with 1.42% drawdown and 8 trades, but could finish a falling window with
zero filled trades and no prize, sized orders off a stale ledger mirror,
counted its brake streak per asset line, and allowed ~90% aggregate
exposure. The 0.005 of practice score buys those fixes and halves the
practice drawdown.)

**Insurance checks:** uniform −10% window → 1 filled trade, score 0.9960;
uniform −28.7% → 1 trade, 0.9925; flat → 1 trade, 0.9976; planned asset
missing for three steps, or missing at the fill step → replans/retries and
still fills.

**Holdout** (30 seeds per regime, defaults, never tuned on; mean score,
worst seed, mean drawdown):

| regime | mean | worst | DD |
|---|---|---|---|
| chop | 0.988 | 0.959 | 1.1% |
| flat | 0.998 | 0.997 | 0.1% |
| up | 0.992 | 0.931 | 1.4% |
| down | 0.988 | 0.949 | 0.7% |
| rally late | 1.029 | 1.004 | 0.7% |
| rally then crash | 0.989 | 0.957 | 0.7% |
| crash then rally | 1.003 | 0.958 | 1.1% |
| early rally | 0.984 | 0.953 | 1.2% |
| gap crash (−40% one candle) | 0.678 | 0.582 | 19.0% |
| missing candles | 0.996 | 0.986 | 0.3% |

Zero-fill windows in holdout: **0 of 300**. The gap-crash regime is the
honest tail: with up to 60% exposure committed, a −40% gap costs about
19% drawdown on average there, and no exit rule can prevent it — only a
smaller cap would, at the cost of every rally window (calibration: cap 45
scores 1.008 on practice, size 20 / cap 60 scores 1.021; both were
rejected for giving up more in ordinary regimes than the tail is worth).

## Known remaining flaws

- **Warmup blindness.** A rally that starts and ends inside the first 48
  hours is missed; the bot falls back to the insurance trade. Measured
  above; kept.
- **Entry lag.** Confirmation costs the first ~1–2% of a rally. A looser
  threshold (1%) was tested earlier: +0.006 practice, −0.004 worst case.
  The tighter setting was kept.
- **The take-profit caps rallies.** Banking part of the position at +5%
  costs score when a rally runs to +10%; it is kept because it cuts
  drawdown in chop/down regimes.
- **One order at a time.** Liquidating two positions takes two steps, and
  entries stagger by a step. That is the price of an exact ledger mirror.
- **Gap tail.** See above: bounded by the exposure cap, not eliminated.
- **One 15-minute candle of fill lag** on every order, per the protocol.

## Determinism

No randomness, no wall time, no network, no environment reads. Two runs
over the practice window give byte-identical decision streams (SHA-1
`58556b5013a8ca8835751525eab8bae7e69fa36c`, 864 lines, 6 non-hold
decisions, ~0.07s per run).
