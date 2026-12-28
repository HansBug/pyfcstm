"""Select event storage, polling order and priority among enabled candidates."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _fill, iter_action_items


def unique(machine_layout):
    # Called exclusively inside the indexed stable-source case. Each execution
    # runs exactly one of these lists. Reject duplicates within that list.
    for s in machine_layout.states:
        if not s.is_stoppable:
            continue
        ids = [
            machine_layout.plan.event_id(t.event)
            for t in s.transitions_from
            if t.event is not None
        ]
        if len(ids) != len(set(ids)):
            return False
    return bool(machine_layout.plan.events)


def first_event(count):
    """Reduce priority and validation together. Replay invalid packets for the first diagnostic."""
    power = not count & (count - 1)
    combine = "largest |= id;" if power else "if (id > largest) largest = id;"
    return """static int @P@normalize_events(
    @M@ *machine, const @M@EventId *event_ids, size_t event_count, @T@EventSet *out)
{
    size_t i;
    int best = @MM@_EVENT_COUNT;
    if (event_ids == NULL && event_count != 0u) {
        @P@set_error(machine, "event_ids must be NULL when event_count is zero only.");
        return @MM@_FAILURE;
    }
    out->count = event_count;
#if !defined(__OPTIMIZE_SIZE__) && !defined(__ARM_ARCH)
    if (event_count >= 8u) {
        unsigned int largest = 0u;
        int even = best, odd = best;
        size_t limit = event_count - event_count % 2u;
        for (i = 0; i < limit; i += 2u) {
            int a = event_ids[i], b = event_ids[i+1u];
            unsigned int id = (unsigned int)a;
            @CHECK@
            id = (unsigned int)b;
            @CHECK@
            if (a < even) even = a;
            if (b < odd) odd = b;
        }
        best = even < odd ? even : odd;
        if (i < event_count) {
            int value = event_ids[i];
            unsigned int id = (unsigned int)value;
            @CHECK@
            if (value < best) best = value;
        }
        if (largest < (unsigned int)@MM@_EVENT_COUNT) {
            out->ids[0] = best;
            return @MM@_SUCCESS;
        }
    }
#endif
    for (i = 0u; i < event_count; ++i) {
        int id = event_ids[i];
        if (!@P@event_id_is_valid(id)) {
            @P@set_error(machine, "Invalid event id: %d", id);
            return @MM@_FAILURE;
        }
        if (id < best) best = id;
    }
    out->ids[0] = event_count ? best : -1;
    return @MM@_SUCCESS;
}
""".replace("@CHECK@", combine)


def stable_target(owner, t):
    return (
        t.to_state is not EXIT_STATE
        and owner.parent is not None
        and owner.parent.substates[t.to_state].is_stoppable
    )


def ranked_source(layout):
    if layout.plan.regions:
        return None
    rows = [
        (i, s, init, t)
        for i, (s, init, t) in enumerate(layout.ordered)
        if t.event is not None
    ]
    if len(rows) < 4:
        return None
    source = rows[0][1]
    if not source.is_stoppable or len(source.transitions_from) != len(rows):
        return None
    ranks = [-1] * len(layout.plan.events)
    if source.parent is None:
        return None
    for tid, s, initial, t in rows:
        if s is not source or initial or t.guard is not None or not stable_target(s, t):
            return None
        eid = layout.plan.event_id(t.event)
        if ranks[eid] < 0:
            ranks[eid] = tid
    return (layout.ids[source.path], ranks)


NORMALIZE = r"""static int @P@normalize_events(
    @M@ *machine, const @M@EventId *event_ids, size_t event_count, @T@EventSet *out)
{
    size_t i;
    if (event_ids == NULL && event_count != 0u) {
        @P@set_error(machine, "event_ids must be NULL when event_count is zero only.");
        return @MM@_FAILURE;
    }
    @SETUP@
    for (i = 0u; i < event_count; ++i) {
        int id = event_ids[i];
        if (!@P@event_id_is_valid(id)) {
            @P@set_error(machine, "Invalid event id: %d", id);
            return @MM@_FAILURE;
        }
        @ADD@
    }
    @COMPLETE@
    return @MM@_SUCCESS;
}

