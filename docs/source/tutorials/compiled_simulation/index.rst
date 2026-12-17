Find and replay a failure with compiled simulation
==================================================

A meter divides a fixed volume by a sampling interval. You will run it
interactively, check three independent sequences, and replay just the
one that divides by zero. All four operations share one compiled model.

Use a release that includes the compiled simulation extras. With a C
compiler and host SDK, install ``pyfcstm[native]``. To include Zig in the
same environment, use the command below. The
:doc:`installation guide </how_to/simulation/compiled>` covers source
checkouts and platforms with limited wheel availability.

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

Run the first tick in one file
-------------------------------

Save this as ``count.py`` and run ``python count.py``. The factory prepares
reusable model code. The instance holds the state of one simulation.
Use only trusted models because preparation loads native code.

.. testcode::

   from pyfcstm.model import load_state_machine_from_text
   from pyfcstm.simulate import CompiledSimulationFactory

   model = load_state_machine_from_text("""
       input int add;
       output int total = 0;
       state Count {
           [*] -> On;
           state On { during { total = total + add; } }
       }
   """)
   with CompiledSimulationFactory(model) as factory:
       with factory.create(input_source={"add": 2}) as live:
           live.cycle()
           print(live.cycle_count, live.configuration, live.outputs["total"])

.. testoutput::

   1 Count.On 2

The first tick enters ``Count.On`` and runs ``during``. A second call to
``live.cycle()`` on the same instance raises the total to 4. Create a new
instance with the same source and its first tick gives 2 again. If preparation
fails, :doc:`check the versions and compiler </how_to/simulation/compiled>`.

Switch to a meter with an event
--------------------------------

Save :download:`meter.fcstm` and :download:`measure.py` in the same
directory. Use a model you trust. Preparing it loads native code into
the interpreter. Run ``python measure.py`` and keep this output nearby.

.. code-block:: console

   $ python measure.py
   live 6 [2.0, 12.0]
   cases ['completed', 'error', 'completed']
   division_by_zero 1 steps 1
   replay [4.0]

The sections below show parts of this same script. See
:doc:`/how_to/simulation/random_cases` to generate larger batches.

Check two ticks before a long run
---------------------------------

.. literalinclude:: meter.fcstm
   :language: text

The first tick enters ``Meter.Idle``. The second supplies the event
declared at the root, enters ``Meter.Running`` and computes 12 / 2.
Both simulators accept the same ``start`` function. Checking the path
and consumed event catches a missing startup tick even if the final
number happens to look right.

.. literalinclude:: measure.py
   :language: python
   :end-before: def compare

Make two decisions and continue the session
--------------------------------------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def compare
   :end-before: def isolate

A bound call accepts a tuple in input order. The comma in ``(3,)``
makes it a one-element tuple. Reading 4 makes the caller choose 4 seconds
next, giving a rate of 3. The final two rows are already known. Their
recorded rates are 2 and 12, and the counter reaches six. Disabling history
and using constant sources allows the fast calls. Use ``cycle`` when
each tick needs its own Python source callback or history entry.

Run independent sequences
-------------------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def isolate
   :end-before: def replay

Each case starts fresh and runs its two prefix rows. The caller supplies
every input. The middle case commits 3 seconds, then fails on 0 seconds.
The failed tick leaves its last rate at 4. The indices are zero-based
within their respective case and phase. The prefix has its own counter.
The third case succeeds because the default error policy continues with
the next case.

Inspect only the failure
------------------------

.. literalinclude:: measure.py
   :language: python
   :start-at: def replay

The JSON string includes the prefix. Save it with the exact model source
and package version to reproduce the run later. On replay the case has
index zero. Only one measured rate appears because the failed tick did
not commit. Inspect ``result.prefix_transitions`` separately when you need
the route to the starting state.

Try replacing the zero with 2. The middle case now completes with rate 6.
To examine this successful batch, print ``batch[1].last`` and return from
``isolate`` before looking up the error. Call ``isolate(factory)`` directly
in the main block because there is no failure to replay.

See :doc:`/how_to/simulation/compiled` for bounded batches and compiler
selection, :doc:`/explanations/compiled_simulation/index` for the two
native libraries, and :doc:`/reference/simulation/compiled` for API details.
