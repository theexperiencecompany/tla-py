"""A schedule: the steps of one behaviour in order, and the text --replay reads them from."""

from dataclasses import dataclass

from tla_py.model import Action, Model


@dataclass(frozen=True)
class Start:
    action: Action
    arguments: tuple[object, ...]
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Resume:
    slot: int
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Call:
    action: Action
    arguments: tuple[object, ...]
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Settle:
    """The I/O request a task waits on is answered: the stand-in runs it, or it fails."""

    slot: int
    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Tick:
    """Logical time passes to the next moment a stand-in changes by itself, such as a key expiring."""

    choices: tuple[int, ...] = ()


@dataclass(frozen=True)
class Fire:
    """Logical time passes to the next timer (asyncio.timeout, wait_for, call_later), which fires."""

    index: int = 0
    choices: tuple[int, ...] = ()


Transition = Start | Resume | Call | Settle | Tick | Fire


SCHEDULE_SEPARATOR = "; "


def format_schedule(initial: int, schedule: tuple[Transition, ...]) -> str:
    """Write a schedule as text that --replay reads back: one token per transition."""
    tokens = [f"init {initial}"]
    for transition in schedule:
        match transition:
            case Start(action=action, arguments=arguments) | Call(action=action, arguments=arguments):
                verb = "start" if isinstance(transition, Start) else "call"
                written = f"{verb} {action.name} {action.argument_lists.index(arguments)}"
            case Resume(slot=slot):
                written = f"resume {slot}"
            case Settle(slot=slot):
                written = f"settle {slot}"
            case Tick():
                written = "tick"
            case Fire(index=index):
                written = f"fire {index}"
        if transition.choices:
            written += " !" + ",".join(map(str, transition.choices))
        tokens.append(written)
    return SCHEDULE_SEPARATOR.join(tokens)


def parse_schedule(model: Model, text: str) -> tuple[int, tuple[Transition, ...]]:
    """Read a schedule format_schedule wrote, against the same model."""
    actions = {action.name: action for action in model.actions}
    initial = 0
    transitions: list[Transition] = []
    for raw in text.split(";"):
        token = raw.strip()
        if not token:
            continue
        words, _, picked = token.partition(" !")
        choices = tuple(int(choice) for choice in picked.split(",")) if picked else ()
        verb, *rest = words.split()
        if verb == "init":
            initial = int(rest[0])
        elif verb in ("start", "call"):
            action = actions.get(rest[0])
            if action is None:
                raise ValueError(f"the schedule names {rest[0]}, which is not an action of {model.path.name}")
            arguments = action.argument_lists[int(rest[1])]
            kind = Start if verb == "start" else Call
            transitions.append(kind(action, arguments, choices))
        elif verb == "resume":
            transitions.append(Resume(int(rest[0]), choices))
        elif verb == "settle":
            transitions.append(Settle(int(rest[0]), choices))
        elif verb == "tick":
            transitions.append(Tick(choices))
        elif verb == "fire":
            transitions.append(Fire(int(rest[0]) if rest else 0, choices))
        else:
            raise ValueError(f"can't read {token!r} as a step of a schedule")
    return initial, tuple(transitions)
