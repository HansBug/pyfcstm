pyfcstm.simulate.compiled.batch
========================================================

.. currentmodule:: pyfcstm.simulate.compiled.batch

.. automodule:: pyfcstm.simulate.compiled.batch


SimulationStep
-----------------------------------------------------

.. autoclass:: SimulationStep
    :members: __post_init__,inputs,events


SimulationCase
-----------------------------------------------------

.. autoclass:: SimulationCase
    :members: __init__,to_dict,from_dict,steps,prefix,initial_state,initial_vars,parameters


PackedSteps
-----------------------------------------------------

.. autoclass:: PackedSteps
    :members: __len__,model_key


PackedCases
-----------------------------------------------------

.. autoclass:: PackedCases
    :members: __len__,case,model_key


RunError
-----------------------------------------------------

.. autoclass:: RunError
    :members: case_index,phase,step_index,kind,message


CommittedTransition
-----------------------------------------------------

.. autoclass:: CommittedTransition
    :members: transition_id,event_id,event


RunResult
-----------------------------------------------------

.. autoclass:: RunResult
    :members: status,prefix_committed,committed,last,columns,delta_flags,prefix_transitions,transitions,error


BatchResult
-----------------------------------------------------

.. autoclass:: BatchResult
    :members: __len__,__getitem__,first_error
