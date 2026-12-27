"""Only permit a poll in live context, with no skipped constant guards."""

from pyfcstm.model import Boolean

from .indexed import require


def accept(machine_layout, poll):
    if not (poll and machine_layout.plan.events):
        return
    require((not machine_layout.plan.hooks), "observable parallel probes")
    for s, initial, t in machine_layout.ordered:
        if t.event is None:
            continue
        require(
            not initial and s.is_stoppable and not isinstance(t.guard, Boolean),
            "poll below trial or dropped guard",
        )
    # Other preconditions guarantee infallible unconditional local starts,
    # no nested regions and no observable parent completion candidates.
