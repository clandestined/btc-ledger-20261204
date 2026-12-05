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

Per asset it keeps the slow SMA of the close (192 candles = 48h), the
close 48 steps ago, the close 12 steps ago, and the position's peak close
since entry. It also mirrors the grader's ledger exactly (integer pBTC
balances, fills at the next candle's open with the 0.3% fee), so it knows its
own equity and peak at every line.

- **BUY 30%** of total holdings when, for two steps running, the close beats
  the slow SMA by 2%, the close is above the close 48 steps ago (the move is
  still going up — a price can sit above a slow average for days after its
  rally ended, while it falls), and the close is 0.3% above the close 12
  steps ago. No position is entered before 192 closes of warmup, and no order
  is sent on the last step (it cannot fill).
- **SELL 100%** when the close falls back to the slow SMA (regime break) or
  2.5% below the position's peak close (trailing stop). Once per position, at
  +5% above the entry price, it banks two-thirds of the position (a 20% sell)
  and lets the runner ride.
- **BRAKE:** if its own tracked equity falls 3% below its peak for two steps
  running, it sells every position and stops entering for 24 steps (6h), then
  re-arms with the peak reset to current equity. A one-step noise dip never
  triggers it.
- **INSURANCE:** a prize needs at least one filled trade of the bot's own. If
  no trade has filled by step 276, the bot buys 20% of the asset with the
  strongest 48-step return and holds it to the end (exits skipped for it, the
  equity brake still applies). In a window with a rally it never fires.

Buys are sized off total holdings and capped by the BTC actually free after
pending buys, so the bot never issues an order the ledger must reject for
insufficient BTC. Sells are 100% of the position (or the 20% take-profit).

## Validation (local replay, exact-integer port of the house engine, verified
## byte-equal against `grade-local` on the momentum baseline)

Practice window (the only real data): **final 1.0487 BTC, worst drawdown
1.42%, score 1.0338 BTC, 8 trades, 0 rejected.** The passive
buy-at-step-192-and-hold benchmark scores 1.0670 on practice; this bot gives
up ~0.03 of that for its confirmation filters, which are what keep it from
bleeding in every other regime.

Synthetic 288-step windows (same volatilities, 3–5 seeds each, mean scores):

| window | this bot | passive hold-from-192 |
|---|---|---|
| chop (flat, noise only) | 0.988 | 0.972 |
| steady up +10% | 0.978 | 0.983 |
| steady down −10% | 0.992 | 0.912 |
| rally late (flat, then +10%) | 1.034 | 1.061 |
| rally then crash | 0.988 | 0.901 |
| crash then rally | 1.014 | 1.031 |

The bot beats the passive benchmark everywhere except steady-up and
rally-shaped windows, where it trails by 0.005–0.027 for entering late on
confirmation; it beats it by 0.08–0.09 in down and rally-then-crash windows,
where the exits and the brake earn their keep. Worst synthetic mean is the
steady-up window at 0.978 — that regime's own ceiling is ~0.983 (the noise
drawdown eats the drift even for a passive holder), so the bot sits within
0.005 of what the regime allows.

## Known remaining flaws

- **Warmup blindness.** Nothing trades before step 192 (48h). A rally that
  starts and ends inside the first 48 hours is missed entirely; the bot would
  then fall back to the insurance trade at step 276. The 48h average is what
  makes the signal chop-proof, so this is a deliberate trade, not an oversight.
- **Entry lag.** Confirmation costs the first ~1–2% of a rally (practice
  entries at steps 232–248 vs the rally's start at ~228) and SOL's breakout
  lags ETH/RAY by up to 16 steps. A looser threshold (1%) was tested: +0.006
  practice, −0.004 worst case. The tighter setting was kept.
- **The take-profit caps rallies.** Banking two-thirds at +5% costs ~0.01–0.02
  of score when a rally runs to +10% (practice, rally-late). It was kept
  because it cuts the practice drawdown from 1.78% to 1.42% and improves the
  chop/down means.
- **One 15-minute candle of fill lag.** Every order fills at the next
  candle's open; in a fast rally that costs a fraction of the move. There is
  no way around it in the protocol.

## Determinism

No randomness, no time, no network, no environment reads. Two runs over the
practice window give byte-identical decision streams (SHA-1
`85dca7a5a2f6a82858090c79046a964c7693e47d`, 864 lines, 8 non-hold decisions).
