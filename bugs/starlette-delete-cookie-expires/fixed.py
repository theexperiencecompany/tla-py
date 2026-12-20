from starlette.responses import Response

ok = True
done = False
why = ""

def delete() -> None:
    global ok, done, why
    done = True
    response = Response("x")
    response.delete_cookie("session")
    header = response.headers.get("set-cookie")
    ok = "Thu, 01 Jan 1970 00:00:00 GMT" in header
    why = header

def expires_header_is_in_the_past() -> bool:
    return ok
