"""Two names hold one account: a deposit through one is seen through the other."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass
class Account:
    owner: str
    balance: int = 0
    history: list[int] = field(default_factory=list)


class Bank:
    def __init__(self) -> None:
        self.accounts = {}

    def open(self, name: str) -> Account:
        account = Account(name)
        self.accounts[name] = account
        return account

    def total(self) -> int:
        return sum(account.balance for account in self.accounts.values())


bank = Bank()
alice = bank.open("alice")


def deposit(amount: Literal[1, 2]) -> None:
    if alice.balance < 3:
        alice.balance += amount
        alice.history.append(amount)


def shared_view_sees_deposit() -> bool:
    return bank.accounts["alice"].balance == alice.balance


def total_small() -> bool:
    return bank.total() < 4
