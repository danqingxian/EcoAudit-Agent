"""Local operator-authorized acceptance run with anonymous uploads and a natural question.

The --share-evidence flag allows selected evidence from these documents to reach
the deployed Nexent team and its model provider. Store the raw receipt locally.
"""

import argparse
import time
from pathlib import Path
from phase2_first import seal, sha
from phase2_replay import post

try:
    import httpx2 as httpx
except ImportError:
    import httpx


def run(files, out, question):
    out.mkdir(parents=True, exist_ok=False)
    seal(out / "request.json", dict(sha256=[sha(f) for f in files], question=question))
    with httpx.Client(base_url="http://127.0.0.1:8912", trust_env=False, timeout=450) as c:
        c.get("/intake").raise_for_status()
        if c.get("/api/intake").json()["revision"]:
            raise ValueError("需要空任务")
        start = time.monotonic()
        s = post(c, [(str(i), p) for i, p in enumerate(files)])
        seal(out / "uploaded.json", dict(seconds=round(time.monotonic() - start, 2), state=s))
        if sorted(d["sha256"] for d in s["documents"]) != sorted(sha(p) for p in files):
            raise ValueError("任务材料与授权范围不同")
        start = time.monotonic()
        r = c.post(
            "/api/intake/ask",
            headers={"X-Intake": "1"},
            json=dict(revision=s["revision"], question=question, consent=True),
        )
        seal(
            out / "answer.json",
            dict(seconds=round(time.monotonic() - start, 2), http=r.status_code, **r.json()),
        )
        print(r.json())
        r.raise_for_status()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("question")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--share-evidence", action="store_true", required=True)
    args = parser.parse_args()
    run(args.files, args.out, args.question)
