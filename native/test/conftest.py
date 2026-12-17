"""Small pytest suite for the installed CPython driver and one host model."""

import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from time import perf_counter

import pytest


def pytest_addoption(parser):
    parser.addoption("--driver-model", type=Path, help="Pre-rendered model directory for an isolated wheel test")
    parser.addoption("--driver-wheel", type=Path, help="Verify this installed artifact and require the entire suite")


class _WheelReport:
    """Record every collected case before pytest filters or skips any of them."""

    def __init__(self, wheel):
        self.wheel = wheel
        self.start = perf_counter()
        self.collected = set()
        self.passed = set()
        self.build_seconds = None

    def pytest_itemcollected(self, item):
        self.collected.add(item.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed:
            self.passed.add(report.nodeid)

    def pytest_sessionfinish(self, session, exitstatus):
        if exitstatus:
            return
        if not self.passed or self.collected != self.passed or self.build_seconds is None:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            print("\nThe wheel must run the complete native driver test suite")
            return
        result = dict(wheel=self.wheel.name, pytest=pytest.__version__, passed=len(self.passed),
                      compile_seconds=self.build_seconds,
                      test_seconds=perf_counter() - self.start - self.build_seconds)
        print("\nPYFCSTM_WHEEL_TESTED", json.dumps(result), flush=True)


def pytest_configure(config):
    wheel = config.getoption("--driver-wheel")
    if wheel:
        config.pluginmanager.register(_WheelReport(wheel), "driver-wheel-report")


def _check_installed(wheel):
    from pyfcstm_native import _driver

    assert _driver.release_version() == wheel.name.split("-")[1]
    binary = Path(_driver.__file__).resolve()
    assert Path(sys.prefix).resolve() in binary.parents, binary
    with zipfile.ZipFile(wheel) as archive:
        assert archive.read("pyfcstm_native/" + binary.name) == binary.read_bytes()


def _compile(source, work):
    if os.name == "nt":
        command = ["cl", "/nologo", "/LD", "/O2", "/std:c11", "/utf-8", str(source), "/Fe:model.dll"]
        result = "model.dll"
    else:
        shared = "-dynamiclib" if sys.platform == "darwin" else "-shared"
        command = ["cc", "-O3", "-std=c99", "-fPIC", shared, str(source), "-lm", "-o", "model.so"]
        result = "model.so"
    subprocess.run(command, cwd=str(work), check=True)
    return str(work / result)


@pytest.fixture(scope="session")
def driver_image(pytestconfig, tmp_path_factory):
    """Compile one shared library. Wheel tests need only pytest and the host C compiler."""
    work = tmp_path_factory.mktemp("driver")
    directory = pytestconfig.getoption("--driver-model")
    report = pytestconfig.pluginmanager.get_plugin("driver-wheel-report")
    if report:
        _check_installed(report.wheel)
    if directory is None:
        # Developers running from the repository can use its installed C template.
        from pyfcstm.model import load_state_machine_from_file
        from pyfcstm.simulate.compiled._render import render_model

        directory = work / "source"
        render_model(load_state_machine_from_file(str(Path(__file__).with_name("driver.fcstm"))), directory)
    key, layout = re.findall(r'"([0-9a-f]{64})"', (directory / "stamp.h").read_text(encoding="ascii"))
    before = perf_counter()
    model = _compile((directory / "model.c").resolve(), work)
    if report:
        report.build_seconds = perf_counter() - before
    return model, key, layout


@pytest.fixture
def library(driver_image):
    from pyfcstm_native import _driver
    return _driver.open_model(*driver_image)
