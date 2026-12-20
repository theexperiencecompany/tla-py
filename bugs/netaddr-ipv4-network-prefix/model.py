from typing import Literal
from netaddr import AddrConversionError, IPNetwork

checked = False
ok = True

def convert(prefix: Literal["::/0", "::/95", "::/96"]) -> None:
    global checked, ok
    checked = True
    try:
        IPNetwork(prefix).ipv4()
        ok = prefix == "::/96"
    except AddrConversionError:
        ok = prefix != "::/96"
    except Exception:
        ok = False

def rejects_short_prefix_with_conversion_error() -> bool:
    return not checked or ok
