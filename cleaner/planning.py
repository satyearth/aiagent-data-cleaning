"""Bounded local planning and transactional execution. Models only select offered actions."""

from copy import copy
from typing import Literal, Self
from uuid import uuid4

import pandas as pd
from pydantic import Field, model_validator

from cleaner.audit import compare
from cleaner.cleaning import Action, StrictModel, standard_names
from cleaner.profiling import Column, profile
from cleaner.provider import (
    PROVIDERS,
    Choice,
    Goal,
    Issue,
    Metric,
    PlanningRequest,
    Preview,
    Provider,
    Selection,
    Unavailable,
)
from cleaner.session import (
    MAX_HISTORY,
    MAX_UNDO,
    MAX_UNDO_BYTES,
    Change,
    Session,
    Snapshot,
    _counts,
    _ids,
)
from cleaner.validation import DatasetError


class Step(StrictModel):
    choice: Choice
    action: Action
    evidence: str
    loss: str
    risk: Literal["Low", "Medium", "High"]
    rule_changes: tuple[tuple[int, str, int | None, int | None], ...]
    depends_on: tuple[int, ...] = ()
    checks: tuple[str, ...] = ("shape", "identifiers", "nulls", "types", "profile", "constraints")


class Batch(StrictModel):
    id: str
    version: int
    source: str
    request: PlanningRequest
    steps: tuple[Step, ...] = Field(max_length=10)
    before: tuple[int, int, int, int]
    after: tuple[int, int, int, int]
    notes: tuple[str, ...]

    @model_validator(mode="after")
    def verify(self) -> Self:
        seen: dict[int, int] = {}
        used: set[tuple[int, str]] = set()
        if self.version != self.request.version or self.source not in {
            "Offline",
            "Edited",
            *PROVIDERS,
        }:
            raise ValueError("Invalid plan version or source.")
        for i, step in enumerate(self.steps, 1):
            c = step.choice
            key = (c.column, "fill" if c.operation in {"mean", "median", "mode"} else c.operation)
            if (
                c not in self.request.options
                or key in used
                or (
                    c.column in seen
                    and self.request.options.index(c)
                    <= self.request.options.index(self.steps[seen[c.column] - 1].choice)
                )
                or c.operation != step.action.operation
                or step.action.columns != ((c.column,) if c.column else ())
                or step.depends_on != ((seen[c.column],) if c.column in seen else ())
            ):
                raise ValueError("Invalid or conflicting steps.")
            seen[c.column] = i
            used.add(key)
        return self


def _choice(op: str, p: int) -> Choice:
    return Choice.model_validate({"operation": op, "column": p})


def _metric(c: Column) -> Metric:
    flags: list[Issue] = []
    n = c.numeric
    if c.type_conflict:
        flags.append("mixed")
    if c.categories and c.categories.whitespace:
        flags.append("spacing")
    if c.categories and c.categories.capitalization:
        flags.append("case")
    if c.placeholders:
        flags.append("placeholder")
    if c.dates and c.dates.ambiguous:
        flags.append("ambiguous")
    if (c.dates and c.dates.invalid) or (n and (n.invalid or n.infinite)):
        flags.append("invalid")
    if n and abs(n.skewness or 0) > 1:
        flags.append("skew")
    return Metric(
        column=c.position,
        kind=c.kind,
        missing=c.missing,
        outliers=n.iqr_outliers if n else None,
        issues=tuple(flags),
    )


