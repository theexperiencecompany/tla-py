"""A sync action marks a user notified, then sends; a send that fails leaves the mark with nothing sent."""

import tla_py as tla


class Mailer:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, to: str) -> None:
        self.sent.append(to)


def _audit(event: str) -> None:
    """Writes to an external audit log; nothing here keeps state."""


mailer = Mailer()
tla.environment(mailer, _audit)
marked: list[str] = []


@tla.max_calls(1)
def notify() -> None:
    marked.append("ana")
    _audit("notify")
    mailer.send("ana")


def every_mark_was_sent() -> bool:
    return all(user in mailer.sent for user in marked)
