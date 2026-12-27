"""Reduce redundant comparison and scope scans in the existing checked interpreter."""

from .layout import replace_one


def ledgers(text, machine_layout):
    # Only enclosing scopes can ever have a pending flag. Keep the reference
    # order and include empty actions as they still participate in trail equality.
    paths = [s.path for s in machine_layout.states] + [
        r.path for r in machine_layout.plan.regions
    ]
    parents = {p[:-1] for p in paths}
    order = sorted(
        (i for i, p in enumerate(paths) if p in parents),
        key=lambda i: (-len(paths[i]), paths[i]),
    )
    regions = {s.path: i for i, s in enumerate(machine_layout.plan.regions)}
    sections = [[] for _ in regions]
    for i in order:
        p = paths[i]
        for length in range(1, len(p) + 1):
            key = p[:length]
            if key in regions:
                sections[regions[key]].append(i)
    offsets = []
    flat = []
    for section in sections:
        offsets.append(len(flat))
        flat += section
    offsets.append(len(flat))
    if len(flat) > 32000 or len(paths) > 32760:
        return text
    begin = text.index(machine_layout.fill("static int @P@under_scope("))
    end = text.index("/* ---- structural steps", begin)
    code = """static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    static const unsigned short boundaries[] = {%s};
    static const unsigned short local[] = {%s};
    static const unsigned short global_order[] = {%s};
    int section = prefix_scope - @NS@;
    int k = prefix_scope < 0 ? 0 : boundaries[section];
    int stop = prefix_scope < 0 ? %d : boundaries[section+1];
    const unsigned short *order = prefix_scope < 0 ? global_order : local;
    for (; k < stop; ++k) {
        int scope = order[k];
        if (c->after_pending[scope]) {
            c->after_pending[scope] = 0;
            if (@P@run_action(m,c,@P@aspect_after[scope]) != 0) return -1;
        }
    }
    return 0;
}

""" % (
        ",".join(map(str, offsets)),
        ",".join(map(str, flat)),
        ",".join(map(str, order)),
        len(order),
    )
    return text[:begin] + machine_layout.fill(code) + text[end:]


def adapt(code, machine_layout, note):
    if not machine_layout.plan.regions:
        return code
    if machine_layout.aspects:
        changed = ledgers(code, machine_layout)
        if changed != code:
            note["features"].append("indexed_pending_scopes")
        code = changed
    # A run starts with no stack seen. A stack greater than every previous
    # stack cannot match old entries. Re-entry in any other order keeps a
    # full search. Budget accounting and the nested run lifetimes are unchanged.
    note["track_region_stack"] = True
    assert code.count("run.steps = 0;") == 2
    code = code.replace(
        "run.steps = 0;",
        "run.steps = 0; run.recent = run.highest = -2; run.begin = run.base;",
    )
    start = code.index(machine_layout.fill("static int @P@run_seen("))
    end = code.index(machine_layout.fill("static int @P@attempt_init("), start)
    part = (
        code[start:end]
        .replace(
            "    int hashed = ",
            """    if (stack != run->recent) {
        run->begin = stack > run->highest ? m->arena_top : run->base;
        if (stack > run->highest) run->highest = stack;
        run->recent = stack;
    }
    int hashed = """,
        )
        .replace("m->arena_top - run->base", "m->arena_top - run->begin")
        .replace("j = run->base;", "j = run->begin;")
    )
    note["features"].append("monotonic_stack_filter")
    if all(
        not any(
            s.regions and s.path[: len(r.path)] == r.path for s in machine_layout.states
        )
        for r in machine_layout.plan.regions
    ):
        # run_seen only compares the variables and the referenced stack. A
        # regional frame here can never hold child regions. Main and DFS
        # arena allocations still copy full state. Logical slot count is fixed.
        part = replace_one(
            part,
            machine_layout.fill("    k = @P@arena_alloc(m, c, stack);"),
            machine_layout.fill("""    if (stack >= 0 && m->arena_top < @MM@_ARENA_CAPACITY) {
        @T@Node *seen;
        k = m->arena_top++;
        seen = &m->arena[k];
        seen->stack = (short)stack;
        seen->ctx.vars = c->vars;
        seen->ctx.regions[stack] = c->regions[stack];
        seen->hashed = 0;
    } else {
        k = @P@arena_alloc(m, c, stack);
    }"""),
        )
        note["features"].append("regional_run_signature")
    return code[:start] + part + code[end:]
