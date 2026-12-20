from typing import Literal
from urllib3.util import Retry

ok = True
done = False
why = ""

def check(total: Literal["none", "three"], status: Literal[429, 503, 200]) -> None:
    global ok, done, why
    done = True
    retry = Retry(total=None) if total == "none" else Retry(total=3)
    got = retry.is_retry("GET", status, has_retry_after=True)
    expected = status in (429, 503)
    ok = got == expected
    why = f"total={total} status={status} got={got} expected={expected}"

def retry_after_status_is_retried() -> bool:
    return ok
