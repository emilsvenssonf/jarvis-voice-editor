"""`ed cut` with a shorter tail after every line, for users who want no dead space at the cuts.

The Everygen long-form toolkit leaves 0.1 s after the last sound of each line. This leaves ED_TAIL seconds
(default 0.03). Run it with the toolkit's own Python, from the folder that holds the toolkit's `tools/`:

    <toolkit python> tightcut.py <path to tools> <path to takes.json>

Do not also give lines `room`, and never put a `drop` at the very end of a take: `ed cut` hangs on it.
"""
import os
import sys

if len(sys.argv) != 3:
    raise SystemExit(__doc__)
sys.path.insert(0, os.path.abspath(sys.argv[1]))
from edlib import job as J, takes  # noqa: E402

TAIL = float(os.environ.get("ED_TAIL", "0.03"))
_orig = takes._out_at


def _tight(e, lv, wls, we, ns):
    off, ran_on = _orig(e, lv, wls, we, ns)
    return (off if ran_on else off - (0.1 - TAIL)), ran_on


takes._out_at = _tight
takes.cut(J.current(None), sys.argv[2], prompt=None)
