"""Bounded optical character recognition of exchange PDF pages."""

from contextlib import closing
from functools import lru_cache
from statistics import median
from threading import Lock


_lock = Lock()


class OCRUnavailable(Exception):
    """The OCR runtime could not read this attachment."""


@lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def _layout(regions, image_width):
    boxes = []
    for box, value, score in regions:
        left, top = map(float, box[0])
        right, bottom = map(float, box[2])
        if float(score) >= 0.72 and right > left and 0 < bottom - top < image_width / 12:
            boxes.append(((top + bottom) / 2, left, right, bottom - top, value))
    if not boxes:
        return ""
    tolerance = median(box[3] for box in boxes) * 0.55
    lines = []
    for box in sorted(boxes):
        if lines and abs(box[0] - median(word[0] for word in lines[-1])) <= tolerance:
            lines[-1].append(box)
        else:
            lines.append([box])
    character_width = image_width / 170
    rows = []
    for line in lines:
        row = ""
        for _, left, right, _, value in sorted(line, key=lambda box: box[1]):
            column = round((left + right) / (2 * character_width) - len(value) / 2)
            row = row.ljust(max(column, len(row) + 2 if row else 0)) + value
        rows.append(row)
    return "\n".join(rows)


def read_scanned_layout(content, page_index, *, width=1500, top_fraction=1):
    """Return aligned text boxes. Rendering and inference share one CPU worker."""
    try:
        import pypdfium2 as pdfium

        with _lock, pdfium.PdfDocument(content) as pdf, closing(pdf[page_index]) as page:
            page_width, page_height = page.get_size()
            crop = (0, page_height * (1 - top_fraction), 0, 0)
            with closing(page.render(scale=min(width / page_width, 2300 / page_height), crop=crop)) as bitmap:
                image = bitmap.to_numpy()
                regions, _ = _engine()(image, use_cls=False)
                return _layout(regions or (), image.shape[1])
    except (ImportError, OSError, RuntimeError, ValueError, IndexError) as error:
        raise OCRUnavailable("The OCR runtime could not read this page.") from error
