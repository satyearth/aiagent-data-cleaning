"""Single-page Streamlit entry point. Keep uploaded data in this session only."""

import json
from pathlib import Path

import streamlit as st
from streamlit.typing import UploadedFile

from cleaner import config
from cleaner.agent import REPORTS, resolve_review, respond
from cleaner.audit import markdown, report
from cleaner.chats import LIMIT, clear_session, provider_control, sidebar, switch
from cleaner.cleaning import GROUPS, REGISTRY, Action, Parameters
from cleaner.exporting import FORMATS, export_dataset
from cleaner.loading import READERS, load_dataset
from cleaner.plan_ui import comparison, plan_panel
from cleaner.provider import PROVIDERS, Provider, Unavailable, advice_body
from cleaner.reporting import count, tables
from cleaner.session import MAX_UNDO_BYTES, Proposal, Session
from cleaner.validation import MAX_UPLOAD_MB, DatasetError

st.set_page_config(page_title="Data cleaner", page_icon=":material/table_rows:", layout="wide")
st.html(Path(__file__).with_name("workspace.css"))
# Dialogs and popovers render outside the app's CSS color scheme.
if st.context.theme.type == "dark":
    st.html("<style>body { color-scheme: dark; }</style>")

SAMPLE = (
    b"order_id,region,amount,order_date\n"
    b"001,North,100,2024-01-12\n"
    b"002,,200,03/04/2024\n"
    b"001,North,100,2024-01-12\n"
    b"003,north,5000,2024-02-30\n"
)


def start_sample(intent: str = "") -> None:
    st.session_state.sample = True
    st.session_state.queued = intent


def preview_rows(current: Session) -> None:
    st.caption("Local preview · Shows real values in this browser. Do not share your screen.")
    choices = range(1, current.stats.columns + 1)
    positions = st.multiselect(
        "Columns to show", choices, default=list(choices)[:6], max_selections=20
    )
    if positions and st.checkbox("Show up to 100 rows on this screen", key="editor_reveal"):
        subset = current.working.iloc[:100, [i - 1 for i in positions]]
        # Bound displayed cells, avoid Arrow conversion of mixed object columns.
        shown = {
            f"Column {n}": subset.iloc[:, i].astype("string").str.slice(0, 180)
            for i, n in enumerate(positions)
        }
        st.dataframe(shown, hide_index=True, alt="Local preview with anonymous headers")
    st.caption("Column types and missingness")
    st.dataframe(
        [
            {
                "Column": c.position,
                "Type": c.kind,
                "Nulls": c.missing,
                "Missing %": round(c.missing_pct, 2),
            }
            for c in current.stats.details
        ],
        column_config={
            "Missing %": st.column_config.ProgressColumn(
                min_value=0, max_value=100, format="%.1f%%", color="blue"
            )
        },
        hide_index=True,
        alt="Missing percentage by column",
    )


def decide(current: Session, review: Proposal, approve: bool) -> None:
    try:
        resolve_review(current, approved=approve, expected=review)
    except DatasetError as error:
        st.session_state.notice = str(error)


