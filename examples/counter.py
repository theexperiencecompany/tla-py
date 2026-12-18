count = 0


def increment() -> None:
    global count
    count += 1


def small() -> bool:
    return count < 3
