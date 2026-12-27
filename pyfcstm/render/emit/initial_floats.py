"""Compact homogeneous float defaults and keep diagnostics in declaration order."""

import re

from .dense import offsets

RESET = re.compile(r"""(?m)^    if \(options != NULL && options->vars_present\.(\w+)\) \{
        scope->\1 = options->vars\.\1;
    \} else \{
        scope->\1 = ([-+]?[0-9]+\.[0-9]+(?:[eE][+-]?[0-9]+)?);
    \}\n""")


def group_entries(text, pattern, emitter, fields):
    blocks = []
    last = -1
    for m in pattern.finditer(text):
        if m[1] not in fields:
            continue
        if m.start() != last:
            blocks.append([])
        blocks[-1].append(m)
        last = m.end()
    count = 0
    for group in reversed(blocks):
        if len(group) < 8:
            continue
        names = [m[1] for m in group]
        if len(set(names)) != len(names):
            continue
        text = (
            text[: group[0].start()] + emitter(group, names) + text[group[-1].end() :]
        )
        count += len(group)
    return text, count


def reset(rows, names):
    values = [r[2] for r in rows]
    same = len(set(values)) == 1
    definition = (
        ""
        if same
        else "        static const double initial[] = {" + ", ".join(values) + "};\n"
    )
    code = (
        "    {\n"
        + offsets(names, "@M@Vars", "at")
        + offsets(names, "@M@VarsPresent", "present")
        + definition
    )
    return (
        code
        + """        typedef char offsets_fit[(sizeof(@M@Vars) < 65536u && sizeof(@M@VarsPresent) < 65536u) ? 1 : -1];
        unsigned i;
        (void)sizeof(offsets_fit);
        for (i = 0; i < sizeof(at)/sizeof(at[0]); ++i) {
            double *dest = (double *)(void *)((unsigned char *)scope + at[i]);
            if (options != NULL && *(const int *)(const void *)((const unsigned char *)&options->vars_present + present[i])) {
                *dest = *(const double *)(const void *)((const unsigned char *)&options->vars + at[i]);
            } else {
                *dest = @VALUE@;
            }
        }
    }
""".replace("@VALUE@", values[0] if same else "initial[i]")
    )
