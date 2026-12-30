import os.path
import pathlib
import shutil
import textwrap
from unittest import mock

import jinja2
import pytest
from hbutils.system import TemporaryDirectory

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.render.render import _ensure_output_parent_dir
from ..testings import get_testfile, dir_compare, walk_files


@pytest.fixture()
def sample_model():
    ast_node = parse_with_grammar_entry(
        """
    def int a = 0;
    def int b = 0x0;
    def int round_count = 0;  // define variables
    state TrafficLight {
        state InService {
            enter {
                a = 0;
                b = 0;
                round_count = 0;
            }

            enter abstract InServiceAbstractEnter /*
                Abstract Operation When Entering State 'InService'
                TODO: Should be Implemented In Generated Code Framework
            */

            // for non-leaf state, either 'before' or 'after' aspect keyword should be used for during block
            during before abstract InServiceBeforeEnterChild /*
                Abstract Operation Before Entering Child States of State 'InService'
                TODO: Should be Implemented In Generated Code Framework
            */

            during after abstract InServiceAfterEnterChild /*
                Abstract Operation After Entering Child States of State 'InService'
                TODO: Should be Implemented In Generated Code Framework
            */

            exit abstract InServiceAbstractExit /*
                Abstract Operation When Leaving State 'InService'
                TODO: Should be Implemented In Generated Code Framework
            */

            state Red {
                during {  // no aspect keywords ('before', 'after') should be used for during block of leaf state
                    a = 0x1 << 2;
                }
            }
            state Yellow;
            state Green;
            [*] -> Red :: Start effect {
                b = 0x1;
            };
            Red -> Green effect {
                b = 0x3;
            };
            Green -> Yellow effect {
                b = 0x2;
            };
            Yellow -> Red : if [a >= 10] effect {
                b = 0x1;
                round_count = round_count + 1;
            };
        }
        state Idle;

        [*] -> InService;
        InService -> Idle :: Maintain;
        Idle -> [*];
    }
    """,
        entry_name="state_machine_dsl",
    )
    model = parse_dsl_node_to_state_machine(ast_node)
    return model


