"""Every command reports a failure the user can cause as one controlled error.

The contract under test: a failure that stops a command before it can produce
its result is written to standard error as ``Error: <headline>`` (with an
optional detail block and ``Hint:`` line), standard output stays empty, the exit
status is ``2`` and no traceback is printed.  The tables below run every command
against every kind of input failure, so a command that falls back to a traceback
fails exactly one cell.
"""

import json
import re

import pytest
from hbutils.testing import simulate_entry

from pyfcstm.entry import pyfcstmcli

pytestmark = pytest.mark.unittest

MODEL_OK = 'state Root { state A; [*] -> A; }\n'
SYNTAX_ERROR = 'state Root {\n'
MODEL_ERROR = 'state Root {\n    state A;\n    [*] -> A;\n    A -> Missing :: Go;\n}\n'
IMPORT_ERROR = 'state Root {\n    import "./nope.fcstm" as M;\n    [*] -> M;\n}\n'
# Bytes whose detected encoding cannot decode them, so the decode step fails.
UNDECODABLE = bytes((i * 37 + 11) % 256 for i in range(600))

QUERY = 'check reach <= 1: active("Root.A");\n'

REENTRY_SPIN = """input int limit;
def int n = 0;
state Root {
    [*] -> Spin;
    state Spin {
        region A {
            [*] -> p : if [n < limit];
            pseudo state p;
            p -> [*];
        }
    }
    state Done;
    Spin -> Spin effect { n = n + 1; };
    Spin -> Done;
}
"""
REENTRY_SPIN_QUERY = 'check reach <= 1: active("Root.Done");\n'

REENTRY_SIX = """control int n = 0;

state Root {
    [*] -> Owner;
    state Owner {
        region A {
            [*] -> Hop : if [n < 6];
            pseudo state Hop;
            Hop -> [*];
        }
    }
    state Done;
    Owner -> Owner effect { n = n + 1; };
    Owner -> Done;
}
"""
REENTRY_SIX_QUERY = 'check reach <= 1: terminated();\n'

DEAD_END = """input int d;
def int x = 0;
state Root {
    [*] -> Run;
    state Run {
        region R {
            [*] -> A;
            state A { during { x = x + 1; } }
            state C {
                [*] -> J effect { x = 10 % d; };
                pseudo state J;
            }
            A -> C : if [d == 0];
        }
    }
}
"""
DEAD_END_QUERY = 'check reach <= 2: var("x") >= 2;\n'


def _nested_owners(depth):
    """Owners that each contain one region holding the next owner."""

    def level(index):
        if index == depth:
            return '[*] -> Leaf; state Leaf;'
        return '[*] -> M%d; state M%d { region R { %s } }' % (index, index, level(index + 1))

    return 'state Root { %s }\n' % level(0)


def _composite_chain(depth):
    """Plain composite states nested ``depth`` deep, no region at all."""

    def level(index):
        if index == depth:
            return '[*] -> Leaf; state Leaf;'
        return '[*] -> C%d; state C%d { %s }' % (index, index, level(index + 1))

    return 'state Root { %s }\n' % level(0)


def _run(*arguments):
    return simulate_entry(pyfcstmcli, ['pyfcstm', *[str(item) for item in arguments]])


def _assert_controlled(result, headline_prefix, exitcode=2):
    """The shape every controlled failure has, and the first line it starts with."""
    assert result.exitcode == exitcode, result.stderr
    assert result.stdout == ''
    assert 'Traceback' not in result.stderr
    assert 'internal error' not in result.stderr
    lines = result.stderr.splitlines()
    assert lines[0].startswith('Error: ' + headline_prefix), lines[0]
    return lines


def _write(tmp_path, name, text):
    path = tmp_path / name
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding='utf-8')
    return path


