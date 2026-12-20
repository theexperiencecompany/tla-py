from typing import Literal
import typer
from typer.testing import CliRunner

kind_used = ""
output = ""
exit_code = 0

def run(kind: Literal["ints", "empty", "strings"]) -> None:
    global kind_used, output, exit_code
    kind_used = kind
    app = typer.Typer()
    if kind == "ints":
        @app.command()
        def main(values=[1, 2]):
            print(repr(values))
    elif kind == "empty":
        @app.command()
        def main(values=[]):
            print(repr(values))
    else:
        @app.command()
        def main(values=["a", "b"]):
            print(repr(values))
    result = CliRunner().invoke(app, [])
    exit_code = result.exit_code
    output = result.output.strip()

def default_is_accepted_list() -> bool:
    expected = {"ints": "[1, 2]", "empty": "[]", "strings": "['a', 'b']"}
    return not kind_used or (exit_code == 0 and output == expected[kind_used])
