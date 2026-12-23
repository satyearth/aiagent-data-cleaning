"""One upload, one pending proposal and bounded transactional history."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import pandas as pd
from pydantic import Field

from cleaner.audit import Comparison, compare
from cleaner.cleaning import REGISTRY, Action, StrictModel
from cleaner.operations import Candidate, candidate
from cleaner.profiling import DEFAULT_PLACEHOLDERS, Profile, profile
from cleaner.reporting import View
from cleaner.validation import DatasetError, validate_table

if TYPE_CHECKING:
    from cleaner.planning import Batch

type Message = tuple[Literal["user", "assistant"], str]
MAX_UNDO = 5
MAX_UNDO_BYTES = 128 * 1024**2
MAX_HISTORY = 50


class Proposal(StrictModel):
    # A serialized action freezes nested options, including category mappings.
    payload: str = Field(repr=False, exclude=True)
    revision: int
    rows: int
    sample: tuple[int, ...]
    positions: tuple[int, ...]
    failures: int
    bounds: tuple[float, float] | None
    shape: tuple[int, int]
    missing: int
    new_type: str | None

    @property
    def action(self) -> Action:
        return Action.model_validate_json(self.payload)

    @property
    def executable(self) -> bool:
        return (
            not self.failures
            and REGISTRY[self.action.operation] != "Validate"
            and self.action.estimated_impact > 0
        )


@dataclass(frozen=True, repr=False)
class Snapshot:
    frame: pd.DataFrame
    stats: Profile
    protected: frozenset[int]
    lineage: tuple[int, ...]


@dataclass(frozen=True)
class Change:
    operation: str
    rows: int
    before: tuple[int, int, int, int]
    after: tuple[int, int, int, int]
    positions: tuple[int, ...]
    names: tuple[tuple[object, str], ...] = field(default=(), repr=False)
    # One bit per input row. Schema and version changes refer to whole columns or frames.
    affected_mask: bytes = field(default=b"", repr=False)
    source: str = "Manual"
    version: int = 0
    comparison: Comparison | None = None


@dataclass(frozen=True)
class FailedConversion:
    revision: int
    operation: str
    position: int
    count: int
    sample: tuple[int, ...]


def _counts(stats: Profile) -> tuple[int, int, int, int]:
    return stats.rows, stats.columns, stats.missing, stats.duplicates


def _ids(stats: Profile) -> frozenset[int]:
    return frozenset(c.position for c in stats.details if c.identifier)


@dataclass
class Session:
    original: pd.DataFrame = field(repr=False)
    rules: dict[tuple[int, str], Action] = field(default_factory=dict, init=False, repr=False)
    rule_counts: dict[tuple[int, str], int | None] = field(default_factory=dict, init=False)
    lineage: tuple[int, ...] = field(init=False)
    exports: list[dict] = field(default_factory=list, init=False)
    working: pd.DataFrame = field(init=False, repr=False)
    stats: Profile = field(init=False)
    messages: list[Message] = field(default_factory=list)
    placeholders: tuple[str, ...] = field(default=DEFAULT_PLACEHOLDERS, repr=False)
    view: View | None = None
    panel: str | None = None
    pending: Proposal | None = field(default=None, init=False, repr=False)
    batch: Batch | None = field(default=None, init=False, repr=False)
    revision: int = field(default=0, init=False)
    history: list[Change] = field(default_factory=list, init=False, repr=False)
    failures: list[FailedConversion] = field(default_factory=list, init=False, repr=False)
    undo: list[Snapshot] = field(default_factory=list, init=False, repr=False)
    protected: frozenset[int] = field(init=False)
    initial: Snapshot = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.working = self.original.copy()
        self.stats = profile(self.working, placeholders=self.placeholders)
        self.protected = _ids(self.stats)
        self.lineage = tuple(range(1, self.stats.columns + 1))
        self.initial = Snapshot(self.original, self.stats, self.protected, self.lineage)

    def _target(self, op: str) -> Snapshot:
        if op == "undo" and self.undo:
            return self.undo[-1]
        if op == "restore" and self.history:
            return self.initial
        raise DatasetError("There is no saved change to reverse.")

    def _preview(self, action: Action) -> tuple[Proposal, Candidate]:
        op = action.operation
        if op in {"undo", "restore"}:
            target = self._target(op)
            result = Candidate(target.frame.copy(deep=False), len(self.working), (), ())
        else:
            result = candidate(self.working, self.stats, action, self.protected)
        if REGISTRY[op] != "Validate" and not result.failures:
            validate_table(result.frame)
        impact = len(result.positions) if op == "snake_case" else result.rows
        reviewed = action.model_copy(update={"estimated_impact": impact})
        new_type = None
        if (
            len(action.columns) == 1
            and REGISTRY[op] in {"Convert", "Text", "Missing values", "Outliers"}
            and op != "drop_columns"
        ):
            new_type = str(result.frame.iloc[:, action.columns[0] - 1].dtype)
        plan = Proposal(
            payload=reviewed.model_dump_json(exclude_unset=True),
            revision=self.revision,
            rows=result.rows,
            sample=result.sample,
            positions=result.positions,
            failures=result.failures,
            bounds=result.bounds,
            shape=result.frame.shape,
            missing=int(result.frame.isna().to_numpy().sum()),
            new_type=new_type,
        )
        return plan, result

    def propose(self, action: Action) -> Proposal:
        self.batch = None
        self.pending = None
        self.view = None
        try:
            checked = Action.model_validate(action.model_dump(exclude_unset=True))
            plan, _ = self._preview(checked)
        except DatasetError:
            raise
        except Exception:
            raise DatasetError(
                "Cannot preview this operation. Check the type and parameters."
            ) from None
        if REGISTRY[checked.operation] == "Validate":
            rule_key = (self.lineage[checked.columns[0] - 1], checked.operation)
            if rule_key not in self.rules and len(self.rules) >= 20:
                raise DatasetError("Clear saved constraints before checking additional rules.")
            self.rules[rule_key] = checked
            self.rule_counts[rule_key] = plan.rows
        if plan.executable:
            self.pending = plan
        elif plan.failures:
            failure = FailedConversion(
                self.revision, checked.operation, checked.columns[0], plan.failures, plan.sample
            )
            self.failures = [*self.failures, failure][-MAX_HISTORY:]
        return plan

    def apply(self, plan: Proposal, *, approved: bool = False) -> None:
        """Revalidate the exact pending action and commit only after successful profiling."""
        if approved is not True:
            raise PermissionError("Explicit approval is required.")
        if plan is not self.pending or plan.revision != self.revision or not plan.executable:
            raise DatasetError("This proposal is stale. Preview the operation again.")
        self.pending = None
        try:
            action = plan.action
            op = action.operation
            checked, result = self._preview(action)
            if checked != plan or checked.payload != plan.payload:
                raise DatasetError("The impact has changed. Request a new preview.")
            lineage = self.lineage
            if op in {"undo", "restore"}:
                target = self._target(op)
                stats, protected, lineage = target.stats, target.protected, target.lineage
            else:
                stats = profile(result.frame, placeholders=self.placeholders)
                protected = self.protected
                if op == "drop_columns":
                    kept = [
                        i for i in range(1, self.stats.columns + 1) if i not in result.positions
                    ]
                    lineage = tuple(self.lineage[i - 1] for i in kept)
                    protected = frozenset(i for i, old in enumerate(kept, 1) if old in protected)
                protected = protected | _ids(stats)
            if any(c.kind == "unavailable" for c in stats.details):
                raise DatasetError("The result could not be validated. No changes were made.")
            comparison = compare(
                self,
                result.frame,
                stats,
                lineage,
                recovery=op in {"undo", "restore"},
                expected_nulls=plan.rows if op == "empty_to_null" else 0,
            )
            saved = (
                self.undo[:-1]
                if op == "undo"
                else [*self.undo, Snapshot(self.working, self.stats, self.protected, self.lineage)]
            )
            while (
                len(saved) > MAX_UNDO or sum(s.stats.memory_bytes for s in saved) > MAX_UNDO_BYTES
            ):
                saved.pop(0)
            entry = Change(
                op,
                plan.rows,
                _counts(self.stats),
                _counts(stats),
                plan.positions,
                result.names,
                result.affected_mask,
                version=self.revision + 1,
                comparison=comparison,
            )
            history = [*self.history, entry][-MAX_HISTORY:]
            counts = comparison.rule_counts()
        except DatasetError:
            raise
        except Exception:
            raise DatasetError("Validation failed. The working copy is unchanged.") from None
        self.working, self.stats, self.protected, self.lineage = (
            result.frame,
            stats,
            protected,
            lineage,
        )
        self.undo, self.history = saved, history
        self.rule_counts = counts
        self.revision += 1
        self.batch = None
        self.view = self.panel = None
