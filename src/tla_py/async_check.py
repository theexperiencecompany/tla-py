"""Check a model that runs async calls: set up the event loop and the stand-ins, then search."""

import warnings

from tla_py.liveness import Tracker
from tla_py.loop import CheckedLoop
from tla_py.model import Model
from tla_py.realcode import environment_of
from tla_py.schedule import Transition
from tla_py.search import Search
from tla_py.tasks import Run
from tla_py.verdict import Result
from tla_py.walks import NamesMatterError, Walker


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
) -> Result:
    """Start every async action with every argument list, and resume every task, from every reachable state."""
    environment = environment_of(model.module)
    if environment is not None:
        environment.capture()
    loop = CheckedLoop()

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
        )

    def search(*, names_matter: bool) -> Result:
        tracker = Tracker(model)
        walker = Walker(model, tracker, new_run, is_strict_throws=is_strict_throws, names_matter=names_matter)
        return Search(model, tracker, walker, should_check_deadlock, max_states).run()

    try:
        with warnings.catch_warnings():
            # A discarded replay drops coroutines the code made to await later; that is no warning about the code.
            warnings.filterwarnings("ignore", "coroutine .* was never awaited", RuntimeWarning)
            try:
                return search(names_matter=False)
            except NamesMatterError:
                return search(names_matter=True)
    finally:
        loop.close()
        # Leave the module and its stand-ins as loading found them, so loading it again starts from the same state.
        model.restore(model.initial_states[0])
        if environment is not None:
            environment.restore()
