# SPDX-License-Identifier: GPL-3.0-or-later
"""Which steps are open. Asks a blocker at most once, only when its answer is shown, and survives one that fails."""
from __future__ import annotations

from dataclasses import dataclass

from ..core import steps
from ..core.scene import settings


class Blockers:
    """One text per step by position, '' when the step is complete.

    A blocker is asked when its text is first needed, and at most once per redraw. While no retopo is linked, each
    blocker of the later steps searches the whole scene for one, and a redraw has 2 ms for everything."""

    def __init__(self, definitions: tuple[steps.StepDef, ...], context) -> None:
        self._definitions, self._context = definitions, context
        self._texts: dict[int, str] = {}
        self.errors: list[Exception] = []           # raised by the blockers asked so far

    def __len__(self) -> int:
        return len(self._definitions)

    def __getitem__(self, i: int) -> str:
        if i not in self._texts:
            self._texts[i], error = ask_blocker(self._definitions[i], self._context)
            if error is not None:
                self.errors.append(error)
        return self._texts[i]


@dataclass(frozen=True)
class Status:
    """The same rules as `steps.reachable` and `steps.complete`, for all steps at once and by position.

    Made for one redraw or one operator call and then dropped: it holds the context."""
    definitions: tuple[steps.StepDef, ...]
    position: int                       # of the current step
    furthest: int
    blockers: Blockers

    @property
    def errors(self) -> tuple[Exception, ...]:
        """Raised by the blockers that were needed up to now; their steps count as incomplete."""
        return tuple(self.blockers.errors)

    @property
    def current(self) -> steps.StepDef:
        return self.definitions[self.position]

    def first_open_before(self, limit: int) -> int:
        """Position of the first incomplete step before step `limit`, or `limit`. Asks no blocker after that step."""
        return next((i for i in range(limit) if self.blockers[i]), limit)

    @property
    def first_open(self) -> int:
        """Position of the first incomplete step, or the number of steps."""
        return self.first_open_before(len(self.blockers))

    def reachable(self, i: int) -> bool:
        return i <= self.furthest and self.first_open_before(i) == i

    def locked(self, i: int) -> str:
        """'' when step `i` is reachable, else the reason why not."""
        if self.reachable(i):
            return ""
        first = self.first_open
        return f"Complete step {first + 1} first: {self.blockers[first]}" if first < i else "Use Next to get there"

    def complete(self, i: int) -> bool:
        return i < self.furthest and not self.blockers[i]


def ask_blocker(step: steps.StepDef, context) -> tuple[str, Exception | None]:
    """The blocker text of one step, and the exception when its check failed."""
    try:
        return step.blocker(context), None
    except Exception as ex:
        return f"Internal error: this step could not be checked ({type(ex).__name__}: {ex})", ex


def read(context) -> Status:
    """Cheap enough for every redraw: it asks nothing yet, and the panel needs few blockers (see Blockers)."""
    wizard = settings(context).wizard
    definitions = steps.steps()
    return Status(definitions, steps.index(wizard.step), wizard.furthest, Blockers(definitions, context))