def show_review(current: Session, plan: Proposal) -> None:
    action = plan.action
    op = action.operation
    label = op.replace("_", " ").capitalize()
    if op == "deduplicate":
        label += f" · Keep {action.parameters.keep}"
    st.markdown(f"**{label}**")
    st.write(action.reason)
    st.caption(
        "I’ll recheck types, nulls, identifiers and saved constraints. "
        "Undo depends on the five-version, 128 MiB budget."
    )
    st.caption(
        {
            "Missing values": "Fills can bias summaries. Dropping data discards other values too.",
            "Text": "Distinct spellings or labels may merge.",
            "Convert": "Formatting or precision may change. Failed conversions block the change.",
            "Headers": "Queries referring to old names may break.",
            "History": "Any later edits in the current version will be replaced.",
        }.get(REGISTRY[op], "Removed or capped observations can change your analysis.")
    )
    if plan.positions:
        positions = ", ".join(map(str, plan.positions[:12]))
        st.caption(f"Column positions · {positions}" + (" …" if len(plan.positions) > 12 else ""))
    if op == "snake_case":
        st.write(
            f"{len(plan.positions)} headers would change. Collisions receive numbered suffixes."
        )
    elif op in {"undo", "restore"}:
        st.write("Replace the entire working copy with the saved version.")
    else:
        st.write(count(plan.rows, "affected row"))
    if plan.sample:
        st.caption("First affected row positions · " + ", ".join(map(str, plan.sample)))
    if plan.bounds:
        st.caption(f"Review limits · {plan.bounds[0]:.8g} to {plan.bounds[1]:.8g}")
    if plan.new_type:
        previous = current.stats.details[action.columns[0] - 1].dtype
        st.caption(f"Column type · {previous} → {plan.new_type}")
    if REGISTRY[op] in {"Duplicates", "Outliers"}:
        st.warning("Large values and repeated transactions can be valid. Check these rows first.")
    st.table(
        [
            {
                "Version": "Current",
                "Rows": current.stats.rows,
                "Columns": current.stats.columns,
                "Missing": current.stats.missing,
            },
            {
                "Version": "Proposed",
                "Rows": plan.shape[0],
                "Columns": plan.shape[1],
                "Missing": plan.missing,
            },
        ],
        hide_index=True,
        alt="Current and proposed dataset counts",
    )
    if current.stats.memory_bytes > MAX_UNDO_BYTES and op != "undo":
        st.warning("This version exceeds the undo budget. The original remains available.")
    with st.container(horizontal=True):
        removal = op in {"deduplicate", "drop_rows", "drop_columns", "remove_iqr", "remove_zscore"}
        with st.container(key="destructive" if removal else "single_action", width="content"):
            st.button(
                "Approve removal" if removal else "Approve change",
                key="approve",
                type="primary",
                on_click=decide,
                args=(current, plan, True),
            )
        st.button("Cancel", key="cancel", on_click=decide, args=(current, plan, False))


def options_for(op: str) -> dict[str, object]:
    if op == "deduplicate":
        return {"keep": st.segmented_control("Keep occurrence", ["first", "last"], default="first")}
    if op == "constant":
        raw = st.text_input(
            "Replacement",
            max_chars=500,
            key="editor_constant",
            help="Text by default. Select JSON for numbers and true or false.",
        )
        typed = st.checkbox("Interpret as JSON scalar", key="editor_typed")
        return {"value": json.loads(raw) if typed and raw else raw}
    if op in {"allowed", "map_categories"}:
        mapping = op == "map_categories"
        raw = st.text_input(
            "Exact replacements as a JSON object" if mapping else "Allowed JSON array",
            placeholder='{"north":"North"}' if mapping else '["North","South"]',
            max_chars=8000,
            key=f"editor_{op}",
        )
        values = json.loads(raw) if raw else None
        if not mapping and isinstance(values, list):
            return {"allowed": tuple(values)}
        return {"mapping" if mapping else "allowed": values}
    if op == "regex":
        return {
            "pattern": st.text_input("Full-match pattern (RE2)", max_chars=256, key="editor_regex")
        }
    if op in {"minimum", "maximum"}:
        return {"limit": st.number_input("Inclusive limit", value=0.0, key="editor_limit")}
    if op == "datetime":
        return {
            "date_format": st.text_input(
                "Date format (blank for ISO only)",
                placeholder="%d/%m/%Y",
                key="editor_format",
                max_chars=64,
            )
        }
    if op == "winsorize":
        lo, hi = st.slider("Quantile limits", 0.0, 1.0, (0.01, 0.99), step=0.01)
        return {"lower": lo, "upper": hi}
    return {}


