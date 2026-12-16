"""Use the same fixture selection and reporting entry point as generated C."""

import pytest

from test.testings.native_semantic_alignment import (
    COMPILED_SIMULATION_ALIGNMENT,
    iter_native_semantic_cases,
    run_native_alignment_case,
)
from test.testings.native_toolchain_alignment.profiles import native_toolchain_enabled


def pytest_generate_tests(metafunc):
    if "case" in metafunc.fixturenames:
        cases = iter_native_semantic_cases("c") if native_toolchain_enabled(metafunc.config) else []
        metafunc.parametrize("case", cases, ids=[case.id for case in cases])


@pytest.mark.native_toolchain
@pytest.mark.unittest
def test_compiled_simulation_alignment(case):
    result = run_native_alignment_case(COMPILED_SIMULATION_ALIGNMENT, case)
    assert result.status == "passed", result.message
    assert result.classification is None
