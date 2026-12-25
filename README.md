# Data Cleaning Agent

A local-first workspace for conversational data profiling, editable cleaning plans, explicit approval, and safe dataset export.

## Features

- 39 deterministic cleaning operations across missing values, duplicates, text normalization, type conversion, validation rules, outliers, headers, and undo/restore.
- CSV, XLSX, JSON, and Parquet import/export (up to 20 MB, 2,000 columns, 2 million cells).
- Works offline without an API key, with 16 optional local and cloud AI providers.
- Contextual workspace tabs: Overview (missing-value and type distribution charts), Data preview (hidden until explicitly revealed), Quality findings, Cleaning plan, and Results & history.
- Atomic, approval-gated execution with identifier protection, 5-version / 128 MiB bounded undo, and warm neutral light/dark themes.

## Interface

![Data Cleaning Agent chat interface](docs/screenshots/chat-interface.png)

![Data Cleaning Agent cleaning workspace](docs/screenshots/cleaning-workspace.png)

## Quick start

```powershell
git clone https://github.com/satyearth/aiagent-data-cleaning.git
cd aiagent-data-cleaning
uv sync --locked
.\.venv\Scripts\python.exe app.py --port 8503
```

Open **http://127.0.0.1:8503**. Press `Ctrl+C` in the terminal to stop the server.

Already installed? Pull the latest changes, run `uv sync --locked`, and launch with `.\.venv\Scripts\python.exe app.py --port 8503`. The old Streamlit launch command is no longer used.

## Usage

1. Click **Upload** (CSV, XLSX, JSON, or Parquet) or **Try sample**.
2. Inspect **Overview** and **Quality findings**, or reveal rows explicitly in **Data preview**.
3. Ask questions such as *"Analyze my dataset"*, *"Show missing values"*, or *"Find duplicates"*.
4. Open **Cleaning plan**, review or edit steps, optionally preview an anonymous AI request, and click **Approve and apply plan**.
5. Use **Undo**, **Restore**, or **Export** to download the cleaned file or anonymous quality report.

## Providers

NVIDIA NIM (`nvidia/nemotron-3.5-lightning-30b-a3b` live-verified with `chat_template_kwargs: {"enable_thinking": false}`), OpenAI, Google Gemini, Anthropic Claude, DeepSeek, xAI Grok, Groq, Mistral AI, OpenRouter, Together AI, Cerebras, Hugging Face, Azure OpenAI, Ollama, LM Studio, and custom OpenAI-compatible endpoints. See [PROVIDERS.md](PROVIDERS.md).

Only NVIDIA NIM has been live-verified; the other 15 provider adapters are mock-tested only.

## Privacy

The server binds strictly to loopback (`127.0.0.1` / `localhost` / `::1`) with host and origin guards. API keys are saved locally in plaintext `.env` (ignored by Git). Conversation history stores only bounded metadata and chat text in `.cleaner_state.json` (never uploaded datasets, raw rows, or API keys). Uploaded data stays in server memory only. AI requests send only anonymous aggregate summaries, column positions, coarse types, issue flags, and offered operations — never raw rows, source headers, or free-form chat text. Exports use fixed filenames (`cleaned_dataset.<ext>`), CSV formula neutralization, and literal Excel text. See [VERIFICATION.md](VERIFICATION.md) for verification results and security disclosures (including the revoked-key incident).

## Stack

Python · FastAPI · Uvicorn · Pandas · PyArrow · Pydantic · HTML/CSS/JavaScript

Run regression tests: `uv run --locked pytest -q --tb=short` (192 passed, 0 failed).
