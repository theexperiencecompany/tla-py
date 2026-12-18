locked = False


def try_lock() -> bool:
    global locked
    if locked:
        return False
    locked = True
    return True


def unlock() -> None:
    global locked
    locked = False
