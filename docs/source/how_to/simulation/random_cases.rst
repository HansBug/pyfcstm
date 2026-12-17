Check a million random cases and replay a failure
=================================================

Can a tank lose water while it fills? Check its final level against a
formula you can derive without simulating the state machine. The caller
chooses valid inputs, defines the check and saves failures. ``run_cases``
executes the supplied cases in order. It makes no random choices.

Start with the :doc:`compiled environment <compiled>`. Download
:download:`check_tank.py </_examples/compiled/check_tank.py>` into an empty
writable directory and run ``python check_tank.py`` there. In a checkout,
the equivalent command from the repository root is below. Run this small
sample before increasing the count.

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py
   checked 1000 cases 4000 ticks

Choose valid starts and inputs
-------------------------------

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: SOURCE =
   :end-before: def check(

``generate`` builds one concrete case. A hot start at ``Tank.Open`` needs
both the parameter and the persistent level. Choose capacity first so the
initial level lies between zero and capacity. Each delivery is 0–3 units.
The four immutable row objects can be reused across all cases.

The random stream for global case ``i`` starts with ``seed + i``. Changing
batch size or worker count preserves those draws for this program and
Python version. Changing the seed by one reuses most streams at shifted
indices. Use disjoint ranges for more samples and keep concrete rows for
long-term replay. Repeated cases are possible.

.. graphviz:: cases.dot
   :align: center
   :alt: A bounded group is generated and packed once. Check each final value and replay only the first failure with full observations.

Only the failing case crosses from the bulk run to detailed replay. A
failure includes the original global index even when it falls in the middle
of a packet.

Check the application rule
---------------------------

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def check(
   :end-before: def scan(

Each addition is nonnegative. Once the tank reaches its limit it stays
there, so capping the sum once gives the same final level as capping every
addition. A drain would invalidate that shortcut. This check cannot detect
an intermediate overfill corrected on the next tick. To enforce a bound
at **every** tick, request ``record="steps"`` during the search and check
every value in ``result.columns["level"]``. Reduce the batch size to keep
memory bounded.

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def scan(
   :end-before: def search(

``pack_cases`` consumes the entire iterable. Feed it a finite range. Each
batch keeps only the selected final column by default. The last batch may
be shorter. Inspect status and committed length before reading the final
value. In this tank, early termination is unexpected. For a model allowed
to end early, check the committed prefix against its stop condition.

.. list-table:: Where to look when a run fails
   :header-rows: 1
   :widths: 29 71

   * - Signal
     - Action
   * - ``BatchInputError``
     - Fix the generator at the reported case, phase and row. The packet
       never ran. See the :doc:`repair example </reference/simulation/compiled>`.
   * - ``status == "error"``
     - Save the concrete case. Check ``error.kind``, phase and step as in
       the :doc:`meter </tutorials/compiled_simulation/index>`.
   * - ``completed`` with a wrong level
     - Check the formula and input constraints. ``batch.first_error``
       cannot detect a failed application assertion.

Prove that a failure can be recovered
-------------------------------------

Deliberately impose a stronger rule with ``--reserve``. Even a correctly
filled tank fails if no space remains. Use a fresh filename. The script
refuses to overwrite an existing file. In the download directory replace
the path below with ``check_tank.py``.

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py --reserve
   saved failure.json 1 no_reserve
   $ echo $?
   1
   $ python docs/source/_examples/compiled/check_tank.py --replay failure.json
   case 1 no_reserve completed 4
   levels [5, 8, 8, 8]

Case 1 starts at 4 with capacity 8. Deliveries of 1, 3, 2 and 0 fill it on
tick two. The model commits all four ticks. The extra rule fails, and the
search exits with status 1. Replay exits successfully when it reproduces
the recorded failure. Inspect the JSON for the source, package version,
seed, index, concrete case, rule and outcome. Replay recompiles saved
source, so open only trusted files and use the same script revision.

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def replay(
   :end-before: def main(

Scale up without the deliberately failing rule
------------------------------------------------

In the download directory run the following longer job. With 4,096 cases
per packet a single worker processes 244 full batches and a final 576
cases. Allow time for input generation and Python checks. The expected
line is ``checked 1000000 cases 4000000 ticks``.

.. code-block:: bash

   python check_tank.py --cases 1000000 --batch 4096 --seed 42

A pass covers the sampled final values only. Change ``generate`` to try
boundary values or a corpus and ``check`` to express your own property.
Keep a regression case for every confirmed defect. For worker selection
and measurements see :doc:`performance`.
