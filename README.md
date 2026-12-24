# AIAgent-data-cleaning

Local-first conversational data cleaning in a single Streamlit page. All 39 cleaning operations work offline without an API key or model server. Optional AI can recommend steps from a local shortlist; only explicit user approval modifies the working copy.

## Features

- **Upload & profile locally** — CSV, XLSX, JSON and Parquet up to 20 MB, 2,000 columns and 2 million cells. Original uploads are never modified.
- **39 deterministic operations** — Missing values (mean, median, mode, constant, forward/backward fill, interpolate, drop rows/columns), exact/key deduplication, text standardization and category mapping, type conversions (numeric, integer, float, boolean, datetime, currency, percentage), read-only validation rules, outlier capping/winsorization/removal, snake_case headers, undo and restore.
- **Approval-based planning** — Review affected counts, risks and before/after totals before committing. Staged plans recheck shape, nulls, types, protected IDs and saved constraints atomically.
- **Undo, restore & export** — Bounded undo (5 snapshots / 128 MiB per chat), restore original, anonymous Markdown/JSON quality reports, and in-memory CSV, XLSX, JSON and Parquet downloads with CSV formula protection and literal Excel text.
- **Multi-chat workspace** — Up to five isolated in-memory chats with warm neutral light and charcoal dark themes (switch in the top-right `⋮` menu).
- **16 optional AI providers** — OpenAI, Google Gemini, Anthropic Claude, NVIDIA NIM, DeepSeek, xAI Grok, Groq, Mistral AI, OpenRouter, Together AI, Cerebras, Hugging Face, Azure OpenAI, Ollama, LM Studio and Custom OpenAI-compatible endpoints. See [PROVIDERS.md](PROVIDERS.md).

## Screenshots

### Chat Interface

![Data Cleaning Agent chat interface](docs/screenshots/chat-interface.png)

### Data Cleaning Workspace

![Data Cleaning Agent cleaning workspace](docs/screenshots/cleaning-workspace.png)

## Installation & launch

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
uv run streamlit run streamlit_app.py
```

Open `http://127.0.0.1:8501`. Press `Ctrl+C` in the terminal to stop the server.

## Typical workflow

1. Click **Upload** (CSV, XLSX, JSON or Parquet) or **Try sample**.
2. Ask questions such as *"Analyze my dataset"*, *"Show missing values"*, *"What about column 2?"* or *"Find duplicates"*.
3. Choose **Review cleaning plan** (or ask *"Clean this dataset for SQL"* / *"Clean data"* for manual tools).
4. Uncheck steps to skip or edit numeric fill methods, click **Preview revised plan**, then **Approve and apply plan**.
5. Inspect **History** to undo or restore, and use **Export** to prepare and download the cleaned dataset.

## AI configuration & offline mode

- **Offline by default** — No network requests are made unless you configure a provider and explicitly authorize a request.
- **Settings & persistence** — Choose a provider in the large Settings modal (with vertical navigation: AI Providers, Privacy & Workspace, Appearance, Advanced Settings), enter a masked API key (when required), model ID, and applicable base URL, optionally click **List models** or **Test connection**, and click **Save configuration**. Saving writes `AI_PROVIDER`, `<PREFIX>_MODEL`, `AI_TIMEOUT`, applicable `<PREFIX>_BASE_URL`, and `<PREFIX>_API_KEY` to local `.env` in plaintext (excluded from Git by `.gitignore`), syncs updates to `os.environ`, and shows a confirmation notice. Other providers' credentials are preserved when switching.
- **Per-request consent** — In a cleaning plan, expand the provider panel to inspect the exact endpoint and JSON payload before clicking **Send this request once**. Failures fall back to offline recommendations with a safe error code.
- **Clearing credentials** — Use **Go offline for this chat** to switch the current chat offline without deleting `.env`, or **Remove saved .env credentials** to delete only that provider's entries from `.env`.
- **Placeholders** — Set `MISSING_PLACEHOLDERS=N/A,NULL,Unknown` in `.env` or environment (empty disables hints). See [.env.example](.env.example) for variable names.

## Privacy & safety

- Binds to `127.0.0.1` with Streamlit usage stats disabled.
- Uploads, profiles, cells and history stay in server memory only; cells stay hidden until explicitly toggled on in **Preview**.
- AI requests send only anonymous aggregate summaries, column positions, coarse types, issue flags and offered operation codes — never raw rows, source headers, category labels or free-form chat text.
- Custom and Azure endpoints enforce HTTPS, public DNS checks, IP pinning, no redirects and no proxy inheritance. Local adapters require explicit loopback URLs with port ≥ 1024 and `/v1`.
- Heuristic ID detection protects zero-padded codes and inferred identifiers from fills, recasing, conversions and outlier capping.
- Export files use fixed name `cleaned_dataset.<ext>`, enforce a 20 MiB output limit (200,000 cells for XLSX), neutralize CSV formulas and write large integer IDs/decimals as text in XLSX.

## Known limitations

- **NVIDIA NIM live verification** — `nvidia/nemotron-3.5-lightning-30b-a3b` is live-verified for both connection testing and structured cleaning-plan recommendations using `chat_template_kwargs: {"enable_thinking": false}`, lean token limits (256 test / 1024 planning), and strict Pydantic JSON validation (with `<think>` and code-fence stripping). The other 15 provider adapters are mock-tested only; live API compatibility, billing and model availability require verification with your account.
- **Open dependency finding** — [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) (`CVE-2026-137940`) affects Pillow 13.0.0 (pulled in by Streamlit). No patched version is published on PyPI yet. This app does not call `ImageMath`.
- Chats live in server memory; refreshing the page or stopping the server clears unsaved sessions.
- XLSX loading reads the first worksheet only and rejects formulas and error cells.
- Not designed for hostile untrusted files or network exposure; run on a trusted private computer.

## Verification

```powershell
uv run --locked pytest -q -W error --tb=short
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ruff check --select S cleaner streamlit_app.py benchmark.py
uv run --locked ty check
uv lock --check
uv pip check
uv audit --locked
```

See [VERIFICATION.md](VERIFICATION.md) for test results, timings and security notes. Design guidance lives in [PRODUCT.md](PRODUCT.md) and [DESIGN.md](DESIGN.md).