def _command_line(command, source, tmp_path):
    query = _write(tmp_path, 'query.fbmcq', QUERY)
    return {
        'generate': ['generate', '-i', source, '--template', 'python', '-o', tmp_path / 'generated'],
        'plantuml': ['plantuml', '-i', source],
        'visualize': ['visualize', '-i', source, '-o', tmp_path / 'view.png'],
        'simulate': ['simulate', '-i', source, '-e', 'cycle'],
        'inspect': ['inspect', '-i', source],
        'bmc': ['bmc', '-i', source, '-q', query],
        'diagram': ['diagram', '-i', source],
    }[command]


COMMANDS = ['generate', 'plantuml', 'visualize', 'simulate', 'inspect', 'bmc', 'diagram']


@pytest.mark.parametrize('command', COMMANDS)
def test_syntax_error_is_one_controlled_error_with_a_position(command, tmp_path):
    source = _write(tmp_path, 'syntax.fcstm', SYNTAX_ERROR)
    result = _run(*_command_line(command, source, tmp_path))
    lines = _assert_controlled(result, 'Failed to parse input DSL file %s' % source)
    assert '[ERROR] syntax error' in lines
    assert '  --> %s:2:1' % source in lines
    assert not (tmp_path / 'generated').exists()


@pytest.mark.parametrize('command', COMMANDS)
def test_model_error_is_one_controlled_error_with_a_source_excerpt(command, tmp_path):
    source = _write(tmp_path, 'model.fcstm', MODEL_ERROR)
    result = _run(*_command_line(command, source, tmp_path))
    lines = _assert_controlled(result, 'Invalid state machine model in %s' % source)
    assert '[ERROR] E_DANGLING_TRANSITION' in lines
    assert '  --> %s:4:5' % source in lines
    assert ' 4 |     A -> Missing :: Go;' in lines
    assert not (tmp_path / 'generated').exists()


@pytest.mark.parametrize('command', COMMANDS)
def test_import_of_a_missing_file_is_a_model_error(command, tmp_path):
    source = _write(tmp_path, 'import.fcstm', IMPORT_ERROR)
    result = _run(*_command_line(command, source, tmp_path))
    lines = _assert_controlled(result, 'Invalid state machine model in %s' % source)
    assert any('E_IMPORT_NOT_FOUND' in line for line in lines)


@pytest.mark.parametrize('command', COMMANDS)
def test_undecodable_input_is_one_controlled_error(command, tmp_path):
    source = _write(tmp_path, 'bytes.fcstm', UNDECODABLE)
    result = _run(*_command_line(command, source, tmp_path))
    _assert_controlled(result, 'Failed to decode input DSL file %s: ' % source)


@pytest.mark.parametrize('command', [item for item in COMMANDS if item != 'diagram'])
def test_missing_input_is_one_controlled_error(command, tmp_path):
    source = tmp_path / 'missing.fcstm'
    result = _run(*_command_line(command, source, tmp_path))
    _assert_controlled(result, 'Input DSL file not found: %s' % source)


@pytest.mark.parametrize('command', [item for item in COMMANDS if item != 'diagram'])
def test_directory_as_input_is_one_controlled_error(command, tmp_path):
    source = tmp_path / 'folder'
    source.mkdir()
    result = _run(*_command_line(command, source, tmp_path))
    _assert_controlled(result, 'Failed to read input DSL file %s: ' % source)


@pytest.mark.parametrize('kind', ['missing', 'directory'])
def test_diagram_leaves_a_missing_or_directory_input_to_click(kind, tmp_path):
    """``diagram -i`` validates the path itself, so the failure is a usage error."""
    source = tmp_path / 'missing.fcstm'
    if kind == 'directory':
        source = tmp_path / 'folder'
        source.mkdir()
    result = _run('diagram', '-i', source)
    assert result.exitcode == 2
    assert result.stdout == ''
    assert "Error: Invalid value for '-i'" in result.stderr
    assert 'Traceback' not in result.stderr


