from collections import deque

HANDLERS = {"a": print}
QUEUE = deque([1])
count = 0


def bump() -> None:
    global count
    count += 1
    QUEUE.append(count)
    if len(QUEUE) > 3:
        QUEUE.popleft()


def small() -> bool:
    return count < 5
