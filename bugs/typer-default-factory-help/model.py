from typing import Literal
from typing import List
import typer
from typer.testing import CliRunner

kind = ""
output = ""

def help_for(choice: Literal["factory_list", "factory_lambda", "plain_default"]) -> None:
    global kind, output
    kind = choice
    app = typer.Typer()
    if choice == "factory_list":
        def main(x: List[int] = typer.Option(default_factory=list, show_default=True)):
            pass
    elif choice == "factory_lambda":
        def main(x: List[int] = typer.Option(default_factory=lambda: [1], show_default=True)):
            pass
    else:
        def main(x: List[int] = typer.Option(default=[1], show_default=True)):
            pass
    app.command()(main)
    output = CliRunner().invoke(app, ["--help"]).output

def factory_shown_dynamic() -> bool:
    if kind == "factory_list":
        return "[default: (dynamic)]" in output
    if kind == "factory_lambda":
        return "[default: (dynamic)]" in output
    return not kind or "[default: 1]" in output
