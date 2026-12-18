from typing import Literal

Account = Literal["alice", "bob"]

balances = {"alice": 2, "bob": 2}


def transfer(source: Account, target: Account, amount: Literal[1, 2]) -> None:
    if balances[source] < amount:
        return
    balances[source] -= amount
    balances[target] += amount


def no_overdraft() -> bool:
    return balances["alice"] >= 0 and balances["bob"] >= 0
