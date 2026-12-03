pyfcstm.model.plantuml
========================================================

.. currentmodule:: pyfcstm.model.plantuml

.. automodule:: pyfcstm.model.plantuml


\_\_all\_\_
-----------------------------------------------------

.. autodata:: __all__


PLANTUML\_ALIAS\_KINDS
-----------------------------------------------------

.. autodata:: PLANTUML_ALIAS_KINDS


DetailLevelLiteral
-----------------------------------------------------

.. autodata:: DetailLevelLiteral


PlantUMLOptionsInput
-----------------------------------------------------

.. autodata:: PlantUMLOptionsInput


PlantUMLOptions
-----------------------------------------------------

.. autoclass:: PlantUMLOptions
    :members: __post_init__,from_value,to_config,detail_level,show_variable_definitions,variable_display_mode,variable_legend_position,state_name_format,show_pseudo_state_style,collapse_empty_states,show_lifecycle_actions,show_enter_actions,show_during_actions,show_exit_actions,show_aspect_actions,show_abstract_actions,show_concrete_actions,abstract_action_marker,max_action_lines,show_transition_guards,show_transition_effects,transition_effect_mode,show_events,event_name_format,event_visualization_mode,event_legend_position,max_depth,collapsed_state_marker,use_skinparam,use_stereotypes,custom_colors


format\_state\_name
-----------------------------------------------------

.. autofunction:: format_state_name


format\_event\_name
-----------------------------------------------------

.. autofunction:: format_event_name


escape\_plantuml\_table\_cell
-----------------------------------------------------

.. autofunction:: escape_plantuml_table_cell


escape\_plantuml\_creole
-----------------------------------------------------

.. autofunction:: escape_plantuml_creole


plantuml\_alias
-----------------------------------------------------

.. autofunction:: plantuml_alias


plantuml\_text
-----------------------------------------------------

.. autofunction:: plantuml_text


plantuml\_block\_lines
-----------------------------------------------------

.. autofunction:: plantuml_block_lines


should\_show\_action
-----------------------------------------------------

.. autofunction:: should_show_action


format\_action\_text
-----------------------------------------------------

.. autofunction:: format_action_text


collect\_event\_transitions
-----------------------------------------------------

.. autofunction:: collect_event_transitions


assign\_event\_colors
-----------------------------------------------------

.. autofunction:: assign_event_colors
