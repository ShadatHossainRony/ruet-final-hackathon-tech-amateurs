"""What can go wrong with a request, sorted by what we may do next."""


class CityError(Exception):
    """The city refused. The same request would be refused again."""

    def __init__(self, status: int, code: str, message: str, case_id: str | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.status = status
        self.code = code
        self.case_id = case_id  # only with MESSAGE_IN_CASE


class DidNotHappen(CityError):
    """The bank is down. We may ask again later."""


class MaybeHappened(CityError):
    """No answer. Find out what happened before asking again."""