def editor(current: Session, panel: str) -> None:
    groups = [name for name in GROUPS if name != "History"]
    initial = {"Mapping": "Text", "Date format": "Convert"}.get(panel, panel)
    group = st.selectbox(
        "Cleaning tool", groups, index=groups.index(initial), key=f"editor_group_{panel}"
    )
    choices = GROUPS[group]
    default = choices.index("map_categories") if panel == "Mapping" and group == "Text" else 0
    if group == "Convert" and panel == "Date format":
        default = choices.index("datetime")
    op = st.selectbox(
        "Operation",
        choices,
        index=default,
        format_func=lambda v: v.replace("_", " ").capitalize(),
        key=f"editor_method_{panel}_{group}",
    )
    columns: tuple[int, ...] = ()
    numbers = [c.position for c in current.stats.details]

    def column_label(pos: int) -> str:
        col = current.stats.details[pos - 1]
        role = "Protected ID" if pos in current.protected else col.kind
        return f"{pos} · {role} · {col.missing} missing"

    if op in {"deduplicate", "drop_rows", "drop_columns"}:
        columns = tuple(
            st.multiselect(
                "Column positions (empty means all)",
                numbers,
                format_func=column_label,
                key="editor_multi",
            )
        )
    elif op != "snake_case":
        default = next((i for i, n in enumerate(numbers) if n not in current.protected), 0)
        if op == "datetime":
            default = next((i for i, c in enumerate(current.stats.details) if c.dates), default)
        if group == "Outliers" or op in {"mean", "median", "interpolate", "minimum", "maximum"}:
            default = next(
                (
                    i
                    for i, c in enumerate(current.stats.details)
                    if c.numeric and c.position not in current.protected
                ),
                default,
            )
        columns = (
            st.selectbox(
                "Column position",
                numbers,
                index=default,
                format_func=column_label,
                key="editor_position",
            ),
        )
    if group == "Validate":
        st.caption(
            "Checks save advisory rules for later comparisons. Rechecking replaces "
            "the same rule for that column."
        )
        if current.rules and st.button("Clear saved rules"):
            current.rules.clear()
            current.rule_counts.clear()
            st.rerun()
    try:
        params = options_for(op)
        if st.button(
            "Check rule" if group == "Validate" else "Preview change", key="preview", type="primary"
        ):
            action = Action(
                operation=op,
                columns=columns,
                parameters=Parameters.model_validate(params),
                reason=f"User requested {op.replace('_', ' ')}.",
            )
            plan = current.propose(action)
            if plan.executable:
                st.rerun()
            sample = ", ".join(map(str, plan.sample))
            if plan.failures:
                st.error(
                    f"{plan.failures} conversions failed. Check row positions {sample}. "
                    "Nothing changed. Use an explicit format for ambiguous dates."
                )
            elif group == "Validate":
                st.info(
                    f"{plan.rows} violations. No changes."
                    + (f" First row positions · {sample}" if sample else "")
                )
            else:
                st.info("No changes are needed for this selection.")
    except DatasetError as error:
        st.error(str(error))
    except (ValueError, TypeError, RecursionError):
        st.error("Check the input format and required parameters.")


def downloads(current: Session) -> None:
    data = report(current)
    with st.container(horizontal=True):
        st.download_button(
            "Markdown report",
            markdown(data),
            "quality.md",
            "text/markdown",
            on_click="ignore",
            key="report_md",
        )
        st.download_button(
            "JSON report",
            json.dumps(data, indent=2),
            "quality.json",
            "application/json",
            on_click="ignore",
            key="report_json",
        )
    st.caption(
        "Anonymous aggregates may still be sensitive. Fewer nulls or repeats alone "
        "do not prove better quality."
    )


