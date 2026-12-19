from typing import Literal
import pathvalidate

status = "ok"

def sanitize(value: Literal["a/.../b"]) -> None:
    global status
    try:
        pathvalidate.sanitize_filepath(value, platform="windows", validate_after_sanitize=True)
        status = "accepted"
    except Exception:
        status = "error"

def sanitize_returns_valid_path() -> bool:
    return status != "error"
