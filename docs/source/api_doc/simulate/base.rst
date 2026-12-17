pyfcstm.simulate.base
========================================================

.. currentmodule:: pyfcstm.simulate.base

.. automodule:: pyfcstm.simulate.base


SimulationRuntimeDfsError
-----------------------------------------------------

.. autoclass:: SimulationRuntimeDfsError


SimulationRuntimeTerminalStateError
-----------------------------------------------------

.. autoclass:: SimulationRuntimeTerminalStateError


SimulationRuntimeEventError
-----------------------------------------------------

.. autoclass:: SimulationRuntimeEventError


CycleResult
-----------------------------------------------------

.. autoclass:: CycleResult
    :members: __post_init__,value,input_events,consumed_events,unconsumed_events,delta,trace,inputs,diagnostics


SimulationRuntimeExpressionError
-----------------------------------------------------

.. autoclass:: SimulationRuntimeExpressionError
    :members: kind


SimulationRuntimeBase
-----------------------------------------------------

.. autoclass:: SimulationRuntimeBase
    :members: cycle,state_machine,vars,parameters,control_variables,outputs,last_inputs,configuration,current_state,cycle_count,is_ended,is_error_state,error_info,input_source_error,capabilities
