"""An in-memory stand-in for the Outbox: its jobs list is state."""


class MemoryOutbox:
    def __init__(self) -> None:
        self.jobs: list[str] = []

    async def enqueue(self, job: str) -> None:
        self.jobs.append(job)
