"""Application code the models of generate_orders import, which keeps state of its own."""

items: list[int] = []
by_name: dict[str, int] = {}
count = 0


class Service:
    def __init__(self) -> None:
        self.jobs: list[int] = []


service = Service()
