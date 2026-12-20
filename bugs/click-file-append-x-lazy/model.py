from typing import Literal
import os
import tempfile
import click
from click.testing import CliRunner

mode_used = ""
created = False

def run(mode: Literal["w", "a", "x"]) -> None:
    global mode_used, created
    mode_used = mode
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "out.txt")
        @click.command()
        @click.option("--out", type=click.File(mode))
        def command(out):
            pass
        CliRunner().invoke(command, ["--out", path])
        created = os.path.exists(path)

def unused_output_not_created() -> bool:
    return not mode_used or not created
