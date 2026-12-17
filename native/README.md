# pyfcstm-native

Run a trusted FCSTM model as a shared C library from Python. This package
provides the CPython extension for [pyfcstm](https://github.com/HansBug/pyfcstm).
It loads a compiled model, manages independent sessions and executes typed
input sequences in C. One installed extension serves many different models.

## Install through the main package

Choose one extra in the interpreter that will run the simulation.

| Environment | Command |
| --- | --- |
| Working host C compiler and SDK | `python -m pip install "pyfcstm[native]"` |
| Include a Zig C compiler | `python -m pip install "pyfcstm[compiled]"` |
| Use the ordinary Python simulator | `python -m pip install pyfcstm` |

Both extras install CMake, Ninja and **exactly the same release** of this
driver as the main package. The driver alone has no Python dependencies.
Use a release that provides these extras. For an unreleased checkout,
follow the [development guide](https://github.com/HansBug/pyfcstm/blob/main/native/docs/development.md).

## Run once, then reuse the model

```python
from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory

model = load_state_machine_from_text("""
    input int amount;
    output int total = 0;
    state Counter {
        [*] -> Active;
        state Active { during { total = total + amount; } }
    }
""")

with CompiledSimulationFactory(model) as factory:
    print(factory.build_info.library.path)
    with factory.create(input_source={"amount": 1}, history_size=0) as live:
        live.cycle()
        step = live.bind_step("total")
        assert step((2,)) == 3
        run = live.run_many([{"amount": 4}], observe=("total",))
        assert run.last["total"] == 7

    packet = factory.pack_cases([[{"amount": 2}], [{"amount": 4}]])
    batch = factory.run_cases(packet, observe=("total",))
    assert [case.last["total"] for case in batch] == [2, 4]
```

The live session accumulates 1, 3 and 7. Each independent case starts
with a fresh counter. Reuse `packet` for repeated measurements. The
[full tutorial](https://pyfcstm.readthedocs.io/en/latest/tutorials/compiled_simulation/index.html)
shows how to save and replay just the case that failed.

## How it runs

The factory renders the bundled C template and invokes CMake and Ninja.
Automatic selection tries a usable host compiler before the installed
Zig fallback. An explicit compiler failure reaches the caller. The
extension loads the model from a private cache under
`~/.cache/pyfcstm/simulation` by default. Inspect `factory.build_info`
for the actual path, compiler, timings and cache status.

Only use trusted models, toolchains and cache directories. A loaded
library executes code inside the Python process. Use `SimulationRuntime`
when you need Python action handlers, trace or decision diagnostics.
The C template uses signed 64-bit integers and double precision.

## Wheel availability

| Platform | Architecture | CPython with the GIL |
| --- | --- | --- |
| manylinux and musllinux 1.2 | x86-64, i686, AArch64 | 3.7–3.14 |
| manylinux and musllinux 1.2 | ARMv7 | 3.9–3.14 |
| Windows | x64, x86 | 3.7–3.14 |
| Windows | ARM64 | 3.9–3.14 |
| macOS | Intel | 3.7–3.14 |
| macOS | Apple Silicon | 3.8–3.14 |

The Linux jobs use manylinux2014 on x86 and AArch64. The ARMv7 job runs
under QEMU and uses glibc 2.31 for its manylinux wheels.
The build selects the [2.23 series](https://cibuildwheel.pypa.io/en/v2.23.4/)
for Python 3.7 and 3.8. Other interpreters use a separately pinned
current builder. [The matrix](https://github.com/HansBug/pyfcstm/blob/main/tools/compiled_wheel_matrix.py)
determines the required interpreter, ABI and platform tags.

Check the available wheels for every dependency of the main package.
A driver wheel covers the CPython extension only. For example, the main
package may need a source build of Z3 on Alpine or native Windows ARM64.

Free-threaded Python and PyPy are outside this matrix. On Windows use
the developer shell for the same CPU as Python when selecting MSVC.
Building the driver from source also requires CPython development headers.

## Troubleshooting

* On a version or import error, run `python -m pip show pyfcstm pyfcstm-native`
  and `python -m pip check`. Reinstall the exact extra shown in the error
  and restart Python. An already loaded extension survives a pip upgrade.
* For compiler discovery failures, check `CC`, the SDK and interpreter
  architecture. Set `compiler="zig"` to request the installed Zig compiler
  or pass a compiler path. The factory never downloads tools.
* For cache or loader errors, try a new private writable `cache_dir`
  on a filesystem that permits executable mappings.

Read the [deployment guide](https://pyfcstm.readthedocs.io/en/latest/how_to/simulation/compiled.html),
[offline Docker recipe](https://pyfcstm.readthedocs.io/en/latest/how_to/simulation/container.html),
[execution model](https://pyfcstm.readthedocs.io/en/latest/explanations/compiled_simulation/index.html),
[Python-to-C call walkthrough](https://pyfcstm.readthedocs.io/en/latest/explanations/compiled_simulation/driver.html)
and [API reference](https://pyfcstm.readthedocs.io/en/latest/reference/simulation/compiled.html).

## Maintain the extension

* [Architecture and source map](https://github.com/HansBug/pyfcstm/blob/main/native/docs/architecture.md)
* [Private ABI and ownership](https://github.com/HansBug/pyfcstm/blob/main/native/docs/abi.md)
* [Local builds, pytest and native coverage](https://github.com/HansBug/pyfcstm/blob/main/native/docs/development.md)
* [Release, verification and recovery](https://github.com/HansBug/pyfcstm/blob/main/native/docs/releasing.md)
