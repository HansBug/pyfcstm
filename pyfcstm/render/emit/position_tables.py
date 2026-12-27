"""Share compact configuration metadata between restore, snapshots and validation."""

import json
import re

from .layout import replace_one


def narrow(src, machine_layout):
    n = len(machine_layout.states)
    r = len(machine_layout.plan.regions)
    if n + r > 32760:
        return src
    start = src.index(machine_layout.fill("typedef struct @M@ConfigurationStateInfo {"))
    stop = src.index("}", start)
    block = src[start:stop]
    for key, size in [
        ("parent", n),
        ("scope", r),
        ("first_region", r),
        ("region_count", r),
        ("is_leaf", 1),
    ]:
        kind = "signed char" if size <= 127 else "short"
        block = replace_one(block, "int " + key + ";", kind + " " + key + ";")
    src = src[:start] + block + src[stop:]
    for label, size in [
        ("@M@_configuration_region_owners", n),
        ("@P@enclosing_region", r),
        ("@P@scope_parent", n + r),
    ]:
        kind = "signed char" if size <= 127 else "short"
        src = src.replace(
            machine_layout.fill("static const int " + label + "["),
            machine_layout.fill("static const " + kind + " " + label + "["),
        )
    return src


def collect(src, machine_layout):
    # C numbering groups a parent's regions together, before their children.
    # Unused slots remain pending and can never name a nested (non-root) owner.
    indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
    for i, r in enumerate(machine_layout.plan.regions):
        for k in range(1, len(r.path)):
            if indices.get(r.path[:k], -1) >= i:
                return src
    i = src.index(machine_layout.fill("static void @P@collect_branch("))
    j = src.index(machine_layout.fill("static int @P@ctx_to_configuration("), i)
    src = src[:i] + src[j:]
    marker = machine_layout.fill("    @P@collect_branch(c, -1, out);")
    text = """    out->at = (@M@StateId)c->main.frames[c->main.size - 1].state;"""
    if indices:
        text += """
    {
        int r;
        for (r=0; r<@NR@; ++r) {
            int owner = @M@_configuration_region_owners[r];
            int parent = @M@_configuration_states[owner].scope;
            int heading = (int)(parent < 0 ? out->at : out->regions[parent]);
            const @T@RegionStack *slot = &c->regions[r];
            if (heading != owner) continue;
            if (slot->size) out->regions[r] = (@M@StateId)slot->frames[slot->size - 1].state;
            else if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) out->regions[r] = @MM@_REGION_SLOT_DONE;
        }
    }"""
    return replace_one(src, marker, machine_layout.fill(text))


def optimize(src, machine_layout):
    if (
        len(machine_layout.states) + len(machine_layout.plan.regions) > 32760
        or max(machine_layout.plan.region_depth, machine_layout.plan.main_depth) > 64
    ):
        return src
    src = collect(src, machine_layout)
    start = src.index("/* ---- the configuration value of a running machine ---- */")
    end = (
        src.index(
            "\n}",
            src.index(
                machine_layout.fill("static int @P@configuration_to_ctx("), start
            ),
        )
        + 2
    )
    text = src[start:end]
    paths = []
    for s in machine_layout.states:
        if s.regions:
            paths.append((machine_layout.ids[s.path], ".".join(s.path)))
    if not paths:
        k = text.index(machine_layout.fill("static int @P@set_top_modes("))
        j = text.index("\n}", k) + 2
        text = (
            text[:k]
            + machine_layout.fill("""static int @P@set_top_modes(@T@Priv *m, @T@Ctx *c, int stack)
{
    @T@Stack st = @P@stack_of(c, stack);
    (void)m;
    if (*st.size && !@M@_configuration_states[st.frames[*st.size-1].state].is_leaf)
        st.frames[*st.size-1].mode = @MM@_K_INIT_WAIT;
    return 0;
}""")
            + text[j:]
        )
    else:
        for key in ("state", "owner"):
            old = machine_layout.fill("@P@states[" + key + "].")
            new = machine_layout.fill("@M@_configuration_states[" + key + "].")
            text = text.replace(
                old + "kind == 1", "(!" + new + "is_leaf && !" + new + "region_count)"
            )
            text = text.replace(old + "kind == 2", new + "region_count > 0")
            text = text.replace(old + "kind != 2", "!" + new + "region_count")
            text = text.replace(old + "region_count", new + "region_count")
            for idx in ("index", "k"):
                text = text.replace(
                    old + "regions[" + idx + "]",
                    "(" + new + "first_region + " + idx + ")",
                )
        if all(re.fullmatch("[a-zA-Z_0-9.]+", v) for _, v in paths):
            strings = [
                "static const char *@P@owner_name(int state)",
                "{",
                "    switch (state) {",
            ]
            strings += [
                "    case %d: return %s;" % (i, json.dumps(v)) for i, v in paths
            ]
            strings += ['    default: return "";', "    }", "}"]
            for key in ["state", "owner"]:
                text = text.replace(
                    machine_layout.fill("@P@state_paths[" + key + "]"),
                    machine_layout.fill("@P@owner_name(" + key + ")"),
                )
            text = machine_layout.fill("\n".join(strings)) + "\n\n" + text
    src = src[:start] + text + src[end:]
    if paths:
        k = src.index(machine_layout.fill("static void @P@single_position("))
        j = src.index("\n}", k) + 2
        block = src[k:j].replace(
            machine_layout.fill("@P@enclosing_region[state]"),
            machine_layout.fill("@M@_configuration_states[state].scope"),
        )
        block = block.replace(
            machine_layout.fill("@P@regions_info[region].owner"),
            machine_layout.fill("@M@_configuration_region_owners[region]"),
        )
        src = src[:k] + block + src[j:]
    return src
