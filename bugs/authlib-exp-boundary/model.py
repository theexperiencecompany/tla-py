from typing import Literal
from authlib.jose import JWTClaims
from authlib.jose.errors import ExpiredTokenError

ok = True
done = False
why = ""

def validate(exp: Literal[99, 100, 101]) -> None:
    global ok, done, why
    done = True
    claims = JWTClaims({"exp": exp}, {"alg": "none"})
    try:
        claims.validate(now=100)
        expired = False
    except ExpiredTokenError:
        expired = True
    ok = expired == (exp <= 100)
    why = f"exp={exp}: expired={expired}"

def token_is_expired_at_exp() -> bool:
    return ok
