from typing import Literal

accounts = [{"owner": "alice", "balance": 2}, {"owner": "bob", "balance": 2}]


def close(owner: Literal["alice", "bob"]) -> None:
    global accounts
    if len(accounts) == 1:
        return
    accounts = [account for account in accounts if account["owner"] != owner]


def alice_balance() -> int:
    return next(account for account in accounts if account["owner"] == "alice")["balance"]