def recommend(
    session: Session, goal: Goal
) -> tuple[PlanningRequest, tuple[Choice, ...], tuple[str, ...]]:
    stats = session.stats
    options: list[Choice] = []
    defaults: list[Choice] = []
    notes = []

    def offer(op: str, p: int, default: bool = True) -> None:
        if len(options) < 32:
            choice = _choice(op, p)
            options.append(choice)
            if default and len(defaults) < 10:
                defaults.append(choice)

    if goal in {"sql", "power_bi", "general"} and tuple(session.working.columns) != standard_names(
        session.working.columns
    ):
        offer("snake_case", 0)
    if session.protected:
        notes.append("Check identifier integrity manually. Identifier values are protected.")
    if stats.duplicates:
        notes.append("Review duplicates separately. Repeated transactions can be legitimate.")
    if any(c.numeric and (c.numeric.iqr_outliers or c.numeric.z_outliers) for c in stats.details):
        notes.append("Outlier flags need business context. No amounts will be capped or removed.")
    if any(c.dates and (c.dates.ambiguous or c.dates.invalid) for c in stats.details):
        notes.append("Review invalid dates and specify an explicit date format in Convert.")
    if any(c.categories and c.categories.capitalization for c in stats.details):
        notes.append(
            "Check case variants and enter an exact category mapping if they are equivalent."
        )
    if stats.columns > 40:
        notes.append(
            "AI context is limited to 40 relevant columns. Review the full profile locally."
        )
    for c in stats.details:
        p = c.position
        if p in session.protected or c.type_conflict or not c.present:
            continue
        series = session.working.iloc[:, p - 1]
        n, cat, d = c.numeric, c.categories, c.dates
        if (
            goal in {"general", "sql", "power_bi", "text"}
            and cat
            and cat.whitespace
            and pd.api.types.infer_dtype(series) == "string"
        ):
            if any(isinstance(v, str) and v.strip() != v for v in series):
                offer("trim", p)
            elif series.astype("string").str.contains(r"[ \t]{2,}", na=False).any():
                offer("collapse_spaces", p)
        if goal in {"general", "missing", "sql", "power_bi"} and c.missing and c.missing_pct <= 50:
            if n and n.count >= 2 and not (n.invalid or n.infinite) and n.mean is not None:
                skew = abs(n.skewness or 0) > 1 or bool(n.iqr_outliers)
                offer("median" if skew else "mean", p)
                offer("mean" if skew else "median", p, False)
            elif (
                cat
                and not c.placeholders
                and cat.top
                and cat.top[0].count >= 2
                and (len(cat.top) == 1 or cat.top[0].count > cat.top[1].count)
            ):
                offer("mode", p)
        if (
            goal in {"sql", "power_bi"}
            and n
            and not (n.invalid or n.infinite)
            and (
                pd.api.types.infer_dtype(series) == "string"
                or pd.api.types.is_string_dtype(series.dtype)
                and series.dtype != object
            )
        ):
            offer("numeric", p)
        if (
            goal in {"sql", "dates", "power_bi", "general"}
            and d
            and not pd.api.types.is_datetime64_any_dtype(series)
            and d.valid
            and not (d.invalid or d.ambiguous)
            and d.formats in {("Y-M-D",), ("ISO timestamp",)}
        ):
            offer("datetime", p)
        if len(options) >= 32:
            break
    ranked = sorted(stats.details, key=lambda c: c.position not in {x.column for x in options})
    request = PlanningRequest(
        version=session.revision,
        goal=goal,
        rows=stats.rows,
        columns=stats.columns,
        duplicates=stats.duplicates,
        missing=stats.missing,
        options=tuple(options),
        metrics=tuple(_metric(c) for c in ranked[:40]),
    )
    return request, tuple(defaults), tuple(notes)


def _explain(s: Session, c: Choice) -> tuple[str, str, str]:
    if not c.column:
        return (
            "Headers contain separators or nonstandard case.",
            "Normalize headers for consistent references.",
            "Existing formulas or downstream queries may reference the old names.",
        )
    col = s.stats.details[c.column - 1]
    if c.operation in {"trim", "collapse_spaces"}:
        return (
            "Spacing differences detected.",
            "Normalize spacing to aid grouping.",
            "Meaningful whitespace may disappear.",
        )
    if c.operation in {"datetime", "numeric"}:
        return (
            "Values look like dates or numbers stored as text.",
            "Use typed fields for sorting and analysis.",
            "The original textual representation can change.",
        )
    reason = {
        "mean": "Use the arithmetic average. Extreme observations may influence it.",
        "median": "Use the middle observation to reduce sensitivity to extreme values.",
        "mode": "Use the single most frequent observed category.",
    }[c.operation]
    skew = col.numeric and abs(col.numeric.skewness or 0) > 1
    return (
        f"Missing cells · {col.missing:,}." + (" Strong skew detected." if skew else ""),
        reason,
        "Estimated values can bias summaries and obscure missingness.",
    )