def test_an_unreadable_query_file_is_reported_with_its_path(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    missing = tmp_path / 'absent.fbmcq'
    result = _run('bmc', '-i', source, '-q', missing)
    _assert_controlled(result, 'Query file not found: %s' % missing)


# --- custom template directories ------------------------------------------------------


def _template(tmp_path, name, config, **files):
    directory = tmp_path / name
    directory.mkdir()
    if config is not None:
        (directory / 'config.yaml').write_text(config, encoding='utf-8')
    for file_name, text in files.items():
        (directory / file_name).write_text(text, encoding='utf-8')
    return directory


@pytest.mark.parametrize(
    'config, reason',
    [
        ('features: region\n', "top-level key 'features' must be a list of feature names"),
        ('features: {region: true}\n', "top-level key 'features' must be a list"),
        ('features: [1]\n', 'features[0] must be a string'),
        ('features: [colour]\n', "declares unknown feature 'colour'"),
        ('features: [region, region]\n', "declares duplicate feature 'region'"),
        ('name: t\n', 'contains unknown top-level key(s)'),
        ('just a string\n', 'must be a mapping'),
        ('expr_styles:\n  x: 3\n', 'expr_styles.x must be a mapping'),
        ('features: [region\n', 'config.yaml'),
        ('globals:\n  f:\n    type: import\n    from: nosuchmodule.x\n', 'nosuchmodule'),
    ],
)
def test_a_template_config_error_is_one_controlled_error(config, reason, tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = _template(tmp_path, 'broken', config, **{'machine.txt.j2': 'x\n'})
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    _assert_controlled(result, 'Invalid template directory %s' % template)
    assert reason in result.stderr
    assert not (tmp_path / 'out').exists()


def test_a_missing_template_config_is_one_controlled_error(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = _template(tmp_path, 'empty', None)
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    _assert_controlled(result, 'Invalid template directory %s: ' % template)
    assert 'config.yaml' in result.stderr


@pytest.mark.parametrize('kind', ['absent', 'file'])
def test_a_template_directory_that_is_not_a_directory_is_one_controlled_error(kind, tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = tmp_path / 'nothing'
    if kind == 'file':
        template = _write(tmp_path, 'plain.txt', 'x')
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    _assert_controlled(result, 'Invalid template directory %s: ' % template)


@pytest.mark.parametrize(
    'text, reason',
    [
        ('{% if %}\n', 'Expected an expression'),
        ('{{ nosuchfunc(1) }}\n', "'nosuchfunc' is undefined"),
    ],
)
def test_a_template_that_fails_to_render_is_one_controlled_error(text, reason, tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = _template(tmp_path, 'bad', '{}\n', **{'machine.txt.j2': text})
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    _assert_controlled(result, 'Failed to render template directory %s' % template)
    assert reason in result.stderr


def test_a_rendering_template_error_names_the_file_and_line(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = _template(tmp_path, 'bad', '{}\n', **{'machine.txt.j2': 'one\n{% if %}\n'})
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    lines = _assert_controlled(result, 'Failed to render template directory %s' % template)
    assert any('machine.txt.j2' in line and '2' in line for line in lines)


def test_a_template_that_cannot_render_the_model_is_refused_with_the_path_as_written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, 'regions.fcstm', 'state Root {\n    region A { [*] -> X; state X; }\n}\n')
    _template(tmp_path, 'plain', '{}\n', **{'machine.txt.j2': 'x\n'})
    result = _run('generate', '-i', 'regions.fcstm', '-t', 'plain', '-o', 'out')
    lines = _assert_controlled(result, 'Template directory plain cannot render this model')
    assert '[ERROR] E_UNSUPPORTED_FEATURE' in lines
    assert '  --> regions.fcstm:2:5' in lines
    assert str(tmp_path) not in result.stderr
    assert '(line' not in result.stderr
    assert any('does not support region models yet' in line for line in lines)
    assert 'The model declares 1 region, the first is' in result.stderr
    assert not (tmp_path / 'out').exists()


# --- failing to write the result ----------------------------------------------------------


def test_generate_reports_an_output_path_that_is_a_file(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    target = _write(tmp_path, 'occupied', 'x')
    result = _run('generate', '-i', source, '--template', 'python', '-o', target)
    _assert_controlled(result, 'Failed to write generated output under %s: ' % target)


def test_plantuml_reports_an_output_directory_that_does_not_exist(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    target = tmp_path / 'nodir' / 'machine.puml'
    result = _run('plantuml', '-i', source, '-o', target)
    _assert_controlled(result, 'Failed to write PlantUML output file %s: ' % target)


@pytest.mark.parametrize(
    'arguments, prefix',
    [
        (['inspect'], 'Failed to write inspect output file '),
        (['bmc', '-q', 'QUERY'], 'cannot write '),
        (['diagram'], 'cannot write '),
    ],
)
def test_other_commands_keep_reporting_an_output_directory_that_does_not_exist(arguments, prefix, tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    query = _write(tmp_path, 'query.fbmcq', QUERY)
    target = tmp_path / 'nodir' / ('result.json' if arguments[0] == 'diagram' else 'result.txt')
    arguments = [str(query) if item == 'QUERY' else item for item in arguments]
    result = _run(*arguments[:1], '-i', source, *arguments[1:], '-o', target)
    lines = _assert_controlled(result, prefix + str(target))
    if prefix == 'cannot write ':
        # The shared atomic writer names the path the user gave, never the
        # hidden file it stages the document in.
        assert lines[0].endswith(': the directory %s does not exist' % target.parent)
        assert '.tmp' not in lines[0]


# --- bmc: limits of the model, refused replays, the new option -------------------------


def test_bmc_reentry_limit_is_one_controlled_error_with_the_option_to_raise_it(tmp_path):
    source = _write(tmp_path, 'spin.fcstm', REENTRY_SPIN)
    query = _write(tmp_path, 'spin.fbmcq', REENTRY_SPIN_QUERY)
    result = _run('bmc', '-i', source, '-q', query)
    lines = _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)
    assert "state 'Root.Spin' re-enters its own group more than 16 times" in lines[0]
    assert 'Hint: pass --max-group-reentries N to unroll deeper' in lines


@pytest.mark.parametrize('limit, expected', [(6, 2), (7, 1)])
def test_bmc_max_group_reentries_decides_whether_a_six_lap_model_builds(limit, expected, tmp_path):
    source = _write(tmp_path, 'six.fcstm', REENTRY_SIX)
    query = _write(tmp_path, 'six.fbmcq', REENTRY_SIX_QUERY)
    result = _run('bmc', '-i', source, '-q', query, '--max-group-reentries', limit)
    if expected == 2:
        lines = _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)
        assert 'more than 6 times' in lines[0]
    else:
        assert result.exitcode == 1
        assert 'GOAL UNREALIZABLE WITHIN BOUND' in result.stdout
        assert result.stderr == ''


def test_bmc_default_limit_builds_the_six_lap_model(tmp_path):
    source = _write(tmp_path, 'six.fcstm', REENTRY_SIX)
    query = _write(tmp_path, 'six.fbmcq', REENTRY_SIX_QUERY)
    result = _run('bmc', '-i', source, '-q', query)
    assert result.exitcode == 1
    assert 'GOAL UNREALIZABLE WITHIN BOUND' in result.stdout


@pytest.mark.parametrize('value', ['0', '-1', 'many'])
def test_bmc_rejects_a_max_group_reentries_that_is_not_a_positive_integer(value, tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    query = _write(tmp_path, 'query.fbmcq', QUERY)
    result = _run('bmc', '-i', source, '-q', query, '--max-group-reentries', value)
    assert result.exitcode == 2
    assert "Invalid value for '--max-group-reentries'" in result.stderr
    assert 'Traceback' not in result.stderr


def test_bmc_help_lists_max_group_reentries():
    result = _run('bmc', '--help')
    assert result.exitcode == 0
    assert '--max-group-reentries' in result.stdout


# Each model loops through pseudo states, and the actions of the loop run on every pass,
# so the relation cannot be unrolled to a bound whatever the options say.
PSEUDO_LOOP_MODELS = {
    'composite-loop': """def int x = 0;
state Root {
    event Go;
    [*] -> S;
    state S { during { x = x + 1; } }
    state Q {
        [*] -> j effect { x = (x + 1) % 5; };
        pseudo state j;
        state Rest;
        j -> [*];
        j -> Rest;
    }
    state T;
    S -> Q : Go;
    S -> T : Go;
    Q -> Q;
}
""",
    'pseudo-self-loop': """def int x = 0;
def int spin = 0;
state Root {
    state A { during { x = x + 1; } }
    pseudo state P { during { spin = spin + 1; } }
    [*] -> A;
    A -> P :: Go effect { x = x + 100; };
    P -> P;
}
""",
    'region-pseudo-loop': """def int k = 0;
state Root {
    event Stop;
    [*] -> S;
    state S {
        [*] -> W : if [k == 0];
        [*] -> D;
        state W { region A { [*] -> A1; state A1 { exit { k = 1; } } } }
        state D { [*] -> X; pseudo state X; X -> [*]; }
    }
    !S -> S : /Stop;
}
""",
}


@pytest.mark.parametrize('name', sorted(PSEUDO_LOOP_MODELS))
def test_bmc_pseudo_state_loop_is_one_controlled_error_not_an_internal_error(name, tmp_path):
    source = _write(tmp_path, 'loop.fcstm', PSEUDO_LOOP_MODELS[name])
    query = _write(tmp_path, 'loop.fbmcq', 'check reach <= 3: terminated();\n')
    result = _run('bmc', '-i', source, '-q', query)
    lines = _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)
    assert 'loop through pseudo states' in lines[0]
    assert 'cannot be bounded' in lines[0]
    assert not any(line.startswith('Hint:') for line in lines)


@pytest.mark.parametrize('name', sorted(PSEUDO_LOOP_MODELS))
def test_bmc_pseudo_state_loop_is_refused_the_same_way_with_json_output(name, tmp_path):
    source = _write(tmp_path, 'loop.fcstm', PSEUDO_LOOP_MODELS[name])
    query = _write(tmp_path, 'loop.fbmcq', 'check forbid <= 2: terminated();\n')
    result = _run('bmc', '-i', source, '-q', query, '--json')
    _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)


def test_bmc_depth_limit_of_the_expansion_is_one_controlled_error(tmp_path):
    source = _write(tmp_path, 'chain.fcstm', _composite_chain(66))
    query = _write(tmp_path, 'chain.fbmcq', 'check reach <= 1: active("Root.C0");\n')
    result = _run('bmc', '-i', source, '-q', query)
    lines = _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)
    assert 'stack-depth safety limit' in lines[0]
    assert not any(line.startswith('Hint:') for line in lines)


def test_bmc_query_errors_name_the_query_file(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    query = _write(tmp_path, 'bad.fbmcq', 'check reach <= 1: active("Root.Nowhere");\n')
    result = _run('bmc', '-i', source, '-q', query)
    _assert_controlled(result, 'Failed to compile BMC query %s: ' % query)


def test_bmc_nested_owners_beyond_the_simulator_limit_end_in_a_replay_mismatch(tmp_path):
    source = _write(tmp_path, 'deep.fcstm', _nested_owners(65))
    query = _write(tmp_path, 'deep.fbmcq', 'check reach <= 1: active("Root.M0");\n')
    result = _run('bmc', '-i', source, '-q', query, '--json')
    assert result.exitcode == 4
    assert result.stderr == ''
    payload = json.loads(result.stdout)
    assert payload['replay']['ok'] is False
    mismatch = payload['replay']['mismatches'][0]
    assert re.match(r'^steps\[\d+\]$', mismatch['path'])
    assert 'SimulationRuntimeDfsError' in mismatch['actual']
    assert 'structural safety limit (64)' in mismatch['actual']
    assert payload['exit_code'] == 4


def test_bmc_human_report_of_a_refused_replay_names_the_simulator_error(tmp_path):
    source = _write(tmp_path, 'deep.fcstm', _nested_owners(65))
    query = _write(tmp_path, 'deep.fbmcq', 'check reach <= 1: active("Root.M0");\n')
    result = _run('bmc', '-i', source, '-q', query, '--color', 'never')
    assert result.exitcode == 4
    assert result.stderr == ''
    assert 'SimulationRuntimeDfsError' in result.stdout


def test_bmc_without_runtime_safety_a_witness_the_simulator_refuses_is_a_replay_mismatch(tmp_path):
    source = _write(tmp_path, 'dead_end.fcstm', DEAD_END)
    query = _write(tmp_path, 'dead_end.fbmcq', DEAD_END_QUERY)
    result = _run('bmc', '-i', source, '-q', query, '--no-runtime-safety', '--json')
    assert result.exitcode == 4
    assert result.stderr == ''
    payload = json.loads(result.stdout)
    assert payload['replay']['ok'] is False
    mismatch = payload['replay']['mismatches'][0]
    assert 'SimulationRuntimeExpressionError' in mismatch['actual']
    # CPython words the failure differently across versions ("integer division or
    # modulo by zero", "integer modulo by zero", "division by zero").
    assert 'by zero' in mismatch['actual']


def test_bmc_with_runtime_safety_the_same_model_is_a_reported_runtime_error(tmp_path):
    source = _write(tmp_path, 'dead_end.fcstm', DEAD_END)
    query = _write(tmp_path, 'dead_end.fbmcq', DEAD_END_QUERY)
    result = _run('bmc', '-i', source, '-q', query)
    assert result.exitcode == 5
    assert 'RUNTIME ERROR REACHABLE WITHIN BOUND' in result.stdout
    assert result.stderr == ''


# --- rarer parser failures and imported files -------------------------------------------


@pytest.mark.parametrize(
    'text, code, location',
    [
        ('/* outer /* inner */\nstate Root;\n', 'malformed documentation', ':1:1'),
        (
            'state Root {\n    /* lead */ enter abstract X /* trail */;\n}\n',
            'duplicate documentation',
            ':2:5',
        ),
    ],
)
def test_documentation_errors_point_at_the_documentation(text, code, location, tmp_path):
    source = _write(tmp_path, 'doc.fcstm', text)
    result = _run('plantuml', '-i', source)
    lines = _assert_controlled(result, 'Failed to parse input DSL file %s' % source)
    assert '[ERROR] %s' % code in lines
    assert '  --> %s%s' % (source, location) in lines


def test_a_refusal_caused_by_an_imported_file_names_that_file(tmp_path):
    child = _write(
        tmp_path,
        'child.fcstm',
        'state Root {\n    region A { [*] -> X; state X; }\n}\n',
    )
    source = _write(
        tmp_path,
        'main.fcstm',
        'state Root { import "./child.fcstm" as C; [*] -> C; }\n',
    )
    template = _template(tmp_path, 'plain', '{}\n', **{'machine.txt.j2': 'x\n'})
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    lines = _assert_controlled(result, 'Template directory %s cannot render this model' % template)
    assert '[ERROR] E_UNSUPPORTED_FEATURE' in lines
    assert '  --> %s:2:5' % child in lines
    # The excerpt of main.fcstm would show the wrong text, so none is drawn.
    assert not any(line.lstrip().startswith('2 |') for line in lines)


def test_a_template_failure_without_a_line_still_names_the_file(tmp_path):
    source = _write(tmp_path, 'machine.fcstm', MODEL_OK)
    template = _template(tmp_path, 'bad', '{}\n', **{'machine.txt.j2': '{{ nosuchfunc(1) }}\n'})
    result = _run('generate', '-i', source, '-t', template, '-o', tmp_path / 'out')
    lines = _assert_controlled(result, 'Failed to render template directory %s: machine.txt.j2: ' % template)
    assert "'nosuchfunc' is undefined" in lines[0]
