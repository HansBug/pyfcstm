Run repeated simulations with a compiled model
================================================

Use one factory for a trusted model and create an instance for each live
simulation. Choose the call according to when you know the next input.

.. list-table::
   :header-rows: 1
   :widths: 49 51

   * - Task
     - Call
   * - Inspect events and inputs after a single cycle
     - ``runtime.cycle(...)``
   * - Decide the next row in Python from one output
     - ``step = runtime.bind_step("reading")``, then ``step(row)``
   * - Continue the current instance with a known sequence
     - ``runtime.run_many(rows, ...)``
   * - Start each example independently
     - ``factory.run_cases(cases, ...)``

Prepare the environment
-----------------------

For a release with matching CPython wheels, install one extra in the
interpreter that will run your simulation. If you have a working C compiler
and host SDK, use ``python -m pip install "pyfcstm[native]"``. To include a
compiler for machines such as a slim Debian container, use the following.

.. code-block:: bash

   python -m pip install "pyfcstm[compiled]"

Both extras install the driver, CMake and Ninja. The second also installs
Zig. Automatic selection checks the host compiler first. On Windows, launch
Python from a Visual Studio developer shell to use MSVC. No extra is needed
for ``SimulationRuntime`` or ``pyfcstm simulate``.

Download :download:`replay_cases.py` and run ``python replay_cases.py``.
The expected line is ``division_by_zero steps 1``. It identifies a deliberate
failure in the second test step of the first case. The other case succeeds.

Compare one cycle and bind a feedback loop
-------------------------------------------

The model divides a parameter by a sampled integer. A function accepting
``SimulationRuntimeBase`` can use the same ordinary call on both runtimes.

.. literalinclude:: replay_cases.py
   :language: python
   :end-before: def feedback(factory)

The next function runs one ordinary cycle, then feeds each scalar back into
Python's next decision. The bound function takes a **tuple** containing every
input. With a single input the trailing comma matters. The final two rows
continue from cycle 1,001 on that same instance.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def feedback(factory)
   :end-before: def replay(factory)

For these fast calls use ``history_size=0`` and numeric constants for the
input sources. Use ``cycle`` to advance a sequence, random or user-defined
source, to retain a history or to resolve short event names. When you know
all the rows in advance, pass the rows directly to ``run_many``. Pack them
once if you plan to replay them.

Locate a failure and replay only that case
------------------------------------------

Give each case concrete inputs. A prefix can move the model to a desired
configuration before measurements begin. The first case commits one prefix
and one test step, then fails. Its last reading is still 6. The next case
starts with its own parameter and returns 4.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: def replay(factory)
   :end-before: if __name__ ==

Save the concrete case together with the exact model source. A replay of
a single case has index 0, even when it was originally later in the batch.
Compare its phase, step and error kind. Enable columns and transitions on
the replay to inspect the steps leading up to the failure.

.. literalinclude:: replay_cases.py
   :language: python
   :start-at: if __name__ ==

Keep memory bounded on a long run
---------------------------------

* Generate manageable groups in the caller, for example 256 or 4,096 cases
  per call. Packing consumes the iterable before the first step. An unbounded
  input generator would never finish packing.
* Keep the factory open. Reuse an immutable ``SimulationStep`` for identical
  rows and a packed buffer for a repeated sequence. Use ``batch.first_error``
  to find the first model failure without converting every result to Python.
* The default ``record="last"`` stores the selected final values. Add
  ``record="steps"`` for per-step data or ``transitions=True`` for the
  committed path. Both increase memory use. Check ``status`` and ``committed``
  before counting work because the model may terminate early.
* A malformed row raises ``BatchInputError`` before the batch runs. Fix its
  input columns, types or event paths first. A model error during execution
  is part of the result. Use ``on_error="stop"`` to leave later cases unstarted.

See the :doc:`compiled simulation reference <../../reference/simulation/compiled>`
for toolchain selection, supported operations, cache ownership and result fields.
