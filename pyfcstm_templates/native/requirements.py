"""Immutable constraints passed from native selection to storage and output."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .columns.bank_steps import BankSteps


@dataclass(frozen=True)
class RegionWalk:
    """A fixed group, one of several controllers, or nested ordered owners."""

    root: int
    states: int
    regions: int
    owner: Optional[int] = None
    done: bool = False
    guarded: bool = False
    gates: bool = False
    tree: bool = False
    order: tuple = ()
    last: tuple = ()
    composite: bool = False
    trial: bool = False

    @classmethod
    def of(cls, layout, **options):
        return cls(
            layout.ids[layout.root.path],
            len(layout.states),
            len(layout.plan.regions),
            **options,
        )


@dataclass(frozen=True)
class LocalCommit:
    """The check preceding a local pass and the predicate for restored branches."""

    test: str
    checked_resume: bool = False


@dataclass(frozen=True)
class Requirements:
    """Workspace and dispatch constraints proved by one native emitter.

    Each bounded emitter declares its scratch space. Full search keeps the
    ordinary capacity macros. Table and callback choices must be made before
    either translation unit is emitted.
    """

    slots: int = 0
    snapshot: bool = False
    exit_workspace: bool = False
    single_scope: bool = False
    guard_restart: bool = False
    track_region_stack: bool = False
    preflight: bool = False
    transition_rows: bool = False
    share_actions: bool = False
    event_mode: str = ""
    event_words: int = 0
    unique_polls: bool = False
    poll_probe: str = ""
    runtime_steps: bool = False
    bank: Optional["BankSteps"] = None
    group: Optional[RegionWalk] = None
    commit: Optional[LocalCommit] = None
