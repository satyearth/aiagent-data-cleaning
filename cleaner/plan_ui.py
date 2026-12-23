"""Review a staged plan. Any edit invalidates the prior approval target."""

import streamlit as st

from cleaner.planning import ask_provider, commit, prepare
from cleaner.provider import Provider, Selection, Unavailable
from cleaner.session import MAX_UNDO_BYTES, Session
from cleaner.validation import DatasetError


def comparison(before: tuple[int, ...], after: tuple[int, ...], label: str) -> None:
    """Keep numeric columns aligned even on a narrow screen."""
    with st.container(key="comparison"):
        st.table(
            [
                {
                    "Measure": title,
                    "Before": a,
                    label: b,
                    "Change": f"{b - a:+,}" if a != b else "—",
                }
                for title, a, b in zip(
                    ("Rows", "Columns", "Missing", "Duplicates"), before, after, strict=True
                )
            ],
            hide_index=True,
            alt="Before and after counts with signed differences",
        )


def plan_panel(session: Session) -> None:
    plan = session.batch
    if plan is None:
        st.info("Request a fresh plan to continue.")
        return
    with st.container(horizontal=True, vertical_alignment="center", key="plan_heading"):
        with st.container(gap="xsmall"):
            st.subheader("Cleaning plan", anchor=False)
            st.markdown(f"{plan.source} · Version {plan.version} · Uncheck a step to skip it.")
        if plan.steps:
            findings = st.popover("Findings and validation", type="tertiary")
    if not plan.steps:
        findings = st.expander("Findings and validation", expanded=True)
    with findings:
        for note in plan.notes:
            st.write(note)
        for i, step in enumerate(plan.steps, 1):
            st.write(f"**{i}.** {step.evidence} {step.action.reason}")
        st.caption(
            f"Plan {plan.id[:8]} · Each step checks shape, IDs, nulls, types, "
            "profile and saved rules. One failed step cancels the batch."
        )
    client: Provider | None = st.session_state.get("provider")
    if client and plan.request.options:
        with st.expander(f"Ask {client.spec.label} to recommend steps"):
            try:
                preview = client.preview(plan.request)
                st.warning("Even anonymous counts can identify small groups. Charges may apply.")
                st.caption("Destination and exact request body. Authentication headers are hidden.")
                st.code(preview.endpoint, language=None)
                st.code(preview.body, language="json", wrap_lines=True)
                if st.button("Send this request once", key=f"send_{plan.id}"):
                    with st.spinner("Checking the response against local rules…"):
                        error_code = ask_provider(session, client, preview)
                        if error_code:
                            st.session_state.notice = (
                                f"Provider unavailable ({error_code}). Showing offline steps."
                            )
                    st.rerun()
            except (DatasetError, Unavailable) as exc:
                st.error(str(exc))
    if not plan.steps:
        st.info("No automatic actions proposed. Use Clean data to review individual tools.")
        if st.button("Review date formats" if plan.request.goal == "dates" else "Clean data"):
            session.panel = "Date format" if plan.request.goal == "dates" else "Missing values"
            session.batch = None
            st.rerun()
        return
    selected = []
    for i, step in enumerate(plan.steps, 1):
        c = step.choice
        label = f"Column {c.column}" if c.column else "Headers"
        with st.container(key=f"step_{i}", gap=None):
            name = {
                "snake_case": "Use snake case",
                "mode": "Fill with mode",
                "mean": "Fill with mean",
                "median": "Fill with median",
                "datetime": "Convert to date",
                "numeric": "Convert to number",
                "trim": "Trim whitespace",
                "collapse_spaces": "Collapse spaces",
            }[c.operation]
            risk = "orange" if step.risk != "Low" else "gray"
            amount = step.action.estimated_impact
            unit = "header" if not c.column else "row"
            impact = f"{amount:,} {unit}{'s' if amount != 1 else ''}"
            with st.container(
                horizontal=True, vertical_alignment="center", gap="xsmall", key=f"impact_{i}"
            ):
                include = st.checkbox(
                    f"**{i}. {name}** · {label}",
                    True,
                    key=f"include_{plan.id}_{i}",
                    width="stretch",
                )
                if include and c.operation in {"mean", "median"}:
                    opts = [
                        v
                        for v in plan.request.options
                        if v.column == c.column and v.operation in {"mean", "median"}
                    ]
                    with st.popover("Edit", type="tertiary", key=f"edit_{i}"):
                        c = st.selectbox(
                            "Fill method",
                            opts,
                            index=opts.index(c),
                            format_func=lambda x: x.operation.title(),
                            key=f"method_{plan.id}_{i}",
                        )
                st.markdown(f"{impact} · :{risk}[{step.risk} risk]", width="content")
            if include:
                selected.append(c)
                with st.container(key=f"loss_{i}"):
                    st.markdown(step.loss)
                for o, op, before, after in step.rule_changes:
                    st.write(f"Original column {o} · {op} violations {before} → {after}")
                if step.depends_on:
                    st.caption(f"Depends on step {step.depends_on[0]}. Review after any edit.")
            else:
                st.caption("Skipped in the next preview.")
    changed = tuple(selected) != tuple(x.choice for x in plan.steps)
    if not changed:
        comparison(plan.before, plan.after, "Proposed")
        if session.stats.memory_bytes > MAX_UNDO_BYTES:
            st.warning("Exceeds the undo budget. Only the original can be restored.")
        else:
            st.caption("Undo reverses the whole plan while its snapshot is retained.")
    with st.container(horizontal=True):
        try:
            if changed:
                if st.button(
                    "Preview revised plan", disabled=not selected, key="revise", type="primary"
                ):
                    prepare(
                        session,
                        plan.request.goal,
                        selection=Selection(version=plan.version, steps=tuple(selected)),
                        source="Edited",
                    )
                    st.rerun()
            elif st.button("Approve and apply plan", key=f"commit_{plan.id}", type="primary"):
                with st.spinner("Rechecking each step before committing…"):
                    commit(session, plan, approved=True)
                session.panel = "History"
                st.rerun()
        except DatasetError as exc:
            st.session_state.notice = str(exc)
            st.rerun()
        if st.button("Reject plan", key="reject", type="tertiary"):
            session.batch = session.panel = None
            session.messages.append(("assistant", "Plan rejected. Nothing changed."))
            st.rerun()
