"""Exercise the optional C observer with a real two-pass generated machine."""

import subprocess
from tempfile import TemporaryDirectory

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
#undef NDEBUG
#include <assert.h>
int main(void) {
    const FCModel *api = pyfcstm_model_api();
    FCState *s = api->create();
    FCValue values[1] = {{0}}, row[1] = {{0}};
    uint8_t mask[1] = {0};
    FCStart options = {NULL, values, NULL, mask, NULL};
    int32_t go = 0;
    assert(s && api->start(s, &options) > 0);
    assert(!*s->started && !*s->ended && !*s->has_inputs);
    assert(api->advance(s, NULL, 0, row, FC_OBSERVE) > 0);
    assert(*s->delta && s->count == 1);
    assert(!s->journal.size);
    row[0].i = 1;
    assert(api->advance(s, NULL, 0, row, FC_OBSERVE) > 0);
    assert(!*s->delta && s->journal.size == 2);
    assert(*s->started && !*s->ended && *s->has_inputs);
    assert(s->journal.items[0].event == -1 && s->journal.items[1].event == -1);
    row[0].i = 0;
    assert(api->advance(s, &go, 1, row, FC_OBSERVE) == 0);
    assert(s->count == 2 && !s->journal.size);
    {
        int32_t code;
        assert(api->error(s, &code) && code == FC_DIVISION_BY_ZERO);
    }
    row[0].i = 2;
    assert(api->advance(s, &go, 1, row, FC_OBSERVE) > 0);
    assert(s->journal.size == 2);
    assert(s->journal.items[0].event == go && s->journal.items[1].event == go);
    assert(s->journal.items[0].transition != s->journal.items[1].transition);
    api->restore(s);
    assert(*s->started && !*s->delta && !*s->ended && *s->has_inputs);
    assert(s->count == 2 && !s->journal.size);
    assert(api->advance(s, &go, 1, row, 0) > 0);
    assert(!s->journal.size);
    api->destroy(s);
    return 0;
}
""", encoding="utf-8")
    (tmp_path / "CMakeLists.txt").write_text("""
cmake_minimum_required(VERSION 3.15)
project(TransitionObservation LANGUAGES C)
add_executable(observer model.c check.c)
set_property(TARGET observer PROPERTY C_STANDARD 11)
if(NOT WIN32)
    target_link_libraries(observer PRIVATE m)
endif()
enable_testing()
add_test(NAME transitions COMMAND observer)
""", encoding="utf-8")
    with TemporaryDirectory() as build:
        subprocess.run(["cmake", "-S", str(tmp_path), "-B", build, "-DCMAKE_BUILD_TYPE=Release"], check=True)
        subprocess.run(["cmake", "--build", build, "--config", "Release"], check=True)
        subprocess.run(["ctest", "-C", "Release", "--output-on-failure"], cwd=build, check=True)
