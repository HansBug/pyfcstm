"""
A legal model must always export PlantUML that PlantUML can draw.

The tests check the text written by ``StateMachine.to_plantuml`` against the line
grammar in :mod:`test.testings.plantuml_grammar`: every alias is declared once,
every reference is declared, every block closes, the document is ASCII, and text
from the model appears only as escaped display text.
"""

import glob
import os
import re
import warnings

import pytest

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.model.plantuml import PlantUMLOptions, plantuml_alias
from pyfcstm.utils.validate import ModelValidationError
from test.testings.plantuml_grammar import check_plantuml_document

_TEST_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _model(source):
    return parse_dsl_node_to_state_machine(parse_with_grammar_entry(source, "state_machine_dsl"))


def _decode(text):
    return re.sub(r"<U\+([0-9A-F]+)>", lambda match: chr(int(match.group(1), 16)), text)


def _corpus():
    files = sorted(
        glob.glob(os.path.join(_TEST_DIR, "testfile", "**", "*.fcstm"), recursive=True)
        + glob.glob(os.path.join(_TEST_DIR, "fixtures", "**", "*.fcstm"), recursive=True)
    )
    models = []
    for path in files:
        with open(path, encoding="utf-8") as stream:
            source = stream.read()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                models.append((os.path.relpath(path, _TEST_DIR), _model(source)))
        except ModelValidationError:
            # Negative fixtures and fixtures that need their import modules
            # are not standalone legal models.
            continue
    return models


_CORPUS = _corpus()

_OPTION_SETS = {
    "minimal": "minimal",
    "normal": "normal",
    "full": "full",
    "inline": PlantUMLOptions(detail_level="full", transition_effect_mode="inline"),
    "depth1": PlantUMLOptions(detail_level="full", max_depth=1),
    "depth2": PlantUMLOptions(detail_level="full", max_depth=2),
    "events": PlantUMLOptions(detail_level="full", event_visualization_mode="both"),
    "names": PlantUMLOptions(
        detail_level="full",
        variable_display_mode="note",
        state_name_format=("extra_name", "name", "path"),
        event_name_format=("extra_name", "relpath"),
    ),
}

_RISKY = (
    'say \\"hi\\" a\\\\b \'q\' **b** //i// --s-- ~~w~~ __u__ <b>t</b> &#34; <U+0041> %date() $x !x @enduml '
    "| ; : # [*] -> end note endlegend \\x01 \\u2028 \\ud800 tab\\there"
)


@pytest.mark.unittest
def test_the_corpus_is_not_empty():
    assert len(_CORPUS) > 300


@pytest.mark.unittest
@pytest.mark.parametrize("name", sorted(_OPTION_SETS))
def test_every_corpus_model_exports_inside_the_grammar(name):
    bad = {}
    for path, machine in _CORPUS:
        problems = check_plantuml_document(machine.to_plantuml(_OPTION_SETS[name]))
        if problems:
            bad[path] = problems[:2]
    assert not bad


@pytest.mark.unittest
def test_the_checker_rejects_what_it_is_meant_to_reject():
    good = _model("state R { [*] -> A; state A; }").to_plantuml("full")
    assert check_plantuml_document(good) == []
    assert check_plantuml_document(good.replace("state R", "state R", 1) + "\n中")
    assert check_plantuml_document(good.replace('"A"', '"A\\"B"'))
    assert check_plantuml_document(good.replace("as s_0_r_0_a", "as s_0_r", 1))
    assert check_plantuml_document(good.replace("[*] --> s_0_r_0_a", "[*] --> s_0_r_0_zz", 1))
    assert check_plantuml_document(good.replace("@enduml", "note as n_0_x\n<U+0061>"))
    assert check_plantuml_document(good.replace("@enduml", "note as n_0_x\nend note\nend note"))
    assert check_plantuml_document(good.replace("@enduml", "legend top left\nraw\nendlegend"))
    assert check_plantuml_document(good.replace("@enduml", "legend top left"))
    assert check_plantuml_document(good.replace("@enduml", "note on link\nraw text\nend note"))


