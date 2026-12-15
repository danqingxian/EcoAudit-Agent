"""Read one scoped Studio question from stdin. Never select an agent or scope from untrusted input."""

import argparse
import json
import sys

if __package__:
    from .phase2_nexent import approved, run_request
else:
    from phase2_nexent import approved, run_request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ephemeral", action="store_true", help="Read a temporary operator-provided endpoint from stdin"
    )
    args = parser.parse_args()
    try:
        req = json.loads(sys.stdin.buffer.read(65537).decode("utf8"))
        if set(req) != {"question", "sha256", "revision"} | ({"url"} if args.ephemeral else set()):
            raise ValueError
        scope = approved(req["sha256"], req["revision"])
        if args.ephemeral and not req["url"]:
            raise ValueError
        data = run_request(req["question"], scope, ephemeral_url=req.get("url"), recover=args.ephemeral)
        checks = data["checks"]
        if checks["release_blocked"]:
            print(json.dumps({"error": "有关键依据未通过复核，答复已拦截。请核对当前档案和标准版本后重试。"}))
            return 1
        if not all(checks[k] for k in ("completed", "delegated", "located", "read", "scope", "final")):
            raise ValueError("Incomplete team run")
        if checks["incomplete_finish"] or (checks["observed_findings"] and not checks["source_verified"]):
            raise ValueError("No matching finding submitted for verification")
        result = dict(
            answer=data["answer"],
            recovered_from_skill_loop=data.get("recovered_from_skill_loop", False),
            tools=data["tools"],
            verified_items=data["verified_items"],
            native_references=data.get("native_references", []),
            park_items=data.get("park_items", []),
            readbacks=data.get("readbacks", []),
        )
    except Exception:
        print(json.dumps({"error": "未获得完整的授权核查结果。请核对任务版本、授权范围和 Nexent 服务。"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
