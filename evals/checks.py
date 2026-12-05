"""Kasauti's ``custom`` check for the Munim eval: exact match of the final answer.

Kasauti loads this file by path. The scoring lives in ``evals.scoring``, so the repository root
goes on ``sys.path`` first; nothing else is changed.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = str(Path(__file__).resolve().parent.parent)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from evals.scoring import score  # noqa: E402

__all__ = ["score"]
