"""Exercise the release matrix and reject missing, mismatched or untested wheels."""

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from build_compiled_wheels import _environment, check_staged_tests, tested_wheels
from compiled_wheel_matrix import TARGETS, contracted_patterns, identifiers, verify


def must_reject(job, wheels, tested):
    try:
        verify(job, "0.8.0", wheels, tested)
    except ValueError:
        # ValueError: malformed wheel tags, duplicate or missing wheels and absent tests.
        return
    raise AssertionError(f"Accepted incomplete wheel evidence for {job}")


def check_windows_linker():
    """Ensure an inactive developer environment fails before installing a builder."""
    with mock.patch.dict(os.environ, PATH="", clear=True):
        try:
            _environment("windows-x64")
        except RuntimeError as err:
            # RuntimeError: MSVC must be selected before building a Windows wheel.
            assert "MSVC" in str(err)
        else:
            raise AssertionError("Missing Windows compiler did not fail before building")


def check_test_distribution():
    """Missing, stale and partial test suites must fail before building wheels."""
    native = Path(__file__).resolve().parents[1] / "native"
    check_staged_tests(native)
    with TemporaryDirectory() as folder:
        root = Path(folder)
        for missing in (True, False):
            if not missing:
                shutil.copytree(native / "test", root / "test")
                (root / "test" / "test_driver.py").write_text("", encoding="utf-8")
            try:
                check_staged_tests(root)
            except ValueError:
                # ValueError: either the test directory or the driver cases are missing.
                continue
            raise AssertionError("Accepted an incomplete unit test distribution")


def check_execution_records():
    """A filename alone cannot prove that pytest exercised a wheel."""
    first = dict(wheel="first.whl", pytest="7.4.4", passed=3, compile_seconds=0.3, test_seconds=0.1)
    second = dict(first, wheel="second.whl", pytest="8.4.2")
    assert tested_wheels([first, second]) == ["first.whl", "second.whl"]
    for records in ([], [dict(first, passed=0)], [first, dict(second, passed=1)]):
        try:
            tested_wheels(records)
        except ValueError:
            # ValueError: missing, empty or inconsistent unit test results.
            continue
        raise AssertionError("Accepted incomplete native unit tests")


def main():
    check_windows_linker()
    check_execution_records()
    check_test_distribution()
    expected = {
        "linux-x86_64": 16, "linux-aarch64": 16, "linux-i686": 16,
        "linux-armv7l": 12,
        "windows-x64": 8, "windows-x86": 8, "windows-arm64": 6,
        "macos-x86_64": 8, "macos-arm64": 7,
    }
    assert set(TARGETS) == set(expected)
    assert {job: t["qemu"] for job, t in TARGETS.items() if t["qemu"]} == {"linux-armv7l": "arm"}
    assert {job for job, t in TARGETS.items() if t["host"]} == {
        "linux-x86_64", "linux-aarch64", "windows-x64", "macos-x86_64", "macos-arm64"
    }
    all_wheels = set()
    for job, count in expected.items():
        wheels = []
        ids = identifiers(job)
        assert len(set(ids)) == count == len(contracted_patterns(job))
        for identifier in ids:
            python, platform = identifier.split("-")
            abi = python + ("m" if python == "cp37" else "")
            if platform.startswith("manylinux_"):
                arch = platform.split("_", 1)[1]
                baseline = "31" if arch == "armv7l" else "17"
                platform = f"manylinux_2_{baseline}_{arch}"
                if baseline == "17":
                    platform += ".manylinux2014_" + arch
                if arch == "i686":
                    platform = "manylinux1_i686.manylinux2014_i686.manylinux_2_17_i686.manylinux_2_5_i686"
                if arch == "armv7l":
                    platform += ".manylinux_2_17_armv7l.manylinux2014_armv7l"
            platform = platform.replace("musllinux_", "musllinux_1_2_").replace("macosx_", "macosx_11_0_")
            wheels.append(Path(f"pyfcstm_native-0.8.0-{python}-{abi}-{platform}.whl"))
        tested = [wheel.name for wheel in wheels]
        verify(job, "0.8.0", wheels, tested)
        assert all_wheels.isdisjoint(wheels)
        all_wheels.update(wheels)
        must_reject(job, wheels[:-1], tested[:-1])
        must_reject(job, wheels + [wheels[-1]], tested)
        must_reject(job, wheels, tested[:-1])
        first = wheels[0].name
        for change in (first.replace("-0.8.0-", "-0.8.1-"), first.replace("-cp", "-pp", 1),
                       first.replace(".whl", ".manylinux_2_17_unknown.whl"),
                       first[:first.rfind("-")] + "-any.whl", first.replace("-cp3", "-abi3-", 2)):
            altered = [Path(change)] + wheels[1:]
            must_reject(job, altered, [wheel.name for wheel in altered])
    assert len(all_wheels) == 97
    print(f"Validated {len(all_wheels)} wheel targets and rejection cases for {len(expected)} platforms")


if __name__ == "__main__":
    main()