def tools_panel(current: Session, panel: str) -> None:
    if panel not in {"Plan", "Mapping", "Date format"}:
        st.subheader("Data preview" if panel == "Preview" else panel, anchor=False)
    if panel == "Preview":
        preview_rows(current)
    elif panel == "Plan":
        plan_panel(current)
    elif panel == "Export":
        fmt = st.selectbox(
            "Download format", list(FORMATS), key="export_format", format_func=str.upper
        )

        st.caption(
            {
                "csv": "CSV loses types. Formula-like text gets a protective apostrophe.",
                "xlsx": "Excel may round numbers. Text identifiers stay text.",
                "json": "JSON dates become text. Some readers round large integers.",
                "parquet": "Mixed types may require conversion before export.",
            }[fmt]
        )
        prepared: tuple[str, bytes] | None = None
        prepare_error: str | None = None
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("Prepare download", key="prepare", type="primary"):
                try:
                    prepared = export_dataset(current.working, fmt)
                    current.exports = [
                        *current.exports,
                        {"version": current.revision, "format": fmt, "bytes": len(prepared[1])},
                    ][-50:]
                except DatasetError as error:
                    prepare_error = str(error)
            if prepared is not None:
                st.download_button(
                    "Download cleaned dataset",
                    prepared[1],
                    prepared[0],
                    FORMATS[fmt],
                    on_click="ignore",
                    key="download",
                )
        if prepare_error:
            st.error(prepare_error)
        downloads(current)
    elif panel == "History":
        if current.failures:
            st.caption("Blocked conversions · Positions refer to the version checked")
            st.dataframe(
                [
                    {
                        "Version": f.revision,
                        "Operation": f.operation,
                        "Column": f.position,
                        "Failures": f.count,
                        "First rows": ", ".join(map(str, f.sample)),
                    }
                    for f in current.failures
                ],
                hide_index=True,
                alt="Blocked conversions with affected row positions",
            )
        if not current.history and not current.failures:
            st.caption("No changes or blocked conversions yet.")
        if current.history:
            latest = [h for h in current.history if h.version == current.revision]
            if latest:
                st.markdown(
                    f":green[✓ Version {current.revision} applied] · "
                    f"{count(len(latest), 'operation')}"
                )
                comparison(latest[0].before, latest[-1].after, "After")
            with st.container(horizontal=True):
                if st.button("Export", key="history_export", type="primary"):
                    respond(current, "export")
                    st.rerun()
                if st.button("Undo last cleaning", disabled=not current.undo, key="undo"):
                    respond(current, "undo")
                    st.rerun()
                if st.button("Restore original data", key="restore", type="tertiary"):
                    respond(current, "restore")
                    st.rerun()
            with st.expander("Operation history"):
                st.dataframe(
                    [
                        {
                            "Version": change.version,
                            "Source": change.source,
                            "Operation": change.operation.replace("_", " "),
                            "Affected": count(len(change.positions), "header")
                            if change.operation == "snake_case"
                            else count(change.rows, "row"),
                            **{
                                label: f"{a} → {b}"
                                for label, a, b in zip(
                                    ("Rows", "Columns", "Missing", "Duplicates"),
                                    change.before,
                                    change.after,
                                    strict=True,
                                )
                            },
                        }
                        for change in current.history
                    ],
                    hide_index=True,
                    alt="Approved changes and before and after counts",
                )
            with st.expander("Validation details"):
                for h in current.history:
                    if h.version == current.revision and (d := h.comparison):
                        st.caption(
                            f"{h.operation} · {d.ids_checked} ID columns checked · "
                            f"{d.removed_ids} removed · {d.ids_changed} changed · "
                            f"{d.new_nulls} new nulls · {d.filled} filled"
                        )
                        st.caption(
                            f"Invalid {d.before.invalid} → {d.after.invalid} · "
                            f"IQR flags {d.before.iqr_flags} → {d.after.iqr_flags}"
                        )
                        for o, a, b in d.types:
                            st.write(f"Original column {o} · {a} → {b}")
                        for o, rule, first, last in d.rules:
                            st.write(f"Original column {o} · {rule} violations {first} → {last}")
        downloads(current)
    else:
        editor(current, panel)
    if panel == "Plan" and current.batch and current.batch.steps:
        return
    if st.button("Close tools", type="tertiary", key="close_tools"):
        current.batch = None
        current.panel = None
        st.rerun()


def uploader() -> UploadedFile | None:
    return st.file_uploader(
        "Attach a dataset",
        type=list(READERS),
        max_upload_size=MAX_UPLOAD_MB,
        label_visibility="collapsed",
        key=f"upload_{state.epoch}",
        on_change=clear_session,
    )


