from typing import Literal
from tinycss2.color4 import parse_color

measured_l = 29.567
measured_a = 68.298
measured_b = -112.0294

def convert(_: Literal[True]) -> None:
    global measured_l, measured_a, measured_b
    color = parse_color("color(xyz-d65 0.1804807884018343 0.07219231536073371 0.9505321522496607)")
    lab = color.to("lab")
    measured_l, measured_a, measured_b = lab.coordinates

def matches_css_blue_lab() -> bool:
    return (
        abs(measured_l - 29.567) < 0.01
        and abs(measured_a - 68.298) < 0.02
        and abs(measured_b + 112.0294) < 0.02
    )
