# Local verification

## Security remediation & standalone FastAPI migration · 25 December 2026

- **Revoked-key incident disclosure:** Commit `58d0158` accidentally staged and pushed `.env` (containing `AI_PROVIDER`, `NVIDIA_MODEL`, `AI_TIMEOUT`, and `NVIDIA_API_KEY`) because a previous `.gitignore` edit introduced an unintended `!.env` negation rule. Commit `79b8c06` removed `.env` from `HEAD` without rewriting Git history. The exposed NVIDIA API key has been **revoked by the user**. Historical copies remain in Git history unless explicitly rewritten in the future.
- **Safeguards added:** Fixed `.gitignore` to cleanly ignore `.env`, `.env.*`, `.cleaner_state.json`, and `.cleaner_state.json.*` while keeping `!.env.example`. Installed a local `.git/hooks/pre-push` hook that blocks pushes containing sensitive files.
- **Dependency cleanup:** `uv remove streamlit` uninstalled 19 packages including `pillow==13.0.0`, eliminating the `GHSA-rr9w-vmjp-9cg9` / `CVE-2026-137940` advisory from the environment.
- **FastAPI migration:** Legacy Streamlit `AppTest` files (`test_app.py`, `test_persistence.py`, `test_workflow.py`, `test_workspace.py`) were replaced by FastAPI `TestClient` tests in `tests/test_fastapi.py` and `tests/test_safety.py`.

## Final release verification · 25 December 2026

- **Regression suite (`pytest`):** **209 passed, 0 failed** in 32.26s. The two tests in `tests/test_app.py` (`test_nvidia_requires_opt_in_and_only_runs_on_suggestion`, `test_all_analysis_prompts_remain_local_when_provider_enabled`) are now isolated from the user's local `.env` by patching `cleaner.config.read_saved_provider`.
- **Live NVIDIA verification:** Verified against `https://integrate.api.nvidia.com/v1` using `nvidia/nemotron-3.5-lightning-30b-a3b` with `chat_template_kwargs: {"enable_thinking": false}`:
  - `test_connection()` returned `True` (256-token budget).
  - `generate_structured_plan()` succeeded in under 2 seconds (`reasoning_tokens: 0`) and returned a valid Pydantic-checked `Selection` (`trim`, `mode`, `snake_case`).
- **Configuration persistence:** `update_env()` atomically updates `.env` and syncs changes/removals to `os.environ`; `read_saved_provider()` handles empty `AI_PROVIDER` values cleanly; the Settings modal (`width="large"`, vertical section navigation) displays a confirmation notice on save.
- **UI & screenshots:** User-approved screenshots added to `docs/screenshots/chat-interface.png` and `docs/screenshots/cleaning-workspace.png`.
- **Other providers:** The other 15 provider adapters remain mock-tested only.

## Previous verification · 23 December 2026

All **209 tests** passed with warnings treated as errors (204 baseline tests plus 5 new tests in `tests/test_persistence.py` covering `.env` persistence, browser-refresh/restart restoration, provider isolation on switch/remove, safe error fallback codes, and anonymous column follow-up responses). Registry checks confirmed **39 cleaning operations** across 8 groups and **16 provider adapters**. No live AI API requests were made.

### Static, dependency & security checks

- `uv run --locked python -m compileall -q cleaner streamlit_app.py benchmark.py tests` — passed
- `uv run --locked ruff check .` — passed
- `uv run --locked ruff format --check .` — passed
- `uv run --locked ruff check --select S cleaner streamlit_app.py benchmark.py` — passed
- `uv run --locked ty check` — passed
- `uv lock --check` & `uv pip check` — passed (58 resolved, 57 compatible)
- `detect-secrets 1.5.0` scan (excluding `.venv`, caches, `.env`, `uv.lock`) — 0 findings
- `uv audit --locked` — 1 known unresolved upstream advisory: **Pillow 13.0.0** ([GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) / `CVE-2026-137940`, ImageMath integer division/modulo exception on crafted mode-`I` TIFFs containing `INT32_MIN`). Direct check of `https://pypi.org/pypi/pillow/json` confirmed `13.0.0` is the latest published release. Pillow is pulled in transitively by Streamlit only; source scans found zero `ImageMath` references across the project, Streamlit, and openpyxl. The audit remains informational until a patched release is published.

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
