# pine

Pine scripts for the indicator product. **Python (`smc-research`) is the
source of truth** — these are ports, kept honest by the parity harness
(Plan B M4). Any semantic change lands in Python first.

```
lite/ict_smc_lite.pine     → publish OPEN SOURCE on TradingView (M1)
pro/ict_smc_pro.pine       → publish INVITE-ONLY, protected source (M5) — drafted
parity/ict_smc_parity.pine → NOT for publication: chart-export variant for the
                             M4 harness (plot titles = DEFAULT_COLUMN_MAP)
lib/                       → shared drawing plumbing library (optional) — not started
presets/                   → generated from smc-research/presets — not started
```

## M4 parity run (one manual pass per Pine change)

1. Add `parity/ict_smc_parity.pine` to a clean BTCUSD 15m chart (≥12 months
   visible; scroll back to load history).
2. Chart menu → "Export chart data…" → CSV (include the indicator plots).
3. `cd smc-research && uv run python -c "from smc_research.parity import diff_export; from smc_research.detectors import *; print(diff_export('<csv>', [FVGDetector(), OrderBlockDetector(), StructureDetector(), LiquiditySweepDetector()]).summary())"`
4. Gate: ≥98% match; explain every leftover individually. Below 98% → fix
   Pine, never the threshold.

## M5 Pro publication checklist (after M4 passes)

- [ ] M4 parity ≥98% on BTCUSD 15m over 12 months.
- [ ] Bar-replay repaint check: no historical signal moves (MTF filter uses
      prior confirmed HTF value with `lookahead_off` by construction — verify anyway).
- [ ] Stats panel vs Python: same window, numbers within 2 percentage points.
- [ ] Alert JSON schema aligned with `tradingview-webhook-relay` (needs that
      repo in session scope; current payload documented in the script).
- [ ] Publish invite-only via the NORMAL public listing flow (never private
      publication + external selling — permanent-ban territory).
- [ ] Honest description; no performance claims; disclaimer.

## M1 publication checklist (Lite)

Pre-publication (all must pass — a ban kills Track B permanently):

- [ ] Read TradingView **House Rules** and **Script Publishing Rules** end to
      end, once, in full.
- [ ] Load on 5 instruments × 3 timeframes (BTC, ETH, EURUSD, SPY/ES, one
      more × 5m/15m/1h): no runtime errors, no "max objects" warnings,
      loads < ~3 s on a 20k-bar chart.
- [ ] Verify **no repainting**: bar replay, confirm no historical signal
      moves. All signals confirm on bar close by construction — verify anyway.
- [ ] Description: honest explanation of method. **Zero mention of any paid
      version, no sales links, no teaser framing, no performance claims.**
- [ ] Educational / not-financial-advice disclaimer in description.
- [ ] Replace `© [your TradingView username]` in the header.

Known port-fidelity notes (for the parity harness):

- `ta.pivothigh/pivotlow` confirm swings `swingStrength` bars after the
  pivot — same delay as Python `StructureDetector`.
- OB displacement baseline is `ta.sma(|body|, 20)[1]` — prior 20 bars,
  current bar excluded, matching Python's deque-then-append order.
- Sessions anchor to UTC via `time(tf, session, "UTC")`, never
  `syminfo.timezone`.

## Verification status

- [x] Ports Python detector semantics 1:1 (by construction, reviewed)
- [ ] Compiled on TradingView (cannot be done from this environment — paste
      into the Pine editor)
- [ ] 5×3 instrument/timeframe visual pass
- [ ] Parity diff vs Python ≥98% (M4 harness, not yet built)