@pytest.mark.unittest
class TestDisplayText:
    def test_quotes_and_backslashes_in_a_name_are_written_as_code_points(self):
        machine = _model(
            'state Root { [*] -> A; state A named "say \\"hi\\" a\\\\b"; }'
        )
        text = machine.to_plantuml("full")
        assert check_plantuml_document(text) == []
        assert 'state "say <U+0022>hi<U+0022> a<U+005C>b" as s_0_root_0_a' in text
        assert '\\"' not in text

    def test_every_risky_character_in_every_text_position_stays_inside_the_grammar(self):
        machine = _model(
            """
            def int x = 0;
            state Root named "%(r)s" {
                event Go named "%(r)s";
                event Stop named "line1\\nline2";
                [*] -> A;
                state A named "%(r)s" {
                    enter abstract Init;
                    during before { x = x ** 2 + x ** 3; }
                    [*] -> A1;
                    state A1 named "%(r)s";
                }
                state B named "";
                A -> B :: Go effect { x = 1; }
                A -> B :: Stop;
                B -> A : if [x ** 2 > 4] effect { if [x > 0] { x = 1; } else { x = 2; } }
            }
            """ % {"r": _RISKY}
        )
        for name, options in _OPTION_SETS.items():
            assert check_plantuml_document(machine.to_plantuml(options)) == [], name

    def test_a_directive_in_a_name_cannot_close_a_note(self):
        machine = _model(
            """
            def int x = 0;
            state Root {
                event Go named "end note";
                [*] -> A;
                state A named "@enduml";
                state B;
                A -> B :: Go effect { x = 1; }
            }
            """
        )
        text = machine.to_plantuml(PlantUMLOptions(detail_level="full", event_visualization_mode="both"))
        assert check_plantuml_document(text) == []
        assert "<U+0040>enduml" in text

    def test_a_line_break_in_a_name_becomes_the_escape_and_not_a_new_line(self):
        machine = _model(
            'state Root { event Go named "line1\\nline2"; [*] -> A; state A; state B; A -> B : /Go; }'
        )
        text = machine.to_plantuml("normal")
        assert check_plantuml_document(text) == []
        assert "line1\\nline2 <U+0028>" in text

    def test_text_that_cannot_be_encoded_in_utf8_is_still_exported(self):
        machine = _model('state Root { [*] -> A; state A named "a\\ud800b\\x00c"; }')
        text = machine.to_plantuml("full")
        assert check_plantuml_document(text) == []
        text.encode("utf-8")
        assert "a<U+005C>ud800b<U+005C>x00c" in text

    def test_a_name_that_turns_empty_still_declares_a_state(self):
        machine = _model('state Root { [*] -> A; state A named ""; }')
        options = PlantUMLOptions(detail_level="full", state_name_format=("extra_name",), collapsed_state_marker="")
        assert check_plantuml_document(machine.to_plantuml(options)) == []
        deep = _model("state Root { [*] -> A; state A { [*] -> B; state B; } }")
        text = deep.to_plantuml(PlantUMLOptions(max_depth=1, collapsed_state_marker=""))
        assert check_plantuml_document(text) == []
        assert 'state " " as c_0_root_0_a' in text


@pytest.mark.unittest
class TestAliases:
    def test_two_regions_that_differ_only_in_case_get_two_aliases(self):
        machine = _model(
            "state P { region Alpha { [*] -> X; state X; } region alpha { [*] -> X; state X; } }"
        )
        text = machine.to_plantuml("full")
        assert check_plantuml_document(text) == []
        for name in ("Alpha", "alpha"):
            assert "note as %s" % plantuml_alias("n", ["P", name]) in text
            assert 'as %s' % plantuml_alias("s", ["P", name, "X"]) in text

    def test_states_whose_lower_cased_names_coincide_stay_apart(self):
        machine = _model(
            """
            state Root {
                [*] -> FooBar;
                state FooBar;
                state foo_bar;
                state a_ { [*] -> b; state b; }
                state a { [*] -> _b; state _b; }
                state Alpha;
                state alpha;
            }
            """
        )
        for name, options in _OPTION_SETS.items():
            assert check_plantuml_document(machine.to_plantuml(options)) == [], name

    def test_a_state_named_like_a_collapsed_marker_keeps_its_own_alias(self):
        machine = _model(
            """
            state Root {
                [*] -> Outer;
                state Outer { [*] -> _collapsed_; state _collapsed_; state x { [*] -> y; state y; } }
            }
            """
        )
        text = machine.to_plantuml(PlantUMLOptions(max_depth=1))
        assert check_plantuml_document(text) == []
        text = machine.to_plantuml(PlantUMLOptions(max_depth=2))
        assert check_plantuml_document(text) == []
        assert 'as %s' % plantuml_alias("s", ["Root", "Outer", "_collapsed_"]) in text
        assert 'as %s' % plantuml_alias("c", ["Root", "Outer", "x"]) in text

    def test_one_state_exported_alone_uses_the_alias_it_has_in_the_machine(self):
        machine = _model("state Root { [*] -> A; state A { [*] -> B; state B; } }")
        state = machine.root_state.substates["A"]
        assert 'as %s' % plantuml_alias("s", ["Root", "A", "B"]) in state.to_plantuml("normal")
        assert 'as %s' % plantuml_alias("s", ["Root", "A", "B"]) in machine.to_plantuml("normal")


