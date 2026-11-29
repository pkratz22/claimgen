#!/usr/bin/env python3
"""Render the claimgen flag reference from the argparse definitions and keep README.md in sync.
python3 flag_docs.py          print the markdown
python3 flag_docs.py --write  replace the section between the flag markers in README.md
"""
import sys
from pathlib import Path

import claimgen

START, END = "<!-- flags:start -->", "<!-- flags:end -->"


def label(x):
    """The flag as -h shows it: name plus its metavar (or upper-cased dest) unless it takes no value."""
    return "`" + x.option_strings[0] + (" " + (x.metavar or x.dest.upper()) if x.nargs != 0 else "") + "`"


def render():
    out = []
    for g in claimgen.build_parser()._action_groups:
        acts = [x for x in g._group_actions if x.option_strings and x.dest != "help"]
        if not acts:
            continue
        out += [f"### {g.title}", "", "| Flag | Default | What it does |", "|---|---|---|"]
        for x in acts:
            flag = label(x)
            default = "this year" if x.dest == "start_year" else "none" if x.default in (None, False) else f"`{x.default}`"
            choices = f" Choices: {', '.join(map(str, x.choices))}." if x.choices else ""
            out.append(f"| {flag} | {default} | {x.help.replace(' (default: %(default)s)', '').replace('|', '/')}{choices} |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write(path=None):
    p = Path(path or Path(__file__).with_name("README.md"))
    t = p.read_text(encoding="utf-8")
    a, b = t.index(START) + len(START), t.index(END)
    p.write_bytes((t[:a] + "\n" + render() + t[b:]).encode("utf-8"))  # "\n" line ends on every system


if __name__ == "__main__":
    write() if "--write" in sys.argv else print(render())
