"""Regenerate the SYNTHETIC sample CSV in data/sample/ (DataCo schema + ext_* extensions + truth_* labels)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from pem.data import generate_world, write_sample  # noqa: E402

if __name__ == "__main__":
    p = write_sample(generate_world(600, 42), ROOT / "data/sample/dataco_pricing_synthetic_sample.csv")
    print(f"wrote {p}")
