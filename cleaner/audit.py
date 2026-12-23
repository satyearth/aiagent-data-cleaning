"""Compare retained cells by original row index and stable column lineage."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

import pandas as pd

from cleaner.cleaning import Action
from cleaner.operations import candidate
from cleaner.validation import DatasetError

if TYPE_CHECKING:
    from cleaner.profiling import Profile
    from cleaner.session import Session


@dataclass(frozen=True)
class Quality:
    rows: int
    columns: int
    missing: int
    duplicates: int
    invalid: int
    iqr_flags: int
    z_flags: int
    ambiguous_dates: int


def quality(stats: Profile) -> Quality:
    return Quality(
        stats.rows,
        stats.columns,
        stats.missing,
        stats.duplicates,
        sum(c.numeric.invalid + c.numeric.infinite for c in stats.details if c.numeric)
        + sum(c.dates.invalid for c in stats.details if c.dates),
        sum(c.numeric.iqr_outliers or 0 for c in stats.details if c.numeric),
        sum(c.numeric.z_outliers or 0 for c in stats.details if c.numeric),
        sum(c.dates.ambiguous for c in stats.details if c.dates),
    )


@dataclass(frozen=True)
class Comparison:
    before: Quality
    after: Quality
    new_nulls: int
    filled: int
    ids_checked: int
    ids_changed: int
    removed_ids: int
    types: tuple[tuple[int, str, str], ...]
    rules: tuple[tuple[int, str, int | None, int | None], ...]

    def rule_counts(self) -> dict[tuple[int, str], int | None]:
        return {(o, op): after for o, op, _, after in self.rules}


def _dtype(value: str) -> str:
    # Extension types can contain metadata supplied by an uploader.
    return (
        value
        if re.fullmatch(
            r"(?i)(object|str|string|category|bool(ean)?|u?int(8|16|32|64)|float(16|32|64)|datetime64\[[unms]*s\])",
            value,
        )
        else "other"
    )


def _violations(
    frame: pd.DataFrame, stats: Profile, lineage: tuple[int, ...], origin: int, action: Action
) -> int | None:
    if origin not in lineage:
        return None
    rule = action.model_copy(update={"columns": (lineage.index(origin) + 1,)})
    try:
        return candidate(frame, stats, rule, frozenset()).rows
    except (DatasetError, TypeError, ValueError, OverflowError):
        # A saved range check can cease to apply after a type conversion or restore.
        return None


def compare(
    s: Session,
    frame: pd.DataFrame,
    stats: Profile,
    lineage: tuple[int, ...],
    *,
    recovery: bool = False,
    expected_nulls: int = 0,
) -> Comparison:
    old = s.working
    if not recovery and (not frame.index.isin(old.index).all() or len(frame) > len(old)):
        raise DatasetError("Unexpected rows. No changes were made.")
    if len(lineage) != stats.columns:
        raise DatasetError("Unexpected schema change.")
    positions = {origin: i for i, origin in enumerate(lineage)}
    pairs = [(i, positions[x]) for i, x in enumerate(s.lineage) if x in positions]
    if not old.index.equals(frame.index):
        common = old.index.intersection(frame.index, sort=False)
        left, right = old.loc[common], frame.loc[common]
    else:
        left, right = old, frame
    checked = changed = 0
    types = []
    for i, j in pairs:
        if i + 1 in s.protected:
            checked += 1
            changed += int(not left.iloc[:, i].equals(right.iloc[:, j]))
        a, b = s.stats.details[i].dtype, stats.details[j].dtype
        if a != b:
            types.append((s.lineage[i], _dtype(a), _dtype(b)))
    before = left.isna().to_numpy()[:, [i for i, _ in pairs]]
    after = right.isna().to_numpy()[:, [j for _, j in pairs]]
    introduced = int((~before & after).sum())
    if (introduced != expected_nulls or changed) and not recovery:
        raise DatasetError("Unexpected nulls or identifier changes. Nothing was applied.")
    rules = tuple(
        (
            o,
            op,
            s.rule_counts[o, op],
            _violations(frame, stats, lineage, o, a),
        )
        for (o, op), a in s.rules.items()
    )
    return Comparison(
        quality(s.stats),
        quality(stats),
        introduced,
        int((before & ~after).sum()),
        checked,
        changed,
        len(s.protected) - checked,
        tuple(types),
        rules,
    )


def report(s: Session) -> dict:
    """Positive list of report fields. Never serialize a session, profile or action."""
    return {
        "version": s.revision,
        "original": asdict(quality(s.initial.stats)),
        "current": asdict(quality(s.stats)),
        "history": [
            {
                "version": h.version,
                "operation": h.operation,
                "affected_rows": h.rows,
                "positions": h.positions,
                "source": h.source,
                "comparison": asdict(h.comparison) if h.comparison else None,
            }
            for h in s.history
        ],
        "blocked": [
            {
                "version": f.revision,
                "operation": f.operation,
                "position": f.position,
                "failures": f.count,
            }
            for f in s.failures
        ],
        "constraints": [
            {
                "original_column": o,
                "rule": op,
                "violations": s.rule_counts[o, op],
            }
            for o, op in s.rules
        ],
        "unresolved": [
            {
                "severity": f.severity,
                "position": f.position,
                "issue": f.issue,
                "evidence": f.evidence,
            }
            for f in s.stats.findings
        ],
        "prepared_exports": s.exports,
        "warnings": [
            "Fewer nulls or repeats alone do not establish quality.",
            "Invalid counts cover inferred numbers and dates. Flags are not errors.",
            "Only retained cells are compared. Rule counts are advisory. "
            "An absent count means the column or rule is unavailable.",
            "History and export preparation lists each retain the latest 50 entries.",
        ],
    }


def markdown(data: dict) -> str:
    lines = [
        f"# Data quality · version {data['version']}",
        "",
        "| Measure | Original | Current |",
        "|---|---:|---:|",
    ]
    for key, val in data["current"].items():
        lines.append(f"| {key.replace('_', ' ')} | {data['original'][key]} | {val} |")
    lines.extend(["", *["- " + w for w in data["warnings"]], "", "## Changes", ""])
    for h in data["history"]:
        lines.append(f"### v{h['version']} · {h['operation']} · {h['source']}")
        lines.append(f"- {h['affected_rows']} affected rows · {len(h['positions'])} columns")
        if d := h["comparison"]:
            for name, val in d["before"].items():
                lines.append(f"- {name.replace('_', ' ')} {val} → {d['after'][name]}")
            lines.extend(
                [
                    f"- New nulls {d['new_nulls']} · Filled {d['filled']}",
                    f"- ID columns checked {d['ids_checked']} · Changed {d['ids_changed']} "
                    f"· Removed {d['removed_ids']}",
                ]
            )
            lines.extend(f"- Original column {o} · {a} → {b}" for o, a, b in d["types"])
            lines.extend(
                f"- Original column {o} · {rule} violations {a} → {b}"
                for o, rule, a, b in d["rules"]
            )
        lines.append("")
    for section in ("blocked", "constraints", "unresolved", "prepared_exports"):
        lines.extend(["## " + section.replace("_", " ").title(), ""])
        for item in data[section]:
            lines.append("- " + " · ".join(f"{k.replace('_', ' ')} {v}" for k, v in item.items()))
        if not data[section]:
            lines.append("None recorded.")
        lines.append("")
    return "\n".join(lines)
