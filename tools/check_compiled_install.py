"""Check real installed wheels and ensure the opt-in suite executed."""

import argparse
import sys
from pathlib import Path
from xml.etree import ElementTree


def smoke():
    """Run with python -I outside the checkout to avoid source-tree imports."""
    import pyfcstm.simulate as sim
    import pyfcstm_native._driver as driver
    from pyfcstm.dsl import parse_with_grammar_entry
    from pyfcstm.model import parse_dsl_node_to_state_machine

    root = Path(__file__).resolve().parents[1]
    for module in (sim, driver):
        path = Path(module.__file__).resolve()
        if root in path.parents:
            raise RuntimeError(f"Expected a wheel installation, imported {path}")
        print(path)
    model = parse_dsl_node_to_state_machine(parse_with_grammar_entry("""
        input int speed;
        output int total = 0;
        state Meter {
            state Running { during { total = total + speed; } }
            [*] -> Running;
        }
    """, "state_machine_dsl"))
    with sim.CompiledSimulationFactory(model) as factory:
        with factory.create(input_source={"speed": 7}, history_size=0) as rt:
            rt.cycle()
            if rt.outputs["total"] != 7 or rt.cycle_count != 1:
                raise RuntimeError("Installed simulation returned incorrect values")
            print(factory.build_info)


def check_tests(filename):
    """Reject a missing native marker or an empty semantic fixture run."""
    tests = ElementTree.parse(filename).findall(".//testcase")
    passed = {case.attrib["name"] for case in tests
              if not any(child.tag in ("skipped", "error", "failure") for child in case)}
    for name in ("test_only_committed_transitions_are_visible", "test_interleaved_instances",
                 "test_auto_uses_system_before_packaged_zig", "test_explicit_pip_zig"):
        if name not in passed:
            raise RuntimeError(f"Required native check did not run successfully: {name}")
    if sys.platform.startswith("linux"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from test.testings.native_semantic_alignment import iter_native_semantic_cases

        required = {f"test_compiled_simulation_alignment[{case.id}]"
                    for case in iter_native_semantic_cases("c")}
        if not required or required - passed:
            raise RuntimeError(f"Missing successful semantic fixtures: {sorted(required - passed)}")
        print(f"Verified {len(required)} compiled fixture results")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group(required=True)
    choices.add_argument("--smoke", action="store_true")
    choices.add_argument("--tests", type=Path)
    args = parser.parse_args()
    if args.smoke:
        smoke()
    else:
        check_tests(args.tests)


if __name__ == "__main__":
    main()
