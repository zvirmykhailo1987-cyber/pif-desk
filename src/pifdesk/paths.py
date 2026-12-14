# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Where things live. ``PIF_HOME`` points at a checkout (the container sets it to /app)."""

from __future__ import annotations

import os
from pathlib import Path

HOME = Path(os.environ.get("PIF_HOME", Path(__file__).resolve().parents[2]))
DATA = HOME / "data"
RAW = DATA / "raw"
EU = DATA / "eu"
EVALS = HOME / "evals"
