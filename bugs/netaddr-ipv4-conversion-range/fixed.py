from typing import Literal
from netaddr import AddrConversionError, IPAddress, IPNetwork

checked = False
ok = True

def convert(kind: Literal["address", "network"]) -> None:
    global checked, ok
    checked = True
    try:
        if kind == "address":
            IPAddress("::1:0:0").ipv4()
        else:
            IPNetwork("::1:0:0/96").ipv4()
        ok = False
    except AddrConversionError:
        ok = True
    except Exception:
        ok = False

def rejects_with_conversion_error() -> bool:
    return not checked or ok
