---
paths:
  - "backend/**/*.py"
---

# Backend data code

- New code reads lazily: `pl.scan_parquet` or `pl.scan_csv`, `select` only the needed columns,
  and `collect` or `sink` once at the end. Name lazy frames `*_lf` and eager ones `*_df`.
- No `map_elements`, no `iter_rows`, no Python loops or dicts over rows. Express it as Polars
  expressions.
- Polars only. No pandas.
- Code must handle datasets far beyond the test sizes. Never hold whole datasets in agent
  context. Agents see samples and summaries.
- Never change a non-missing value. Only empty cells are filled.
- Shared code goes in the shared modules (`helpers/`, `solantis_operators/`). A worker module
  holds only worker-specific code. Each constant lives in the module it belongs to.
