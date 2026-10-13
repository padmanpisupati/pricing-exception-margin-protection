import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# Optional: locate Package 3 (agcp) for adapter tests. Set AGCP_SRC, or keep repos side by side.
if "AGCP_SRC" not in os.environ:
    for cand in sorted(ROOT.parent.glob("*agentic-governance-control-plane/src")):
        os.environ["AGCP_SRC"] = str(cand)
        break

from pem.data import generate_world  # noqa: E402
from pem.workflow import run_workflow  # noqa: E402


@pytest.fixture(scope="session")
def world():
    return generate_world(600, 42)


@pytest.fixture(scope="session")
def run(world):
    return run_workflow(generate_world(600, 42), "fallback")
