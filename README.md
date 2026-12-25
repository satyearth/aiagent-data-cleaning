# AIAgent-data-cleaning

Standalone local-first conversational data cleaning application built with **FastAPI** and native **HTML, CSS, and JavaScript**. All 39 cleaning operations work offline without an API key or model server. Optional AI can recommend steps from a local shortlist; only explicit user approval modifies the working copy.

## Features

- **Upload & profile locally** — CSV, XLSX, JSON and Parquet up to 20 MB, 2,000 columns and 2 million cells. Original uploads are never modified.
- **39 deterministic operations** — Missing values (mean, median, mode, constant, forward/backward fill, interpolate, drop rows/columns), exact/key deduplication, text standardization and category mapping, type conversions (numeric, integer, float, boolean, datetime, currency, percentage), read-only validation rules, outlier capping/winsorization/removal, snake_case headers, undo and restore.
- **Contextual cleaning workspace** — Compact tabs for Overview (with missing-value and data-type distribution charts), Data preview (hidden until explicitly revealed), Quality findings, Cleaning plan, and Results & history.
- **Approval-based planning** — Review affected counts, risks and before/after totals before committing. Staged plans recheck shape, nulls, types, protected IDs and saved constraints atomically.
- **Undo, restore & export** — Bounded undo (5 snapshots / 128 MiB per chat), restore original, anonymous Markdown/JSON quality reports, and in-memory CSV, XLSX, JSON and Parquet downloads with CSV formula protection and literal Excel text.
- **Local conversation history** — Collapsible sidebar, rename/delete/clear controls, and bounded metadata persistence in gitignored `.cleaner_state.json` (never persists uploaded datasets, raw rows, or API keys).
- **Warm neutral light & charcoal dark themes** — Toggle directly from the sidebar footer or Settings.
- **16 optional AI providers** — OpenAI, Google Gemini, Anthropic Claude, NVIDIA NIM (`nvidia/nemotron-3.5-lightning-30b-a3b` live-verified with `chat_template_kwargs: {"enable_thinking": false}`), DeepSeek, xAI Grok, Groq, Mistral AI, OpenRouter, Together AI, Cerebras, Hugging Face, Azure OpenAI, Ollama, LM Studio and Custom OpenAI-compatible endpoints. See [PROVIDERS.md](PROVIDERS.md).

## Installation & launch

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
.\.venv\Scripts\python.exe app.py --port 8503
```

Open `http://127.0.0.1:8503`. Press `Ctrl+C` in the terminal to stop the server.

## Typical workflow

1. Click **Upload** (CSV, XLSX, JSON or Parquet) or **Try sample**.
2. Inspect **Overview**, **Quality findings**, or explicitly reveal rows in **Data preview**.
3. Ask questions in the composer such as *"Analyze my dataset"*, *"Show missing values"*, *"What about column 2?"* or *"Find duplicates"*.
4. Open **Cleaning plan**, review or edit steps, optionally preview an anonymous AI request, and click **Approve and apply plan**.
5. Inspect **Results & history** to **Undo** or **Restore**, and use **Export** to download the cleaned dataset or anonymous quality report.

## Privacy & safety

- Binds strictly to loopback (`127.0.0.1` / `localhost` / `::1`) with host and origin guards.
- Uploads, profiles, cells and undo history stay in server memory only; cells stay hidden until explicitly revealed in **Data preview**.
- AI requests send only anonymous aggregate summaries, column positions, coarse types, issue flags and offered operation codes — never raw rows, source headers, category labels or free-form chat text.
- Custom and Azure endpoints enforce HTTPS, public DNS checks, IP pinning, no redirects and no proxy inheritance. Local adapters require explicit loopback URLs with port ≥ 1024 and `/v1`.
- Export files use fixed name `cleaned_dataset.<ext>`, enforce a 20 MiB output limit (200,000 cells for XLSX), neutralize CSV formulas and write large integer IDs/decimals as text in XLSX.
- Removing Streamlit eliminated **19 unused packages including `pillow==13.0.0`**, resolving the previously tracked `GHSA-rr9w-vmjp-9cg9` / `CVE-2026-137940` advisory.

## Verification

```powershell
uv run --locked pytest -q --tb=short
uv lock --check
```

See [VERIFICATION.md](VERIFICATION.md) and [PROVIDERS.md](PROVIDERS.md) for details.