def load_attachment(name: str, content: bytes, intent: str = "") -> None:
    try:
        with st.spinner("Reading the file and profiling locally…"):
            state.dataset = Session(load_dataset(name, content), placeholders=settings.placeholders)
        state.filename = name.replace("\\", "/").split("/")[-1]
        state.queued = intent or state.pop("intent", "")
    except DatasetError as error:
        state.notice = str(error)
    except Exception:
        state.notice = "Could not profile this table. Try a smaller file with simple values."
    if "dataset" not in state:
        state.epoch += 1
    st.rerun()


def choose_intent(intent: str) -> None:
    state.intent = "" if state.get("intent") == intent else intent


def welcome() -> None:
    with st.container(key="welcome", horizontal_alignment="center", gap=None):
        st.title("What are we cleaning today?", anchor=False)
        st.write("Attach your data and start a conversation.")
        with st.container(key="start_box", gap=None):
            # Keep the upload button available while the dataset-required prompt is locked.
            st.chat_input(
                state.get("intent") or "Upload a file to begin",
                disabled=True,
                key="start_prompt",
            )
            upload = uploader()
        if notice := state.pop("notice", None):
            st.error(notice)
        with st.container(horizontal=True, horizontal_alignment="center", key="prompts"):
            for label, icon, intent in (
                ("Analyze data", "query_stats", "Analyze my dataset"),
                ("Clean missing values", "filter_alt", "Clean missing values safely"),
            ):
                st.button(
                    label,
                    icon=f":material/{icon}:",
                    on_click=choose_intent,
                    args=(intent,),
                    type="secondary" if state.get("intent") == intent else "tertiary",
                )
            st.button(
                "Try sample",
                icon=":material/table_view:",
                key="sample_button",
                type="tertiary",
                on_click=start_sample,
            )
        if state.get("intent"):
            st.caption("Upload a file or try the sample to run this request.")
        if upload:
            load_attachment(upload.name, upload.getvalue())


def dataset_header(current: Session) -> None:
    stats = current.stats
    status = f"Version {current.revision}" if current.revision else "Original"
    with st.container(key="dataset_bar", horizontal=True, vertical_alignment="center", wrap=False):
        with st.container(gap=None, key="file_info"):
            # Render the filename as plain text, never as links or Markdown.
            st.text(state.filename)
            st.markdown(f"{count(stats.rows, 'row')} · {count(stats.columns, 'column')} · {status}")
        with st.popover("File", key="file_menu", type="tertiary"):
            st.caption(
                "Replacing or removing this file clears unsaved work and history. "
                "Attach in the message box to open another chat."
            )
            uploader()
            if st.button("Remove dataset", key="remove_dataset", type="tertiary"):
                clear_session()
                state.epoch += 1
                st.rerun()
        provider_control()


def quick_actions(current: Session) -> None:
    with st.container(horizontal=True, key="actions", vertical_alignment="center"):
        if st.button("Review cleaning plan", key="plan", type="primary"):
            with st.spinner("Previewing the plan locally…"):
                respond(current, "Suggest a cleaning plan")
            st.rerun()
        if st.button("Preview", key="data_preview", type="tertiary"):
            current.panel = "Preview"
            current.view = None
            st.rerun()
        with st.popover("Analyze", type="tertiary", key="insights"):
            for view, label in (
                ("overview", "Overview"),
                ("numeric", "Numbers"),
                ("categories", "Categories"),
                ("dates", "Dates"),
                ("outliers", "Outliers"),
                ("quality", "Quality report"),
            ):
                if st.button(label, key=view, type="tertiary", width="stretch"):
                    respond(current, REPORTS[view][0])
                    st.rerun()
            for label, key in (
                ("Missing values", "missing"),
                ("Review duplicates", "duplicates"),
                ("Suggest a next step", "suggest"),
            ):
                if st.button(label, key=key, type="tertiary", width="stretch"):
                    respond(current, label, provider=settings if use_nvidia else None)
                    st.rerun()
        for label, key in (("Clean data", "clean"), ("History", "history"), ("Export", "export")):
            if st.button(label, key=key, type="tertiary"):
                respond(current, label)
                st.rerun()


