import heapq

queue: list[int] = []


def push_two() -> bool:
    heapq.heappush(queue, 2)
    return True
