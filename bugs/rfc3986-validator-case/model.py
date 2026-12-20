from typing import Literal
from rfc3986 import uri_reference
from rfc3986.exceptions import UnpermittedComponentError
from rfc3986.validators import Validator

checked = False
accepted = True

def validate(variant: Literal["lower", "upper_scheme", "upper_host"]) -> None:
    global checked, accepted
    checked = True
    if variant == "upper_scheme":
        text = "HTTPS://example.com/"
    elif variant == "upper_host":
        text = "https://EXAMPLE.COM/"
    else:
        text = "https://example.com/"
    try:
        Validator().allow_schemes("https").allow_hosts("example.com").validate(uri_reference(text))
        accepted = True
    except UnpermittedComponentError:
        accepted = False

def allowed_values_are_case_insensitive() -> bool:
    return not checked or accepted
