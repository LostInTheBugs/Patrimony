"""Petit générateur PDF sans dépendance (rapport annuel, 2026.12.036).

Juste ce qu'il faut pour un rapport : pages A4, texte Helvetica / Helvetica-Bold
(polices standard PDF, non embarquées, encodage WinAnsi = cp1252 : accents
français et « € » compris), rectangles, traits, et une mise en page en flux
(titres, paragraphes, tableaux avec saut de page et en-tête répété, graphiques
en barres). Aucun accès réseau, aucune dépendance : l'image Docker et la
version de bureau restent inchangées.

Coordonnées : origine en HAUT à gauche, y vers le bas, en points (1/72 pouce) ;
la conversion vers le repère PDF (origine en bas) est faite à l'écriture.
"""

import zlib
from datetime import datetime, timezone

PAGE_W, PAGE_H = 595.28, 841.89  # A4
MARGIN = 42.0

# Largeurs (1/1000 em) des caractères cp1252 32..255 — métriques AFM standard
# Helvetica et Helvetica-Bold (0 = point de code absent de cp1252).
_W_REG = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584, 761,
    556, 0, 222, 556, 333, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0,
    0, 222, 222, 333, 333, 350, 556, 1000, 333, 1000, 500, 333, 944, 0, 500, 667,
    278, 333, 556, 556, 556, 556, 260, 556, 333, 737, 370, 556, 584, 333, 737, 333,
    400, 584, 333, 333, 333, 556, 537, 278, 333, 333, 365, 556, 834, 834, 834, 611,
    667, 667, 667, 667, 667, 667, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278,
    722, 722, 778, 778, 778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611,
    556, 556, 556, 556, 556, 556, 889, 500, 556, 556, 556, 556, 278, 278, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 584, 611, 556, 556, 556, 556, 500, 556, 500,
)

_W_BOLD = (
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584, 761,
    556, 0, 278, 556, 500, 1000, 556, 556, 333, 1000, 667, 333, 1000, 0, 611, 0,
    0, 278, 278, 500, 500, 350, 556, 1000, 333, 1000, 556, 333, 944, 0, 500, 667,
    278, 333, 556, 556, 556, 556, 280, 556, 333, 737, 370, 556, 584, 333, 737, 333,
    400, 584, 333, 333, 333, 611, 556, 278, 333, 333, 365, 556, 834, 834, 834, 611,
    722, 722, 722, 722, 722, 722, 1000, 722, 667, 667, 667, 667, 278, 278, 278, 278,
    722, 722, 778, 778, 778, 778, 778, 584, 778, 722, 722, 722, 722, 667, 667, 611,
    556, 556, 556, 556, 556, 556, 889, 556, 556, 556, 556, 556, 278, 278, 278, 278,
    611, 611, 611, 611, 611, 611, 611, 584, 611, 611, 611, 611, 611, 556, 611, 556,
)

# Caractères Unicode courants hors cp1252 → équivalent imprimable.
_SUBST = {
    "\u2212": "-",      # signe moins
    "\u202f": "\xa0",   # espace fine insécable (format fr)
    "\u2009": " ", "\u2007": " ", "\u2002": " ", "\u2003": " ",
    "\u2192": "->", "\u2190": "<-", "\u2264": "<=", "\u2265": ">=",
    "\u2248": "~", "\u2713": "v", "\u2714": "v", "\u2717": "x",
    "\u25b2": "+", "\u25bc": "-",
}


def to_cp1252(s: str) -> bytes:
    """Texte → octets WinAnsi ; les caractères non représentables (emoji…)
    sont remplacés, ou supprimés s'ils n'ont pas d'équivalent."""
    out = bytearray()
    for ch in str(s):
        ch = _SUBST.get(ch, ch)
        for c in ch:
            try:
                out += c.encode("cp1252")
            except UnicodeEncodeError:
                if c.isspace():
                    out += b" "
                # sinon : supprimé (emoji, symboles exotiques)
    return bytes(out)


def text_width(s: str, size: float, bold: bool = False) -> float:
    tab = _W_BOLD if bold else _W_REG
    w = 0
    for b in to_cp1252(s):
        w += tab[b - 32] if b >= 32 else 0
    return w * size / 1000.0


def _esc(b: bytes) -> bytes:
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _num(x: float) -> str:
    s = f"{x:.2f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def _rgb(c) -> tuple:
    """'#rrggbb' ou (r, g, b) 0..1 → (r, g, b)."""
    if isinstance(c, str):
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return tuple(c)


def fit(s: str, width: float, size: float, bold: bool = False) -> str:
    """Tronque `s` avec « … » pour tenir dans `width`."""
    s = str(s)
    if text_width(s, size, bold) <= width:
        return s
    while s and text_width(s + "…", size, bold) > width:
        s = s[:-1]
    return (s.rstrip() + "…") if s else ""


