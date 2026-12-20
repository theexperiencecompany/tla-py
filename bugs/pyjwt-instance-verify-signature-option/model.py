import jwt

ok = True
why = ""

def decode_with_wrong_key() -> None:
    global ok, why
    token = jwt.encode({"a": "b"}, "secret", algorithm="HS256")
    try:
        decoded = jwt.PyJWT(options={"verify_signature": False}).decode(token, "wrong", algorithms=["HS256"])
        ok = decoded == {"a": "b"}
        why = repr(decoded)
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def instance_option_disables_verification() -> bool:
    return ok
