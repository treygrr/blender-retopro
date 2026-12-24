# SPDX-License-Identifier: GPL-3.0-or-later
"""What the Generate step tells the user. Works on plain values only, so it is cheap enough for draw."""
from __future__ import annotations

import math
import re

from ..core.constants import CORE_LABELS, CORES, KIND_LABELS
from ..core.exchange import nominal_edge
from .api import section

ENGINE = {              # by the codes of engine_client; {engine} is the label of the Surface Type, see engine_problem
    'MISSING': "This package has no {engine} engine for your system. Reinstall RetoPro",
    'BLOCKED': "The system refused to start the {engine} engine. See 'Engine blocked' in the user guide",
    'MISMATCH': "The {engine} engine does not match this version of the addon. Reinstall RetoPro",
    'WRONG_CORE': "The {engine} engine of this package is another program. Reinstall RetoPro",
}
NO_ENGINE = "This package has no RetoPro engine for your system"        # neither of the two: the wrong package
SURFACE_CHANGED = "Surface Type changed since this result. Regenerate to use it"
STALE_COPY = "The source changed after Fix. Fix again or discard the fixed copy"

LOST_LIMIT = 20         # the report lists at most this many lost areas
MAX_QUADS = 1000000

_REASONS = {
    'too_few_quads': "too few quads there",
    'conflict': "crossed by another stroke",
    'off_surface': "too far from the surface",
    'unsupported': "not supported by this engine",
    'disabled': "strength is 0",
    'other_side': "on the mirrored side",
}
_OUTCOMES = {'not_followed': "not followed", 'partly': "partly followed", 'ignored': "ignored"}
# Warnings that have their own lines on the screen, or that repeat what the Source step says. All others are shown as
# the engine wrote them, unless `_WARNINGS` has a text of ours.
_SHOWN_ELSEWHERE = {'low_coverage', 'new_openings', 'openings_closed', 'islands_lost', 'islands_skipped',
                    'strokes_not_followed', 'nonmanifold_input'}
# Our own words for warnings of the engines, by code: (for one, for several). {count} is the first number in the
# engine's message, 1 when it has none (the engines write "one part").
_WARNINGS = {
    'sharp_edges_dropped': ("Sharp edges were not kept on 1 part of the model: the quads there do not follow them",
                            "Sharp edges were not kept on {count} parts of the model: the quads there do not follow "
                            "them"),
}


def _number(value) -> float:
    """Reports may hold null for everything that was not measured."""
    return value if isinstance(value, (int, float)) else 0


def _percent(share: float) -> str:
    """One decimal, rounded down, so that 100% is said only when it is true."""
    return f"{math.floor(share * 1000.0 + 1e-6) / 10.0:g}%"


def _plural(count: int, noun: str) -> str:
    return f"{count:,} {noun}{'' if count == 1 else 's'}"


# --------------------------------------------------------------------------------------- before the run

def engine_problem(code: str, core: str, other_code: str = '') -> str:
    """'' or why the engine for the chosen Surface Type cannot run, and what the user can do about it.

    `code` is the status of the engine with this `core`, `other_code` the status of the other engine. The addon never
    takes the other engine by itself, so the text says when switching Surface Type would help."""
    if code not in ENGINE:
        return ''
    if code == 'MISSING' and other_code == 'MISSING':
        return NO_ENGINE
    text = ENGINE[code].format(engine=CORE_LABELS[core])
    if other_code == 'OK':
        text += f", or switch Surface Type to {CORE_LABELS[other_core(core)]}"
    return text


def other_core(core: str) -> str:
    return next(name for name in CORES if name != core)


def small_loops(area: float, radii, quads: int) -> str:
    """'' or the warning about loops whose radius is under four quads."""
    limit = 4.0 * nominal_edge(area, quads)
    small = [r for r in radii if 0.0 < r < limit]
    if not small:
        return ''
    need = 16.0 * area / min(small) ** 2
    step = 10 ** max(0, math.floor(math.log10(need)) - 1)
    need = math.ceil(need / step) * step
    advice = f"Use about {need}, or paint density there" if need <= MAX_QUADS else "Paint density there"
    what = "1 loop is" if len(small) == 1 else f"{len(small)} loops are"
    return f"{what} too small for {quads} quads. {advice}"


# ---------------------------------------------------------------------------------------- after the run

def statistics(report: dict) -> list[str]:
    output = section(report, 'output')
    if not output:
        return []
    ratio = output.get('quad_ratio')
    lines = [f"{_number(output.get('quads')):,} quads" + (f" ({_percent(ratio)} of all faces)" if ratio else "")]
    if output.get('irregular_vertices') is not None:
        lines.append(_plural(output['irregular_vertices'], "pole"))
    return lines


def made_by(report: dict) -> str:
    """Which engine made the result, '' when the report does not say (QuadriFlow, or a result of an older version)."""
    core = section(report, 'addon').get('core')
    return f"Made by the {CORE_LABELS[core]} engine" if isinstance(core, str) and core in CORE_LABELS else ''


def _largest(entries: list) -> str:
    share = max((_number(e.get('area_ratio')) for e in entries), default=0)
    return f" (largest {share * 100.0:.1f}%)" if share else ""


