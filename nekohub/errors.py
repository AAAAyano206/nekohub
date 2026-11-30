"""Neko Watch 的异常。"""


class NekoError(Exception):
    """所有预期内错误的基类，带 HTTP 状态和机器可读的 code。"""

    code = "error"
    status = 500

    def __init__(self, message: str, code: str = None, status: int = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class BadRequest(NekoError):
    code = "bad_request"
    status = 400


class NotFound(NekoError):
    code = "not_found"
    status = 404


class Conflict(NekoError):
    code = "conflict"
    status = 409


class TooLarge(NekoError):
    code = "too_large"
    status = 413