"""

_MEMBERSHIP = r"""static PYFCSTM_GENERATED_UNUSED int @P@event_active(@T@Priv *p, const @T@Ctx *context, int event_id)
{
    (void)context;
    if (event_id < 0) return 1;
    @TEST@
}"""


def normalize(setup, add, complete):
    """Validate the complete packet even when selection needs only one id."""
    return (
        NORMALIZE.replace("@SETUP@", setup)
        .replace("@ADD@", add)
        .replace("@COMPLETE@", complete)
    )


def tune_events(machine_layout, poll, ranking):
    if poll:
        return "", "poll-ordered"
    n = len(machine_layout.plan.events)
    table = ""
    if n == 0:
        return "", "no-events"
    if ranking:
        base = min(i for i in ranking[1] if i >= 0)
        if all(e == i + base for i, e in enumerate(ranking[1])):
            read = f"id + {base}"
            kind = "rank-linear"
        else:
            table = (
                "static const int @P@priority[] = {"
                + ", ".join(map(str, ranking[1]))
                + "};\n"
            )
            read = "@P@priority[id]"
            kind = "rank-table"
        setup = "int best = -1, selected = -1;"
        add = (
            """{
            int rank = """
            + read
            + """;
            if (rank >= 0 && (best < 0 || rank < best)) { best = rank; selected = id; }
        }"""
        )
        complete = "out->ids[0] = best; out->use_bitset = selected;"
        test = "return p->events.use_bitset == event_id;"
    else:
        if n <= 32:
            setup = "unsigned long bits = 0ul;"
            add = "bits |= 1ul << id;"
            complete = "out->bitset[0] = bits;"
            test = "return !!(p->events.bitset[0] & (1ul << event_id));"
            kind = "word"
        else:
            setup = """out->count = event_count;
    if (event_count <= 1u) {
        int id = event_count ? event_ids[0] : -1;
        if (event_count && !@P@event_id_is_valid(id)) {
            @P@set_error(machine, "Invalid event id: %d", id);
            return @MM@_FAILURE;
        }
        out->ids[0] = id;
        return @MM@_SUCCESS;
    }
    memset(out->bitset, 0, sizeof(out->bitset));"""
            add = "out->bitset[(unsigned)id / @MM@_EVENTSET_WORD_BITS_INTERNAL] |= 1ul << ((unsigned)id % @MM@_EVENTSET_WORD_BITS_INTERNAL);"
            complete = ""
            test = """if (p->events.count <= 1u) return event_id == p->events.ids[0];
    return !!(p->events.bitset[(unsigned)event_id / @MM@_EVENTSET_WORD_BITS_INTERNAL] &
              (1ul << ((unsigned)event_id % @MM@_EVENTSET_WORD_BITS_INTERNAL)));"""
            kind = "singleton-or-bitset"
    code = table + normalize(setup, add, complete) + _MEMBERSHIP.replace("@TEST@", test)
    return machine_layout.fill(code), kind


_ENTER = (
    "if (@P@run_action(m,&m->ctx,@P@states[m->ctx.main.frames[m->ctx.main.size-1].state].enter) != 0) return 0;\n"
    "            "
)
_DURING = "return (@P@run_action(m, &m->ctx, @P@states[m->ctx.main.frames[m->ctx.main.size-1].state].during) == 0);"
_LIVE_CYCLE = """
static int @P@run_cycle(@T@Priv *m)
{
    int result;
    m->hooks_live=1;
    result=@P@dispatch_live(m);
    m->hooks_live=0;
    return result;
}
"""


def dispatch_body(machine_layout, body):
    """Bind the three explicit completion points of an indexed cycle.

    A self-transition re-enters the state. An unmatched stable row runs only
    ``during``. An unresolved hot start in a pseudo-state reports Delta and
    runs neither. When callbacks are observable the wrapper clears the live
    flag even if an action fails.
    """
    stages = {group for _, group, _ in iter_action_items(machine_layout.model)}
    observed = bool(machine_layout.plan.hooks)
    arrive = _ENTER if "enter" in stages else ""
    stay = _DURING if "during" in stages else "return 1;"
    return _fill(
        body,
        {
            "DISPATCH": "dispatch_live" if observed else "run_cycle",
            "ARRIVE": arrive + stay,
            "STAY": stay,
            "WAIT": "m->delta = 1; return 1;",
            "WRAPPER": _LIVE_CYCLE if observed else "",
        },
    )
