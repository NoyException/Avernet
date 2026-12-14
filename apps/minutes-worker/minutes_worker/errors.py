"""Safe stage errors: capacity blocks; exhausted model attempts remain recoverable."""


class CapacityError(ValueError):
    pass


class ModelRetryError(RuntimeError):
    def __init__(self, code, error_type, http_status=0):
        super().__init__('Model transport or output validation failed after 3 attempts')
        self.code, self.error_type, self.http_status = code, error_type, http_status
