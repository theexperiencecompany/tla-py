from typing import Literal
from python_multipart.multipart import parse_options_header

ok = True
done = False
why = ""

def parse(path_kind: Literal["drive", "unc"]) -> None:
    global ok, done, why
    done = True
    header = {
        "drive": r'form-data; filename="C:\Users\alice\file.txt"',
        "unc": r'form-data; filename="\\server\share\file.txt"',
    }[path_kind]
    _, options = parse_options_header(header)
    value = options[b"filename"]
    ok = value == b"file.txt"
    why = repr(value)

def full_path_is_reduced_to_basename() -> bool:
    return ok
