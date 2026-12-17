# Building and testing the driver

## Driver unit tests

Run the [pytest suite](https://github.com/HansBug/pyfcstm/tree/main/native/test)
from the repository root. Start with a clean virtual environment, the
repository asset build prerequisites and the CPython development headers. Activate the MSVC development environment on Windows or provide
`cc` on Linux and macOS.

```sh
make build_assets
python -m pip install -r requirements-test.txt ./native ".[native]"
python -m pip check
python -m pytest -q native/test
```

The fixture renders `native/test/driver.fcstm` with the bundled C template
and compiles a single shared library per test session. Each test creates
its own model sessions. Tests cover startup, typed inputs, event selection,
commit and rollback, bound feedback, packet reuse, independent resets,
errors, chunk boundaries, termination and result lifetimes. They also check
the positional signatures and run the examples exposed by `help()`.

For wheel builds, the staging job runs
`python -m tools.check_native_wheel --render wheel-model` once. The native
sdist carries the test directory. The installed wheel has no dependency on
pytest or the main package. After repair and installation, cibuildwheel's
[test command](https://cibuildwheel.pypa.io/en/stable/options/#test-command)
runs the following equivalent command in its isolated test environment.
Here `source` is the unpacked sdist and `$WHEEL` is the repaired wheel.

```sh
python -I -m pytest -q -p no:cacheprovider --tb=short source/test \
  --driver-model wheel-model --driver-wheel "$WHEEL"
```

With `--driver-wheel` the fixture checks that the imported extension is
inside the active environment, byte-identical to the wheel member and
built with the release number in the wheel filename.
An empty, skipped or deselected suite fails the build. The job records
the pytest version, pass count, model compilation time and remaining test
time for every wheel. If the Intel builder cannot run the macOS ARM64
Python 3.8 wheel, the same suite runs on the native ARM64 interpreter.

## Measuring C coverage

The Code Test workflow builds a separate instrumented copy with
[Clang source-based coverage](https://clang.llvm.org/docs/SourceBasedCodeCoverage.html).
The release wheels use the normal compiler flags. To reproduce one Linux
report, install matching versions of Clang, llvm-profdata and llvm-cov.
Use `LLVM_DIR` for their bin directory when they are absent from PATH.

```sh
python tools/check_compiled_native.py --output native.json --html native-html
```

`native-html/units` shows the driver unit suite alone.
`native-html/combined` adds allocation and ABI failure injection, Python
integration and retry tests. The JSON report also includes the generated
model adapter and the transition observer. CI groups true and false
outcomes by source location and requires every outcome to run on Linux
or Windows. A single host can leave platform-specific branches uncovered.
The ordinary Python branch gate and the opt-in semantic fixture run are
separate checks.

## Reproduce an installed-wheel failure

Keep the failing Python minor, machine architecture and libc. From a clean
checkout, render the fixture and build the standalone sdist before testing
a repaired wheel. The source archive carries the ABI header, release number,
tests, fixture and maintenance notes.

```sh
python -m pip install build twine
python -m build --sdist --outdir driver-source native
python -m twine check --strict driver-source/*.tar.gz
python -m tools.check_native_wheel --render wheel-model
python -m pytest -q --run-native-toolchain test/simulate/compiled
```

For a complete local wheel build use the matching runner and dependencies
from [the build workflow](https://github.com/HansBug/pyfcstm/blob/main/.github/workflows/release_pipeline.yml).
For example, on x86-64 Linux with Docker and the required interpreters
available, the staging command for the current host ABI is

```sh
python tools/build_compiled_wheels.py --target linux-x86_64 --host-only \
  --source driver-source/pyfcstm_native-*.tar.gz --model wheel-model \
  --output native-stage --test-report native-tests.json
```

The host-only command selects CPython 3.11 on the runner. The release
workflow omits this flag and requires every matrix tag. Its test-command
configuration lives in `tools/cibuildwheel.toml`. To inspect a loader
failure, run the test from outside the checkout, use `python -I`, compare
`_driver.__file__` and `_driver.release_version()` to the installed wheel,
and check the model's exported symbol and dependency paths. Never open
an untrusted model image to diagnose it.
