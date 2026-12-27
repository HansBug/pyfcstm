"""Sparse source-major rank index using runs of consecutive event/edge pairs."""

from pyfcstm.render.c_kernel import iter_action_items

from .bounded import helpers
from .dense import data_column
from .event_plan import NORMALIZE
from .indexed import group_access, require


def lower(machine_layout, first, stable, poll, small):
    events_block = ""
    n = len(machine_layout.plan.events)
    size = sum(map(len, stable.values()))
    require(
        not any(iter_action_items(machine_layout.model))
        and n * len(stable) > max(1024, size * 3),
        "dense priorities",
    )
    require(
        all(
            p.trigger >= 0 and p.guard is None and p.intermediate < 0
            for row in stable.values()
            for p in row
        ),
        "non-event suffix",
    )
    starts = [0]
    keys = []
    runs = []
    paths = []
    for sid in range(len(machine_layout.states)):
        row = stable.get(sid, [])
        ordered = sorted((p.trigger, len(paths) + i) for i, p in enumerate(row))
        require(
            len({a for a, b in ordered}) == len(ordered), "multiple branches per event"
        )
        first_run = len(runs)
        for event, rank in ordered:
            if (
                len(runs) > first_run
                and event == runs[-1][1] + 1
                and rank == runs[-1][2] + event - runs[-1][0]
            ):
                runs[-1][1] = event
            else:
                runs.append([event, event, rank])
        paths.extend(row)
        keys.append(len(paths))
        starts.append(len(runs))
    table, dispatch = group_access(machine_layout, paths, [None] * len(paths))
    if not poll:
        require(n < 65536, "range id overflow")
        setup = """int best = -1;
    const @T@Priv *p = @P@priv(machine);
    int source = p->ctx.main.frames[p->ctx.main.size-1].state;"""
        definitions = (
            """static const unsigned short @P@bounds[] = {"""
            + ", ".join(map(str, starts))
            + """};
static const unsigned short @P@range[][3] = {
"""
            + ",\n".join("    {%d,%d,%d}" % tuple(j) for j in runs)
            + """
};
"""
        )
        add = """{
            int lo = @P@bounds[source], hi = @P@bounds[source+1];
            while (lo < hi) {
                int mid = lo+(hi-lo)/2;
                const unsigned short *r = @P@range[mid];
                if (id < r[0]) hi=mid;
                else if (id > r[1]) lo=mid+1;
                else {
                    int k = r[2] + id - r[0];
                    if (best<0 || k<best) best=k;
                    break;
                }
            }
        }"""
        normal = definitions + NORMALIZE.split(
            "static PYFCSTM_GENERATED_UNUSED int @P@event_active("
        )[0].replace("@SETUP@", setup).replace("@ADD@", add).replace(
            "@COMPLETE@", "out->ids[0] = best;"
        )
        events_block = machine_layout.fill(normal)
        read = "k = m->events.ids[0];\n    if (k<0) return 1;"
    else:
        decl, trigger = data_column([p.trigger for p in paths], "triggers", "k")
        # Each row has distinct events and a poll scans the selected row once.
        read = (
            """static const unsigned short ends[] = {"""
            + ", ".join(map(str, keys))
            + """};
    """
            + decl
            + """
    for (k=ends[top->state-1]; k<ends[top->state]; ++k) {
        if (@P@poll_once(m, &m->ctx, """
            + trigger
            + """)) break;
    }
    if (k==ends[top->state]) return 1;"""
        )
    code = (
        helpers(machine_layout, False, False)
        + """
static int @P@run_cycle(@T@Priv *m)
{
    @M@ *machine = @P@pub(m);
    @M@Vars *scope = &m->ctx.vars;
    @T@Frame *top = &m->ctx.main.frames[m->ctx.main.size-1];
    int k;
    (void)machine; (void)scope;
    if (top->state == @ROOT_ID@) {
        m->started=1;
        m->ctx.main.frames[0].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].mode = @MM@_K_ACTIVE;
        m->ctx.main.frames[1].plain_before_pending=0;
        m->ctx.main.frames[1].state="""
        + str(first)
        + """;
        m->ctx.main.size=2;
        return 1;
    }
    """
        + read
        + "\n    "
        + table
        + "\n    "
        + dispatch
        + """
    return 1;
}
"""
    )
    return (
        events_block,
        machine_layout.fill(code),
        dict(
            slots=0,
            snapshot=False,
            events="poll-once" if poll else "rank-ranges",
            unique_polls=poll,
            features=["sparse_event_rows"],
            ranges=len(runs),
            paths=size + len(stable),
            direct_chars=len(code),
        ),
    )
