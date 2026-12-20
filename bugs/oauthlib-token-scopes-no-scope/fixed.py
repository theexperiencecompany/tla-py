from typing import Literal
from oauthlib.oauth2.rfc6749.parameters import parse_token_response

ok = True
done = False
why = ""

def read_scopes(scope_kind: Literal["absent", "present"]) -> None:
    global ok, done, why
    done = True
    body = '{"access_token": "x", "token_type": "Bearer"}' if scope_kind == "absent" else '{"access_token": "x", "token_type": "Bearer", "scope": "read write"}'
    token = parse_token_response(body)
    try:
        scopes = token.scopes
        ok = (scopes == []) if scope_kind == "absent" else (set(scopes) == {"read", "write"})
        why = repr(scopes)
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def scopes_property_always_returns_a_list() -> bool:
    return ok
