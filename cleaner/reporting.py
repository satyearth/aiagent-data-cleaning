"""Local aggregate reports. Column positions replace potentially identifying headers."""

from typing import Literal

from cleaner.profiling import Profile
from cleaner.provider import Topic

type View = Literal["overview", "missing", "numeric", "categories", "dates", "outliers", "quality"]
type Row = dict[str, object]
type Table = tuple[str, list[Row]]


def count(value: int, noun: str) -> str:
    return f"{value:,} {noun}{'' if value == 1 else 's'}"


def summary(stats: Profile) -> str:
    return " · ".join(
        (
            count(stats.rows, "row"),
            count(stats.columns, "column"),
            count(stats.missing, "missing cell"),
            count(stats.duplicates, "repeated row"),
        )
    )


def recommendation(topic: Topic) -> str:
    match topic:
        case "duplicates":
            return "Review repeated rows first. Identical records can represent separate events."
        case "missing":
            return "Review missing cells first. Check what the blanks mean before filling them."
        case "summary":
            return (
                "I found no missing cells or repeated rows. Other quality issues may still exist."
            )


def describe_view(stats: Profile, view: View) -> str:
    match view:
        case "overview":
            return (
                f"{summary(stats)}. {stats.completeness:.2f}% complete "
                f"({stats.present:,} populated cells). Estimated memory including index "
                f"is {stats.memory_bytes:,} bytes. Identifier suggestions are heuristic."
            )
        case "missing":
            hints = sum(c.placeholders for c in stats.details)
            return (
                f"I counted {count(stats.missing, 'missing cell')} out of "
                f"{stats.rows * stats.columns:,} ({stats.missing_pct:.2f}%). "
                f"{count(stats.empty_rows, 'empty row')} and "
                f"{count(len(stats.empty_columns), 'empty column')}. "
                f"{count(hints, 'possible text placeholder')} counted separately."
            )
        case "numeric" | "outliers":
            n = sum(c.numeric is not None for c in stats.details)
            if not n:
                return "I found no numerical columns. Likely identifiers are excluded."
            if view == "numeric":
                return (
                    f"Found {count(n, 'numerical column')}. Statistics use finite values. "
                    "A missing mode means no repeated value. Ties show the smallest mode."
                )
            return (
                "These are review flags only. Both methods use finite values. "
                "IQR requires 4 values and Z-score requires 10. A dash means unavailable. "
                "Skew and repeated values can affect the flags. Counts can overlap."
            )
        case "categories":
            n = sum(c.categories is not None for c in stats.details)
            if not n:
                return "I found no categorical columns."
            return (
                f"Found {count(n, 'categorical column')}. Top counts are ranked by frequency. "
                "Rare means a singleton or below 1% of populated cells in its column. "
                "Formatting checks cover up to 50,000 distinct values per column."
            )
        case "dates":
            if not any(c.dates for c in stats.details):
                return "I found no likely date columns."
            return (
                "Ranges use unambiguous calendar dates only. Invalid and ambiguous "
                "entries are listed separately. No dates were changed."
            )
        case "quality":
            if not stats.findings:
                return "No issues surfaced in these checks. Domain-specific rules may find others."
            high = sum(f.severity == "High" for f in stats.findings)
            return (
                f"I found {count(len(stats.findings), 'review item')}, including "
                f"{high} with high priority. Severity guides review. No values were changed."
            )


def tables(stats: Profile, view: View) -> list[Table]:
    """Build only the latest requested view. Never serialize the profile into the UI."""
    columns = stats.details
    if view == "overview":
        return [
            (
                "Column overview",
                [
                    {
                        "Column": c.position,
                        "Type": c.dtype,
                        "Likely role": c.identifier or c.kind,
                        "Present": c.present,
                        "Missing": c.missing,
                        "Distinct": c.distinct,
                    }
                    for c in columns
                ],
            )
        ]
    if view == "missing":
        return [
            (
                "Missing values by column",
                [
                    {
                        "Column": c.position,
                        "Missing": c.missing,
                        "Missing %": round(c.missing_pct, 3),
                        "Present": c.present,
                        "Possible placeholders": c.placeholders,
                    }
                    for c in columns
                ],
            ),
            (
                "Most common missing patterns",
                [
                    {"Columns missing together": ", ".join(map(str, p.positions)), "Rows": p.rows}
                    for p in stats.patterns
                ],
            ),
        ]
    if view == "quality":
        return [
            (
                "Data quality findings",
                [
                    {
                        "Priority": f.severity,
                        "Column": str(f.position or "All"),
                        "Issue": f.issue,
                        "Evidence": f.evidence,
                    }
                    for f in sorted(
                        stats.findings, key=lambda f: ("High", "Medium", "Low").index(f.severity)
                    )
                ],
            )
        ]
    if view == "dates":
        return [
            (
                "Calendar dates",
                [
                    {
                        "Column": c.position,
                        "Valid": d.valid,
                        "Missing": d.missing,
                        "Invalid": d.invalid,
                        "Ambiguous": d.ambiguous,
                        "Earliest": d.minimum,
                        "Latest": d.maximum,
                        "Formats": ", ".join(d.formats) or "—",
                    }
                    for c in columns
                    if (d := c.dates)
                ],
            )
        ]
    if view == "categories":
        return [
            (
                "Category frequencies and formatting",
                [
                    {
                        "Column": c.position,
                        "Distinct": c.distinct,
                        "Missing %": round(c.missing_pct, 3),
                        "Top counts (% present)": ", ".join(
                            f"{f.count} ({f.percentage:.1f}%)" for f in cat.top
                        ),
                        "Rare": cat.rare,
                        "Spacing": cat.whitespace,
                        "Case groups": cat.capitalization,
                        "Checked": cat.checked,
                    }
                    for c in columns
                    if (cat := c.categories)
                ],
            )
        ]
    numbers = [(c.position, c.numeric) for c in columns if c.numeric is not None]
    if view == "outliers":
        return [
            (
                "Potential outliers",
                [
                    {
                        "Column": p,
                        "Finite": n.count,
                        "IQR flags": n.iqr_outliers,
                        "IQR %": n.iqr_pct,
                        "Z flags": n.z_outliers,
                        "Z %": n.z_pct,
                        "Review": "Skewed"
                        if abs(n.skewness or 0) > 1
                        else "Constant"
                        if n.distinct == 1
                        else "—",
                    }
                    for p, n in numbers
                ],
            )
        ]
    return [
        (
            "Numerical overview",
            [
                {
                    "Column": p,
                    "Finite": n.count,
                    "Distinct": n.distinct,
                    "Mean": n.mean,
                    "Median": n.median,
                    "Mode": n.mode,
                    "Modes": n.modes,
                    "Zeros": n.zeros,
                    "Negative": n.negatives,
                    "Invalid": n.invalid,
                    "Infinite": n.infinite,
                }
                for p, n in numbers
            ],
        ),
        (
            "Distribution and spread",
            [
                {
                    "Column": p,
                    "Min": n.minimum,
                    "Q1": n.q1,
                    "Q3": n.q3,
                    "Max": n.maximum,
                    "IQR": n.iqr,
                    "Std dev": n.std,
                    "Variance": n.variance,
                    "Skewness": n.skewness,
                    "Excess kurtosis": n.kurtosis,
                }
                for p, n in numbers
            ],
        ),
    ]
