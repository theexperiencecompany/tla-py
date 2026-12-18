accounts = ["alice", "bob"]


def close() -> None:
    if accounts:
        accounts.pop()


def first_account() -> str:
    if not accounts:
        raise LookupError("no accounts left")
    return accounts[0]
