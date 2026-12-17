"""Time one known input sequence on two fresh sessions. Run without -O."""

import argparse
from time import perf_counter as clock

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory, SimulationRuntime, SimulationStep

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--cache", help="private model cache directory")
parser.add_argument("--ticks", type=int, default=10000)
args = parser.parse_args()
if args.ticks < 1:
    parser.error("--ticks must be positive")

model = load_state_machine_from_text("""
    input int add;
    output int total = 0;
    state Count {
        [*] -> On;
        state On { during { total = total + add; } }
    }
""")
options = dict(history_size=0, input_source={"add": 0})
start = clock()
with CompiledSimulationFactory(model, cache_dir=args.cache) as factory:
    ready = clock()
    info = factory.build_info
    print("cache", info.cache, "compiler", info.library.origin)
    print("prepare %.6f configure %.6f build %.6f" % (
        ready - start, info.library.configure_seconds, info.library.build_seconds))
    with factory.create(**options) as live:
        before = clock()
        choices = [SimulationStep({"add": i}) for i in range(4)]
        rows = [choices[i % 4] for i in range(args.ticks)]
        made = clock()
        packet = factory.pack_steps(rows)
        packed = clock()
        run = live.run_many(packet, observe=("total",))
        ran = clock()
        total = run.last["total"]
        assert run.status == "completed" and run.committed == args.ticks
        assert total == sum(row.inputs["add"] for row in rows)
        checked = clock()

reference = SimulationRuntime(model, **options)
then = clock()
for row in rows:
    reference.cycle(inputs=row.inputs)
python_time = clock() - then
assert reference.cycle_count == run.committed and reference.outputs["total"] == total
print("make %.6f pack %.6f run %.6f check %.6f" % (
    made - before, packed - made, ran - packed, checked - ran))
print("python %.6f ticks %d total %d" % (python_time, run.committed, total))
