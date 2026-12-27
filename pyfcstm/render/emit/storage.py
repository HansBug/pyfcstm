"""Compute fixed bound and member selection before either native template emits declarations."""

from dataclasses import dataclass
from typing import Optional, Tuple

from pyfcstm.render.c_kernel import _Field, _layout, _round_up

_FLAGS = (
    "has_last_inputs",
    "started",
    "initialized",
    "delta",
    "error_kind",
    "init_depth",
    "speculation",
    "hooks_live",
    "arena_top",
    "work_size",
    "trail_size",
)
_SEARCH_FLAGS = ("init_depth", "arena_top", "work_size", "trail_size")


@dataclass(frozen=True)
class StoragePlan:
    """Private fields and conservative byte counts for matching header and implementation.

    The ordinary layout leaves the byte counts to the capacity macros in the
    header. Its specialized entry point only clears the slots it can use.
    The compact layout has fixed capacities and no outer search or trail.
    Both layouts are checked against the target compiler's actual structure.
    """

    slots: int
    snapshot: bool = True
    exit_workspace: bool = False
    outer: bool = True
    flags: Tuple[str, ...] = _FLAGS
    ledger: Optional[int] = None
    error_bytes: int = 512
    context_bytes: Optional[int] = None
    private32: Optional[int] = None
    private_bytes: Optional[int] = None


def plan_storage(machine_layout, note, poll, active, words, buffer):
    """Keep the complete search state when a bound cannot be proved."""
    plan = machine_layout.plan
    slots = note.get("slots", 0)
    if not note["compact"]:
        return StoragePlan(slots, ledger=1 if note.get("empty_ledger") else None)
    flags = tuple(key for key in _FLAGS if key not in _SEARCH_FLAGS)
    snapshot = bool(note.get("snapshot"))
    exit_workspace = bool(note.get("exit_workspace"))
    short = note.get("single_scope", False) or not machine_layout.aspects
    scopes = 1 if short else len(plan.states) + len(plan.regions)
    if short and any(
        x in active for x in ("c->before_done[scope]", "c->after_pending[scope]")
    ):
        raise ValueError("indexed aspect access requires a full ledger")
    ctx = _layout(
        [
            _Field(
                "vars",
                plan.variable_struct_size(len(plan.var_names)),
                8 if plan.var_names else 4,
            ),
            _Field("main", plan.main_depth * 4 + 4, 4),
            _Field(
                "regions",
                max(1, len(plan.regions)) * _round_up(plan.region_depth * 4 + 6, 4),
                4,
            ),
            _Field("ended", 1, 1),
            _Field("ledger", 2 * scopes, 1),
        ]
    )
    assert 192 <= buffer <= 512

    def estimate(ptr):
        def values(key, n):
            return _Field(key, max(4, n * 8), 8 if n else 4)

        n = len(machine_layout.model.inputs)
        # Four pointers for provider context, hooks, hook context and active vars.
        pointers = 4
        events = ptr * words * (2 if poll else 1)
        if not poll:
            events += ptr + 8 + (ptr - 4) * 2
        fields = [
            _Field("ctx", ctx, 8),
            _Field("snapshot", ctx if snapshot else 0, 8),
            values("parameters", len(machine_layout.model.parameters)),
            values("inputs", n),
            _Field("read", ptr, ptr),
            _Field("provider", n * ptr if n else 4, ptr if n else 4),
            _Field("pointers", ptr * pointers, ptr),
            _Field("flags", len(flags) * 4, 4),
            _Field("error", buffer, 1),
            _Field(
                "arena",
                plan.variable_struct_size(len(plan.var_names))
                if exit_workspace
                else ctx * slots,
                8,
            ),
            _Field("work", 0 if exit_workspace else 4 * slots, 4),
            _Field("events", events, ptr),
        ]
        if poll:
            fields.extend([_Field("checks", 2 * ptr, ptr), _Field("mounted", 4, 4)])
        return _round_up(_layout(fields), 8)

    return StoragePlan(
        slots=slots,
        snapshot=snapshot,
        exit_workspace=exit_workspace,
        outer=False,
        flags=flags,
        context_bytes=ctx,
        ledger=scopes,
        private32=estimate(4),
        private_bytes=estimate(8),
        error_bytes=buffer,
    )
