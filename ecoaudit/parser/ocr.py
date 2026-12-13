"""Local-only optical text anchors for image PDFs. Coordinates use physical PDF points."""
from pathlib import Path

from .assets import Asset, AssetIndex
from .loader import fingerprint


def ocr_index(path, code, *, pages=None, scale=2.5, engine=None, progress=None):
    """Page numbers are 1-based. OCR text is a transcription, not a verified measurement."""
    import pypdfium2 as pdfium
    if engine is None:
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1, det_limit_side_len=1280)
    path = Path(path)
    digest = fingerprint(path)
    with pdfium.PdfDocument(path) as pdf:
        idx = AssetIndex(code, path.name, len(pdf), source_sha256=digest)
        selected = sorted(set(pages)) if pages is not None else range(1,len(pdf)+1)
        for number in selected:
            if type(number) is not int or not 1 <= number <= len(pdf):
                raise ValueError("OCR 物理页码越界")
            page = pdf[number-1]
            bitmap = page.render(scale=scale)
            try:
                sx, sy = page.get_width()/bitmap.width, page.get_height()/bitmap.height
                rows, _ = engine(bitmap.to_pil().convert("RGB"))
            finally:
                bitmap.close()
                page.close()
            for line, (points, text, score) in enumerate(rows or (), 1):
                xs, ys = zip(*points)
                bbox = [round(v,2) for v in (min(xs)*sx, min(ys)*sy, max(xs)*sx, max(ys)*sy)]
                idx.add(Asset(f"{code}_P{number:03d}_OCR_L{line:03d}",number,"TXT",text,bbox))
            if progress:
                progress(number, len(rows or ()))
    if fingerprint(path) != digest:
        raise ValueError("OCR 期间原件发生变化")
    return idx


def read_cell(path, idx, page_number, bbox, *, engine=None, min_score=.9):
    """Recognize an isolated cell crop in PDF points, retaining the exact crop as evidence."""
    from hashlib import sha256
    import pypdfium2 as pdfium
    if engine is None:
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR(intra_op_num_threads=2,inter_op_num_threads=1)
    path = Path(path)
    if fingerprint(path) != idx.source_sha256 or path.name != idx.source_pdf:
        raise ValueError("补识时原件不匹配")
    with pdfium.PdfDocument(path) as pdf:
        if not 1 <= page_number <= len(pdf):
            raise ValueError("补识页码越界")
        page = pdf[page_number-1]
        x0,y0,x1,y1 = bbox
        if not (0 <= x0 < x1 <= page.get_width() and 0 <= y0 < y1 <= page.get_height()):
            raise ValueError("补识坐标越界")
        bitmap = page.render(scale=4)
        try:
            crop = bitmap.to_pil().crop(tuple(round(x*4) for x in bbox)).convert("RGB")
        finally:
            bitmap.close()
            page.close()
    rows, _ = engine(crop,use_det=False,use_cls=False)
    if not rows or len(rows)!=1 or not rows[0][0].strip() or not rows[0][1]>=min_score:
        raise ValueError("单元格补识置信度不足")
    digest = sha256(str(tuple(bbox)).encode()).hexdigest()[:10]
    aid = f"{idx.project_code}_P{page_number:03d}_OCR_C{digest}"
    return Asset(aid,page_number,"TXT",rows[0][0],list(bbox)), float(rows[0][1])
