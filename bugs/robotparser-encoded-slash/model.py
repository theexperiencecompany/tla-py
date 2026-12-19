from typing import Literal
import urllib.robotparser

allowed = True
checked = False

def can_fetch(url: Literal["http://x/a%2Fb"]) -> None:
    global allowed, checked
    checked = True
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(["User-agent: *", "Disallow: /a/b"])
    allowed = parser.can_fetch("*", url)

def encoded_slash_is_a_different_path() -> bool:
    return allowed
