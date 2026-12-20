from typing import Literal
from mimetypes import MimeTypes

checked = False
type_found = True
extension_found = True

def check(variant: Literal["lower", "upper_type", "upper_ext"]) -> None:
    global checked, type_found, extension_found
    checked = True
    types = MimeTypes()
    if variant == "upper_type":
        types.add_type("Application/X-Custom", ".xyz")
    elif variant == "upper_ext":
        types.add_type("application/x-custom", ".XYZ")
    else:
        types.add_type("application/x-custom", ".xyz")
    type_found = types.guess_type("file.xyz")[0] == "application/x-custom"
    extension_found = types.guess_extension("application/x-custom") == ".xyz"

def added_type_roundtrips() -> bool:
    return not checked or (type_found and extension_found)
