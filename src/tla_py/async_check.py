"""Check a model that runs async calls: set up the event loop and the stand-ins, then search."""

import warnings
from dataclasses import dataclass, field

from tla_py.fingerprint import UnsupportedValueError
from tla_py.liveness import Tracker
from tla_py.loop import CheckedLoop
from tla_py.model import Model
from tla_py.named_state import NamedState
from tla_py.orders import search_fewer_orders
from tla_py.realcode import environment_of
from tla_py.schedule import Transition
from tla_py.search import Search
from tla_py.tasks import ReplayDivergedError, Run, UnkeyableValueError
from tla_py.verdict import Outcome, Result
from tla_py.walks import DrawsMatterError, KeyOrderMattersError, NamesMatterError, WalkAgainError, Walker


def check_async(
    model: Model,
    *,
    is_strict_throws: bool,
    should_check_deadlock: bool,
    max_states: int,
    max_tasks: int,
    max_faults: int = 1,
    max_clock_steps: int = 1,
    crashes: bool = False,
    expected: tuple[type[BaseException], ...] = (),
    every_order: bool = False,
    skip_orders: bool = False,
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state.

    every_order lets library tasks overtake each other; skip_orders leaves out orders that can't change the verdict.
    """
    environment = environment_of(model.module)
    loop = CheckedLoop()
    # Each is taken to be so until a step or a rule shows it isn't; then the search starts again. Without a stand-in
    # that tells its keys apart, any call may touch what any other does, and there is next to nothing to skip.
    assumed = Assumptions(is_skipping=skip_orders and environment is not None and bool(environment.keyed()))
    if assumed.is_skipping:
        assumed.stop_skipping(_why_every_order(model))
    named_state = NamedState(model) if assumed.is_skipping else None
    if named_state is not None and named_state.unseen:
        assumed.stop_skipping(f"tla-py doesn't see all that changes in {named_state.unseen}")

    def new_run(initial: int, schedule: tuple[Transition, ...]) -> Run:
        return Run.replay(
            model,
            loop,
            max_tasks,
            initial,
            schedule,
            max_faults=max_faults,
            max_clock_steps=max_clock_steps,
            crashes=crashes,
            expected=expected,
            every_order=every_order,
            keys_names=assumed.draws_matter,
            shows_all=assumed.is_skipping,
        )

    if environment is not None:
        # First, as it may make a stand-in's empty parts, which are then restored with the rest.
        environment.tell_keys_apart(skip_orders)
        environment.capture()

    def search() -> Result:
        if environment is not None:
            environment.tell_keys_apart(assumed.is_skipping, ignores_order=not assumed.key_order_matters)
        tracker = Tracker(model)
        walker = Walker(
            model,
            tracker,
            new_run,
            is_strict_throws=is_strict_throws,
            names_matter=assumed.names_matter,
            draws_matter=assumed.draws_matter,
            key_order_matters=assumed.key_order_matters,
            named_state=named_state if assumed.is_skipping else None,
        )
        every = Search(model, tracker, walker, should_check_deadlock, max_states, why_every_order=assumed.why)
        return search_fewer_orders(every) if assumed.is_skipping else every.run()

    def search_until_sure() -> Result:
        while True:
            if named_state is not None and (stuck := named_state.put_back()):
                raise UnkeyableValueError(
                    f"a step changed {stuck}, which tla-py can't put back to search again; take every order from the "
                    "start with --every-state"
                )
            try:
                return search()
            except WalkAgainError as error:
                assumed.correct(error)
            except (ReplayDivergedError, UnkeyableValueError, UnsupportedValueError):
                if not assumed.is_skipping:
                    raise
                # It may be about something only a search that skips orders keys; the other one tells.
                assumed.stop_skipping("some of the state can't be compared as closely as that takes")

    try:
        with warnings.catch_warnings():
            # A discarded replay drops coroutines the code made to await later; that is no warning about the code.
            warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)
            found = search_until_sure()
            if not assumed.is_skipping or found.outcome is Outcome.PASSED:
                return found
            # The shortest way to a broken rule may be one of the orders skipped, and so may be the one way there
            # that is short enough for max_states.
            assumed = Assumptions(is_skipping=False)
            every = search_until_sure()
            if found.outcome is Outcome.BOUND or every.outcome not in (Outcome.PASSED, Outcome.BOUND):
                return every
            # It gave up before it got there; the trace found first is as real.
            found.may_be_shorter = True
            return found
    finally:
        loop.close()
        # Leave the module and its stand-ins as loading found them, so loading it again starts from the same state.
        model.restore(model.initial_states[0])
        if environment is not None:
            environment.restore()
            environment.tell_keys_apart(False)


@dataclass
class Assumptions:
    """What makes a search shorter for as long as nothing in the model shows it isn't so."""

    # Whether orders of steps that can't matter are skipped; and when they aren't, though asked for, why.
    is_skipping: bool
    why: str = ""
    names_matter: bool = False
    draws_matter: bool = False
    key_order_matters: bool = field(init=False)

    def __post_init__(self) -> None:
        self.key_order_matters = not self.is_skipping

    def stop_skipping(self, why: str) -> None:
        if why:
            self.is_skipping, self.key_order_matters, self.why = False, True, why

    def correct(self, error: WalkAgainError) -> None:
        match error:
            case NamesMatterError():
                self.names_matter = True
                self.draws_matter |= isinstance(error, DrawsMatterError)
            case KeyOrderMattersError():
                self.key_order_matters = True
            case _:
                self.stop_skipping(str(error))


def _why_every_order(model: Model) -> str:
    """What a model declares that depends on more than the states reached; empty when nothing does."""
    if model.declarations.has_liveness or model.declarations.step_rules:
        return "the model declares a property about steps or about the future"
    if model.untouched.clear_caches:
        return "tla-py doesn't see all that changes in a functools cache"
    return ""
