"""Check a model that runs async calls: set up the event loop and the stand-ins, then search."""

import contextlib
import warnings
from dataclasses import dataclass

from tla_py.determinism import ThreadStartError
from tla_py.fingerprint import UnsupportedValueError
from tla_py.liveness import Tracker
from tla_py.loop import CheckedLoop
from tla_py.model import Model
from tla_py.named_state import NamedState
from tla_py.orders import search_fewer_orders
from tla_py.outside import UntrackedStateError
from tla_py.realcode import EnvironmentDeclarationError, environment_of
from tla_py.replay import ScheduleError, replay
from tla_py.schedule import Transition
from tla_py.search import Search
from tla_py.tasks import ReplayDivergedError, Run, UnkeyableValueError, UnschedulableAwaitError
from tla_py.verdict import ModelBehaviorError, Outcome, Result
from tla_py.walks import (
    DrawsMatterError,
    KeyOrderMattersError,
    NamesMatterError,
    OpenWorkMattersError,
    WalkAgainError,
    Walker,
)

# What tla-py raises on code it can't check.
UNCHECKABLE = (
    UnschedulableAwaitError,
    UnkeyableValueError,
    ReplayDivergedError,
    EnvironmentDeclarationError,
    UnsupportedValueError,
    ThreadStartError,
    UntrackedStateError,
)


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
    looks_past_bound: bool = False,
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state.

    every_order lets library tasks overtake each other; skip_orders leaves out orders that shouldn't matter.
    looks_past_bound does so too, but only to look for bugs once the search of every order stopped at max_states.
    """
    limits = {
        "max_tasks": max_tasks,
        "max_faults": max_faults,
        "max_clock_steps": max_clock_steps,
        "crashes": crashes,
        "expected": expected,
        "every_order": every_order,
    }
    searches = _Searches(model, is_strict_throws, should_check_deadlock, max_states, limits)
    try:
        with warnings.catch_warnings():
            # A discarded replay drops coroutines the code made to await later; that is no warning about the code.
            warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)
            if skip_orders:
                return searches.skipping_first()
            every = searches.every_order()
            return searches.past_bound(every) if looks_past_bound and every.outcome is Outcome.BOUND else every
    finally:
        searches.close()


@dataclass
class Assumptions:
    """What makes a search shorter for as long as nothing in the model shows it isn't so."""

    # Whether orders of steps that shouldn't matter are skipped.
    is_skipping: bool
    names_matter: bool = False
    draws_matter: bool = False
    key_order_matters: bool = False
    open_work_matters: bool = False

    def correct(self, error: WalkAgainError) -> None:
        match error:
            case NamesMatterError():
                self.names_matter = True
                self.draws_matter |= isinstance(error, DrawsMatterError)
            case KeyOrderMattersError():
                self.key_order_matters = True
            case OpenWorkMattersError():
                self.open_work_matters = True
            case _:
                raise error


