"""Upload anonymous originals through the same HTTP API as the local browser."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import random
import sys
import time

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.intake import application
from phase2_first import sha, seal

QUESTION = "这批企业哪些设备和活性炭数据需要核实？我应该先找谁补什么材料？"


def post(client, files, question=""):
    with ExitStack() as stack:
        docs = [
            ("files", (f"{name}.pdf", stack.enter_context(path.open("rb")), "application/pdf"))
            for name, path in files
        ]
        response = client.post(
            "/api/intake", files=docs, data={"question": question}, headers={"X-Intake": "1"}
        )
        response.raise_for_status()
    start = time.monotonic()
    while time.monotonic() - start < 1800:
        response = client.get("/api/intake")
        response.raise_for_status()
        data = response.json()
        if not data["busy"]:
            print(data["revision"], len(data["documents"]), data["issues"], flush=True)
            return data
        time.sleep(1)
    raise TimeoutError


def run(first, output, stagger=False, port=None):
    assert sha(first / "first.json") == (first / "first.sha256").read_text()
    original = json.loads((first / "first.json").read_text("utf8"))
    rng = random.Random(2491)
    files = []
    for doc in original["documents"]:
        path = first / (doc["code"] + ".pdf")
        assert sha(path) == doc["sha256"]
        files.append((rng.getrandbits(48), path))
    rng.shuffle(files)
    output.mkdir(parents=True, exist_ok=bool(port))
    if any(output.glob("*.json")):
        raise FileExistsError("Select an unused output directory")
    t = time.monotonic()
    if port:
        try:
            import httpx2 as httpx
        except ImportError:
            import httpx

        client = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=90, trust_env=False)
    else:
        client = TestClient(application(output))
    with client as c:
        c.get("/intake").raise_for_status()
        assert c.get("/api/intake").json()["revision"] == 0
        if stagger:
            for n in range(1, 4):
                interim = post(c, files[n - 1 : n], QUESTION if n == 1 else "")
                seal(output / f"step{n}.json", interim)
            result = post(c, files[3:])
        else:
            result = post(c, files, QUESTION)
        seal(output / "upload.json", dict(result, seconds=round(time.monotonic() - t, 2)))
        assert len(result["documents"]) == len(files)
        export = c.get("/api/intake/export")
        export.raise_for_status()
        assert export.json() == result
        receipt = dict(export=True, checks=0, anchors=0, equipment=0)
        for project in result["projects"]:
            for row in project["equipment"]:
                assert row["left_ids"] and row["right_ids"]
                receipt["equipment"] += 1
            for check in project["checks"]:
                if check["evidence"]:
                    receipt["checks"] += 1
                for proof in check["evidence"]:
                    citation = c.get(
                        "/api/intake/cite", params={"code": proof["code"], "aid": proof["ids"][-1]}
                    )
                    citation.raise_for_status()
                    assert citation.json()["quote"]
                    receipt["anchors"] += 1
        second = post(c, files[:1])
        assert len(second["documents"]) == len(files) and second["issues"]
        assert (
            c.get(f"/api/intake?revision={result['revision']}").json()["projects"] == result["projects"]
        )
        receipt["duplicate_ignored"] = True
        seal(output / "receipt.json", receipt)
        print(receipt, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("first", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--stagger",
        action="store_true",
        help="Upload a partial file set, then supplement in the same task",
    )
    p.add_argument("--port", type=int, help="Use a local serve_intake instance instead of TestClient")
    args = p.parse_args()
    run(args.first, args.output, args.stagger, args.port)
