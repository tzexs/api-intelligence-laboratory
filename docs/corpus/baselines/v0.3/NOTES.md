# Baseline v0.3 — revision note

**Previous:** v0.2. **Reason:** C1a, C4a and C3d, in that order.
**Full analysis:** [Findings 0004](../../../findings/0004-checkpoint-c1a-c4a-c3d.md)

## What moved

| Layer | APIs affected | Rows |
|---|---|---|
| claims | elexon, mock_provider, open_charge_map | -6 / +1 / +2 |
| resolution | github (C3d, no claim changed), elexon, mock_provider, open_charge_map | 12 rows on github |
| capability | elexon (FL-3), open_meteo (FL-2), open_charge_map (FL-1) | 3 |
| questions | elexon, smard, open_meteo, open_charge_map | — |

## Published numbers this invalidates

- **Findings 0001 §3** — `field.type` contradicted 6 (0.6%) becomes **0 (0%)**.
  The entire measured error rate was an absence counted as a disagreement.
- **Findings 0001 §0** — corpus contradictions 20 → 14.
- **Findings 0003 §8** — corpus contradictions 26 → 18.
- **Findings 0003 §6.1** — `FL-2` block rate 43% → 57%, strengthening the
  falsification rather than weakening it.

## Caveat carried forward

Five stores were re-derived because the model cannot retract a claim made by a
superseded rule. Elexon's `FL-3` improvement is a consequence of discarding a
stale run, not of a better rule. See Findings 0004 §3.3.