@pytest.mark.unittest
class TestRenderRender:
    @pytest.mark.parametrize(
        ["template_name", "result_name"],
        [
            ("template_1", "template_1_result"),
            ("template_1_with_static_file", "template_1_with_static_file_result"),
            ("template_1_with_ignore", "template_1_with_ignore_result"),
        ],
    )
    def test_actual_render(self, template_name, result_name, sample_model):
        template_dir = get_testfile(template_name)
        expected_result_dir = get_testfile(result_name)

        renderer = StateMachineCodeRenderer(template_dir)
        with TemporaryDirectory() as td:
            renderer.render(
                model=sample_model,
                output_dir=td,
            )
            dir_compare(expected_result_dir, td)

    @pytest.mark.parametrize(
        ["template_name", "result_name"],
        [
            ("template_1", "template_1_result"),
            ("template_1_with_static_file", "template_1_with_static_file_result"),
            ("template_1_with_ignore", "template_1_with_ignore_result"),
        ],
    )
    def test_actual_render_with_clear(self, template_name, result_name, sample_model):
        template_dir = get_testfile(template_name)
        expected_result_dir = get_testfile(result_name)

        renderer = StateMachineCodeRenderer(template_dir)
        with TemporaryDirectory() as td:
            for file in walk_files(get_testfile(".")):
                dst_file = os.path.join(td, file)
                os.makedirs(os.path.dirname(dst_file), exist_ok=True)
                shutil.copyfile(get_testfile(file), dst_file)
            renderer.render(
                model=sample_model,
                output_dir=td,
                clear_previous_directory=True,
            )
            dir_compare(expected_result_dir, td)

    def test_rendered_template_files_use_lf_newlines(self, sample_model):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(
                os.path.join(template_dir, "multiline.txt.j2"),
                "w",
                encoding="utf-8",
                newline="\n",
            ) as f:
                f.write("line1\n{{ model.root_state.name }}\nline3")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)
                with open(os.path.join(output_dir, "multiline.txt"), "rb") as f:
                    data = f.read()

        assert b"\r\n" not in data
        assert data == b"line1\nTrafficLight\nline3"

    def test_renderer_handles_nested_outputs_and_ignores(self, sample_model):
        with TemporaryDirectory() as template_dir:
            nested_template_dir = os.path.join(template_dir, "nested")
            nested_static_dir = os.path.join(template_dir, "assets", "nested")
            ignored_dir = os.path.join(template_dir, "assets", "ignored")
            os.makedirs(nested_template_dir, exist_ok=True)
            os.makedirs(nested_static_dir, exist_ok=True)
            os.makedirs(ignored_dir, exist_ok=True)

            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("ignores:\n  - 'assets/ignored/**'\n")
            with open(os.path.join(nested_template_dir, "rendered.txt.j2"), "w") as f:
                f.write("state={{ model.root_state.name }}")
            with open(os.path.join(nested_static_dir, "static.txt"), "w") as f:
                f.write("static asset")
            with open(os.path.join(ignored_dir, "skip.txt"), "w") as f:
                f.write("ignored asset")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)

                with open(os.path.join(output_dir, "nested", "rendered.txt"), "r") as f:
                    rendered = f.read()
                with open(
                    os.path.join(output_dir, "assets", "nested", "static.txt"), "r"
                ) as f:
                    static = f.read()

                assert rendered == "state=TrafficLight"
                assert static == "static asset"
                assert not os.path.exists(
                    os.path.join(output_dir, "assets", "ignored", "skip.txt")
                )

    def test_renderer_recreates_nested_output_dirs_after_clear(self, sample_model):
        with TemporaryDirectory() as template_dir:
            nested_template_dir = os.path.join(template_dir, "nested")
            nested_static_dir = os.path.join(template_dir, "assets", "nested")
            os.makedirs(nested_template_dir, exist_ok=True)
            os.makedirs(nested_static_dir, exist_ok=True)

            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(nested_template_dir, "rendered.txt.j2"), "w") as f:
                f.write("state={{ model.root_state.name }}")
            with open(os.path.join(nested_static_dir, "static.txt"), "w") as f:
                f.write("static asset")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)
                stale_file = os.path.join(output_dir, "nested", "stale.txt")
                with open(stale_file, "w") as f:
                    f.write("stale")

                renderer.render(
                    model=sample_model,
                    output_dir=output_dir,
                    clear_previous_directory=True,
                )

                with open(os.path.join(output_dir, "nested", "rendered.txt"), "r") as f:
                    rendered = f.read()
                with open(
                    os.path.join(output_dir, "assets", "nested", "static.txt"), "r"
                ) as f:
                    static = f.read()

                assert rendered == "state=TrafficLight"
                assert static == "static asset"
                assert not os.path.exists(stale_file)

    @pytest.mark.skipif(
        not hasattr(os, "symlink"),
        reason="symlink support is not available on this platform",
    )
    def test_renderer_clear_previous_directory_unlinks_directory_symlinks(
        self,
        sample_model,
    ):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "rendered.txt.j2"), "w") as f:
                f.write("state={{ model.root_state.name }}")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                with TemporaryDirectory() as external_dir:
                    external_file = os.path.join(external_dir, "keep.txt")
                    with open(external_file, "w") as f:
                        f.write("external")

                    stale_link = os.path.join(output_dir, "stale_link")
                    try:
                        os.symlink(external_dir, stale_link)
                    except OSError as err:
                        # OSError: some Windows runners expose os.symlink but
                        # deny creating directory symlinks without privilege.
                        pytest.skip(
                            "directory symlink creation is unavailable: %s" % err
                        )

                    renderer.render(
                        model=sample_model,
                        output_dir=output_dir,
                        clear_previous_directory=True,
                    )

                    assert os.path.exists(external_file)
                    assert not os.path.lexists(stale_link)
                    with open(os.path.join(output_dir, "rendered.txt"), "r") as f:
                        rendered = f.read()

                assert rendered == "state=TrafficLight"

    def test_output_parent_dir_helper_handles_nested_and_bare_files(self):
        with TemporaryDirectory() as output_dir:
            output_file = os.path.join(output_dir, "nested", "rendered.txt")

            _ensure_output_parent_dir(output_file)
            assert os.path.isdir(os.path.dirname(output_file))
            assert not os.path.exists(output_file)

            _ensure_output_parent_dir(output_file)
            _ensure_output_parent_dir("bare-file.txt")

    def test_renderer_uses_local_partials_without_exporting_them(self, tmp_path, sample_model):
        for name in ("first", "second"):
            template = tmp_path / name
            parts = template / "components"
            parts.mkdir(parents=True)
            (template / "config.yaml").write_text("ignores: ['/components/']\n", encoding="utf-8")
            (template / "main.txt.j2").write_text(
                "{% include 'components/line.j2' %}", encoding="utf-8"
            )
            (parts / "line.j2").write_text(
                "{% import 'components/names.j2' as names %}{{ names.title(model) }}", encoding="utf-8"
            )
            (parts / "names.j2").write_text(
                "{% macro title(model) %}" + name + " {{ model.root_state.name }}{% endmacro %}",
                encoding="utf-8",
            )
            output = tmp_path / (name + "_out")
            StateMachineCodeRenderer(str(template)).render(sample_model, str(output))
            assert list(output.iterdir()) == [output / "main.txt"]
            assert (output / "main.txt").read_text(encoding="utf-8") == name + " TrafficLight"

    def test_component_directory_is_an_ordinary_output_without_ignores(self, tmp_path, sample_model):
        template = tmp_path / "template"
        folder = template / "components"
        folder.mkdir(parents=True)
        (template / "config.yaml").write_text("{}\n", encoding="utf-8")
        (folder / "message.j2").write_text("{{ model.root_state.name }}", encoding="utf-8")
        (folder / "asset.txt").write_bytes(b"static")
        output = tmp_path / "out"
        StateMachineCodeRenderer(str(template)).render(sample_model, str(output))
        assert (output / "components" / "message").read_text(encoding="utf-8") == "TrafficLight"
        assert (output / "components" / "asset.txt").read_bytes() == b"static"

    def test_old_template_can_emit_literal_paths_matching_repository_links(self, tmp_path, sample_model):
        root = tmp_path / "templates"
        template = root / "cpp"
        template.mkdir(parents=True)
        (template / "config.yaml").write_text("{}\n", encoding="utf-8")
        (template / "template.json").write_text("{}", encoding="utf-8")
        (root / "c").mkdir()
        (root / "c" / "machine.c.j2").write_text("unrelated", encoding="utf-8")
        literal = "../c/machine.c.j2"
        (template / "machine.c.j2").write_text(literal, encoding="utf-8")

        output = tmp_path / "out"
        StateMachineCodeRenderer(str(template)).render(sample_model, str(output))
        assert (output / "machine.c").read_text(encoding="utf-8") == literal

    @pytest.mark.parametrize("wrapper, core", [("cpp", "c"), ("cpp_poll", "c_poll")])
    def test_pre_manifest_wrapper_uses_both_git_placeholders(self, tmp_path, sample_model, wrapper, core):
        project = tmp_path / wrapper
        sibling = tmp_path / core
        for folder in (project, sibling):
            folder.mkdir()
            (folder / "config.yaml").write_text("{}\n", encoding="utf-8")
            (folder / "template.json").write_text('{"name": "%s"}' % folder.name, encoding="utf-8")
        for name in ("machine.cpp.j2", "machine.hpp.j2"):
            (project / name).write_text("wrapper", encoding="utf-8")
        for name in ("machine.c.j2", "machine.h.j2"):
            (sibling / name).write_text(name + " {{ model.root_state.name }}", encoding="utf-8")
            (project / name).write_bytes(("../" + core + "/" + name).encode("ascii"))

        out = tmp_path / "output"
        StateMachineCodeRenderer(str(project)).render(sample_model, str(out))
        assert (out / "machine.c").read_text(encoding="utf-8") == "machine.c.j2 TrafficLight"
        assert (out / "machine.h").read_text(encoding="utf-8") == "machine.h.j2 TrafficLight"

        # Explicit link declarations take priority, including an empty map.
        manifest = tmp_path / "pyfcstm-links.json"
        manifest.write_text("{}", encoding="utf-8")
        StateMachineCodeRenderer(str(project)).render(sample_model, str(out))
        literal = "../" + core + "/machine.c.j2"
        assert (out / "machine.c").read_text(encoding="utf-8") == literal

        # A literal path beside a custom header is not a pair of Git links.
        manifest.unlink()
        (project / "machine.h.j2").write_text("custom", encoding="utf-8")
        StateMachineCodeRenderer(str(project)).render(sample_model, str(out))
        assert (out / "machine.c").read_text(encoding="utf-8") == literal
        assert (out / "machine.h").read_text(encoding="utf-8") == "custom"

        # A neighboring directory with matching filenames need not be a template.
        (project / "machine.h.j2").write_bytes(("../" + core + "/machine.h.j2").encode("ascii"))
        (sibling / "template.json").unlink()
        StateMachineCodeRenderer(str(project)).render(sample_model, str(out))
        assert (out / "machine.c").read_text(encoding="utf-8") == literal

    @pytest.mark.parametrize("manifest", ["{", "[]", '{"board": []}'])
    def test_malformed_checkout_manifest_names_the_file(self, tmp_path, manifest):
        template = tmp_path / "board"
        template.mkdir()
        (template / "config.yaml").write_text("{}\n", encoding="utf-8")
        (template / "template.json").write_text("{}", encoding="utf-8")
        (tmp_path / "pyfcstm-links.json").write_text(manifest, encoding="utf-8")
        with pytest.raises(ValueError, match="pyfcstm-links.json"):
            StateMachineCodeRenderer(str(template))

    @pytest.mark.skipif(os.name != "nt", reason="Windows checkout paths ignore case")
    def test_case_insensitive_checkout_project_name(self, tmp_path, sample_model):
        template = tmp_path / "board"
        template.mkdir()
        (template / "config.yaml").write_text("{}\n", encoding="utf-8")
        (template / "template.json").write_text("{}", encoding="utf-8")
        (tmp_path / "shared").mkdir()
        (tmp_path / "shared" / "message.j2").write_text("{{ model.root_state.name }}", encoding="utf-8")
        (template / "message.j2").write_text("../shared/message.j2", encoding="utf-8")
        (tmp_path / "pyfcstm-links.json").write_text(
            '{"board": {"message.j2": "shared"}}', encoding="utf-8"
        )
        output = tmp_path / "out"
        StateMachineCodeRenderer(str(tmp_path / "BOARD")).render(sample_model, str(output))
        assert (output / "message").read_text(encoding="utf-8") == "TrafficLight"

    @pytest.mark.parametrize("link", ["components/shared/title.j2", "components/shared/"])
    def test_checkout_component_edits_reach_reused_renderer(self, tmp_path, sample_model, link):
        template = tmp_path / "board"
        source = tmp_path / "common" / "components" / "shared" / "title.j2"
        source.parent.mkdir(parents=True)
        stub = template / link
        stub.parent.mkdir(parents=True)
        stub.write_bytes(os.path.relpath(tmp_path / "common" / link, stub.parent).encode() + b"\r\n")
        (tmp_path / "pyfcstm-links.json").write_text(
            '{"board": {"%s": "common"}}' % link, encoding="utf-8"
        )
        (template / "config.yaml").write_text(
            "ignores: ['/components/', 'template.json']\n", encoding="utf-8"
        )
        (template / "template.json").write_text("{}", encoding="utf-8")
        (template / "main.j2").write_text(
            "{% include 'components/shared/title.j2' %}", encoding="utf-8"
        )
        source.write_text("first", encoding="utf-8")
        renderer = StateMachineCodeRenderer(str(template))
        output = tmp_path / "out"
        renderer.render(sample_model, str(output))
        assert list(output.iterdir()) == [output / "main"]
        assert (output / "main").read_text(encoding="utf-8") == "first"

        # Advance the timestamp explicitly even on coarse filesystems.
        timestamp = source.stat().st_mtime
        source.write_text("{% if %}", encoding="utf-8")
        os.utime(str(source), (timestamp + 2, timestamp + 2))
        with pytest.raises(jinja2.TemplateSyntaxError) as error:
            renderer.render(sample_model, str(output))
        assert error.value.name == "components/shared/title.j2"
        source.write_text("{{ model.root_state.name }}", encoding="utf-8")
        os.utime(str(source), (timestamp + 4, timestamp + 4))
        renderer.render(sample_model, str(output))
        assert (output / "main").read_text(encoding="utf-8") == "TrafficLight"

    @pytest.mark.parametrize("path", ["components/missing.j2", "../outside.j2"])
    def test_component_lookup_reports_missing_or_parent_path(self, tmp_path, sample_model, path):
        template = tmp_path / "template"
        template.mkdir()
        (tmp_path / "outside.j2").write_text("other project", encoding="utf-8")
        (template / "config.yaml").write_text("{}\n", encoding="utf-8")
        (template / "main.j2").write_text("{% include '" + path + "' %}", encoding="utf-8")
        with pytest.raises(jinja2.TemplateNotFound) as error:
            StateMachineCodeRenderer(str(template)).render(sample_model, str(tmp_path / "out"))
        assert error.value.name == path
        assert not (tmp_path / "out" / "main").exists()

    def test_renderer_has_no_template_file_name_postprocessing(self):
        import ast

        render_source = (
            pathlib.Path(__file__).parents[2] / "pyfcstm" / "render" / "render.py"
        )

        source = render_source.read_text(encoding="utf-8")

        # This is an architectural boundary guard: the generic renderer must
        # not restore Python-template-only post-processing keyed by a concrete
        # built-in template file name. Behavioral tests cover rendering; this
        # source-level check keeps the boundary violation from reappearing.
        assert "machine.py.j2" not in source
        assert "os.path.basename(template_file)" not in source
        assert "re.sub" not in source
        imports = [node for node in ast.walk(ast.parse(source))
                   if isinstance(node, (ast.Import, ast.ImportFrom))]
        assert not any(
            node.module == 're' if isinstance(node, ast.ImportFrom)
            else any(alias.name == 're' for alias in node.names)
            for node in imports
        )

    def test_renderer_expr_render_supports_language_aliases(self, sample_model):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "expr.txt.j2"), "w") as f:
                f.write("{{ 2.0 | expr_render(style='javascript') }}")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)
                with open(os.path.join(output_dir, "expr.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == "2.0"

    def test_renderer_expr_render_inherits_current_custom_style_recursively(
        self, sample_model
    ):
        ast_node = parse_with_grammar_entry(
            """
        def int counter = 0;
        state Root {
            state A {
                during {
                    counter = counter + 1;
                }
            }
            [*] -> A : if [counter >= 1];
        }
        """,
            entry_name="state_machine_dsl",
        )
        model = parse_dsl_node_to_state_machine(ast_node)

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write(
                    "expr_styles:\n"
                    "  python_vars:\n"
                    "    base_lang: python\n"
                    '    Name: "vars_[{{ node.name | tojson }}]"\n'
                )
            with open(os.path.join(template_dir, "expr.txt.j2"), "w") as f:
                f.write(
                    "{{ model.root_state.init_transitions[0].guard.to_ast_node() "
                    "| expr_render(style='python_vars') }}"
                )

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=model, output_dir=output_dir)
                with open(os.path.join(output_dir, "expr.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == 'vars_["counter"] >= 1'

    def test_renderer_expr_render_seeds_python_condition_helpers(self):
        ast_node = parse_with_grammar_entry(
            """
        def int a = 0;
        def int b = 0;
        def int c = 0;
        state Root {
            state A;
            [*] -> A : if [a > 0 iff b > 0 == c > 0];
        }
        """,
            entry_name="state_machine_dsl",
        )
        model = parse_dsl_node_to_state_machine(ast_node)

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write(
                    "expr_styles:\n"
                    "  python_names:\n"
                    "    base_lang: python\n"
                    '    Name: "{{ node.name }}"\n'
                )
            with open(os.path.join(template_dir, "expr.txt.j2"), "w") as f:
                f.write(
                    "{{ model.root_state.init_transitions[0].guard.to_ast_node() "
                    "| expr_render(style='python_names') }}"
                )

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=model, output_dir=output_dir)
                with open(os.path.join(output_dir, "expr.txt"), "r") as f:
                    rendered = f.read()

        assert eval(rendered, {}, {"a": 1, "b": -1, "c": 0}) is True

    def test_renderer_rejects_unknown_config_keys_with_path_and_allowed_keys(self):
        with TemporaryDirectory() as template_dir:
            config_file = os.path.join(template_dir, "config.yaml")
            with open(config_file, "w") as f:
                f.write("globals_typo: {}\n")

            with pytest.raises(ValueError) as exc_info:
                StateMachineCodeRenderer(template_dir)

        message = str(exc_info.value)
        assert config_file in message
        assert "globals_typo" in message
        for key in (
            "expr_styles",
            "stmt_styles",
            "globals",
            "filters",
            "tests",
            "ignores",
        ):
            assert key in message

    @pytest.mark.parametrize(
        "config_text, section, expected_text",
        [
            ("expr_styles: []\n", "expr_styles", "mapping"),
            ("stmt_styles: []\n", "stmt_styles", "mapping"),
            ("globals: []\n", "globals", "mapping"),
            ("filters: []\n", "filters", "mapping"),
            ("tests: []\n", "tests", "mapping"),
            ("ignores: assets/**\n", "ignores", "list of string patterns"),
            ("ignores:\n  - 123\n", "ignores[0]", "string pattern"),
        ],
    )
    def test_renderer_rejects_invalid_top_level_config_section_types(
        self,
        config_text,
        section,
        expected_text,
    ):
        with TemporaryDirectory() as template_dir:
            config_file = os.path.join(template_dir, "config.yaml")
            with open(config_file, "w") as f:
                f.write(config_text)

            with pytest.raises(ValueError) as exc_info:
                StateMachineCodeRenderer(template_dir)

        message = str(exc_info.value)
        assert config_file in message
        assert section in message
        assert expected_text in message

    @pytest.mark.parametrize(
        "config_text, section, style_name",
        [
            ("expr_styles:\n  missing_base: {}\n", "expr_styles", "missing_base"),
            ("stmt_styles:\n  missing_base: {}\n", "stmt_styles", "missing_base"),
        ],
    )
    def test_renderer_rejects_style_without_base_lang(
        self,
        config_text,
        section,
        style_name,
    ):
        with TemporaryDirectory() as template_dir:
            config_file = os.path.join(template_dir, "config.yaml")
            with open(config_file, "w") as f:
                f.write(config_text)

            with pytest.raises(ValueError) as exc_info:
                StateMachineCodeRenderer(template_dir)

        message = str(exc_info.value)
        assert config_file in message
        assert section in message
        assert style_name in message
        assert "base_lang" in message

    @pytest.mark.parametrize(
        "config_text, section, style_name",
        [
            ("expr_styles:\n  invalid_style: python\n", "expr_styles", "invalid_style"),
            ("stmt_styles:\n  invalid_style: python\n", "stmt_styles", "invalid_style"),
        ],
    )
    def test_renderer_rejects_non_mapping_style_config(
        self,
        config_text,
        section,
        style_name,
    ):
        with TemporaryDirectory() as template_dir:
            config_file = os.path.join(template_dir, "config.yaml")
            with open(config_file, "w") as f:
                f.write(config_text)

            with pytest.raises(ValueError) as exc_info:
                StateMachineCodeRenderer(template_dir)

        message = str(exc_info.value)
        assert config_file in message
        assert section in message
        assert style_name in message
        assert "mapping" in message

    @pytest.mark.parametrize("config_text", ["", "# empty\n"])
    def test_renderer_accepts_empty_config_files(self, config_text, sample_model):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write(config_text)
            with open(os.path.join(template_dir, "state.txt.j2"), "w") as f:
                f.write("{{ model.root_state.name }}")

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)
                with open(os.path.join(output_dir, "state.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == "TrafficLight"

    @pytest.mark.parametrize("config_text", ["- globals\n", "[]\n", "false\n"])
    def test_renderer_rejects_non_mapping_config_root_with_path(self, config_text):
        with TemporaryDirectory() as template_dir:
            config_file = os.path.join(template_dir, "config.yaml")
            with open(config_file, "w") as f:
                f.write(config_text)

            with pytest.raises(ValueError) as exc_info:
                StateMachineCodeRenderer(template_dir)

        message = str(exc_info.value)
        assert config_file in message
        assert "mapping" in message

    def test_renderer_does_not_consume_config_item_dicts(self, sample_model):
        template_config = {
            "type": "template",
            "params": ["value"],
            "template": "{{ value }}!",
        }
        value_config = {
            "type": "value",
            "value": "OK",
        }

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write(
                    textwrap.dedent(
                        """
                        globals:
                          shout:
                            type: template
                            params:
                              - value
                            template: "{{ value }}!"
                          literal:
                            type: value
                            value: OK
                        filters:
                          echo:
                            type: template
                            params:
                              - value
                            template: "{{ value }}"
                        tests:
                          always_true:
                            type: import
                            from: builtins.bool
                        """
                    ).lstrip()
                )
            with open(os.path.join(template_dir, "result.txt.j2"), "w") as f:
                f.write(
                    "{{ shout(literal) }} {{ 'x' | echo }} {{ 'non-empty' is always_true }}"
                )

            with mock.patch("pyfcstm.render.render.yaml.safe_load") as safe_load:
                loaded_config = {
                    "globals": {
                        "shout": template_config,
                        "literal": value_config,
                    },
                    "filters": {
                        "echo": {
                            "type": "template",
                            "params": ["value"],
                            "template": "{{ value }}",
                        },
                    },
                    "tests": {
                        "always_true": {
                            "type": "import",
                            "from": "builtins.bool",
                        },
                    },
                }
                safe_load.return_value = loaded_config
                renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)
                with open(os.path.join(output_dir, "result.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == "OK! x True"
        assert sorted(loaded_config) == ["filters", "globals", "tests"]
        assert template_config == {
            "type": "template",
            "params": ["value"],
            "template": "{{ value }}!",
        }
        assert value_config == {
            "type": "value",
            "value": "OK",
        }

    def test_statement_default_context_restores_after_template_error(
        self, sample_model
    ):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            template_file = os.path.join(template_dir, "broken.txt.j2")
            with open(template_file, "w") as f:
                f.write("{{ missing_call() }}")

            renderer = StateMachineCodeRenderer(template_dir)
            renderer.env.globals["_stmt_default_state_vars"] = ("previous",)
            renderer.env.globals["_stmt_default_var_types"] = {"previous": "int"}
            renderer.env.globals["_stmt_default_var_roles"] = {"previous": "input"}

            with TemporaryDirectory() as output_dir:
                with pytest.raises(jinja2.exceptions.UndefinedError):
                    renderer.render_one_file(
                        model=sample_model,
                        output_file=os.path.join(output_dir, "broken.txt"),
                        template_file=template_file,
                    )

        assert renderer.env.globals["_stmt_default_state_vars"] == ("previous",)
        assert renderer.env.globals["_stmt_default_var_types"] == {"previous": "int"}
        assert renderer.env.globals["_stmt_default_var_roles"] == {"previous": "input"}

    def test_statement_default_context_restores_explicit_none_values(
        self, sample_model
    ):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "state.txt.j2"), "w") as f:
                f.write("{{ model.root_state.name }}")

            renderer = StateMachineCodeRenderer(template_dir)
            renderer.env.globals["_stmt_default_state_vars"] = None
            renderer.env.globals["_stmt_default_var_types"] = None
            renderer.env.globals["_stmt_default_var_roles"] = None

            with TemporaryDirectory() as output_dir:
                renderer.render(model=sample_model, output_dir=output_dir)

        assert "_stmt_default_state_vars" in renderer.env.globals
        assert "_stmt_default_var_types" in renderer.env.globals
        assert renderer.env.globals["_stmt_default_state_vars"] is None
        assert renderer.env.globals["_stmt_default_var_types"] is None
        assert "_stmt_default_var_roles" in renderer.env.globals
        assert renderer.env.globals["_stmt_default_var_roles"] is None

    def test_statement_default_context_does_not_leak_between_models(self):
        ast_node_a = parse_with_grammar_entry(
            """
        def int counter = 0;
        state RootA {
            state A {
                enter { counter = counter + 1; }
            }
            [*] -> A;
        }
        """,
            entry_name="state_machine_dsl",
        )
        ast_node_b = parse_with_grammar_entry(
            """
        def int other = 0;
        state RootB {
            state A {
                enter { tmp = other + 1; other = tmp + 2; }
            }
            [*] -> A;
        }
        """,
            entry_name="state_machine_dsl",
        )
        model_a = parse_dsl_node_to_state_machine(ast_node_a)
        model_b = parse_dsl_node_to_state_machine(ast_node_b)

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "stmt.txt.j2"), "w") as f:
                f.write(
                    "{{ model.root_state.substates['A'].on_enters[0].operations | stmts_render(style='c') }}"
                )

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(
                    model=model_a, output_dir=output_dir, clear_previous_directory=True
                )
                with open(os.path.join(output_dir, "stmt.txt"), "r") as f:
                    rendered_a = f.read()
                renderer.render(
                    model=model_b, output_dir=output_dir, clear_previous_directory=True
                )
                with open(os.path.join(output_dir, "stmt.txt"), "r") as f:
                    rendered_b = f.read()

        assert "_stmt_default_var_roles" not in renderer.env.globals
        assert "scope->counter = scope->counter + 1;" == rendered_a
        assert (
            rendered_b == "int tmp;\ntmp = scope->other + 1;\nscope->other = tmp + 2;"
        )

    def test_explicit_statement_context_overrides_renderer_default(self):
        ast_node = parse_with_grammar_entry(
            """
        def int counter = 0;
        state Root {
            state A {
                enter { counter = counter + 1; }
            }
            [*] -> A;
        }
        """,
            entry_name="state_machine_dsl",
        )
        model = parse_dsl_node_to_state_machine(ast_node)

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "stmt.txt.j2"), "w") as f:
                f.write(
                    "{{ stmts_render(model.root_state.substates['A'].on_enters[0].operations, "
                    "style='c', state_vars=(), var_types={}) }}"
                )

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=model, output_dir=output_dir)
                with open(os.path.join(output_dir, "stmt.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == "int counter;\ncounter = counter + 1;"
        assert "scope->counter" not in rendered

    def test_renderer_does_not_register_c_runtime_helpers_by_default(self):
        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")

            renderer = StateMachineCodeRenderer(template_dir)

        assert "render_c_action_body" not in renderer.env.globals
        assert "render_c_condition_body" not in renderer.env.globals
        assert "render_c_reset_vars_body" not in renderer.env.globals

    def test_renderer_injects_default_state_vars_and_var_types_for_default_cpp_stmt_rendering(
        self,
    ):
        ast_node = parse_with_grammar_entry(
            """
        def int counter = 0;
        state Root {
            state A {
                enter {
                    tmp = counter + 1;
                    counter = tmp + 2;
                }
            }
            [*] -> A;
        }
        """,
            entry_name="state_machine_dsl",
        )
        model = parse_dsl_node_to_state_machine(ast_node)

        with TemporaryDirectory() as template_dir:
            with open(os.path.join(template_dir, "config.yaml"), "w") as f:
                f.write("{}\n")
            with open(os.path.join(template_dir, "stmt.txt.j2"), "w") as f:
                f.write(
                    "Enter operations:\n"
                    "{{ model.root_state.substates['A'].on_enters[0].operations "
                    "| stmts_render(style='c++') }}"
                )

            renderer = StateMachineCodeRenderer(template_dir)

            with TemporaryDirectory() as output_dir:
                renderer.render(model=model, output_dir=output_dir)
                with open(os.path.join(output_dir, "stmt.txt"), "r") as f:
                    rendered = f.read()

        assert rendered == (
            "Enter operations:\n"
            "int tmp;\n"
            "tmp = scope->counter + 1;\n"
            "scope->counter = tmp + 2;"
        )
