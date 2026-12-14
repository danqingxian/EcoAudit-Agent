"""Run only the private upload page, independent of the demonstration registry."""

import argparse
from pathlib import Path
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.intake import application

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8912)
    p.add_argument("--out", type=Path, default=ROOT / "out" / "intake")
    args = p.parse_args()
    uvicorn.run(application(args.out), host="127.0.0.1", port=args.port, access_log=False)
