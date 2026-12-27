"""Only one outgoing use per sampled event in a flat indexed state."""


def unique(machine_layout):
    # Called exclusively inside the indexed stable-source case. Each execution
    # runs exactly one of these lists. Reject duplicates within that list.
    for s in machine_layout.states:
        if not s.is_stoppable:
            continue
        ids = [
            machine_layout.plan.event_id(t.event)
            for t in s.transitions_from
            if t.event is not None
        ]
        if len(ids) != len(set(ids)):
            return False
    return bool(machine_layout.plan.events)
