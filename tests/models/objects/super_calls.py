"""super() reaches the next class in the receiver's MRO: Savings adds a bonus, then runs Account's deposit."""

from typing import Literal


class Base:
    def __init__(self) -> None:
        super().__init__()
        self.ready = True


class Account(Base):
    def __init__(self, owner: str) -> None:
        super().__init__()
        self.owner = owner
        self.balance = 0

    def deposit(self, amount: int) -> int:
        self.balance += amount
        return self.balance


class Savings(Account):
    def __init__(self, owner: str) -> None:
        super().__init__(owner)
        self.bonus = 1

    def deposit(self, amount: int) -> int:
        return super().deposit(amount + self.bonus)


account: Account | None = None


def open_account(kind: Literal["plain", "savings"]) -> None:
    global account
    if account is not None:
        return
    account = Account("a") if kind == "plain" else Savings("a")


def deposit(amount: Literal[1, 2]) -> None:
    if account is None or account.balance > 4:
        return
    account.deposit(amount)


def balance_stays_small() -> bool:
    return account is None or (account.ready and account.balance <= 6)
