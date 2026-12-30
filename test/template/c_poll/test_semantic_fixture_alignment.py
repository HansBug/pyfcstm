import pytest

from test.testings.native_semantic_alignment import (
    GENERATED_C_POLL_ALIGNMENT,
    iter_native_semantic_cases,
    run_native_alignment_case_subprocess,
)


@pytest.mark.unittest
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize(
    "case",
    # The shared generated-runtime subset, plus the region corpus once the
    # template declares the ``region`` feature.
    iter_native_semantic_cases("c_poll"),
    ids=lambda case: case.id,
)
def test_generated_c_poll_alignment_semantic_fixture(case, compact):
    result = run_native_alignment_case_subprocess(GENERATED_C_POLL_ALIGNMENT, case.id, compact=compact)

    assert result.status == "passed", result.message
    assert result.classification is None