@pytest.mark.unittest
class TestCollapse:
    _SOURCE = """
        state Root {
            [*] -> Outer;
            state Outer {
                [*] -> Inner;
                state Inner { [*] -> Leaf; state Leaf; }
            }
        }
    """

    def test_a_collapsed_state_draws_no_transition_into_a_hidden_child(self):
        text = _model(self._SOURCE).to_plantuml(PlantUMLOptions(max_depth=1))
        assert check_plantuml_document(text) == []
        assert plantuml_alias("s", ["Root", "Outer", "Inner"]) not in text
        assert "[*] --> %s" % plantuml_alias("s", ["Root", "Outer"]) in text

    def test_a_collapsed_state_inside_an_expanded_one_still_draws_what_the_expanded_one_owns(self):
        text = _model(self._SOURCE).to_plantuml(PlantUMLOptions(max_depth=2))
        assert check_plantuml_document(text) == []
        assert "[*] --> %s" % plantuml_alias("s", ["Root", "Outer", "Inner"]) in text
        assert plantuml_alias("s", ["Root", "Outer", "Inner", "Leaf"]) not in text

    def test_a_collapsed_region_draws_no_transition(self):
        machine = _model(
            "state P { region A { [*] -> X; state X { [*] -> Y; state Y; } X -> X; } region B { [*] -> Z; state Z; } }"
        )
        for depth in (0, 1, 2, 3):
            assert check_plantuml_document(machine.to_plantuml(PlantUMLOptions(max_depth=depth))) == [], depth


@pytest.mark.unittest
class TestTransitionEffects:
    _SOURCE = """
        def int x = 0;
        state Root {
            [*] -> A;
            state A;
            state B;
            A -> B effect {
                if [x > 0] {
                    x = 1;
                    if [x > 2] { x = 3; }
                } else {
                    x = 2;
                }
            }
        }
    """

    def test_a_nested_block_in_a_note_keeps_its_indentation(self):
        text = _model(self._SOURCE).to_plantuml(PlantUMLOptions(detail_level="full", transition_effect_mode="note"))
        assert check_plantuml_document(text) == []
        lines = text.splitlines()
        start = lines.index("    note on link")
        end = lines.index("    end note", start)
        body = [line[4:] for line in lines[start + 1:end]]
        assert body[0] == "effect {"
        assert body[-1] == "}"
        for line in body[1:-1]:
            assert line.startswith("    "), line
        decoded = [_decode(line) for line in body]
        assert decoded == [
            "effect {",
            "    if [x > 0] {",
            "        x = 1;",
            "        if [x > 2] {",
            "            x = 3;",
            "        }",
            "    } else {",
            "        x = 2;",
            "    }",
            "}",
        ]

    def test_an_inline_effect_is_one_line_with_a_label_separator(self):
        text = _model(self._SOURCE).to_plantuml(PlantUMLOptions(detail_level="full", transition_effect_mode="inline"))
        assert check_plantuml_document(text) == []
        transition = [line for line in text.splitlines() if line.strip().startswith(plantuml_alias("s", ["Root", "A"]) + " -->")]
        assert len(transition) == 1
        assert " : <U+002F> if <U+005B>x <U+003E> 0<U+005D> <U+007B> x <U+003D> 1<U+003B>" in transition[0]

    def test_several_effects_are_joined_without_doubled_semicolons(self):
        machine = _model(
            "def int x = 0; def int y = 0; state Root { [*] -> A; state A; state B; A -> B effect { x = 1; y = 2; } }"
        )
        text = machine.to_plantuml(PlantUMLOptions(detail_level="full", transition_effect_mode="inline"))
        assert check_plantuml_document(text) == []
        assert "<U+003B><U+003B>" not in text
        assert "x <U+003D> 1<U+003B> y <U+003D> 2<U+003B>" in text

    def test_an_inline_effect_after_an_event_keeps_the_event_in_the_label(self):
        machine = _model(
            "def int x = 0; state Root { event Go; [*] -> A; state A; state B; A -> B : /Go effect { x = 1; } }"
        )
        options = PlantUMLOptions(
            detail_level="full", transition_effect_mode="inline", event_name_format=("name",)
        )
        text = machine.to_plantuml(options)
        assert check_plantuml_document(text) == []
        assert " : Go / x = 1;" in _decode(text)


_HISTORY = """
    state R {
        state Outer {
            state O {
                state A;
                state B;
                [*] -> A;
                [H*] -> A;
                A -> B :: Next;
            }
            state Side;
            [*] -> O.[H*];
            !O -> Side :: Leave;
            Side -> O.[H*] :: Back;
        }
        state Away;
        [*] -> Outer;
        !Outer -> Away :: Out;
        !Away -> Outer :: In;
    }
"""


