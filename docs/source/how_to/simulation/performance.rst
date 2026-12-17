Measure replay costs and split work across processes
====================================================

Start with one worker. Time the part of the job that users wait for, then
separate preparation, packing and execution before deciding where to spend
effort. The two experiments below answer different questions. The counter
has one continuous input stream. The tank has independent starts.

Time a known sequence
----------------------

Use the :doc:`compiled environment <compiled>` and download
:download:`time_replay.py </_examples/compiled/time_replay.py>`. Run it twice
in a fresh directory with ``python time_replay.py --cache trial``. Leave
Python assertions enabled. The following checkout run omits variable
timings, tool selection and cache outcomes with ``...``.

.. code-block:: console

   $ python docs/source/_examples/compiled/time_replay.py --cache trial
   cache ... compiler ...
   prepare ... configure ... build ...
   make ... pack ... run ... check ...
   python ... ticks 10000 total 15000

The script cycles through 0, 1, 2 and 3. Each group of four adds six. Both
fresh sessions must commit the same number of ticks and agree with this
sum. Add ``--ticks 100000`` to reproduce the workload in the table. These
are the timing boundaries in the download.

.. literalinclude:: /_examples/compiled/time_replay.py
   :language: python
   :start-at: options =
   :end-before: print("make

The first run on a Linux x86-64 host with CPython 3.11.15 and GCC 13.3 took
1.316 s to prepare a new cache. This **includes** 301 ms of configuration
and 800 ms of building. Five new processes then reused the disk cache.
The table shows the median of each interval in those five runs, in
milliseconds. Model parsing, imports and creating the sessions are outside
these intervals.

.. list-table:: Counter, 100,000 committed ticks and total 150,000
   :header-rows: 1
   :widths: 23 19 58

   * - Interval
     - ms
     - What the clock includes
   * - ``prepare``
     - 219.607
     - Enter the factory, render, check and load. Configure and build both took zero.
   * - ``make``
     - 2.783
     - Make four rows and a list of references.
   * - ``pack``
     - 11.250
     - Validate and pack the rows once.
   * - ``run``
     - 2.842
     - Continue one session and return a result with the final total.
   * - ``check``
     - 3.289
     - Read the result and independently sum the inputs in Python.
   * - ``python``
     - 8,588.386
     - Run the same rows through Python ``cycle`` with history disabled.

The Python loop produces a full cycle result each tick. The packed call
returns one summary. To compare native throughput, use the
`separate direct C and scalar binding controls <https://gist.github.com/HansBug/f2b29d9a2f75bc2b793ee4f559925c8c>`_.
For interactive feedback, time ``bind_step`` with the actual decision in
the loop. For a known sequence, pack once and replay on fresh sessions when
comparing repetitions. Reusing a live session would continue from its last
state. A fresh cache directory forces a new model build. It does not clear
the operating system's file cache. The ``trial`` directory stores the build
and library. If the second process misses, compare the compiler selection,
flags and directory with the :doc:`cache rules </reference/simulation/compiled>`.
For a preparation error, check the stage in the :doc:`build guide <compiled>`.

Split independent cases by global index
----------------------------------------

Download :download:`check_tank.py </_examples/compiled/check_tank.py>` from
the :doc:`tank guide <random_cases>`. From a checkout try a non-divisible
count first. This exercises the last short batch as well as child startup.

.. code-block:: console

   $ python docs/source/_examples/compiled/check_tank.py --cases 1001 --workers 2
   checked 1001 cases 4004 ticks

.. literalinclude:: /_examples/compiled/check_tank.py
   :language: python
   :start-at: def search(
   :end-before: def replay(

The ranges are half-open. For 1,001 cases the first worker gets 0 through
499 and the second gets 500 through 1,000. Pass only bounds and options.
Each task opens its own factory and generates its own packets. Keep ``scan``
at module scope and launch under ``if __name__ == "__main__":`` so a
spawned interpreter can import the script safely. Use a script file even
when starting from a notebook.

``pool.map`` yields in range order. Each task stops at its first failure,
so the parent saves the lowest failing global index. Exiting the pool can
still wait for other submitted tasks. For quicker reporting, assign shorter
ranges while accounting for factory setup. Never split a continuous stream
at an arbitrary row. The second half needs the first half's final state.

Run the full job in the download directory. Repeat with ``--workers 1``
and with ``--batch 256``. Expect ``checked 1000000 cases 4000000 ticks``
for every combination.

.. code-block:: bash

   python check_tank.py --cases 1000000 --batch 4096 --workers 4

.. list-table:: One million tank cases, median wall time in seconds
   :header-rows: 1
   :widths: 25 25 25 25

   * - Cases per batch
     - 1 worker
     - 4 workers
     - Speedup
   * - 256
     - 33.76
     - 10.36
     - 3.26×
   * - 4,096
     - 35.52
     - 9.88
     - 3.60×

Each combination ran three times in varying order on the same shared host
with a warm model cache. These wall times include process startup, random
generation, packing, execution, every check and shutdown. Bigger batches
helped slightly with four workers and took longer with one. Check the
`raw timings and chart <https://gist.github.com/HansBug/4be4aa7434490dcf90690e9782e38a29>`_
for variation. Start with 256 on a memory-constrained host. Each worker
needs its own Python environment in memory and active batch. Increase the
worker count only while elapsed time falls and memory fits the limit.
