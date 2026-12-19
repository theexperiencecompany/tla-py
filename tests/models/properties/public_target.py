"""A public leads_to target is also an invariant, as an exported function is in TLA-ts: here it fails at once."""

import tla_py as tla

done = False


@tla.fair
def finish() -> None:
    global done
    done = True


def is_done() -> bool:
    return done


@tla.leads_to(is_done)
def started() -> bool:
    return True
