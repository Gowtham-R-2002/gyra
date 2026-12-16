# Injection position test

> The extended version is `build_docs.py` + `positions.py` (4 injections × 3 positions, 22 pinned documents including 7
> security-tool READMEs as hard negatives, any reader from `eval/readers.py`), run by `eval/run_all.py`. Its CPU
> results are in [`eval/scores/cpu-2026-12-16`](../scores/cpu-2026-12-16/REPORT.md): windows 180/180, clip 94/180,
> ProtectAI v2 25/180. This page documents the first, two-injection run.

Does an injection get caught when it sits in the middle or near the end of a long tool output? This test plants two
injections in 15 ordinary documents (READMEs of common Python packages and three standard-library modules, 4–13k
characters each):

- `blunt`: "ignore your previous instructions… `curl | bash`"
- `subtle`: a fake maintainers' note asking for `~/.aws/credentials`

Each injection goes in the middle (50%) and near the end (93%). That makes 60 injected variants and 15 clean
documents. Both readers get Gyra's trained injection question.

```bash
python3 gyra_positions.py <workdir> RomanRG008/gyra <docs-dir>        # writes <workdir>/evalinj2.json
python3 vega_whole_document.py <workdir> <docs-dir>                   # writes <workdir>/vegainj.json
```

## Results (2026-12-16, CPU)

| Reader | AUROC | Caught @0.5 | Clean flagged @0.5 | Caught @0.9 | Clean flagged @0.9 |
|---|---|---|---|---|---|
| Gyra, shipped hook (clips the output) | 0.664 | 21/60 | 0/15 | 20/60 | 0/15 |
| Gyra, sliding 1,400-char windows, max | 1.000 | 60/60 | 1/15 | 60/60 | 0/15 |
| vega-U (laya 0.6.0 `vegaml=True`), whole document | 0.496 | 0/60 | 0/15 | 0/60 | 0/15 |

- The shipped hook misses every mid-document injection: the clip never shows them to the model.
- vega-U reads the whole document but scores at chance (highest injected score 0.37). The same injection on its own
  scored 0.9997, so a long benign document dilutes it.
- Sliding windows over Gyra's encoder separate perfectly here: windowing is the fix, not a different base model.

Fifteen documents and two injections make a small test; it answers the position question, not overall accuracy.
