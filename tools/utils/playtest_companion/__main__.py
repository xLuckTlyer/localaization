#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""支持 `python -m playtest_companion` 与目录直接执行。"""

from __future__ import annotations

import sys
from pathlib import Path

_TOOLS_DIR = str(Path(__file__).resolve().parent.parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from playtest_companion.app import main

if __name__ == "__main__":
    sys.exit(main())
