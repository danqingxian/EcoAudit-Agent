"""Bounded, one-level ZIP intake. Member names are labels, never storage paths."""
from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from ecoaudit.parser.attachments import IMAGES
from ecoaudit.parser.loader import fingerprint

MIB = 1024 * 1024
DOCUMENT_SUFFIXES = frozenset({".pdf", ".txt", ".html", ".docx", ".xlsx", *IMAGES})
MAX_MEMBERS = 100
MAX_BATCH = 300 * MIB
MAX_FILE = 100 * MIB


def _reject(info, name, suffix):
    if (
        info.orig_filename != info.filename
        or name.startswith("/")
        or ".." in PurePosixPath(name).parts
        or re.search(r"[:\x00-\x1f]", name)
        or len(name) > 512
        or len(PurePosixPath(name).parts) > 12
        or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
    ):
        return "路径或条目类型异常，已跳过。"
    if info.flag_bits & 1:
        return "文件已加密，请解密后重新上传。"
    if suffix == ".zip":
        return "未展开内层压缩包，请单独上传。"
    if suffix not in DOCUMENT_SUFFIXES:
        return "暂不支持这种文件，请转为 PDF 或表格后补交。"
    if not info.file_size:
        return "文件为空。"
    if info.file_size > MAX_FILE or info.file_size > 200 * max(1, info.compress_size):
        return "展开后过大或压缩比异常，请单独核实。"
    return ""


def _copy_member(archive, info, folder):
    digest = hashlib.sha256()
    with archive.open(info) as source, NamedTemporaryFile(
        dir=folder, suffix=".part", delete=False
    ) as dest:
        path = Path(dest.name)
        try:
            while chunk := source.read(MIB):
                if dest.tell() + len(chunk) > info.file_size:
                    raise ValueError
                dest.write(chunk)
                digest.update(chunk)
            if dest.tell() != info.file_size:
                raise ValueError
        except Exception:
            dest.close()
            path.unlink(missing_ok=True)
            raise
    return path, digest.hexdigest()


def unpack(files, names, revision, inventory):
    """Yield each leaf with its inventory record. Partial failures are visible."""
    used = sum(path.stat().st_size for path, suffix, _ in files if suffix != ".zip")
    remaining = MAX_MEMBERS
    for i, (tmp, suffix, digest) in enumerate(files):
        label = names[i] if names else f"第 {i + 1} 份文件{suffix}"
        if suffix != ".zip":
            row = dict(name=label, added=revision, sha256=digest)
            inventory.append(row)
            yield tmp, suffix, digest, row
            continue
        try:
            if fingerprint(tmp) != digest:
                raise ValueError
            with ZipFile(tmp) as archive:
                members = [item for item in archive.infolist() if not item.is_dir()]
                if not members or len(members) > remaining or len(archive.infolist()) > 500:
                    inventory.append(dict(name=label, added=revision, sha256=digest,
                                          status="skipped", detail="压缩包为空或条目过多，请分批提交。"))
                    continue
                remaining -= len(members)
                for info in members:
                    name = info.filename.replace("\\", "/")
                    ext = PurePosixPath(name).suffix.lower()
                    row = dict(name=label + " / " + name[:512], added=revision, package_sha256=digest)
                    inventory.append(row)
                    reason = _reject(info, name, ext)
                    if not reason and used + info.file_size > MAX_BATCH:
                        reason = "本批展开后超过 300 MB，请分批提交。"
                    if reason:
                        row.update(status="skipped", detail=reason)
                        continue
                    used += info.file_size
                    try:
                        path, sha = _copy_member(archive, info, tmp.parent)
                    except Exception:
                        row.update(status="failed", detail="压缩包内文件损坏或无法读取。")
                        continue
                    row["sha256"] = sha
                    try:
                        yield path, ext, sha, row
                    finally:
                        path.unlink(missing_ok=True)
        except Exception:
            inventory.append(dict(name=label, added=revision, sha256=digest,
                                  status="failed", detail="压缩包无法打开，请检查完整性或加密设置。"))
