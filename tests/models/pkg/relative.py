from .helper import LIMIT

tool = lambda: None
exported_text = "not a function"
__all__ = ["exported_text", "keyword_only", "pick", "tool"]
total = 0


def pick(items: list[int] | None) -> None:
    global total
    total += len(items or [])


def keyword_only(*, amount: int) -> None:
    if amount > LIMIT:
        raise ValueError(amount)
    global total
    total += amount
    assert total < 6
