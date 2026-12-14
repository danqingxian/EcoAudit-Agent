"""Local private intake and Nexent review, without re-registering the demo services."""

import argparse
from pathlib import Path
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.intake import application


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8916)
    cli.add_argument("--trial-vocabulary", type=Path)
    cli.add_argument("--version")
    args = cli.parse_args()
    if bool(args.trial_vocabulary) != bool(args.version):
        cli.error("试用词表与独立锁定的版本必须一同指定")
    trial = None
    if args.trial_vocabulary:
        from scripts.park_learning import sealed

        trial = (sealed(args.trial_vocabulary), args.version)
    uvicorn.run(application(ROOT / "out", trial=trial), host="127.0.0.1", port=args.port, access_log=False)
