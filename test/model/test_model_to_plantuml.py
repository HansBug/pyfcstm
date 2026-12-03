"""
Tests for State.to_plantuml() and StateMachine.to_plantuml() methods.

This module tests the PlantUML generation methods of State and StateMachine
classes, ensuring proper integration with PlantUMLOptions configuration.
"""

import pytest

from test.testings.plantuml_grammar import decode_plantuml_text

from pyfcstm.model.model import (
    State, StateMachine, VarDefine, Event, Transition, OnStage, OnAspect,
    Operation, IfBlock, IfBlockBranch,
)
from pyfcstm.model.plantuml import PlantUMLOptions
from pyfcstm.model.expr import Integer, Variable, BinaryOp


@pytest.mark.unittest
class TestStateToPlantUML:
    """Test cases for State.to_plantuml() method."""

    def test_state_default_options(self):
        """Test state PlantUML generation with default options."""
        state = State(
            name='TestState',
            extra_name='测试状态',
            path=('TestState',),
            substates={},
        )
        result = state.to_plantuml()
        result = decode_plantuml_text(result)

        # Default should show extra_name
        assert '"测试状态"' in result
        assert 'as s_0_test_state' in result

    def test_state_name_format_name_only(self):
        """Test state name format with name only."""
        state = State(
            name='TestState',
            extra_name='测试状态',
            path=('TestState',),
            substates={},
        )
        options = PlantUMLOptions(state_name_format=('name',))
        result = state.to_plantuml(options)

        assert '"TestState"' in result
        assert '测试状态' not in result

    def test_state_name_format_extra_name_and_name(self):
        """Test state name format with extra_name and name."""
        state = State(
            name='TestState',
            extra_name='测试状态',
            path=('TestState',),
            substates={},
        )
        options = PlantUMLOptions(state_name_format=('extra_name', 'name'))
        result = state.to_plantuml(options)
        result = decode_plantuml_text(result)

        assert '"测试状态 (TestState)"' in result

    def test_state_name_format_fallback_when_no_extra_name(self):
        """Test state name format falls back to name when extra_name is missing."""
        state = State(
            name='TestState',
            extra_name=None,
            path=('TestState',),
            substates={},
        )
        options = PlantUMLOptions(state_name_format=('extra_name',))
        result = state.to_plantuml(options)

        # Should fallback to name
        assert '"TestState"' in result

    def test_state_pseudo_style_enabled(self):
        """Test pseudo state style is shown when enabled."""
        state = State(
            name='PseudoState',
            extra_name=None,
            path=('PseudoState',),
            substates={},
            is_pseudo=True,
        )
        options = PlantUMLOptions(show_pseudo_state_style=True)
        result = state.to_plantuml(options)

        assert '#line.dotted' in result

    def test_state_pseudo_style_disabled(self):
        """Test pseudo state style is hidden when disabled."""
        state = State(
            name='PseudoState',
            extra_name=None,
            path=('PseudoState',),
            substates={},
            is_pseudo=True,
        )
        options = PlantUMLOptions(show_pseudo_state_style=False)
        result = state.to_plantuml(options)

        assert '#line.dotted' not in result

    def test_state_to_plantuml_accepts_detail_level_string(self):
        """Test State.to_plantuml accepts detail level string input."""
        state = State(
            name='TestState',
            extra_name='测试状态',
            path=('TestState',),
            substates={},
        )

        result = state.to_plantuml('minimal')
        result = decode_plantuml_text(result)

        assert 'state "测试状态" as s_0_test_state' in result

    def test_state_to_plantuml_rejects_invalid_option_type(self):
        """Test State.to_plantuml rejects invalid option type."""
        state = State(
            name='TestState',
            extra_name='测试状态',
            path=('TestState',),
            substates={},
        )

        with pytest.raises(TypeError, match='Invalid plantuml options type'):
            state.to_plantuml(1)

    def test_state_with_no_actions(self):
        """Test state with no lifecycle actions."""
        state = State(
            name='EmptyState',
            extra_name=None,
            path=('EmptyState',),
            substates={},
        )

        options = PlantUMLOptions(show_lifecycle_actions=True)
        result = state.to_plantuml(options)

        # Should not have action text
        assert 'EmptyState :' not in result

    def test_state_with_all_action_types(self):
        """Test state with enter, during, exit, and aspect actions."""
        enter_action = OnStage(
            stage='enter',
            aspect=None,
            name='EnterAction',
            doc=None,
            operations=[],
            is_abstract=False,
            state_path=('TestState', 'EnterAction'),
        )
        during_action = OnStage(
            stage='during',
            aspect=None,
            name='DuringAction',
            doc=None,
            operations=[],
            is_abstract=False,
            state_path=('TestState', 'DuringAction'),
        )
        exit_action = OnStage(
            stage='exit',
            aspect=None,
            name='ExitAction',
            doc=None,
            operations=[],
            is_abstract=False,
            state_path=('TestState', 'ExitAction'),
        )
        aspect_action = OnAspect(
            stage='during',
            aspect='before',
            name='AspectAction',
            doc=None,
            operations=[],
            is_abstract=False,
            state_path=('TestState', 'AspectAction'),
        )

        state = State(
            name='TestState',
            extra_name=None,
            path=('TestState',),
            substates={},
            on_enters=[enter_action],
            on_durings=[during_action],
            on_exits=[exit_action],
            on_during_aspects=[aspect_action],
        )

        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            show_enter_actions=True,
            show_during_actions=True,
            show_exit_actions=True,
            show_aspect_actions=True,
        )
        result = state.to_plantuml(options)

        # Should show all action types
        assert 'enter' in result
        assert 'during' in result
        assert 'exit' in result
        assert 'before' in result


