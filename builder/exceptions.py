from orders.exceptions import OrderCreationError


class BuilderError(Exception):
    """A rejected quote or add-build. The basket is left unchanged."""

    def __init__(self, code, message, *, status=400, invalid=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.invalid = invalid


class BuildRejected(OrderCreationError):
    """The current basket cannot be submitted as an order."""

    def __init__(self, code, message, *, invalid=None):
        super().__init__(code, message)
        self.invalid = invalid
