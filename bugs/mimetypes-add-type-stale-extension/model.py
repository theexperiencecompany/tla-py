from typing import Literal
from mimetypes import MimeTypes

mime = "text/plain"
extension = ".txt"
actual = "text/plain"

def guess(kind: Literal["text/plain", "application/x-custom"]) -> None:
    global mime, extension, actual
    types = MimeTypes()
    types.add_type("application/x-custom", ".txt")
    mime = kind
    extension = types.guess_extension(kind)
    actual = types.guess_type("file" + extension)[0]

def extension_matches_type() -> bool:
    return actual == mime
