from typing import Literal
import urllib.robotparser

allowed = True
checked = False

def can_fetch(url: Literal["http://x/public#/private"]) -> None:
    global allowed, checked
    checked = True
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(["User-agent: *", "Disallow: /*private"])
    allowed = parser.can_fetch("*", url)

def fragment_is_not_sent_to_server() -> bool:
    return allowed