def _stage(
    s: Session,
    request: PlanningRequest,
    choices: tuple[Choice, ...],
    source: str,
    notes: tuple[str, ...],
    plan_id: str,
) -> tuple[Batch, Session]:
    if request.version != s.revision or len(choices) > 10:
        raise DatasetError("Outdated or excessive plan.")
    work = copy(s)
    work.history = []
    steps = []
    last: dict[int, int] = {}
    for i, c in enumerate(choices, 1):
        if c not in request.options or c.column > work.stats.columns:
            raise DatasetError("The proposed action is not supported by this profile.")
        evidence, reason, loss = _explain(work, c)
        action = Action(
            operation=c.operation, columns=(c.column,) if c.column else (), reason=reason
        )
        preview, result = work._preview(action)
        if not preview.executable:
            raise DatasetError("A step is no longer applicable. Review your selection.")
        stats = profile(result.frame, placeholders=s.placeholders)
        if (
            result.frame.shape != s.working.shape
            or stats.missing > work.stats.missing
            or any(col.kind == "unavailable" for col in stats.details)
        ):
            raise DatasetError("A validation check failed. The plan was discarded.")
        audit = compare(work, result.frame, stats, work.lineage)
        work.rule_counts = audit.rule_counts()
        work.history.append(
            Change(
                c.operation,
                preview.rows,
                _counts(work.stats),
                _counts(stats),
                preview.positions,
                result.names,
                result.affected_mask,
                source,
                s.revision + 1,
                audit,
            )
        )
        work.working, work.stats = result.frame, stats
        work.protected = work.protected | _ids(stats)
        steps.append(
            Step(
                choice=c,
                action=preview.action,
                evidence=evidence,
                loss=loss,
                rule_changes=tuple(row for row in audit.rules if row[2] != row[3]),
                risk="Low" if c.operation in {"trim", "collapse_spaces"} else "Medium",
                depends_on=(last[c.column],) if c.column in last else (),
            )
        )
        last[c.column] = i
    return Batch(
        id=plan_id,
        version=s.revision,
        request=request,
        steps=tuple(steps),
        before=_counts(s.stats),
        after=_counts(work.stats),
        notes=notes,
        source=source,
    ), work


def prepare(
    s: Session,
    goal: Goal = "general",
    *,
    selection: Selection | None = None,
    source: str = "Offline",
) -> Batch:
    s.batch = s.pending = None
    s.view = None
    s.panel = "Plan"
    request, choices, notes = recommend(s, goal)
    if selection:
        if selection.version != s.revision:
            raise DatasetError("Rebuild the plan for this version.")
        choices = selection.steps
    try:
        plan, _ = _stage(s, request, choices, source, notes, uuid4().hex)
    except Exception:
        raise DatasetError(
            "Plan failed preflight. Check types and conflicts or preview one operation."
        ) from None
    s.batch = plan
    return plan


def ask_provider(s: Session, client: Provider, preview: Preview) -> str | None:
    """Return None on success, or a safe error code after falling back to offline steps."""
    if not s.batch:
        raise DatasetError("Review a local plan first.")
    request = s.batch.request
    try:
        selection = client.generate_structured_plan(request, preview)
        prepare(s, request.goal, selection=selection, source=client.settings.provider)
        return None
    except Unavailable as exc:
        prepare(s, request.goal)
        return exc.error.code
    except DatasetError:
        prepare(s, request.goal)
        return "invalid plan"


def commit(s: Session, plan: Batch, *, approved: bool = False) -> None:
    if approved is not True:
        raise PermissionError("Approve this exact plan first.")
    if s.batch is not plan or s.revision != plan.version or not plan.steps:
        raise DatasetError("This plan is stale or empty.")
    s.batch = None
    try:
        checked, work = _stage(
            s,
            plan.request,
            tuple(step.choice for step in plan.steps),
            plan.source,
            plan.notes,
            plan.id,
        )
        if checked != plan:
            raise DatasetError("The plan changed.")
        saved = [*s.undo, Snapshot(s.working, s.stats, s.protected, s.lineage)]
        while len(saved) > MAX_UNDO or sum(x.stats.memory_bytes for x in saved) > MAX_UNDO_BYTES:
            saved.pop(0)
        history = [*s.history, *work.history][-MAX_HISTORY:]
    except Exception:
        raise DatasetError("Plan validation failed. No steps were committed.") from None
    s.working, s.stats, s.protected = work.working, work.stats, work.protected
    s.undo, s.history = saved, history
    s.rule_counts = work.rule_counts
    s.revision += 1
    s.panel = None
    s.messages.append(
        (
            "assistant",
            f"Applied {len(plan.steps)} approved steps as version {s.revision}. "
            f"Missing cells moved from {plan.before[2]} to {plan.after[2]}. "
            "Review the comparison before relying on the results.",
        )
    )
