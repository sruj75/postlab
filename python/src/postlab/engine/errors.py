"""Engine errors carry an HTTP status and a stable code (SPEC-engine: Errors)."""

import math


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def not_finite() -> APIError:
    message = "The training's numbers got too large to compute with. Try a lower learning rate."
    return APIError(422, "not_finite", message)


def finite(loss: float) -> float:
    if not math.isfinite(loss):
        raise not_finite()
    return loss
