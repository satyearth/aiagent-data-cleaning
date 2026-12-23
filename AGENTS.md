# Project instructions

Maintain one local-first cleaning workflow with optional recommendation providers. Keep one agent and a single Streamlit page. Use Python 3.12+, type hints, small modules and uv. Do not add autonomous cleaning, agent frameworks, retrieval infrastructure or remote storage.

## Safety and behavior

- Parse uploads from bytes. Never write datasets to disk, trust an upload name as a path, or modify the original frame.
- Keep uploaded data in per-session state. Clear prior approvals, history and provider consent on file changes.
- Keep profiles local and read-only. Report columns by position, keep text placeholders separate from nulls and exclude ambiguous dates from ranges. Refresh the profile after approved changes.
- Present the impact before changing a working copy. Require explicit approval in both the UI and deterministic cleaning code.
- Add operations to the registry with strict parameter checks. Use current one-based column positions and read-only candidates. Validate and profile before commit. Invalidate superseded previews. Test refusal, rollback and bounded undo for every new mutation path.
- Protect inferred identifiers, refuse partial conversions and keep validation rules read-only. Never infer a date order from ambiguous data.
- Export only approved working data through explicit in-memory downloads. Keep fixed filenames, size limits, CSV formula protection and literal XLSX text. Test all formats using synthetic fixtures.
- Keep data, identifiers, prompts, credentials, model text and raw exceptions out of logs and reports. Use synthetic fixtures.
- Keep network access in `cleaner/provider.py`. Preview and authorize the exact anonymous planning payload per request. The legacy NVIDIA shortcut can send only two approved quality flags. Keep credentials scoped to a provider and endpoint. Reject redirects and private custom endpoints. Never fail over to another service. Validate the response with Pydantic, use local wording and maintain offline fallback.
- Never execute generated code or accept approval from a model. Accept keys and model IDs only from the session, environment, or explicit user-triggered **Save configuration** writes to gitignored `.env` (with plaintext disclosure; never silently persist). Restrict provider choices to the local shortlist and typed schema.
- Keep the project local. Do not create or push a remote repository without a new request.

- Recompute approved plans against the same version and stage every step before committing. Preserve the five-version, 128 MiB undo budget. Compare retained cells by stable row and column identity. Keep constraint violations advisory.
- Construct reports from approved aggregate fields. Never serialize full sessions, provider responses, source names or action parameters. Keep XML protections, input limits and spreadsheet export guards enabled.

## Development

Use `uv sync --locked` to set up the environment. For UI work, follow the version-matched developing-with-streamlit skill bundled with Streamlit. Use `uv run streamlit docs st.chat_input` or the corresponding command for other widgets. Keep the entry point in `streamlit_app.py` and small focused modules in `cleaner/`. Isolate chat states, drafts and provider clients. Never cache datasets globally.

Run the checks listed in README.md after changes. Use pytest and Streamlit AppTest for regressions. Mock provider calls and never use real credentials for automated tests. Keep the lockfile current with any dependency changes. Report outstanding audit findings without suppressing them.
