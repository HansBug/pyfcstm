"""Bound private diagnostic storage without changing any public error reports."""

import re

from pyfcstm.utils import to_c_path_identifier

# Generated diagnostic strings contain no literal newlines. Adjacent fragments
# count as one message. Counting escaped characters without decoding is safe.
_STRINGS = re.compile(r'(?:"(?:[^"\\\n]|\\.)*"[ \t\r\n]*)+')
_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')


class ErrorSpace:
    def __init__(self, layout, poll):
        # The public configuration error struct holds at most 159 bytes plus NUL.
        # Its prefix plus payload fits 192, including the terminating NUL.
        self.bound = 192
        m = layout.cls
        self.record(
            "Machine is not initialized; call "
            + m
            + "_init(...) or "
            + m
            + "_hot_start(...) before cycle()."
        )
        for name in layout.model.defines:
            self.record("Initial value for " + name + " must be finite")
        for state in layout.states:
            if state.regions:
                self.record(
                    "All regions are Done at '"
                    + ".".join(state.path)
                    + "'; a finished owner cannot be hot-started."
                )
        if poll:
            self.record(
                "Event checks are not mounted for this c_poll runtime. Call "
                + m
                + "_set_event_checks(...) with all generated check_xxx fields populated before cycle()."
            )
            self.record(
                "Event checks are required before cycle(). Call "
                + m
                + "_set_event_checks(...) with a complete generated event-check table."
            )
            for event in layout.plan.events:
                name = "check_" + to_c_path_identifier(event.split("."))
                self.record(
                    "Missing required event check function: "
                    + m
                    + "EventChecks."
                    + name
                    + "."
                )

    def record(self, text):
        # For implementation-defined numeric formatting, retain the original
        # buffer. No locale or floating-point printing assumptions are needed.
        if "%.15g" in text or not text.isascii():
            self.bound = 512
        else:
            self.bound = max(self.bound, len(text) + 1 + 22 * text.count("%d"))

    def include(self, block):
        """Account for literals where each private helper or action is lowered."""
        if self.bound >= 512 or ("set_error(" not in block and "_fail(" not in block):
            return
        for match in _STRINGS.finditer(block):
            self.record("".join(_LITERAL.findall(match[0])))

    def bytes(self):
        return min(512, ((self.bound + 7) // 8) * 8)
