"""Run the Studio temporary grant through Nexent; retain consented traces locally only."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecoaudit.studio.review_request import endpoint, presentation
from scripts.phase2_bind import bind, prepare
from scripts.phase2_first import seal
from scripts.phase2_nexent import approved, run_request


def probe(snapshot, target, question, *, port=8914):
    grant = prepare(snapshot)
    state = json.loads(snapshot.read_text("utf8"))
    target.mkdir(parents=True, exist_ok=False)
    scope = approved(grant["documents"], state["revision"])
    with TemporaryDirectory() as temp:
        binding = Path(temp) / "access.grant"
        bind(grant, binding)
        with endpoint(binding, port=port, question=question) as url:
            result = run_request(
                question, scope, ephemeral_url=url, trace_sink=lambda x: seal(target / "trace.json", x)
            )
        if prepare(snapshot) != grant:
            raise ValueError("复核期间原件或版本发生变化")
        seal(target / "result.json", result)
        view = presentation(state, result, binding, question=question)
    if prepare(snapshot) != grant:
        raise ValueError("复核期间原件或版本发生变化")
    checks = result["checks"]
    print(result["tools"], checks, flush=True)
    if (
        not all(checks[k] for k in ("completed", "delegated", "located", "read", "scope", "final"))
        or checks["release_blocked"]
        or checks["incomplete_finish"]
    ):
        raise RuntimeError("轨迹未通过，保留失败记录")
    seal(target / "view.json", view)
    print([v["text"] for v in view["verified_items"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("question")
    parser.add_argument("--allow-nexent-text", action="store_true", required=True)
    parser.add_argument("--port", type=int, choices=(8914, 8915, 8917), default=8914)
    args = parser.parse_args()
    probe(args.snapshot, args.target, args.question, port=args.port)
