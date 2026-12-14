"""Read a pre-authorized set of document revisions, without discovery.

The host must construct a scope from its own task manifest, never from a
request's document list. Use a loader rooted in the same workspace that checks
the original file against its index. The scope additionally binds that index
to the code and digest granted when this task was opened.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
import re
from types import MappingProxyType

from ecoaudit.parser.assets import Asset, AssetIndex

Loader = Callable[[str], AssetIndex]


def _citation(idx: AssetIndex, asset: Asset) -> dict:
    return dict(project_code=idx.project_code, sha256=idx.source_sha256,
                asset_id=asset.asset_id, page=asset.page, kind=asset.kind,
                quote=asset.text, table=asset.table, row=asset.row, col=asset.col)


@dataclass(frozen=True)
class DocumentScope:
    """One immutable allowlist. Explicit empty selections always stay empty."""

    digests: Mapping[str, str] = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.digests, Mapping):
            raise ValueError("需要任务授权清单")
        bound = {}
        for code, sha in self.digests.items():
            if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", code)
                    or not isinstance(sha, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", sha)):
                raise ValueError("任务原件编码或版本摘要无效")
            bound[code] = sha.lower()
        if len({code.lower() for code in bound}) != len(bound):
            raise ValueError("任务原件编码存在大小写冲突")
        object.__setattr__(self, "digests", MappingProxyType(bound))

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(sorted(self.digests))

    def require(self, code: str) -> str:
        if not isinstance(code, str) or code not in self.digests:
            raise ValueError("原件不在当前任务授权范围内")
        return code

    def _selection(self, codes: Iterable[str] | None) -> tuple[str, ...]:
        if codes is None:
            return self.codes
        if isinstance(codes, (str, bytes)):
            raise ValueError("请传入原件编码列表")
        # Check the entire request before the first call to a loader / cache.
        return tuple(sorted({self.require(code) for code in codes}))

    def load(self, code: str, loader: Loader) -> AssetIndex:
        idx = loader(self.require(code))
        if (idx.project_code != code or not isinstance(idx.source_sha256, str)
                or idx.source_sha256.lower() != self.digests[code]):
            raise ValueError("原件编码或版本与任务清单不符")
        return idx

    def indexes(self, loader: Loader, codes: Iterable[str] | None = None) -> dict[str, AssetIndex]:
        return {code: self.load(code, loader) for code in self._selection(codes)}

    def export(self, references: Iterable[tuple[str, str]], loader: Loader) -> list[dict]:
        """Reconstruct quotes from authorized assets, ignoring client-supplied text."""
        refs = list(references)
        docs = self.indexes(loader, (code for code, _ in refs))
        rows = []
        for code, aid in refs:
            idx = docs[code]
            asset = idx.get(aid) if isinstance(aid, str) else None
            if not asset or asset.asset_id != aid:
                raise ValueError("引文不在所选原件内")
            rows.append(_citation(idx, asset))
        return rows

    def cite(self, code: str, asset_id: str, loader: Loader) -> dict:
        return self.export([(code, asset_id)], loader)[0]

    def search(self, keyword: str, loader: Loader, *, codes: Iterable[str] | None = None,
               offset: int = 0, limit: int = 5) -> dict:
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("offset 从 0 开始，limit 为 1 至 10 的整数")
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError("请输入检索词")
        query = "".join(keyword.casefold().split())
        items, total = [], 0
        for code in self._selection(codes):
            idx = self.load(code, loader)
            for asset in idx.assets:
                if query not in "".join(asset.text.casefold().split()):
                    continue
                if offset <= total < offset + limit:
                    items.append(_citation(idx, asset))
                total += 1
        return dict(total=total, offset=offset, items=items,
                    next_offset=offset + limit if offset + limit < total else None)

    def backscan(self, loader: Loader, active_rules: Iterable[dict], *,
                 codes: Iterable[str] | None = None) -> dict:
        """Count rule/document checks separately from distinct reports for review."""
        from ecoaudit.evolve import rules

        selected = self._selection(codes)
        active = list(active_rules)
        if any(r.get("status") != "active" or rules.validated(r)[0] != "可提交审批" for r in active):
            raise ValueError("回扫仅接受已验证并生效的规则")
        scanned, skipped, rows = 0, [], []
        if active:
            for code in selected:
                try:
                    idx = self.load(code, loader)
                except (ValueError, KeyError, OSError, TypeError):
                    skipped.append(code)
                    continue
                rows.extend(rules.backscan([idx], active))
                scanned += 1
        # rules.backscan omits NOT_APPLICABLE. Never count unread inputs as passes.
        counts = Counter(r["status"] for r in rows)
        counts["NOT_APPLICABLE"] = scanned * len(active) - len(rows)
        reviews = sorted({r["report"] for r in rows if r["status"] == "VIOLATION"})
        return dict(scanned=scanned, records=rows, counts=dict(counts), skipped=skipped,
                    review_reports=reviews)
