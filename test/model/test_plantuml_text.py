"""
Unit tests for the PlantUML alias and text encoders.

Aliases must be injective and drawn only from lower-case letters, digits and
underscores. Display text must come out as ASCII built from a fixed alphabet, so
that no model-controlled character can reach PlantUML as syntax.
"""

import itertools
import re

import pytest

from pyfcstm.model.plantuml import (
    PLANTUML_ALIAS_KINDS,
    plantuml_alias,
    plantuml_block_lines,
    plantuml_text,
)

_ALIAS_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_TEXT_PATTERN = re.compile(r"^(?:[A-Za-z0-9 ]|<U\+[0-9A-F]{4,6}>|\\n)*$")


@pytest.mark.unittest
class TestPlantUMLAlias:
    def test_documented_forms(self):
        assert plantuml_alias("s", ["Root"]) == "s_0_root"
        assert plantuml_alias("s", ["Root", "A_b"]) == "s_0_root_0_a__b"
        assert plantuml_alias("s", ["Root", "aB"]) == "s_0_root_0a_b"
        assert plantuml_alias("n", ["P", "r2"]) == "n_0_p_0r2"

    def test_every_kind_is_accepted(self):
        for kind in PLANTUML_ALIAS_KINDS:
            assert plantuml_alias(kind, ["X"]).startswith(kind + "_0")

    def test_unknown_kind_is_rejected(self):
        with pytest.raises(ValueError):
            plantuml_alias("z", ["X"])
        with pytest.raises(ValueError):
            plantuml_alias("", ["X"])

    def test_a_character_outside_the_identifier_alphabet_is_still_encoded(self):
        alias = plantuml_alias("s", ["a-b", "é"])
        assert _ALIAS_PATTERN.match(alias)
        assert alias == "s_0a_12d_b_0_1e9_"

    def test_aliases_are_injective_and_lower_case(self):
        alphabet = ["a", "A", "b", "B", "_", "0", "1", "-", "é"]
        segments = ["".join(item) for n in (1, 2, 3) for item in itertools.product(alphabet, repeat=n)]
        paths = [(seg,) for seg in segments] + [
            (left, right)
            for left in segments[:40]
            for right in segments[:40]
        ]
        seen = {}
        for kind in PLANTUML_ALIAS_KINDS:
            for path in paths:
                alias = plantuml_alias(kind, path)
                assert _ALIAS_PATTERN.match(alias), alias
                assert alias == alias.lower()
                assert seen.setdefault(alias, (kind, path)) == (kind, path)
        # Names that only differ in letter case, or whose lower-cased forms
        # coincide through underscores, must not share an alias.
        assert plantuml_alias("s", ["Alpha"]) != plantuml_alias("s", ["alpha"])
        assert plantuml_alias("s", ["FooBar"]) != plantuml_alias("s", ["foo_bar"])
        assert plantuml_alias("s", ["a_", "b"]) != plantuml_alias("s", ["a", "_b"])
        assert plantuml_alias("s", ["a", "b"]) != plantuml_alias("s", ["a_0b"])


@pytest.mark.unittest
class TestPlantUMLText:
    def test_letters_digits_and_spaces_stay_as_they_are(self):
        assert plantuml_text("Hello World 42") == "Hello World 42"
        assert plantuml_text("") == ""

    def test_every_other_character_becomes_a_code_point_escape(self):
        assert plantuml_text('say "hi"') == "say <U+0022>hi<U+0022>"
        assert plantuml_text("a\\b") == "a<U+005C>b"
        assert plantuml_text("x ** 2") == "x <U+002A><U+002A> 2"
        assert plantuml_text("<b>") == "<U+003C>b<U+003E>"
        assert plantuml_text("中文") == "<U+4E2D><U+6587>"
        assert plantuml_text("\U0001F600") == "<U+1F600>"
        assert plantuml_text("\t") == "<U+0009>"

    def test_line_breaks_become_the_two_character_escape(self):
        assert plantuml_text("a\nb") == "a\\nb"
        assert plantuml_text("a\r\nb\rc") == "a\\nb\\nc"

    def test_characters_that_cannot_be_shown_are_written_as_visible_text(self):
        assert plantuml_text("\x01") == "<U+005C>x01"
        assert plantuml_text("\x00") == "<U+005C>x00"
        assert plantuml_text("\x7f") == "<U+005C>x7f"
        assert plantuml_text("\x85") == "<U+005C>x85"
        assert plantuml_text("\ud800") == "<U+005C>ud800"
        assert plantuml_text("  ") == "<U+005C>u2028<U+005C>u2029"
        assert plantuml_text("￾￿﷐") == "<U+005C>ufffe<U+005C>uffff<U+005C>ufdd0"

    def test_result_is_always_ascii_from_the_fixed_alphabet(self):
        text = "".join(chr(code) for code in list(range(0, 0x250)) + [0x2028, 0x4E2D, 0xD800, 0xFFFF, 0x1F600])
        assert _TEXT_PATTERN.match(plantuml_text(text))


@pytest.mark.unittest
class TestPlantUMLBlockLines:
    def test_plain_lines_start_with_an_escape(self):
        assert plantuml_block_lines("end note") == ["<U+0065>nd note"]
        assert plantuml_block_lines("@enduml") == ["<U+0040>enduml"]
        assert plantuml_block_lines("x = 1;\ny = 2;") == ["<U+0078> <U+003D> 1<U+003B>", "<U+0079> <U+003D> 2<U+003B>"]

    def test_indentation_is_kept_in_front_of_the_escaped_first_character(self):
        assert plantuml_block_lines("if [x] {\n    x = 1;\n}") == [
            "<U+0069>f <U+005B>x<U+005D> <U+007B>",
            "    <U+0078> <U+003D> 1<U+003B>",
            "<U+007D>",
        ]

    def test_blank_lines_stay_blank(self):
        assert plantuml_block_lines("a\n\n   \nb") == ["<U+0061>", "", "   ", "<U+0062>"]

    def test_line_breaks_of_every_kind_split_the_text(self):
        assert plantuml_block_lines("a\r\nb\rc") == ["<U+0061>", "<U+0062>", "<U+0063>"]

    def test_empty_text_has_one_blank_line(self):
        assert plantuml_block_lines("") == [""]
