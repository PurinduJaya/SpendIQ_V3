"""One error type for business rules, so the rules can be tested without a web server. The web layer turns it into an HTTP error."""


class OpError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status, self.detail = status, detail
