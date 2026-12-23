# Local verification

## Final release verification · 23 December 2026

All **209 tests** passed with warnings treated as errors (204 baseline tests plus 5 new tests in `tests/test_persistence.py` covering `.env` persistence, browser-refresh/restart restoration, provider isolation on switch/remove, safe error fallback codes, and anonymous column follow-up responses). Registry checks confirmed **39 cleaning operations** across 8 groups and **16 provider adapters**. No live AI API requests were made.

### Static, dependency & security checks

- `uv run --locked python -m compileall -q cleaner streamlit_app.py benchmark.py tests` — passed
- `uv run --locked ruff check .` — passed
- `uv run --locked ruff format --check .` — passed
- `uv run --locked ruff check --select S cleaner streamlit_app.py benchmark.py` — passed
- `uv run --locked ty check` — passed
- `uv lock --check` & `uv pip check` — passed (58 resolved, 57 compatible)
- `detect-secrets 1.5.0` scan (excluding `.venv`, caches, `.env`, `uv.lock`) — 0 findings
- `uv audit --locked` — 1 known unresolved upstream advisory: **Pillow 13.0.0** ([GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) / `CVE-2026-137940`, ImageMath integer division/modulo exception on crafted mode-`I` TIFFs containing `INT32_MIN`). Direct check of `https://pypi.org/pypi/pillow/json` confirmed `13.0.0` is the latest published release. Pillow is pulled in transitively by Streamlit only; source scans found zero `ImageMath` references across the project, Streamlit, and openpyxl. The audit remains enabled and informational in CI until a patched release is published.

### Profiling benchmarks (`benchmark.py`, ms)

Deduplicating `nunique()` scans and checking placeholders, padded/long-integer IDs, and non-numeric candidacy over unique `value_counts`:

| Shape | Metric | Before | After |
| --- | --- | ---: | ---: |
| Wide (80 × 250) | upload / profile / plan / commit | 283.0 / 224.2 / 245.7 / 228.8 | 251.5 / 189.0 / 207.9 / 193.6 |
| Sparse (10,000 × 12) | upload / profile / plan / commit | 120.0 / 57.0 / 66.5 / 64.0 | 107.9 / 39.4 / 47.0 / 46.6 |
| Tall (100,000 × 3) | upload / profile / plan / commit | 737.1 / 471.5 / 485.2 / 494.2 | 464.9 / 159.1 / 232.1 / 226.1 |

### Browser & persistence verification

Verified against headless Microsoft Edge via Playwright (`uv run --no-project --with playwright`, not an app dependency) on loopback:

- Desktop light & dark (1440×900) and mobile light (390×844): zero horizontal overflow, zero console/page errors.
- Core workflow: **Try sample** → anonymous column follow-up (*"What about column 2?"*, no raw header/value leak) → **Review cleaning plan** → uncheck step switches to **Preview revised plan** → approve (**Version 1 applied**) → **Export** → **Prepare download** and **Download cleaned dataset** side-by-side.
- Permanent `.env` persistence across `page.reload()`, **New chat**, complete server stop & fresh restart, provider switching (preserving other providers' credentials), masked key reload indicator, and explicit **Remove saved .env credentials** (removing only the targeted provider).
- Physical touch devices, screen readers, non-Edge browser engines, and live third-party API accounts remain unverified.
