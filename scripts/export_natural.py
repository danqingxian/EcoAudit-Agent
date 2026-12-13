"""Export a private local replay bundle for each matched arm via the Nexent native service."""
import argparse
from pathlib import Path
import tempfile

from .nexent_natural_spec import CHIEF, FLAT, ROOT
from .run_natural import call, config, read, save
from .verify_nexent_team import save_export


def export(v1, revision):
    cfg = config(read(v1 / "bindings.json"), revision)
    state = call("export", cfg, natural=True)
    directory = ROOT / "out/day11-12"
    directory.mkdir(exist_ok=True, parents=True)
    target = Path(tempfile.mkdtemp(dir=directory, prefix="bundles-"))
    checksums = {}
    for name, payload in state.pop("bundles").items():
        folder = target / name
        folder.mkdir()
        members = {k: r for k, r in state["roles"].items() if (k == FLAT) == (name == FLAT)}
        filename = "EcoAudit-1plus4.zip" if name == CHIEF else "Flat-v2-Single.zip"
        checksums[name] = save_export(
            folder, payload, dict(new_skills=cfg["natural_skills"]), members, root=name,
            extra_servers=["http://host.docker.internal:8902/sse"], filename=filename)
    save(target / "bindings.json", dict(state, sha256=checksums))
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1", required=True, type=Path)
    parser.add_argument("--revision", action="store_true")
    options = parser.parse_args()
    print(export(options.v1, options.revision))