def wrap(s: str, width: float, size: float, bold: bool = False) -> list[str]:
    """Découpe un paragraphe en lignes de largeur ≤ `width` (coupure aux espaces)."""
    lines: list[str] = []
    for para in str(s).split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = word if not cur else cur + " " + word
            if text_width(cand, size, bold) <= width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = word
        lines.append(fit(cur, width, size, bold))
    return lines


class Pdf:
    """Document PDF multipage, primitives de dessin."""

    def __init__(self, title: str = "", author: str = "Patrimony"):
        self.title, self.author = title, author
        self.pages: list[list[bytes]] = []

    @property
    def page_no(self) -> int:
        return len(self.pages)

    def add_page(self) -> None:
        self.pages.append([])

    def _op(self, s: str | bytes, page: int | None = None) -> None:
        ops = self.pages[-1 if page is None else page]
        ops.append(s.encode("latin-1") if isinstance(s, str) else s)

    def text(self, x: float, y: float, s: str, size: float = 10, bold: bool = False,
             color="#1f2328", align: str = "left", page: int | None = None) -> None:
        """Texte dont la LIGNE DE BASE est à `y` (repère haut-gauche)."""
        if align != "left":
            w = text_width(s, size, bold)
            x -= w if align == "right" else w / 2
        r, g, b = _rgb(color)
        self._op(f"BT /{'F2' if bold else 'F1'} {_num(size)} Tf {_num(r)} {_num(g)} {_num(b)} rg"
                 f" {_num(x)} {_num(PAGE_H - y)} Td (".encode("latin-1")
                 + _esc(to_cp1252(s)) + b") Tj ET", page)

    def rect(self, x: float, y: float, w: float, h: float, fill="#000000",
             stroke=None, lw: float = 0.5, page: int | None = None) -> None:
        if w <= 0 or h <= 0:
            return
        parts = []
        if fill is not None:
            r, g, b = _rgb(fill)
            parts.append(f"{_num(r)} {_num(g)} {_num(b)} rg")
        if stroke is not None:
            r, g, b = _rgb(stroke)
            parts.append(f"{_num(r)} {_num(g)} {_num(b)} RG {_num(lw)} w")
        op = "B" if fill is not None and stroke is not None else ("f" if fill is not None else "S")
        parts.append(f"{_num(x)} {_num(PAGE_H - y - h)} {_num(w)} {_num(h)} re {op}")
        self._op(" ".join(parts), page)

    def line(self, x1: float, y1: float, x2: float, y2: float, color="#d0d7de",
             lw: float = 0.5, dash: bool = False, page: int | None = None) -> None:
        r, g, b = _rgb(color)
        d = "[2 2] 0 d " if dash else ""
        self._op(f"q {d}{_num(r)} {_num(g)} {_num(b)} RG {_num(lw)} w {_num(x1)} {_num(PAGE_H - y1)} m"
                 f" {_num(x2)} {_num(PAGE_H - y2)} l S Q", page)

    def output(self) -> bytes:
        """Sérialise le document (flux compressés, table xref)."""
        if not self.pages:
            self.add_page()
        n = len(self.pages)
        # objets : 1 catalogue, 2 pages, 3-4 polices, 5 info, puis (page, contenu)×n
        objs: dict[int, bytes] = {}
        kids = " ".join(f"{6 + 2 * i} 0 R" for i in range(n))
        objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()
        objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        objs[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
        now = datetime.now(timezone.utc).strftime("D:%Y%m%d%H%M%SZ")
        objs[5] = (b"<< /Title (" + _esc(to_cp1252(self.title)) + b") /Author ("
                   + _esc(to_cp1252(self.author)) + b") /Producer (Patrimony) /CreationDate ("
                   + now.encode() + b") >>")
        for i, ops in enumerate(self.pages):
            pid, cid = 6 + 2 * i, 7 + 2 * i
            objs[pid] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_num(PAGE_W)} {_num(PAGE_H)}]"
                         f" /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {cid} 0 R >>").encode()
            data = zlib.compress(b"\n".join(ops))
            objs[cid] = (f"<< /Length {len(data)} /Filter /FlateDecode >>\nstream\n".encode()
                         + data + b"\nendstream")
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = {}
        for k in sorted(objs):
            offsets[k] = len(out)
            out += f"{k} 0 obj\n".encode() + objs[k] + b"\nendobj\n"
        xref = len(out)
        size = max(objs) + 1
        out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
        for k in range(1, size):
            out += f"{offsets[k]:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {size} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)
