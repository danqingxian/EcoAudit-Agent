"""Recreate the pre-change, zero-registration baseline from a Git archive.

Only filenames and digests are used. The per-PDF runner never sees the manifest,
gold, original filename, assumed stage, pair, or company. Pair every EIA against
every acceptance document and retain failed joins. Never overwrite a run.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import io
from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

BASE = 'd2a3086ac95738af792a1edeba2f87bef52c6379'
ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def seal(path, obj):
    with path.open('x', encoding='utf8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
    with path.with_suffix('.sha256').open('x') as f:
        f.write(sha(path))


def run(item):
    directory, path = item
    sys.path.insert(0, str(directory / 'src'))
    from ecoaudit.parser.loader import read_report
    from ecoaudit.equipment import _identity
    from ecoaudit.reason.lifecycle import infer_stage, parse_lifecycle
    from ecoaudit.parser.ocr import ocr_index
    code = path.stem
    result = dict(sha256=sha(path), code=code)
    t = time.perf_counter()
    try:
        idx, _, _ = read_report(path, code)
        assert idx.source_sha256 == result['sha256']
        pages = [p for p in range(1, min(idx.n_pages, 3)+1)
                 if sum(len(a.text) for a in idx.page_assets(p) if a.kind=='TXT') < 14]
        result.update(pages=idx.n_pages, ocr_pages=pages)
        if pages:
            for a in ocr_index(path, code, pages=pages).assets:
                idx.add(a)
        dest = directory / (code + '.json')
        idx.to_json(dest)
        result.update(index_sha256=sha(dest), stage=infer_stage(idx), titles=_identity(idx))
        result['facts'] = parse_lifecycle([(result['stage'], idx)])['observations']
    except Exception as e:
        result['error'] = str(e)
    result['seconds'] = round(time.perf_counter()-t, 3)
    seal(directory / (code + '.result.json'), result)
    print(code, result.get('stage'), len(result.get('facts', [])), result.get('error',''), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('manifests', nargs='+', type=Path)
    args = parser.parse_args()
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    files = {}
    for manifest in args.manifests:
        for row in json.loads(manifest.read_text('utf8')):
            path = manifest.parent / row['file']
            digest = sha(path)
            if digest != row['sha256'] or digest in files:
                raise ValueError('source drift or duplicate')
            files[digest] = path
    archive = subprocess.check_output(['git','archive','--format=zip', BASE,'ecoaudit','domains',
                                       'mcp_servers','requirements.txt','requirements-ocr.txt'], cwd=ROOT)
    zipfile.ZipFile(io.BytesIO(archive)).extractall(directory/'src')
    paths = []
    for digest, source in sorted(files.items()):
        dst = directory / ('U' + digest[:15] + '.pdf')
        shutil.copyfile(source, dst)
        paths.append((directory, dst))
    seal(directory/'protocol.json', dict(revision=BASE, archive_sha256=hashlib.sha256(archive).hexdigest(),
         runner_sha256=sha(Path(__file__)), files=sorted(files), ocr='first three physical pages with <14 TXT characters',
         metrics=['stage', 'title', 'annotated page and unit-normalized value per field', 'all EIA x acceptance pairs'],
         mode='local, no external inference, deterministic lifecycle extractor; preserve errors'))
    with ProcessPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(run, paths))
    sys.path.insert(0, str(directory/'src'))
    from ecoaudit.parser.assets import AssetIndex
    from ecoaudit.reason.lifecycle import parse_lifecycle
    from ecoaudit.equipment import compare_equipment
    def group(stage):
        return [AssetIndex.from_json(directory/(r['code']+'.json')) for r in results if r.get('stage') == stage]
    pairs = []
    for a, b in product(group('eia'), group('acceptance')):
        pair = dict(left=a.project_code, right=b.project_code)
        try:
            life = parse_lifecycle(dict(eia=a, acceptance=b))
            pair.update(joined=True, links=life['links'], equipment=compare_equipment(a,b)['counts'])
        except Exception as exc:
            pair.update(joined=False, error=str(exc))
        pairs.append(pair)
    seal(directory/'first.json', dict(revision=BASE, documents=results, pairs=pairs))
    print('sealed', sha(directory/'first.json'))


if __name__ == '__main__':
    main()
