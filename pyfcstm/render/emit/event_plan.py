"""Choose constant-size membership or an ordered event selector at generation time."""

from pyfcstm.dsl import EXIT_STATE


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
