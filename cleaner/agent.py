"""Single-agent routing for a small set of local requests."""

import re

from cleaner.cleaning import Action
from cleaner.config import Settings
from cleaner.planning import Goal, prepare
from cleaner.provider import Topic, request_advice
from cleaner.reporting import View, count, describe_view, recommendation, summary
from cleaner.session import Proposal, Session
from cleaner.validation import DatasetError


def _panel(words: set[str]) -> str | None:
    if words & {"export", "download"}:
        return "Export"
    if words & {"history", "compare"}:
        return "History"
    if words & {"invalid", "validate", "validation", "constraints", "regex"}:
        return "Validate"
    if words & {"convert", "conversion", "cast"}:
        return "Convert"
    if words & {"headers", "rename", "names"}:
        return "Headers"
    if words & {"text", "whitespace", "trim", "lowercase", "uppercase", "unicode"} or (
        words & {"categories", "category"} and words & {"map", "clean", "fix", "standardize"}
    ):
        return "Text"
    if words & {"impute", "fill", "interpolate"} or (
        words & {"nulls", "missing"} and words & {"clean", "handle", "fix", "drop", "remove"}
    ):
        return "Missing values"
    if words & {"outlier", "outliers"} and words & {"handle", "remove", "cap", "clean", "fix"}:
        return "Outliers"
    if words & {"duplicates", "duplicate"} and words & {
        "last",
        "selected",
        "keys",
        "subset",
        "clean",
    }:
        return "Duplicates"
    if words & {"clean", "cleaning"}:
        return "Missing values"
    return None


REPORTS: dict[View, tuple[str, set[str]]] = {
    "quality": ("Generate data quality report", {"quality", "report", "issues"}),
    "outliers": ("Detect outliers", {"outlier", "outliers", "iqr", "score", "zscore"}),
    "missing": ("Show missing values", {"missing", "nulls", "null", "blanks", "empty"}),
    "numeric": ("Analyze numerical columns", {"numerical", "numeric", "numbers", "statistics"}),
    "categories": ("Analyze categorical columns", {"categories", "category", "categorical"}),
    "dates": ("Analyze dates", {"date", "dates", "datetime", "timestamps"}),
    "overview": (
        "Analyze my dataset",
        {
            "summary",
            "summarize",
            "overview",
            "profile",
            "rows",
            "columns",
            "dataset",
            "analyze",
            "analyse",
            "identifiers",
        },
    ),
}


