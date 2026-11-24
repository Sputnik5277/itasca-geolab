"""Prose shared between tool descriptions.

``itasca_execute_code`` and ``itasca_execute_task`` both told the caller how to
write engine code, and the two texts had drifted into near-duplicates: 542
characters were byte-identical, so every tool-list request paid for the same
paragraph twice and a fix to one silently left the other stale.

The text lives here once. Each description still reads as a whole - the constant
is interpolated into the docstring, not referenced by name - because a caller
reading the schema should not have to go hunting for the rules that apply to it.

The literal is single-quote triple-delimited on purpose: it contains
``itasca.command(\"\"\"...\"\"\")``, which would terminate a double-quoted literal
three characters in.
"""

from __future__ import annotations

__all__ = ["SCRIPT_WRITING_RULES"]


SCRIPT_WRITING_RULES = '''\
Script-writing rules:
- Multi-line itasca.command("""...""") batches are normalized
  to one engine call per command, keeping the bridge reachable
  mid-batch. Normalization recognizes itasca.command through its
  import name; call it through that name directly - rebinding
  via intermediate variables (`_it = itasca`) bypasses it and
  logs a bridge warning.
- Pass each FISH definition block (`fish define` /
  `fish operator` / legacy bare `define`, through its
  terminating standalone `end`) whole, in ONE itasca.command()
  string; feeding one line-by-line leaves the engine blocked in
  interactive FISH mode until completed manually in the GUI
  console. Per-line loops are fine for ordinary commands.
- `program call '<file>'` (.p3dat / .p2dat / .dat / ...) is
  supported: the bridge runs the file inline, one command per
  engine call, so the bridge stays reachable, the call stays
  interruptible, and the file's output lands in the task log
  command by command.'''
