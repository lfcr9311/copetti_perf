"""Leitura e gravacao minimas de .xlsx so com a biblioteca padrao (o
container nao tem openpyxl).

read_rows(path) -> lista de linhas (listas de str), linha i = linha i+1 da
primeira planilha. Datas viram dd/mm/aaaa e horas HH:MM.

write_columns(src, dst, start_col, cells) grava em dst uma copia de src com
celulas novas a partir da coluna start_col (0 = A) nas linhas pedidas
({indice da linha (0 = linha 1): [valores]}). As celulas que ja existiam
dessas linhas a partir de start_col sao apagadas (resultado de uma rodada
anterior). O resto do arquivo (formatacao, filtros, linhas ocultas) fica
como estava: o XML da planilha e editado no lugar.
"""

import datetime as dt
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
DATE_FORMATS = set(range(14, 18)) | {22}
TIME_FORMATS = set(range(18, 22)) | {45, 46, 47}
EPOCH = dt.datetime(1899, 12, 30)


class XlsxError(Exception):
    pass


def col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def col_letters(index):
    s, index = "", index + 1
    while index:
        index, r = divmod(index - 1, 26)
        s = chr(65 + r) + s
    return s


def first_sheet(z):
    """Caminho (dentro do zip) da primeira planilha do livro."""
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    sheet = wb.find("m:sheets/m:sheet", NS)
    if sheet is None:
        raise XlsxError("Planilha sem abas")
    rid = sheet.get(f"{{{NS['r']}}}id")
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    for rel in rels.findall("rel:Relationship", NS):
        if rel.get("Id") == rid:
            target = rel.get("Target")
            return target.lstrip("/") if target.startswith("/") \
                else posixpath.normpath(posixpath.join("xl", target))
    raise XlsxError("Nao achei a primeira aba no workbook.xml.rels")


def shared_strings(z):
    try:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    out = []
    for si in root.findall("m:si", NS):
        # texto simples (<t>) ou com formatacao (<r><t>); ignora <rPh>
        parts = [t.text or "" for t in si.findall("m:t", NS)] + \
                [t.text or "" for t in si.findall("m:r/m:t", NS)]
        out.append("".join(parts))
    return out


def style_kinds(z):
    """Para cada estilo de celula (atributo s): 'date', 'time', 'datetime'
    ou None."""
    try:
        root = ET.fromstring(z.read("xl/styles.xml"))
    except KeyError:
        return []
    custom = {int(f.get("numFmtId")): f.get("formatCode", "")
              for f in root.findall("m:numFmts/m:numFmt", NS)}
    kinds = []
    for xf in root.findall("m:cellXfs/m:xf", NS):
        fid = int(xf.get("numFmtId", 0))
        kind = None
        if fid in DATE_FORMATS:
            kind = "datetime" if fid == 22 else "date"
        elif fid in TIME_FORMATS:
            kind = "time"
        elif fid in custom:
            code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", custom[fid]).lower()
            has_date = bool(re.search(r"[dy]", code)) or "mmm" in code
            has_time = bool(re.search(r"[hs]", code))
            kind = "datetime" if has_date and has_time else \
                "date" if has_date else "time" if has_time else None
        kinds.append(kind)
    return kinds


def number_text(value, kind):
    x = float(value)
    if kind in ("date", "datetime", "time"):
        moment = EPOCH + dt.timedelta(days=x)
        moment += dt.timedelta(seconds=0.5)          # arredonda o segundo
        if kind == "time" or (kind == "datetime" and x < 1):
            return moment.strftime("%H:%M")
        if kind == "date":
            return moment.strftime("%d/%m/%Y")
        return moment.strftime("%d/%m/%Y %H:%M")
    return f"{int(x)}" if x.is_integer() else f"{x:g}"


def read_rows(path):
    with zipfile.ZipFile(path) as z:
        sheet = first_sheet(z)
        strings = shared_strings(z)
        kinds = style_kinds(z)
        root = ET.fromstring(z.read(sheet))
    rows = []
    for row in root.iterfind("m:sheetData/m:row", NS):
        r = int(row.get("r", len(rows) + 1)) - 1
        while len(rows) < r:
            rows.append([])
        values = []
        for c in row.findall("m:c", NS):
            ref = c.get("r")
            col = col_index(re.match(r"[A-Z]+", ref).group()) if ref \
                else len(values)
            t = c.get("t", "n")
            v = c.find("m:v", NS)
            v = v.text if v is not None and v.text is not None else ""
            if t == "s":
                text = strings[int(v)] if v else ""
            elif t == "inlineStr":
                text = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
            elif t == "b":
                text = "TRUE" if v == "1" else "FALSE" if v else ""
            elif t in ("str", "e"):
                text = v
            else:
                s = int(c.get("s", 0))
                kind = kinds[s] if s < len(kinds) else None
                text = number_text(v, kind) if v else ""
            values += [""] * (col - len(values))
            values.append(text)
        rows.append(values)
    return rows


# ------------------------------------------------------------- gravacao

CELL_RE = re.compile(r'<c\b[^>]*?(?:/>|>.*?</c>)', re.S)
ROW_RE = re.compile(r'(<row\b[^>]*?)(/>|>(.*?)</row>)', re.S)


def cell_xml(ref, value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"><v>{value!r}</v></c>'
    text = "" if value is None else str(value)
    if text == "":
        return ""
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return (f'<c r="{ref}" t="inlineStr"><is><t{space}>{escape(text)}</t>'
            f'</is></c>')


def write_columns(src, dst, start_col, cells):
    with zipfile.ZipFile(src) as z:
        sheet = first_sheet(z)
        xml = z.read(sheet).decode("utf-8")
        entries = [(info, z.read(info.filename)) for info in z.infolist()]
    if re.search(r"<\w+:sheetData\b", xml):
        raise XlsxError("Formato de planilha nao suportado (tags com "
                        "prefixo); salve de novo pelo Excel")
    last_col = start_col + max((len(v) for v in cells.values()), default=0) - 1

    def new_row(m):
        head = m.group(1)
        r = re.search(r'\br="(\d+)"', head)
        if not r:
            return m.group(0)
        i = int(r.group(1)) - 1
        if i not in cells:
            return m.group(0)
        body = m.group(3) or ""
        kept = []
        for c in CELL_RE.findall(body):
            ref = re.search(r'\br="([A-Z]+)\d+"', c)
            if ref is None or col_index(ref.group(1)) < start_col:
                kept.append(c)
        extra = "".join(cell_xml(f"{col_letters(start_col + k)}{i + 1}", v)
                        for k, v in enumerate(cells[i]))
        head = re.sub(r'\s+spans="[^"]*"', "", head)   # spans e opcional
        return f"{head}>{''.join(kept)}{extra}</row>"

    xml = ROW_RE.sub(new_row, xml)
    # dimensao da planilha: estende ate a ultima coluna nova
    def new_dim(m):
        a, b = m.group(1), m.group(2)
        bc, br = re.match(r"([A-Z]+)(\d+)", b).groups()
        if col_index(bc) < last_col:
            b = f"{col_letters(last_col)}{br}"
        return f'<dimension ref="{a}:{b}"/>'
    xml = re.sub(r'<dimension ref="([A-Z]+\d+):([A-Z]+\d+)"\s*/>', new_dim,
                 xml, count=1)

    tmp = dst.with_name(dst.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as out:
        for info, data in entries:
            if info.filename == sheet:
                data = xml.encode("utf-8")
            out.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    tmp.replace(dst)
