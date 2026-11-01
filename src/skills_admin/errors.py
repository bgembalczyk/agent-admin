class Error(Exception):
    def __init__(self, code, message, exit_code=2, **details):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.details = details


def require(condition, code, message, exit_code=2, **details):
    if not condition:
        raise Error(code, message, exit_code, **details)
