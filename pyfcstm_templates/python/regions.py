"""Prove that Python branch trials cannot publish rejected effects."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from ..analysis.classify import all_integer
from ..analysis.controllers import Controllers
from ..analysis.groups import Mixed
from ..analysis.layout import Unsupported, require
from ..analysis.parallel import supported
from .predicates import predicates


def prepare(machine_layout):
    from .predicates import predicates

    initial = machine_layout.mod_guard
    try:
        machine_layout.mod_guard = predicates(machine_layout, True)
        ready = prepare_live(machine_layout)
    finally:
        if not getattr(machine_layout, "py_mixed_guard", False):
            machine_layout.mod_guard = initial
    return ready


def prepare_live(machine_layout):
    if not machine_layout.plan.regions or len(machine_layout.ordered) >= 2400:
        return False
    if not all_integer(machine_layout, True):
        return False
    if not machine_layout.plan.hooks and not any(
        s.is_pseudo
        or (not s.is_stoppable and not s.regions and s is not machine_layout.root)
        for s in machine_layout.states
    ):
        return False
    try:
        try:
            owner, done = supported(machine_layout, False)
            if done:
                require(
                    not machine_layout.aspects
                    and owner.transitions_from
                    and all(
                        t.to_state is not EXIT_STATE
                        and machine_layout.root.substates[t.to_state].is_stoppable
                        for t in owner.transitions_from
                    ),
                    "nonlocal continuation",
                )
                machine_layout.py_join = True
                return True
            waiting = ()
        except Unsupported:
            # A nested branch may include read-only entry guards and literal event combinations.
            proof = Mixed(machine_layout, False)
            require(
                not proof.fallible or machine_layout.mod_guard,
                "late errors are observable",
            )
            owner = proof.owner
            waiting = tuple(
                machine_layout.ids[s.path]
                for group in proof.region_states
                for s in group
                if not s.is_stoppable
            )
        require(not owner.transitions_from, "completion path")
        for s, g, item in iter_action_items(machine_layout.model):
            if _resolve(item).is_abstract:
                require(
                    g in ("enter", "during")
                    and s.path in machine_layout.ids
                    and s.is_stoppable,
                    "observable candidate prefix",
                )
        for src, init, t in machine_layout.ordered:
            if t.to_state is EXIT_STATE and src is not machine_layout.root:
                require(
                    src.parent.path in machine_layout.ids
                    and src.parent is not machine_layout.root,
                    "group exit",
                )
    except Unsupported:
        # Other hooks keep the established validation-before-notification order.
        return False
    machine_layout.py_mixed_guard = True
    machine_layout.py_waiting = waiting
    return True


def closed_regions(layout):
    """A leaf takes one edge, climbs ancestors, then enters one initial path.

    A region never exits and siblings are visited in declaration order. Exclude
    a branching initial path, partial expressions, observations and pseudo states.
    Ordinary leaf guards are validated independently by the predicate emitter.
    """
    if (
        not layout.plan.regions
        or layout.aspects
        or layout.plan.hooks
        or layout.mod_guard
        or len(layout.ordered) + 2 * len(layout.plan.regions) + 8 >= 960
        or not all_integer(layout)
        or any(s.is_pseudo or len(s.path) >= 48 for s in layout.states)
    ):
        return False
    owners = [s for s in layout.states if s.regions]
    if (
        len(owners) != 1
        or owners[0].parent is not layout.root
        or owners[0].transitions_from
    ):
        return False
    owner = owners[0]
    if owner.list_on_durings(aspect="before", with_ids=True):
        return False
    regions = {r.path for r in layout.plan.regions}
    nested = False
    for s in layout.states:
        if s is layout.root or s is owner or s.is_leaf_state:
            continue
        if (
            s.parent is layout.root
            or len(s.init_transitions) != 1
            or len(s.transitions_from) > 1
        ):
            return False
        nested = True
    for s, init, t in layout.ordered:
        # The active owner never exits. The implicit root exit is unreachable.
        if s is layout.root or s.parent is layout.root:
            continue
        if t.to_state is EXIT_STATE:
            if (
                init
                or s.parent is None
                or s.parent.path in regions
                or s.parent is layout.root
            ):
                return False
            if len(s.parent.transitions_from) != 1:
                return False
        if (init or not s.is_leaf_state) and (
            t.guard is not None or t.event is not None
        ):
            return False
    return nested


def accept(machine_layout):
    if (
        not machine_layout.plan.regions
        or not all_integer(machine_layout, True)
        or machine_layout.mod_guard
        or len(machine_layout.ordered) > 2300
    ):
        return False
    from ..analysis.branches import Local

    try:
        if len([s for s in machine_layout.states if s.regions]) > 1:
            from ..analysis.controllers import Subtrees

            graph = Subtrees(machine_layout, False)
            require(len(machine_layout.plan.regions) < 200, "nested work budget")
            machine_layout.full_local = True
            machine_layout.py_waiting = ()
            return True
        graph = Local(machine_layout, False)
        entry = (
            graph.main is not machine_layout.root
            or graph.conditional
            or bool(graph.stages[graph.owner.path, "during_before"])
        )
        # Region and owner/root scopes are flushed by _finish_branch and
        # _flush_after_aspects respectively. Other scoped epilogues are opaque.
        require(
            not any(
                g.startswith("aspect")
                and s.path in machine_layout.ids
                and s is not graph.owner
                and s is not machine_layout.root
                for s, g, _ in iter_action_items(machine_layout.model)
            ),
            "nonlocal after stages",
        )
        steps = 8
        for i, r in enumerate(machine_layout.plan.regions):
            lengths = []
            for s in [r] + graph.units[i]:
                for path, done in graph.rows(r, s, allow_exit=graph.join is not None):
                    lengths.append(2 * len(path) + 2)
                    require(not done or s.is_stoppable, "pending exit")
            steps += max(lengths)
        require(steps < 850, "shared work bound")
    except Unsupported:
        # Fallible, cyclic or nonlocal branches keep the reference checked kernel.
        return False
    machine_layout.full_local = True
    machine_layout.guard_entry = entry
    machine_layout.py_join = graph.join is not None
    machine_layout.py_waiting = tuple(
        machine_layout.ids[s.path]
        for s in machine_layout.states
        if not s.is_stoppable and s is not graph.owner and s is not machine_layout.root
    )
    return True


def accept_modes(layout):
    # An ordinary cycle begins in a leaf or an ordered group with independent
    # stacks. A completed local frame stays inert. Only the last completing
    # branch can affect the enclosing mode. Its continuation must resolve to
    # a leaf, possibly through one statically checked transient gate.
    if not layout.plan.regions or len(layout.ordered) >= 2400:
        return False
    previous, native_proof = layout.mod_guard, layout.native_proof
    confirmed = False
    try:
        layout.native_proof = True
        layout.mod_guard = predicates(layout, True)
        require(all_integer(layout, True), "action preconditions")
        graph = Controllers(layout, False)
        require(not graph.links and graph.max_steps < 860, "nonlocal work")
        require(not layout.root.is_pseudo and not layout.root.is_stoppable, "root type")
        confirmed = True
    except Unsupported:
        # Unsupported is raised for conditional entries, side effects on
        # rejected pseudo prefixes and unbounded or dynamic continuations.
        return False
    finally:
        layout.native_proof = native_proof
        if not confirmed:
            layout.mod_guard = previous
    if confirmed:
        layout.full_local = True
        layout.py_join = any(s.transitions_from for s in graph.owners)
        layout.py_waiting = ()
    return confirmed