class _Searches:
    """The searches of one model: of every order of its steps, and of fewer."""

    def __init__(
        self,
        model: Model,
        is_strict_throws: bool,
        should_check_deadlock: bool,
        max_states: int,
        limits: dict[str, object],
    ) -> None:
        self.model = model
        self.is_strict_throws = is_strict_throws
        self.should_check_deadlock = should_check_deadlock
        self.max_states = max_states
        self.limits = limits
        self.environment = environment_of(model.module)
        self.loop = CheckedLoop()
        # Why no order can be skipped; empty when some may.
        self.why_every_order = self._why_every_order()
        # As it is before the first step, so that a second search can start from the same.
        self.named_state = None if self.why_every_order else NamedState(model)
        if self.named_state is not None and self.named_state.unseen:
            self.why_every_order = f"tla-py doesn't see all that changes in {self.named_state.unseen}"
        if self.environment is not None:
            # First, as it may make a stand-in's empty parts, which are then restored with the rest.
            self.environment.tell_keys_apart(not self.why_every_order)
            self.environment.capture()

    def close(self) -> None:
        self.loop.close()
        self._leave_as_found()

    def every_order(self) -> Result:
        # A rule about a step is given the state before it, where nothing notices that it looks at every key.
        sees_key_order = bool(self.model.declarations.step_rules)
        return self._until_sure(Assumptions(is_skipping=False, key_order_matters=sees_key_order))

    def skipping_first(self) -> Result:
        """Skip orders; when that passes no verdict, or can't be done, search every order as well."""
        found = None
        if not self.why_every_order:
            try:
                found = self._until_sure(Assumptions(is_skipping=True))
            except WalkAgainError as error:
                self.why_every_order = str(error)
            except (UnkeyableValueError, UnsupportedValueError):
                # It may be about something only a search that skips orders keys; the other one tells.
                self.why_every_order = "some of the state can't be compared as closely as skipping orders takes"
        if found is not None and found.outcome is Outcome.PASSED:
            return found
        if self.named_state is not None and (stuck := self.named_state.put_back()):
            raise UnkeyableValueError(
                f"a step changed {stuck}, which tla-py can't put back to search again: leave out --skip-orders"
            )
        # The shortest way to a broken rule may be one of the orders skipped.
        every = self.every_order()
        every.why_every_order = self.why_every_order
        is_silent = every.outcome in (Outcome.PASSED, Outcome.BOUND)
        return self._with_what_skipping_found(every, found) if found is not None and is_silent else every

    def past_bound(self, every: Result) -> Result:
        """Look for a bug further on by skipping orders. Whatever that says, the search of every order is incomplete."""
        if self.why_every_order or self.named_state is None:
            return every
        # Where it can't be done, what there is to say has been said.
        with contextlib.suppress(WalkAgainError, ModelBehaviorError, *UNCHECKABLE):
            if not self.named_state.put_back():
                return self._with_what_skipping_found(every, self._until_sure(Assumptions(is_skipping=True)))
        return every

    def _with_what_skipping_found(self, every: Result, fewer: Result) -> Result:
        """The bug only a search that skips orders got to, run once more; else what the search of every order says."""
        if fewer.outcome in (Outcome.PASSED, Outcome.BOUND):
            every.skipping_found_nothing = True
            return every
        if not self._is_real(fewer):
            raise ReplayDivergedError(
                f"skipping orders led to a broken rule ({fewer.message}) that running the same steps again doesn't "
                "break: code under check keeps state tla-py doesn't restore (declare it with tla_py.state(...))"
            )
        fewer.may_be_shorter = True
        return fewer

    def _is_real(self, found: Result) -> bool:
        """Whether the steps to a broken rule break it when they are run once more, from the start."""
        if self.named_state is None or self.named_state.put_back():
            return False
        self._leave_as_found()
        try:
            again = replay(self.model, found.replay, is_strict_throws=self.is_strict_throws, **self.limits)
        except ScheduleError:
            return False
        # That no step leads out of a state is known from taking each, which a replay of the way there doesn't.
        return again.outcome is (Outcome.PASSED if found.outcome is Outcome.DEADLOCK else found.outcome)

    def _until_sure(self, assumed: Assumptions) -> Result:
        """Search, again for as long as a step or a rule shows that something assumed isn't so."""
        while True:
            try:
                return self._search(assumed)
            except WalkAgainError as error:
                assumed.correct(error)
                if self.named_state is not None:
                    self.named_state.put_back()

    def _search(self, assumed: Assumptions) -> Result:
        def new_run(initial: int, schedule: tuple[Transition, ...]) -> Run:
            return Run.replay(
                self.model,
                self.loop,
                initial=initial,
                schedule=schedule,
                keys_names=assumed.draws_matter,
                shows_all=assumed.is_skipping,
                counts_open_work=assumed.open_work_matters,
                **self.limits,
            )

        if self.environment is not None:
            is_watched = assumed.is_skipping or not assumed.key_order_matters
            self.environment.tell_keys_apart(is_watched, ignores_order=not assumed.key_order_matters)
        tracker = Tracker(self.model)
        walker = Walker(
            self.model,
            tracker,
            new_run,
            is_strict_throws=self.is_strict_throws,
            names_matter=assumed.names_matter,
            draws_matter=assumed.draws_matter,
            key_order_matters=assumed.key_order_matters,
            open_work_matters=assumed.open_work_matters or assumed.is_skipping,
            named_state=self.named_state if assumed.is_skipping else None,
        )
        search = Search(self.model, tracker, walker, self.should_check_deadlock, self.max_states)
        return search_fewer_orders(search) if assumed.is_skipping else search.run()

    def _why_every_order(self) -> str:
        """What in a model means that no order can be skipped; empty when nothing does."""
        if self.environment is None or not self.environment.keyed():
            return "without a Redis stand-in, tla-py can't tell which steps meet"
        if self.model.declarations.has_liveness or self.model.declarations.step_rules:
            return "the model declares a property about steps or about the future"
        if self.model.untouched.clear_caches:
            return "tla-py doesn't see all that changes in a functools cache"
        return ""

    def _leave_as_found(self) -> None:
        """Put the module and its stand-ins as loading left them, so whatever comes next starts from the same state."""
        self.model.restore(self.model.initial_states[0])
        if self.environment is not None:
            self.environment.restore()
            self.environment.tell_keys_apart(False)
