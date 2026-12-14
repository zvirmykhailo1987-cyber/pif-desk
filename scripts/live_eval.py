# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Live evaluation with the Anthropic API under a hard spend cap. All logic and documentation: src/pifdesk/live.py.

python scripts/live_eval.py --provider anthropic --set dev --max-usd 3 --estimate-only
"""

from pifdesk.live import main

if __name__ == "__main__":
    raise SystemExit(main())