@pytest.mark.unittest
class TestStateMachineToPlantUML:
    """Test cases for StateMachine.to_plantuml() method."""

    def test_state_machine_default_options(self):
        """Test state machine PlantUML generation with default options."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(value=0),
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root_state,
        )

        result = sm.to_plantuml()

        assert '@startuml' in result
        assert '@enduml' in result
        assert 'hide empty description' in result
        # Default NORMAL level now shows variable definitions as legend
        assert 'legend top left' in result
        assert 'counter' in result

    def test_state_machine_minimal_detail(self):
        """Test state machine with MINIMAL detail level."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(value=0),
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root_state,
        )

        options = PlantUMLOptions(detail_level='minimal')
        result = sm.to_plantuml(options)

        # MINIMAL level now shows variable definitions as legend
        assert 'legend top left' in result
        assert 'counter' in result

    def test_state_machine_variable_definitions_shown(self):
        """Test variable definitions are shown when enabled."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(value=0),
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root_state,
        )

        options = PlantUMLOptions(
            show_variable_definitions=True,
            variable_display_mode='note',
        )
        result = sm.to_plantuml(options)

        assert 'note as DefinitionNote' in result
        assert 'defines {' in result
        assert 'counter' in result

    def test_state_machine_variable_definitions_hidden(self):
        """Test variable definitions are hidden when disabled."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(value=0),
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root_state,
        )

        options = PlantUMLOptions(show_variable_definitions=False)
        result = sm.to_plantuml(options)

        assert 'DefinitionNote' not in result
        assert 'defines' not in result

    def test_state_machine_propagates_options_to_states(self):
        """Test that options are propagated to child states."""
        root_state = State(
            name='Root',
            extra_name='根状态',
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        options = PlantUMLOptions(state_name_format=('name', 'extra_name'))
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # State name should follow the format
        assert '"Root (根状态)"' in result

    def test_state_machine_to_plantuml_accepts_detail_level_string(self):
        """Test StateMachine.to_plantuml accepts detail level string input."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        result = sm.to_plantuml('full')

        assert '@startuml' in result
        assert '@enduml' in result

    def test_state_machine_to_plantuml_rejects_invalid_option_type(self):
        """Test StateMachine.to_plantuml rejects invalid option type."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        with pytest.raises(TypeError, match='Invalid plantuml options type'):
            sm.to_plantuml(object())

    def test_empty_state_machine(self):
        """Test empty state machine with no variables."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        result = sm.to_plantuml()

        assert '@startuml' in result
        assert '@enduml' in result
        # No variable definitions should be shown
        assert 'DefinitionNote' not in result


@pytest.mark.unittest
class TestTransitionEffectModes:
    """Test cases for transition effect display modes in to_plantuml()."""

    def test_transition_effect_inline_mode(self):
        """Test inline transition effect mode."""
        operation = Operation(
            var_name='counter',
            expr=BinaryOp(
                x=Variable('counter'),
                op='+',
                y=Integer(1),
            )
        )
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=None,
                    guard=None,
                    effects=[operation],
                )
            ],
        )

        options = PlantUMLOptions(
            show_transition_effects=True,
            transition_effect_mode='inline'
        )
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should have inline effect with /
        assert '/ counter = counter + 1' in result

    def test_transition_effect_note_mode(self):
        """Test note transition effect mode."""
        operation = Operation(
            var_name='counter',
            expr=Integer(0),
        )
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=None,
                    guard=None,
                    effects=[operation],
                )
            ],
        )

        options = PlantUMLOptions(
            show_transition_effects=True,
            transition_effect_mode='note'
        )
        result = root.to_plantuml(options)

        # Should have note on link
        assert 'note on link' in result
        assert 'effect {' in result
        assert 'end note' in result

    def test_transition_effect_note_mode_with_if_block(self):
        """Test note transition effect mode keeps if-block structure intact."""
        effect = IfBlock(
            branches=[
                IfBlockBranch(
                    condition=BinaryOp(
                        x=Variable('counter'),
                        op='>',
                        y=Integer(0),
                    ),
                    statements=[
                        Operation(
                            var_name='counter',
                            expr=BinaryOp(
                                x=Variable('counter'),
                                op='+',
                                y=Integer(1),
                            ),
                        )
                    ],
                ),
                IfBlockBranch(
                    condition=None,
                    statements=[Operation(var_name='counter', expr=Integer(0))],
                ),
            ]
        )
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=None,
                    guard=None,
                    effects=[effect],
                )
            ],
        )

        options = PlantUMLOptions(
            show_transition_effects=True,
            transition_effect_mode='note'
        )
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        assert 'note on link' in result
        assert 'if [counter > 0] {' in result
        assert '} else {' in result
        assert 'counter = counter + 1;' in result
        assert 'counter = 0;' in result

    def test_multiple_transitions_same_states(self):
        """Test multiple transitions between same states."""
        event1 = Event(name='Event1', state_path=('Root',), extra_name=None)
        event2 = Event(name='Event2', state_path=('Root',), extra_name=None)

        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )

        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event1,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event2,
                    guard=None,
                    effects=[],
                ),
            ],
        )

        result = root.to_plantuml()
        result = decode_plantuml_text(result)

        # Should have both transitions
        assert result.count('s_0_root_0_child1 --> s_0_root_0_child2') == 2


@pytest.mark.unittest
class TestVariableDisplayModes:
    """Test cases for variable display modes in to_plantuml()."""

    def test_variable_display_legend_mode(self):
        """Test legend variable display mode."""
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(0),
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root,
        )

        options = PlantUMLOptions(
            show_variable_definitions=True,
            variable_display_mode='legend'
        )
        result = sm.to_plantuml(options)

        # Should have legend with table
        assert 'legend top left' in result
        assert '|= Variable |= Type |= Initial Value |' in result
        assert '| counter | int | 0 |' in result
        assert 'endlegend' in result

    def test_variable_display_note_mode(self):
        """Test note variable display mode."""
        var_def = VarDefine(
            name='counter',
            type='int',
            init=Integer(0),
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={'counter': var_def},
            root_state=root,
        )

        options = PlantUMLOptions(
            show_variable_definitions=True,
            variable_display_mode='note'
        )
        result = sm.to_plantuml(options)

        # Should have note
        assert 'note as DefinitionNote' in result
        assert 'defines {' in result
        assert 'end note' in result


@pytest.mark.unittest
class TestActionFilteringAndFormatting:
    """Test cases for action filtering and formatting features in to_plantuml()."""

    def test_show_abstract_actions_only(self):
        """Test showing only abstract actions."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state Active {
                enter abstract InitHardware;
                enter {
                    counter = 0;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # Show only abstract actions
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            show_abstract_actions=True,
            show_concrete_actions=False,
        )
        result = sm.to_plantuml(options)

        # Should show abstract action
        assert 'enter abstract InitHardware' in result
        # Should not show concrete action
        assert 'counter = 0' not in result

    def test_show_concrete_actions_only(self):
        """Test showing only concrete actions."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state Active {
                enter abstract InitHardware;
                enter {
                    counter = 0;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # Show only concrete actions
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            show_abstract_actions=False,
            show_concrete_actions=True,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should not show abstract action
        assert 'enter abstract InitHardware' not in result
        # Should show concrete action
        assert 'counter = 0' in result

    def test_show_both_abstract_and_concrete_actions(self):
        """Test showing both abstract and concrete actions."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state Active {
                enter abstract InitHardware;
                enter {
                    counter = 0;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # Show both types
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            show_abstract_actions=True,
            show_concrete_actions=True,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should show both
        assert 'enter abstract InitHardware' in result
        assert 'counter = 0' in result

    def test_abstract_action_marker_text(self):
        """Test abstract action marker with text mode."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        state System {
            state Active {
                enter abstract InitHardware;
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            abstract_action_marker='text',
        )
        result = sm.to_plantuml(options)

        # Should use 'abstract' keyword
        assert 'enter abstract InitHardware' in result
        assert '«abstract»' not in result

    def test_abstract_action_marker_symbol(self):
        """Test abstract action marker with symbol mode."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        state System {
            state Active {
                enter abstract InitHardware;
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            abstract_action_marker='symbol',
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should use symbol marker (may be Unicode escaped in JSON)
        assert ('«abstract»' in result or '\\u00ababstract\\u00bb' in result)
        assert 'InitHardware' in result

    def test_abstract_action_marker_none(self):
        """Test abstract action marker with none mode."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        state System {
            state Active {
                enter abstract InitHardware;
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            abstract_action_marker='none',
        )
        result = sm.to_plantuml(options)

        # Should not have abstract marker
        assert 'enter abstract InitHardware' not in result
        assert '«abstract»' not in result
        # But should still show the action name
        assert 'InitHardware' in result

    def test_max_action_lines_limit(self):
        """Test max_action_lines limits the number of lines shown."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int a = 0;
        def int b = 0;
        def int c = 0;
        def int d = 0;

        state System {
            state Active {
                enter {
                    a = 1;
                    b = 2;
                    c = 3;
                    d = 4;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # Limit to 3 lines (enter {, a = 1;, b = 2;)
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            max_action_lines=3,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should have ellipsis indicating truncation
        assert '...' in result
        # Should show first lines
        assert 'a = 1' in result
        assert 'b = 2' in result
        # Should not show later lines
        assert 'c = 3' not in result
        assert 'd = 4' not in result

    def test_max_action_lines_no_limit(self):
        """Test max_action_lines with None shows all lines."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int a = 0;
        def int b = 0;
        def int c = 0;
        def int d = 0;

        state System {
            state Active {
                enter {
                    a = 1;
                    b = 2;
                    c = 3;
                    d = 4;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # No limit
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            max_action_lines=None,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should show all lines
        assert 'a = 1' in result
        assert 'b = 2' in result
        assert 'c = 3' in result
        assert 'd = 4' in result

    def test_combined_filtering_and_formatting(self):
        """Test combined abstract/concrete filtering with formatting."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state Active {
                enter abstract InitHardware;
                enter {
                    counter = 0;
                }
                during abstract ProcessData;
                during {
                    counter = counter + 1;
                }
            }

            [*] -> Active;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        # Show only abstract with symbol marker
        options = PlantUMLOptions(
            show_lifecycle_actions=True,
            show_abstract_actions=True,
            show_concrete_actions=False,
            abstract_action_marker='symbol',
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Should show abstract actions with symbol
        assert ('«abstract»' in result or '\\u00ababstract\\u00bb' in result)
        assert 'InitHardware' in result
        assert 'ProcessData' in result
        # Should not show concrete actions
        assert 'counter = 0' not in result
        assert 'counter = counter + 1' not in result


@pytest.mark.unittest
class TestCollapseEmptyStates:
    """Test cases for collapse_empty_states feature in to_plantuml()."""

    def test_collapse_empty_states_disabled(self):
        """Test that empty states show actions when collapse is disabled."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state EmptyState;
            state ActiveState {
                enter {
                    counter = 1;
                }
            }

            [*] -> EmptyState;
            EmptyState -> ActiveState;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        options = PlantUMLOptions(
            collapse_empty_states=False,
            show_lifecycle_actions=True,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Empty state should be present
        assert 'EmptyState' in result
        # Active state should show actions
        assert 'counter = 1' in result

    def test_collapse_empty_states_enabled(self):
        """Test that empty states are collapsed when enabled."""
        from pyfcstm.dsl import parse_with_grammar_entry
        from pyfcstm.model.model import parse_dsl_node_to_state_machine

        dsl_code = """
        def int counter = 0;

        state System {
            state EmptyState;
            state ActiveState {
                enter {
                    counter = 1;
                }
            }

            [*] -> EmptyState;
            EmptyState -> ActiveState;
        }
        """

        ast_node = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
        sm = parse_dsl_node_to_state_machine(ast_node)

        options = PlantUMLOptions(
            collapse_empty_states=True,
            show_lifecycle_actions=True,
        )
        result = sm.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Empty state should still be present (structure preserved)
        assert 'EmptyState' in result
        # But should not have action text (EmptyState : ...)
        assert 'System_EmptyState :' not in result
        # Active state should still show actions
        assert 'counter = 1' in result


@pytest.mark.unittest
class TestUseSkinparam:
    """Test cases for use_skinparam feature in to_plantuml()."""

    def test_use_skinparam_enabled(self):
        """Test that skinparam styling is added when enabled."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        options = PlantUMLOptions(use_skinparam=True)
        result = sm.to_plantuml(options)

        # Should contain skinparam block
        assert 'skinparam state {' in result
        assert 'BackgroundColor<<pseudo>> LightGray' in result
        assert 'BackgroundColor<<composite>> LightBlue' in result
        assert 'BorderColor<<pseudo>> Gray' in result
        assert 'FontStyle<<pseudo>> italic' in result

    def test_use_skinparam_disabled(self):
        """Test that skinparam styling is not added when disabled."""
        root_state = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={},
        )
        sm = StateMachine(
            defines={},
            root_state=root_state,
        )

        options = PlantUMLOptions(use_skinparam=False)
        result = sm.to_plantuml(options)

        # Should not contain skinparam block
        assert 'skinparam' not in result


@pytest.mark.unittest
class TestUseStereotypes:
    """Test cases for use_stereotypes feature in to_plantuml()."""

    def test_use_stereotypes_enabled_pseudo_state(self):
        """Test that pseudo state stereotype is added when enabled."""
        state = State(
            name='PseudoState',
            extra_name=None,
            path=('PseudoState',),
            substates={},
            is_pseudo=True,
        )

        options = PlantUMLOptions(use_stereotypes=True)
        result = state.to_plantuml(options)

        # Should have pseudo stereotype
        assert '<<pseudo>>' in result

    def test_use_stereotypes_enabled_composite_state(self):
        """Test that composite state stereotype is added when enabled."""
        child_state = State(
            name='Child',
            extra_name=None,
            path=('Parent', 'Child'),
            substates={},
        )
        parent_state = State(
            name='Parent',
            extra_name=None,
            path=('Parent',),
            substates={'Child': child_state},
        )

        options = PlantUMLOptions(use_stereotypes=True)
        result = parent_state.to_plantuml(options)

        # Should have composite stereotype
        assert '<<composite>>' in result

    def test_use_stereotypes_enabled_pseudo_composite_state(self):
        """Test that both stereotypes are added for pseudo composite state."""
        child_state = State(
            name='Child',
            extra_name=None,
            path=('Parent', 'Child'),
            substates={},
        )
        parent_state = State(
            name='Parent',
            extra_name=None,
            path=('Parent',),
            substates={'Child': child_state},
            is_pseudo=True,
        )

        options = PlantUMLOptions(use_stereotypes=True)
        result = parent_state.to_plantuml(options)

        # Should have both stereotypes
        assert '<<pseudo,composite>>' in result

    def test_use_stereotypes_disabled(self):
        """Test that stereotypes are not added when disabled."""
        child_state = State(
            name='Child',
            extra_name=None,
            path=('Parent', 'Child'),
            substates={},
        )
        parent_state = State(
            name='Parent',
            extra_name=None,
            path=('Parent',),
            substates={'Child': child_state},
            is_pseudo=True,
        )

        options = PlantUMLOptions(use_stereotypes=False)
        result = parent_state.to_plantuml(options)

        # Should not have stereotypes
        assert '<<pseudo>>' not in result
        assert '<<composite>>' not in result


@pytest.mark.unittest
class TestMaxDepth:
    """Test cases for max_depth and collapsed_state_marker in to_plantuml()."""

    def test_max_depth_none_expands_all(self):
        """Test that max_depth=None expands all substates."""
        # Create nested states: Root -> Level1 -> Level2 -> Level3
        level3 = State(
            name='Level3',
            extra_name=None,
            path=('Root', 'Level1', 'Level2', 'Level3'),
            substates={},
        )
        level2 = State(
            name='Level2',
            extra_name=None,
            path=('Root', 'Level1', 'Level2'),
            substates={'Level3': level3},
        )
        level1 = State(
            name='Level1',
            extra_name=None,
            path=('Root', 'Level1'),
            substates={'Level2': level2},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Level1': level1},
        )

        options = PlantUMLOptions(max_depth=None)
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        # All levels should be expanded
        assert 'as s_0_root_0_level1' in result
        assert 'as s_0_root_0_level1_0_level2' in result
        assert 'as s_0_root_0_level1_0_level2_0_level3' in result

    def test_max_depth_0_shows_only_root(self):
        """Test that max_depth=0 shows only root state with collapsed marker."""
        level2 = State(
            name='Level2',
            extra_name=None,
            path=('Root', 'Level1', 'Level2'),
            substates={},
        )
        level1 = State(
            name='Level1',
            extra_name=None,
            path=('Root', 'Level1'),
            substates={'Level2': level2},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Level1': level1},
        )

        options = PlantUMLOptions(max_depth=0, collapsed_state_marker='...')
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Root should be shown
        assert 'state "Root"' in result
        # Level1 should NOT be expanded, collapsed marker should be shown
        assert 'as s_0_root_0_level1' not in result
        assert '"..."' in result
        assert 'as c_0_root' in result

    def test_max_depth_1_expands_one_level(self):
        """Test that max_depth=1 expands only one level."""
        level3 = State(
            name='Level3',
            extra_name=None,
            path=('Root', 'Level1', 'Level2', 'Level3'),
            substates={},
        )
        level2 = State(
            name='Level2',
            extra_name=None,
            path=('Root', 'Level1', 'Level2'),
            substates={'Level3': level3},
        )
        level1 = State(
            name='Level1',
            extra_name=None,
            path=('Root', 'Level1'),
            substates={'Level2': level2},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Level1': level1},
        )

        options = PlantUMLOptions(max_depth=1)
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        # Level1 should be expanded
        assert 'as s_0_root_0_level1' in result
        # Level2 should NOT be expanded (collapsed)
        assert 'as s_0_root_0_level1_0_level2' not in result
        # Collapsed marker should be shown in Level1
        assert 'as c_0_root_0_level1' in result

    def test_custom_collapsed_marker(self):
        """Test custom collapsed state marker."""
        level1 = State(
            name='Level1',
            extra_name=None,
            path=('Root', 'Level1'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Level1': level1},
        )

        options = PlantUMLOptions(max_depth=0, collapsed_state_marker='[more...]')
        result = root.to_plantuml(options)
        result = decode_plantuml_text(result)

        assert '"[more...]"' in result


@pytest.mark.unittest
class TestEventVisualization:
    """Test cases for event_visualization_mode in to_plantuml()."""

    def test_event_visualization_none(self):
        """Test that event_visualization_mode='none' shows no colors or legend."""
        event = Event(name='TestEvent', state_path=('Root',), extra_name=None)
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event,
                    guard=None,
                    effects=[],
                )
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        options = PlantUMLOptions(event_visualization_mode='none')
        result = sm.to_plantuml(options)

        # Should not have legend
        assert 'legend' not in result.lower()
        # Should not have color codes after event names (except in directives)
        lines = result.split('\n')
        for line in lines:
            if 'TestEvent' in line:
                # Event line should not have color code
                assert not line.strip().endswith('#4E79A7')  # Default first color

    def test_event_visualization_color(self):
        """Test that event_visualization_mode='color' applies colors to transition arrows."""
        event = Event(name='TestEvent', state_path=('Root',), extra_name=None)
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        child3 = State(
            name='Child3',
            extra_name=None,
            path=('Root', 'Child3'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2, 'Child3': child3},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child2',
                    to_state='Child3',
                    event=event,
                    guard=None,
                    effects=[],
                )
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        options = PlantUMLOptions(event_visualization_mode='color')
        result = sm.to_plantuml(options)

        # Should have color code in arrow syntax: -[#RRGGBB]->
        # Colors only applied to events that appear >= 2 times
        import re
        assert re.search(r'-\[#[0-9A-F]{6}\]->', result, re.IGNORECASE) is not None

    def test_event_visualization_legend(self):
        """Test that event_visualization_mode='legend' shows event legend."""
        event = Event(name='TestEvent', state_path=('Root',), extra_name='测试事件')
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event,
                    guard=None,
                    effects=[],
                )
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        options = PlantUMLOptions(event_visualization_mode='legend')
        result = sm.to_plantuml(options)

        # Should have legend
        assert 'legend right' in result
        assert 'Event Scoping' in result
        assert 'TestEvent' in result
        assert '1 transitions' in result
        assert 'endlegend' in result

    def test_event_visualization_both(self):
        """Test that event_visualization_mode='both' shows both colors and legend."""
        event = Event(name='TestEvent', state_path=('Root',), extra_name=None)
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        child3 = State(
            name='Child3',
            extra_name=None,
            path=('Root', 'Child3'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2, 'Child3': child3},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child2',
                    to_state='Child3',
                    event=event,
                    guard=None,
                    effects=[],
                )
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        options = PlantUMLOptions(event_visualization_mode='both')
        result = sm.to_plantuml(options)

        # Should have both legend and colors in arrow syntax
        assert 'legend right' in result
        assert 'Event Scoping' in result
        import re
        assert re.search(r'-\[#[0-9A-F]{6}\]->', result, re.IGNORECASE) is not None

    def test_event_visualization_custom_colors(self):
        """Test custom event colors applied to arrows."""
        event = Event(name='TestEvent', state_path=('Root',), extra_name=None)
        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        child3 = State(
            name='Child3',
            extra_name=None,
            path=('Root', 'Child3'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2, 'Child3': child3},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child2',
                    to_state='Child3',
                    event=event,
                    guard=None,
                    effects=[],
                )
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        custom_colors = {'Root.TestEvent': '#FF0000'}
        options = PlantUMLOptions(
            event_visualization_mode='color',
            custom_colors=custom_colors
        )
        result = sm.to_plantuml(options)

        # Should use custom color in arrow syntax
        assert '-[#FF0000]->' in result

    def test_multiple_events_different_colors(self):
        """Test that multiple events get different colors when they appear >= 2 times."""
        event1 = Event(name='Event1', state_path=('Root',), extra_name=None)
        event2 = Event(name='Event2', state_path=('Root',), extra_name=None)

        child1 = State(
            name='Child1',
            extra_name=None,
            path=('Root', 'Child1'),
            substates={},
        )
        child2 = State(
            name='Child2',
            extra_name=None,
            path=('Root', 'Child2'),
            substates={},
        )
        child3 = State(
            name='Child3',
            extra_name=None,
            path=('Root', 'Child3'),
            substates={},
        )
        child4 = State(
            name='Child4',
            extra_name=None,
            path=('Root', 'Child4'),
            substates={},
        )
        root = State(
            name='Root',
            extra_name=None,
            path=('Root',),
            substates={'Child1': child1, 'Child2': child2, 'Child3': child3, 'Child4': child4},
            transitions=[
                Transition(
                    from_state='Child1',
                    to_state='Child2',
                    event=event1,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child2',
                    to_state='Child3',
                    event=event1,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child3',
                    to_state='Child4',
                    event=event2,
                    guard=None,
                    effects=[],
                ),
                Transition(
                    from_state='Child4',
                    to_state='Child1',
                    event=event2,
                    guard=None,
                    effects=[],
                ),
            ],
        )

        sm = StateMachine(defines={}, root_state=root)
        options = PlantUMLOptions(event_visualization_mode='color')
        result = sm.to_plantuml(options)

        # Both events appear >= 2 times, so both should get colors
        # Should have at least 2 different color codes in arrow syntax
        import re
        color_matches = re.findall(r'-\[#([0-9A-F]{6})\]->', result, re.IGNORECASE)
        assert len(color_matches) >= 2
        # Should have at least 2 different colors
        unique_colors = set(color_matches)
        assert len(unique_colors) >= 2

    def test_variable_legend_position_default(self):
        """Test default variable legend position is top left."""
        sm = StateMachine(
            defines={'counter': VarDefine(name='counter', type='int', init=Integer(value=0))},
            root_state=State(name='Root', extra_name=None, path=('Root',), substates={})
        )
        options = PlantUMLOptions(show_variable_definitions=True, variable_display_mode='legend')
        result = sm.to_plantuml(options)

        # Default position should be top left
        assert 'legend top left' in result
        assert 'counter' in result

    def test_variable_legend_position_custom(self):
        """Test custom variable legend positions."""
        sm = StateMachine(
            defines={'counter': VarDefine(name='counter', type='int', init=Integer(value=0))},
            root_state=State(name='Root', extra_name=None, path=('Root',), substates={})
        )

        # Test different positions
        positions = [
            'top left', 'top center', 'top right',
            'bottom left', 'bottom center', 'bottom right',
            'left', 'right', 'center'
        ]

        for position in positions:
            options = PlantUMLOptions(
                show_variable_definitions=True,
                variable_display_mode='legend',
                variable_legend_position=position
            )
            result = sm.to_plantuml(options)
            assert f'legend {position}' in result
            assert 'counter' in result

    def test_variable_legend_centered_columns(self):
        """Test that all columns are left-aligned in legend."""
        sm = StateMachine(
            defines={
                'a': VarDefine(name='a', type='int', init=Integer(value=0)),
                'b': VarDefine(name='b', type='int', init=BinaryOp(x=Integer(value=2), op='|', y=Integer(value=5)))
            },
            root_state=State(name='Root', extra_name=None, path=('Root',), substates={})
        )
        options = PlantUMLOptions(show_variable_definitions=True, variable_display_mode='legend')
        result = sm.to_plantuml(options)

        # Check for left-aligned columns
        assert '| a | int | 0 |' in result
        # A pipe inside a cell is written as an escape and cannot split the table.
        assert '| b | int | 2 <U+007C> 5 |' in result
