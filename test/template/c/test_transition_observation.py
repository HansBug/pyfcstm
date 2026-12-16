"""Exercise the optional C observer with a real two-pass generated machine."""

import os
import shutil
import subprocess

import pytest

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.simulate.compiled._render import render_model


@pytest.mark.unittest
@pytest.mark.native_toolchain
def test_only_committed_transitions_are_visible(tmp_path):
    model = parse_dsl_node_to_state_machine(parse_with_grammar_entry("""
        input int allow;
        def int x = 0;
        state Root {
            event Go;
            region First {
                [*] -> A;
                state A { enter abstract Start; }
                state B;
                A -> B : /Go effect { x = 8 / allow; };
            }
            region Second {
                [*] -> C : if [allow != 0];
                state C;
                state D;
                C -> D : /Go;
            }
        }
    """, "state_machine_dsl"))
    render_model(model, tmp_path)
    (tmp_path / "check.c").write_text(r"""
#include "model_api.h"
#include <assert.h>
int main(void) {
    const FCModel *api = pyfcstm_model_api();
    FCState *s = api->create();
    FCValue values[1] = {{0}}, row[1] = {{0}};
    uint8_t mask[1] = {0};
    FCStart options = {NULL, values, NULL, mask, NULL};
    const FCTaken *taken;
    int32_t go = 0;
    assert(s && api->start(s, &options) > 0);
    assert(!*s->started && !*s->ended && !*s->has_inputs);
    assert(api->advance(s, NULL, 0, row, FC_OBSERVE) > 0);
    assert(*s->delta && s->count == 1);
    assert(!api->observations(s, &taken));
    row[0].i = 1;
    assert(api->advance(s, NULL, 0, row, FC_OBSERVE) > 0);
    assert(!*s->delta && api->observations(s, &taken) == 2);
    assert(*s->started && !*s->ended && *s->has_inputs);
    assert(taken[0].event == -1 && taken[1].event == -1);
    row[0].i = 0;
    assert(api->advance(s, &go, 1, row, FC_OBSERVE) == 0);
    assert(s->count == 2 && !api->observations(s, &taken));
    {
        int32_t code;
        assert(api->error(s, &code) && code == FC_DIVISION_BY_ZERO);
    }
    row[0].i = 2;
    assert(api->advance(s, &go, 1, row, FC_OBSERVE) > 0);
    assert(api->observations(s, &taken) == 2);
    assert(taken[0].event == go && taken[1].event == go);
    assert(taken[0].transition != taken[1].transition);
    api->restore(s);
    assert(*s->started && !*s->delta && !*s->ended && *s->has_inputs);
    assert(s->count == 2 && !api->observations(s, &taken));
    assert(api->advance(s, &go, 1, row, 0) > 0);
    assert(!api->observations(s, &taken));
    api->destroy(s);
    return 0;
}
""", encoding="utf-8")
    binary = tmp_path / ("check.exe" if os.name == "nt" else "check")
    if os.name == "nt" and shutil.which("cl"):
        command = ["cl", "/nologo", "/std:c11", "model.c", "check.c", "/Fe:check.exe"]
    else:
        command = ["cc", "-std=c99", "model.c", "check.c", "-lm", "-o", str(binary)]
    subprocess.run(command, cwd=str(tmp_path), check=True)
    subprocess.run([str(binary)], cwd=str(tmp_path), check=True)
