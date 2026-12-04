"""Reconcile NEWARE elapsed, wall and step clocks in instrument record order."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any

from ..exceptions import InconsistentSourceError, UnsupportedFormatError

_CLOCK_EPSILON_S = 1e-8


@dataclass
class RecordClock:
    name: str
    seconds: Any
    tick: float
    problem: str | None = None


def _check(clock: RecordClock) -> None:
    values = clock.seconds
    if not values.map(isfinite).all():
        clock.problem = "missing or non-finite timestamp"
        return
    delta = values.diff()
    if (delta < 0).any():
        clock.problem = "backward timestamp"
    elif len(values) > 1 and not (delta > 0).any():
        clock.problem = "clock never advances"


def _interval_residual_span(left: RecordClock, right: RecordClock, runs: Any = None) -> float:
    """Largest interval difference, independent of each clock's origin within a run."""
    residual = left.seconds - right.seconds
    if runs is None:
        return float(residual.max() - residual.min())
    groups = residual.groupby(runs, sort=False)
    return float((groups.max() - groups.min()).max())


def _agrees(left: RecordClock, right: RecordClock, runs: Any = None) -> bool:
    """Two endpoint differences can disagree by the sum of the clocks' reporting quanta."""
    return _interval_residual_span(left, right, runs) <= left.tick + right.tick + _CLOCK_EPSILON_S


def reconcile_record_clocks(
    elapsed: RecordClock | None,
    wall: RecordClock | None,
    step: RecordClock | None,
    boundaries: Any,
    step_durations: dict[int, float],
    *,
    prefer_record_time: bool = False,
) -> tuple[RecordClock, list[str], dict[str, Any]]:
    """Select a clock that other usable clocks corroborate, retaining the reason for every exclusion."""
    runs = boundaries.cumsum()
    # A per-step clock measures intervals inside a step. Its global origin is unknown after
    # an unobserved inter-step gap; a complete ordered step sheet gives the active-test timeline.
    step_global = None
    if step is not None:
        if runs.nunique() == 1:
            step_global = step
        elif set(step_durations) == set(runs.unique()):
            offsets: dict[int, float] = {}
            offset = 0.0
            for run, group in step.seconds.groupby(runs, sort=False):
                offsets[int(run)] = offset
                duration = step_durations[int(run)]
                if group.max() > duration + step.tick:
                    break
                offset += duration
            else:
                step_global = RecordClock(step.name, step.seconds + runs.map(offsets), step.tick)
        local_delta = step.seconds.diff().where(~boundaries)
        if not step.seconds.map(isfinite).all():
            step.problem = "missing or non-finite timestamp"
        elif (local_delta < 0).any():
            step.problem = "backward timestamp inside a step"
        if step_global and not step.problem:
            _check(step_global)
    direct = [clock for clock in (elapsed, wall) if clock is not None]
    for clock in direct:
        _check(clock)
    usable = [clock for clock in direct if clock.problem is None]
    local = step if step is not None and not step.problem else None
    if step_global and (step_global.problem or local is None):
        step_global = None
    # A record clock with verified step boundaries measures intervals within
    # steps. In the two-clock layout the calendar clock still spans the resets.
    use_record_time = (
        prefer_record_time
        and elapsed is None
        and wall is not None
        and wall.problem is None
        and local is not None
        and local.seconds.ge(0).all()
        and (local.seconds.diff().where(~boundaries) > 0).any()
    )

    names = [clock for clock in (*direct, step) if clock is not None]
    if not names:
        raise UnsupportedFormatError("The selected record sheet has no supported NEWARE clock columns.")
    warnings = [f"NEWARE {clock.name} clock: {clock.problem}." for clock in names if clock.problem]
    details = {}
    for clock in names:
        delta = clock.seconds.diff()
        if clock is step:
            delta = delta.where(~boundaries)
        details[clock.name] = {
            "tick_s": clock.tick,
            "missing_rows": int((~clock.seconds.map(isfinite)).sum()),
            "backward_intervals": int((delta < 0).sum()),
            "within_step_ties": int(((delta == 0) & ~boundaries).sum()),
            "problem": clock.problem,
        }
    if (
        step_global is not None
        and usable
        and not ((step_global.seconds.diff() == 0) & ~boundaries).any()
        and all(
            clock.tick > step_global.tick
            and ((clock.seconds.diff() == 0) & ~boundaries).any()
            and _agrees(clock, step_global)
            for clock in usable
        )
    ):
        selected = step_global
        warnings.append(f"NEWARE {selected.name} resolves ties on the coarser whole-test clocks.")
    elif len(usable) == 2 and _agrees(*usable):
        selected, alternative = usable
        # Agreement at the elapsed clock's precision can hide finer intervals.
        # Confirm that detail within each step and keep the wall clock's observed gaps.
        if (
            alternative.tick < selected.tick
            and not details[alternative.name]["within_step_ties"]
            and details[selected.name]["within_step_ties"]
            and (local is None or _agrees(alternative, local, runs))
        ):
            warnings.append(f"NEWARE {alternative.name} resolves within-step ties in {selected.name}.")
            selected = alternative
        elif (
            local is not None
            and max(alternative.tick, local.tick) < selected.tick
            and _agrees(alternative, local, runs)
            and _interval_residual_span(selected, alternative, runs)
            > alternative.tick + local.tick + _CLOCK_EPSILON_S
        ):
            warnings.append(
                f"NEWARE {local.name} corroborates finer intervals in {alternative.name}; "
                f"using {alternative.name} instead of {selected.name}."
            )
            selected = alternative
    elif len(usable) == 2:
        if step_global:
            matches = [clock for clock in usable if _agrees(clock, step_global)]
        elif local:
            matches = [clock for clock in usable if _agrees(clock, local, runs)]
        else:
            matches = []
        if len(matches) != 1:
            raise InconsistentSourceError(
                f"NEWARE record clocks {usable[0].name} and {usable[1].name} disagree; "
                "step time does not resolve the discrepancy."
            )
        selected = matches[0]
    elif usable:
        selected = usable[0]
        if local and not use_record_time and not _agrees(selected, local, runs):
            raise InconsistentSourceError(
                f"NEWARE clocks {selected.name} and {local.name} disagree within a step."
            )
    elif step_global:
        if runs.nunique() > 1 and not any(
            clock.seconds.map(isfinite).all() and _agrees(step_global, clock) for clock in direct
        ):
            raise InconsistentSourceError(
                "NEWARE step clock gives active duration but no global clock confirms the inter-step intervals."
            )
        selected = step_global
    else:
        raise InconsistentSourceError("No usable NEWARE record clock. " + " ".join(warnings))
    for other in direct:
        if other is not selected and other.seconds.map(isfinite).all() and not _agrees(selected, other):
            warnings.append(
                f"NEWARE {selected.name} and {other.name} clocks disagree; using {selected.name}."
            )
    if local:
        details[local.name]["agrees_within_steps"] = _agrees(selected, local, runs)
        if use_record_time:
            details[local.name]["preferred_for_within_step_intervals"] = True
        elif not details[local.name]["agrees_within_steps"]:
            warnings.append(
                f"NEWARE step clock and corroborated record clocks disagree; using {selected.name}."
            )
    return selected, warnings, details
