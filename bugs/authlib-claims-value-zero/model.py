from typing import Literal
from authlib.jose import JWTClaims
from authlib.jose.errors import InvalidClaimError

ok = True
done = False
why = ""

def validate(level: Literal[0, 1]) -> None:
    global ok, done, why
    done = True
    claims = JWTClaims({"level": level}, {"alg": "none"}, options={"level": {"value": 0}})
    try:
        claims.validate(now=0)
        raised = False
    except InvalidClaimError:
        raised = True
    ok = raised == (level != 0)
    why = f"level={level}: raised={raised}"

def expected_claim_value_is_enforced() -> bool:
    return ok