@pytest.mark.unittest
class TestHistory:
    def test_history_is_a_declared_node_that_every_entering_arrow_points_at(self):
        text = _model(_HISTORY).to_plantuml("full")
        assert check_plantuml_document(text) == []
        node = plantuml_alias("d", ["R", "Outer", "O"])
        assert 'state "H<U+002A>" as %s <<history*>>' % node in text
        assert "[*] --> %s" % node in text
        assert "%s --> %s" % (plantuml_alias("s", ["R", "Outer", "Side"]), node) in text
        assert "%s --> %s" % (node, plantuml_alias("s", ["R", "Outer", "O", "A"])) in text

    def test_a_shallow_history_is_drawn_the_same_way(self):
        machine = _model(
            """
            state Root {
                [*] -> P;
                state P { [H] -> A; [*] -> A; state A; state B; A -> B :: Next; }
                state Q;
                Q -> P.[H] :: Back;
                P -> Q :: Away;
            }
            """
        )
        text = machine.to_plantuml("full")
        assert check_plantuml_document(text) == []
        node = plantuml_alias("h", ["Root", "P"])
        assert 'state "H" as %s <<history>>' % node in text
        assert "%s --> %s" % (plantuml_alias("s", ["Root", "Q"]), node) in text
        assert "%s --> %s" % (node, plantuml_alias("s", ["Root", "P", "A"])) in text

    def test_a_collapsed_owner_keeps_the_node_its_neighbours_point_at(self):
        for depth in (1, 2, 3):
            text = _model(_HISTORY).to_plantuml(PlantUMLOptions(detail_level="full", max_depth=depth))
            assert check_plantuml_document(text) == [], depth
        text = _model(_HISTORY).to_plantuml(PlantUMLOptions(detail_level="full", max_depth=2))
        node = plantuml_alias("d", ["R", "Outer", "O"])
        assert "as %s <<history*>>" % node in text
        assert "%s --> %s" % (node, plantuml_alias("s", ["R", "Outer", "O", "A"])) not in text

    def test_a_deep_default_that_is_still_drawn_gets_its_arrow(self):
        text = _model(_HISTORY).to_plantuml(PlantUMLOptions(detail_level="full", max_depth=3))
        node = plantuml_alias("d", ["R", "Outer", "O"])
        assert "%s --> %s" % (node, plantuml_alias("s", ["R", "Outer", "O", "A"])) in text

    def test_history_inside_a_region_is_drawn(self):
        machine = _model(
            """
            state Root {
                event Out;
                event Back;
                [*] -> P;
                state P {
                    region A {
                        [*] -> K;
                        state K { [H] -> K1; [*] -> K1; state K1; state K2; K1 -> K2; }
                        state Idle;
                        !K -> Idle : /Out;
                        Idle -> K.[H] : /Back;
                    }
                    region B { [*] -> B1; state B1; }
                }
            }
            """
        )
        for name, options in _OPTION_SETS.items():
            assert check_plantuml_document(machine.to_plantuml(options)) == [], name

    def test_an_entered_history_of_a_deep_default_is_never_drawn_twice(self):
        text = _model(_HISTORY).to_plantuml("full")
        node = plantuml_alias("d", ["R", "Outer", "O"])
        assert len(re.findall(r"as %s\b" % node, text)) == 1


@pytest.mark.unittest
class TestEventLegendAndColors:
    _SOURCE = """
        state Root {
            event Go named "go & <b>stop</b>";
            [*] -> A;
            state A;
            state B;
            A -> B : /Go;
            B -> A : /Go;
        }
    """

    def test_the_event_legend_and_colored_arrows_stay_inside_the_grammar(self):
        for mode in ("color", "legend", "both"):
            options = PlantUMLOptions(detail_level="full", event_visualization_mode=mode)
            text = _model(self._SOURCE).to_plantuml(options)
            assert check_plantuml_document(text) == [], mode
        assert "<U+25A0>" in text

    def test_a_custom_color_is_used_for_its_event(self):
        options = PlantUMLOptions(
            detail_level="full",
            event_visualization_mode="color",
            custom_colors={"Root.Go": "#FF0000"},
        )
        text = _model(self._SOURCE).to_plantuml(options)
        assert check_plantuml_document(text) == []
        assert "-[#FF0000]->" in text


@pytest.mark.unittest
class TestRegions:
    def test_region_titles_and_aspects_stay_inside_the_grammar(self):
        machine = _model(
            """
            def int x = 0;
            state P named "%(r)s" {
                >> during before { x = x + 1; }
                region Alpha {
                    >> during after { x = x ** 2; }
                    [*] -> X;
                    state X named "%(r)s";
                }
                region beta { [*] -> Y; state Y; }
            }
            """ % {"r": _RISKY}
        )
        for name, options in _OPTION_SETS.items():
            assert check_plantuml_document(machine.to_plantuml(options)) == [], name
