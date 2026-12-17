"""Fixed workload matrix for the installed-package comparison."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE.parents[1] / "test" / "fixtures" / "simulate_semantics" / "cases"
MODELS = (
    "region_controller_interlock_prototype_trace",
    "input_calculation",
    "multiple_inputs_latched_output",
    "region_inputs_are_sampled_once_for_all_regions",
    "event_duplicate_inputs_preserve_public_state",
)
PROFILES = {
    "smoke": (1, 1, 1 << 15),
    "host": (1, 3, 1 << 18),
    "release": (3, 9, 1 << 20),
}
PRIMARY = {(n, size) for n in (256, 4096) for size in (16, 128)}
EXTRA = {(n, size) for n in (1, 16, 256, 4096) for size in (1, 16, 128, 0)} - PRIMARY
COMPILERS = ("gcc", "clang", "zig")


def case_lengths(count, length, pair):
    """Rotate the one-case mixed workload across pairs, including empty segments."""
    if length:
        return [length] * count
    sizes = (1, 16, 128, 0)
    return [sizes[(index + (pair if count == 1 else 0)) % 4] for index in range(count)]


def expected(profile):
    required = set()
    for name in MODELS:
        required.add(("binding", name, "feedback"))
        required.add(("many", name, "continuous"))
        for count, size in PRIMARY:
            required.add(("cases", name, f"{count}x{size}"))
        if profile == "release":
            required.add(("observed", name, "256x16-step-trace"))
            required.add(("observed", name, "256x16-step-trace-repeated"))
            for count, size in EXTRA:
                required.add(("small", name, f"{count}x{size or 'mix'}"))
            for compiler in COMPILERS:
                required.add(("build", name, compiler))
    return required