def respond(session: Session, prompt: str, *, provider: Settings | None = None) -> None:
    """Store recognized intents only. Never forward or replay free-form user input."""
    words = set(re.findall(r"[a-z]+", prompt.lower()))
    stats = session.stats
    session.pending = None
    session.batch = None
    session.view = None
    session.panel = None
    view = next((v for v, (_, keywords) in REPORTS.items() if words & keywords), None)
    if words & {"undo", "restore", "reset"}:
        op = "undo" if "undo" in words else "restore"
        intent = "Undo last cleaning" if op == "undo" else "Restore original data"
        try:
            session.propose(Action(operation=op, reason=intent))
            reply = "Review the target shape and missing counts before reverting the working copy."
        except DatasetError as error:
            reply = str(error)
    elif (
        words & {"plan", "sql", "safely", "everything"}
        or {"clean", "dataset"} <= words
        or {"power", "bi"} <= words
        or ("standardize" in words and words & {"dates", "date"})
    ):
        goal: Goal = (
            "sql"
            if "sql" in words
            else "power_bi"
            if "power" in words
            else "missing"
            if "missing" in words
            else "dates"
            if words & {"dates", "date"}
            else "text"
            if "text" in words
            else "general"
        )
        intent = "Prepare a " + goal.replace("_", " ") + " cleaning plan"
        try:
            batch = prepare(session, goal)
            reply = (
                "I found changes to review. Nothing has been applied."
                if batch.steps
                else "No automatic steps fit. Review the findings locally."
            )
        except DatasetError as error:
            session.panel = None
            reply = str(error)
    elif ("why" in words and words & {"invalid", "column"}) or (
        re.search(r"\bcolumn\s*#?\d{1,4}\b", prompt.lower())
        and words & {"what", "explain", "inspect", "describe", "check", "about"}
        and not words & {"clean", "drop", "remove", "convert", "fill", "impute", "cap"}
    ):
        intent = (
            "Explain column findings" if "invalid" not in words else "Explain validation findings"
        )
        session.view = "quality"
        match = re.search(r"\bcolumn\s*#?(\d{1,4})\b", prompt.lower())
        if match and 1 <= (pos := int(match[1])) <= stats.columns:
            evidence = [f.evidence for f in stats.findings if f.position == pos]
            col = stats.details[pos - 1]
            evidence.extend(
                f"{op} violations · {n}"
                for (o, op), n in session.rule_counts.items()
                if o == session.lineage[pos - 1]
            )
            role = col.identifier or col.kind
            reply = (
                f"Column {pos} looks {role} ({col.distinct:,} distinct, {col.missing:,} missing). "
            )
            reply += " ".join(evidence) or "No column-specific flags. Check your business rules."
        else:
            reply = (
                "Invalid dates and numbers are excluded from statistics. "
                "Ask about a position, for example ‘Why is column 2 invalid?’"
            )
    elif words & {"changed", "changes"}:
        intent = "What changed after cleaning?"
        session.panel = "History"
        reply = "Review the before and after counts, including any blocked conversions."
    elif panel := _panel(words):
        session.panel = panel
        intent = panel
        if panel == "Text" and words & {"category", "categories"}:
            session.panel = "Mapping"
        reply = {
            "Export": "Choose an in-memory format for the current working copy.",
            "Validate": "Choose a constraint. I’ll flag violations without changing any cells.",
            "History": "Here are the latest changes and blocked conversions in this session.",
        }.get(panel, "Choose an operation and review its impact before approving any changes.")
    elif words & {"duplicate", "duplicates", "deduplicate", "repeated", "dedupe"}:
        intent = "Review duplicates"
        reply = "I found no repeated rows."
        if stats.duplicates:
            session.propose(Action(operation="deduplicate", reason="Review exact repeats."))
            reply = (
                f"Keeping the first occurrence of each row would remove {stats.duplicates:,} "
                f"of {stats.rows:,} rows. All columns must match. "
                f"The working copy would have {count(stats.rows - stats.duplicates, 'row')}."
            )
    elif view is not None:
        session.view = view
        intent = REPORTS[view][0]
        reply = describe_view(stats, view)
    elif words & {"suggest", "recommend", "recommendation", "next", "advice"}:
        intent = "Suggest a next step"
        topic: Topic | None = request_advice(provider, stats) if provider else None
        source = "NVIDIA suggests this review."
        if topic is None:
            source = "Local suggestion."
            if provider:
                source = "NVIDIA advice unavailable. I used local rules."
            topic = "duplicates" if stats.duplicates else "missing" if stats.missing else "summary"
        reply = f"{source} {recommendation(topic)}"
    else:
        intent = "Other request"
        reply = (
            "Ask for a summary, missing values, duplicates, numerical or categorical "
            "columns, dates, outliers, a quality report or a next step."
        )
    session.messages.extend([("user", intent), ("assistant", reply)])
    del session.messages[:-100]


def resolve_review(session: Session, *, approved: bool, expected: Proposal | None = None) -> None:
    if not session.pending:
        raise DatasetError("Preview a change before deciding.")
    plan = session.pending
    if expected is not None and plan is not expected:
        raise DatasetError("The pending proposal has changed.")
    if approved:
        session.apply(plan, approved=approved)
        decision = "Approve " + plan.action.operation.replace("_", " ")
        reply = f"Updated the working copy. {summary(session.stats)}"
    else:
        decision = "Cancel change"
        reply = "I left the working copy unchanged."
    session.pending = None
    session.messages.extend([("user", decision), ("assistant", reply)])
