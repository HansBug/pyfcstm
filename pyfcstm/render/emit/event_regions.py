"""Scan local event words in region order for quiet flat banks, without a per-instance worklist."""

from collections import Counter

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .layout import replace_one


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


def prefer_scan(machine_layout, poll):
    """Select the factored loop before expanding either transition rows or macros."""
    return (
        not poll
        and 8 <= len(machine_layout.plan.regions) <= 990
        and bool(machine_layout.plan.events)
        and ranges(machine_layout) is not None
    )


NEXT = r"""static PYFCSTM_GENERATED_UNUSED int @P@next_region(const @T@EventSet *ev, int from)
{
    unsigned int first = @FIRST@u + (unsigned int)from * @WIDTH@u;
    unsigned int word, shift;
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
#if (defined(__GNUC__) || defined(__clang__)) && !defined(PYFCSTM_PORTABLE_SCAN)
    shift = (unsigned int)__builtin_ctzl(mask);
#else
    for (shift = 0u; (mask & 1ul) == 0ul; mask >>= 1) ++shift;
#endif
    return (int)((word * stride + shift - @FIRST@u) / @WIDTH@u);
}

"""


def accelerate(code, machine_layout, poll, meta):
    n = len(machine_layout.plan.regions)
    feature = meta.get("features", [])
    if not (
        8 <= n <= 990
        and meta.get("factored") == n
        and (not meta.get("snapshot") or meta.get("guard_restart"))
    ):
        return code
    guarded = feature in (["bounded_branch_rows"], ["bounded_branch_macros"])
    if not guarded and feature not in (
        ["ordered_units", "immediate_commit"],
        ["specialized_transition_rows"],
    ):
        return code
    if poll or meta.get("events") not in ("word", "singleton-or-bitset"):
        return code
    model = ranges(machine_layout)
    if model is None:
        return code
    first, width, common = model
    original = f"for (unit = 0; unit < {n}; ++unit) {{"
    if (
        code.count(original) != 1
        or code.count("slot = &fcx->ctx.regions[(0 + ((int)unit) * (1))];") != 1
    ):
        return code
    # Layout conversion clears has_last_inputs on both hot start entry points. Thus
    # even partial, Done and Waiting starts always get a complete first visit.
    condition = (
        " && ".join("!@P@event_active(fcx, &fcx->ctx, %d)" % k for k in common) or "1"
    )
    gate = """int stop = @N@;
        int sparse = 0;
        unit = 0;
        if (!entering && fcx->has_last_inputs) {
"""
    if meta["events"] == "singleton-or-bitset":
        gate += """            if (fcx->events.count <= 1u) {
                int id = fcx->events.ids[0];
                if (id < 0) stop = 0;
                else if ((unsigned int)(id - @FIRST@) < @SPAN@u) {
                    unit = (id - @FIRST@) / @WIDTH@;
                    stop = unit + 1;
                }
            } else if (fcx->events.count < @CUT@u && @CHECK@) sparse = 1;
"""
    else:
        gate += """            if (@CHECK@) sparse = 1;
"""
    gate += """        }
        for (; unit < stop; ++unit) {
            if (sparse) {
                unit = @P@next_region(&fcx->events, unit);
                if (unit >= stop) break;
            }"""

    def fill(text):
        for k, v in dict(
            FIRST=first,
            WIDTH=width,
            END=first + n * width,
            N=n,
            CHECK=condition,
            SPAN=n * width,
            CUT=max(7, n // 4),
        ).items():
            text = text.replace("@" + k + "@", str(v))
        return machine_layout.fill(text)

    if guarded:
        # A hot start into an inner node can fail to commit for arbitrarily many
        # cycles. The restart latch, unlike has_last_inputs, stays set on delta.
        if (
            not meta.get("guard_restart")
            or meta.get("guard_entry")
            or meta.get("ordered_join")
        ):
            return code
        gate = gate.replace(
            "!entering && fcx->has_last_inputs",
            "fcx->has_last_inputs && !fcx->ctx.after_pending[0]",
        )
    if meta.get("runtime_steps"):
        # Omitted inert slots would still charge one step in the interpreter.
        # Skip slots only when the entire packet provably fits. Shared events
        # disable the sparse and singleton filters in the existing gate.
        gate = gate.replace(
            "fcx->has_last_inputs &&",
            "fcx->events.count <= %du && fcx->has_last_inputs &&" % ((999 - n) // 2),
        )
    # A non-uniform branch must never be skipped. Only a single unconditional
    # factored loop can be selected during planning.
    if "defined(PYFCSTM_UNIFORM_REGIONS)" in code:
        return code
    meta.update(region_scan=dict(first=first, stride=width, shared=common))
    # The output buffer pass needs every context reference in the body to
    # refer to the destination. Scalar event membership has no context reads.
    helper = NEXT
    if meta["events"] == "word":
        helper = (
            NEXT[: NEXT.index("    unsigned int word, shift;")]
            + """    unsigned int shift;
    unsigned long mask;
    if (first >= @END@u) return @N@;
    mask = ev->bitset[0] & (~0ul << first);
    if (!mask) return @N@;
"""
            + NEXT[NEXT.index("#if (defined") :].replace(
                "word * stride + shift", "shift"
            )
        )
    return fill(helper) + replace_one(code, original, fill(gate))
