"""Scan local event words in region order for quiet flat banks, without a per-instance worklist."""

from collections import Counter
from dataclasses import dataclass
from typing import Tuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _fill, iter_action_items


def ranges(machine_layout):
    if (
        machine_layout.aspects
        or machine_layout.plan.hooks
        or len(machine_layout.root.substates) != 1
    ):
        return
    owner = next(iter(machine_layout.root.substates.values()))
    if len(owner.regions) != len(machine_layout.plan.regions) or owner.transitions_from:
        return
    if any(
        kind not in ("enter", "exit")
        for state, kind, item in iter_action_items(machine_layout.model)
    ):
        return
    used = []
    count = Counter()
    for reg in machine_layout.plan.regions:
        if len(reg.init_transitions) != 1:
            return
        initial = reg.init_transitions[0]
        if (
            initial.guard is not None
            or initial.event is not None
            or initial.to_state is EXIT_STATE
        ):
            return
        if (
            initial.to_state not in reg.substates
            or not reg.substates[initial.to_state].is_stoppable
        ):
            return
        slots = set()
        for state in reg.substates.values():
            if state.is_pseudo:
                if len(state.transitions_from) != 1:
                    return
                edge = state.transitions_from[0]
                if edge.event is not None or edge.to_state is EXIT_STATE:
                    return
                if (
                    edge.to_state not in reg.substates
                    or not reg.substates[edge.to_state].is_stoppable
                ):
                    return
                continue
            if not state.is_stoppable:
                return
            for t in state.transitions_from:
                if t.to_state is EXIT_STATE or t.event is None:
                    return
                slots.add(machine_layout.plan.event_id(t.event))
        used.append(slots)
        count.update(slots)
    private = [sorted(k for k in row if count[k] == 1) for row in used]
    if not private[0] or len(private[0]) > 16:
        return
    width = len(private[0])
    start = private[0][0]
    for i, keys in enumerate(private):
        if keys != list(range(start + i * width, start + (i + 1) * width)):
            return
    common = sorted(k for k, c in count.items() if c >= 2)
    if len(common) > 6:
        return
    return start, width, common


@dataclass(frozen=True)
class RegionScan:
    """One event interval per region, plus any events shared by several regions."""

    first: int
    stride: int
    shared: Tuple[int, ...]
    count: int
    singleton: bool
    guarded: bool
    metered: bool

    def _fill(self, template):
        return _fill(
            template,
            {
                "FIRST": str(self.first),
                "WIDTH": str(self.stride),
                "END": str(self.first + self.count * self.stride),
                "N": str(self.count),
                "SPAN": str(self.count * self.stride),
                "CUT": str(max(7, self.count // 4)),
            },
        )

    def helper(self):
        """Locate the next active word without allocating a per-instance worklist."""
        scan = _WORDS if self.singleton else _WORD
        bit = "word * stride + shift" if self.singleton else "shift"
        return self._fill(_HEAD + scan + _fill(_TAIL, {"BIT": bit}))

    def header(self):
        """Only skip inert regions after a complete first visit and a successful resume."""
        condition = (
            " && ".join("!@P@event_active(fcx, &fcx->ctx, %d)" % k for k in self.shared)
            or "1"
        )
        # The restart latch stays set across a failed transient resumption.
        # Both hot-start entry points clear has_last_inputs.
        ready = (
            "fcx->has_last_inputs && !fcx->ctx.after_pending[0]"
            if self.guarded
            else "!entering && fcx->has_last_inputs"
        )
        if self.metered:
            # Inert slots cost one step as well. Visit them all if the packet
            # might not fit in the step budget. A broadcast disables skipping.
            ready = "fcx->events.count <= %du && " % ((999 - self.count) // 2) + ready
        selector = _SINGLETON if self.singleton else _SPARSE
        return self._fill(
            _fill(_LOOP, {"READY": ready, "SELECT": selector, "CHECK": condition})
        )

    def metadata(self):
        """Describe the intervals actually used by the emitted loop."""
        return dict(first=self.first, stride=self.stride, shared=list(self.shared))


def plan_scan(machine_layout, events, *, guarded=False, metered=False):
    """Prove a stable event-to-region mapping for non-polling event sets."""
    n = len(machine_layout.plan.regions)
    if not 8 <= n <= 990 or events not in ("word", "singleton-or-bitset"):
        return None
    model = ranges(machine_layout)
    if model is None:
        return None
    first, width, common = model
    return RegionScan(
        first,
        width,
        tuple(common),
        n,
        events == "singleton-or-bitset",
        guarded,
        metered,
    )


_HEAD = r"""static PYFCSTM_GENERATED_UNUSED int @P@next_region(const @T@EventSet *ev, int from)
{
    unsigned int first = @FIRST@u + (unsigned int)from * @WIDTH@u;
"""

_WORD = """    unsigned int shift;
    unsigned long mask;
    if (first >= @END@u) return @N@;
    mask = ev->bitset[0] & (~0ul << first);
    if (!mask) return @N@;
"""

_WORDS = """    unsigned int word, shift;
    unsigned long mask;
    const unsigned int stride = @MM@_EVENTSET_WORD_BITS_INTERNAL;
    if (first >= @END@u) return @N@;
    word = first / stride;
    shift = first % stride;
    mask = ev->bitset[word] & (~0ul << shift);
    while (!mask) {
        if (++word > (@END@u - 1u) / stride) return @N@;
        mask = ev->bitset[word];
    }
"""

_TAIL = """#if (defined(__GNUC__) || defined(__clang__)) && !defined(PYFCSTM_PORTABLE_SCAN)
    shift = (unsigned int)__builtin_ctzl(mask);
#else
    for (shift = 0u; (mask & 1ul) == 0ul; mask >>= 1) ++shift;
#endif
    return (int)((@BIT@ - @FIRST@u) / @WIDTH@u);
}

"""


_LOOP = """int stop = @N@;
        int sparse = 0;
        unit = 0;
        if (@READY@) {
@SELECT@        }
        for (; unit < stop; ++unit) {
            if (sparse) {
                unit = @P@next_region(&fcx->events, unit);
                if (unit >= stop) break;
            }"""

_SINGLETON = """            if (fcx->events.count <= 1u) {
                int id = fcx->events.ids[0];
                if (id < 0) stop = 0;
                else if ((unsigned int)(id - @FIRST@) < @SPAN@u) {
                    unit = (id - @FIRST@) / @WIDTH@;
                    stop = unit + 1;
                }
            } else if (fcx->events.count < @CUT@u && @CHECK@) sparse = 1;
"""

_SPARSE = """            if (@CHECK@) sparse = 1;
"""