def conversation(current: Session) -> None:
    if not current.messages and not current.panel:
        st.subheader("Ready for review", anchor=False)
        st.write(
            f"I found {count(current.stats.missing, 'missing cell')} and "
            f"{count(current.stats.duplicates, 'repeated row')}. "
            "Review suggested changes before applying them to a working copy."
        )
    start = max(0, len(current.messages) - 30)
    if current.panel or current.pending:
        # Keep the current exchange adjacent to its tools, even in a long chat.
        latest = len(current.messages) - 1
        if latest > 0 and current.messages[latest - 1][0] == "user":
            latest -= 1
        if latest > start:
            with st.expander("Earlier messages"):
                for role, message in current.messages[start:latest]:
                    st.markdown(f"**{'You' if role == 'user' else 'Assistant'}** · {message}")
            start = latest
    for index, (role, message) in enumerate(current.messages[start:], start=start):
        if role == "user":
            with st.container(key=f"request_{index}", horizontal_alignment="right"):
                st.markdown(message, width="content")
        else:
            with st.container(key=f"answer_{index}"):
                st.markdown(message)
                if index == len(current.messages) - 1 and current.view:
                    for title, rows in tables(current.stats, current.view):
                        if rows:
                            st.markdown(f"**{title}**")
                            st.dataframe(
                                rows, hide_index=True, alt=title, key=f"table_{index}_{title}"
                            )
                    st.caption("Columns are numbered from 1 in the current order.")
                    if current.view == "quality":
                        downloads(current)
    if notice := state.pop("notice", None):
        st.error(notice)
    if current.pending:
        show_review(current, current.pending)
    elif current.panel:
        tools_panel(current, current.panel)
    else:
        quick_actions(current)


sidebar()
state = st.session_state
settings = config.read_settings()
if "provider" not in state and not state.get("no_env"):
    saved_name = config.read_saved_provider()
    if saved_name in PROVIDERS:
        saved_cfg = config.read_settings(saved_name)
        if saved_cfg.configured:
            try:
                state.provider = Provider(saved_cfg)
            except Unavailable:
                state.provider = None
if "incoming" in state:
    load_attachment(*state.pop("incoming"))
if "dataset" not in state and state.get("sample"):
    load_attachment("Sample orders.csv", SAMPLE, state.pop("queued", ""))

if "dataset" not in state:
    with st.container(key="topline", horizontal=True, horizontal_alignment="right"):
        provider_control()
    welcome()
    st.stop()

session: Session = state.dataset
if queued := state.pop("queued", None):
    respond(session, queued)
with st.container(key="workspace"):
    dataset_header(session)
    use_nvidia = False
    if not state.get("provider") and settings.configured and not state.get("no_env"):
        with st.expander("NVIDIA suggestion request"):
            st.caption("POST https://integrate.api.nvidia.com/v1/chat/completions")
            st.code(
                json.dumps(advice_body(settings, session.stats)), language="json", wrap_lines=True
            )
            st.caption(
                "These flags can be sensitive. Charges may apply. "
                "Choose Analyze → Suggest a next step to send."
            )
            use_nvidia = st.toggle("Use NVIDIA for next-step suggestions", key="use_nvidia")
    conversation(session)

with st.bottom, st.container(key="composer"):
    submission = st.chat_input(
        "Ask about your data",
        key=f"prompt_{state.epoch}",
        max_chars=500,
        submit_mode="disable",
        accept_file=True,
        file_type=list(READERS),
        max_upload_size=MAX_UPLOAD_MB,
    )
if submission:
    if submission.files:
        if len(state.chats) >= LIMIT:
            state.notice = "Delete a chat before attaching another dataset."
        else:
            file = submission.files[0]
            switch()
            state.incoming = (file.name, file.getvalue(), submission.text)
    elif submission.text:
        with st.spinner("Checking your request locally…"):
            respond(session, submission.text)
    st.rerun()