def _first_number(text) -> int:
    found = re.search(r"\d+", text) if isinstance(text, str) else None
    return int(found.group()) if found else 0


def _said(report: dict, code: str) -> int:
    """The number that the engine's own message for the warning `code` names, 0 without one."""
    return max((_first_number(w.get('message')) for w in report.get('warnings') or () if w.get('code') == code),
               default=0)


def lost_lines(report: dict) -> list[str]:
    """What of the source has no quads on it: one line for the areas and one for the loose parts, [] when the report
    names neither. A report can hold both, and the loose parts (teeth, buttons) are not part of the areas."""
    coverage = section(report, 'coverage')
    lines = []
    for key, one, many in (('lost_patches', "area", "areas"), ('lost_islands', "loose part", "loose parts")):
        entries = coverage.get(key) or []
        if not entries:
            continue
        count = len(entries)
        text = str(count)
        if count >= LOST_LIMIT:
            # The list is cut off; the engine's messages have the full numbers of the parts.
            said = _said(report, 'islands_lost') + _said(report, 'islands_skipped') if key == 'lost_islands' else 0
            count = max(count, said)
            text = f"{count:,}" if said >= len(entries) else f"{len(entries)} or more"
        noun, verb = (one, "is") if count == 1 else (many, "are")
        lines.append(f"{text} {noun} of the source {verb} missing{_largest(entries)}")
    return lines


def lost_parts(report: dict) -> str:
    """The first of `lost_lines`, '' when the report names nothing that is missing."""
    return next(iter(lost_lines(report)), '')


def _uncovered(report: dict) -> str:
    ratio = section(report, 'coverage').get('ratio')
    if ratio is None:
        return "Parts of the source are missing"
    return f"{(1.0 - ratio) * 100.0:.1f}% of the source is not covered"


def _codes(report: dict) -> set[str]:
    return {w.get('code') for w in report.get('warnings') or ()}


def incomplete(report: dict) -> str:
    """For the red box of a partial result."""
    return f"The result is incomplete. {_uncovered(report)}"


def surface_problems(report: dict, partial: bool) -> list[str]:
    """For the yellow box, or below the headline of the red one."""
    codes = _codes(report)
    lines = []
    if partial or codes & {'low_coverage', 'islands_lost', 'islands_skipped'}:
        lost = lost_lines(report)
        if not lost and not partial and codes & {'low_coverage', 'islands_lost'}:
            lost = [_uncovered(report)]                     # the red headline of a partial result has the share
        lines.extend(lost)
    if 'new_openings' in codes:
        # An engine of before this field does not say how many are new. `boundary_loops` counts every opening of the
        # result, and only for a closed source are all of them new: a source with openings of its own keeps those.
        output = section(report, 'output')
        loops = _number(output.get('new_boundary_loops'))
        if not loops and section(report, 'input').get('boundary_loops') == 0:
            loops = _number(output.get('boundary_loops'))
        what = _plural(loops, "opening") if loops else "openings"
        lines.append(f"The result has {what} that the source does not have")
    if 'openings_closed' in codes:                          # QuadriFlow, with Keep Openings on
        count = _said(report, 'openings_closed')
        lines.append(f"{_plural(count, 'opening')} of the source {'is' if count == 1 else 'are'} closed in the result"
                     if count else "Openings of the source are closed in the result")
    return lines


def other_warnings(report: dict) -> list[str]:
    lines = []
    # Parts left out as debris are named with the lost parts, by the report's list. Without that list (a report of
    # an older engine) the engine's own sentence is all there is.
    shown = _SHOWN_ELSEWHERE if section(report, 'coverage').get('lost_islands') else _SHOWN_ELSEWHERE - {'islands_skipped'}
    for warning in report.get('warnings') or ():
        code, message = warning.get('code'), warning.get('message')
        if code in shown or not (message or code in _WARNINGS):
            continue
        if code in _WARNINGS:
            count = _first_number(message) or 1
            message = _WARNINGS[code][count != 1].format(count=f"{count:,}")
        lines.append(message)
    return lines


def missed_strokes(entries: list[dict]) -> list[str]:
    """`api.unfollowed`, grouped by type, outcome and reason; the worst first."""
    order = list(_OUTCOMES)
    groups: dict[tuple[str, str, str], int] = {}
    for entry in entries:
        status = entry['status'] if entry['status'] in _OUTCOMES else 'ignored'
        key = (status, entry['kind'], entry['reason'])
        groups[key] = groups.get(key, 0) + 1
    lines = []
    for (status, kind, reason), count in sorted(groups.items(), key=lambda g: (order.index(g[0][0]), g[0])):
        text = f"{_plural(count, f'{KIND_LABELS.get(kind, kind.title())} stroke')} {_OUTCOMES[status]}"
        lines.append(text + (f": {_REASONS[reason]}" if reason in _REASONS else ""))
    return lines


def summary(report: dict, partial: bool) -> str:
    """One line for the message field when the run has ended."""
    parts = [", ".join(statistics(report)) or "Done"]
    problems = surface_problems(report, partial)
    if partial:
        return f"{incomplete(report)}. {parts[0]}"
    return ". ".join(parts + problems[:1])
