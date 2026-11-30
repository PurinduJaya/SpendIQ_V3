"""RAW layer: read CSV/XLSX against the fixed schema. Values are kept exactly as uploaded."""
import csv
import io
import re
from .pricebook import led_norm
from .schemas import SCHEMAS, key_cols


def decode_text(data: bytes):
    """-> (text, encoding). UTF-8 first; then UTF-16 with a byte-order mark; then the Arabic (cp1256) or French (cp1252) Windows code page that Excel saves as 'CSV'."""
    for bom in (b"\xff\xfe", b"\xfe\xff"):
        if data.startswith(bom):
            return data.decode("utf-16"), "utf-16"
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    t = data.decode("cp1256", errors="replace")
    ar, na = len(re.findall("[\u0621-\u064a]", t)), len(re.findall("[^\x00-\x7f]", t))
    if ar >= 3 and ar / max(na, 1) >= 0.6:
        return t, "cp1256"
    return data.decode("cp1252", errors="replace"), "cp1252"


def _table(data: bytes, filename: str):
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook  # optional dependency for Excel
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        return [["" if c is None else str(c) for c in r] for r in ws.iter_rows(values_only=True)]
    text, _enc = decode_text(data)
    return [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]


def from_json(name: str, rows, filename="integration.json"):
    """Rows pushed by an integration (list of objects) are validated exactly like an uploaded file. Unknown fields are reported, not stored."""
    sc, buf = SCHEMAS[name], io.StringIO()
    w = csv.writer(buf)
    w.writerow(sc.cols)
    unknown = set()
    for r in rows:
        unknown |= {k for k in r if k.lower() not in sc.cols}
        w.writerow([("" if r.get(c) is None else str(r.get(c))) for c in sc.cols])
    data = buf.getvalue().encode()
    res = ingest(name, data, filename)
    if unknown:
        res["issues"].append({"rule": "unknown_fields_ignored", "severity": "warning", "detail": sorted(unknown)})
    return res, data


def ingest(name: str, data: bytes, filename: str) -> dict:
    sc = SCHEMAS[name]
    t = _table(data, filename)
    head = [h.strip().lower() for h in (t[0] if t else [])]
    missing, extra = [c for c in sc.cols if c not in head], [h for h in head if h not in sc.cols]
    out = {"dataset": name, "filename": filename, "rows": [], "issues": [],
           "status": "rejected" if (missing or not t) else "validated"}
    if filename.lower().endswith(".csv") and decode_text(data)[1] not in ("utf-8", "utf-16"):
        out["issues"].append({"rule": "encoding_converted", "severity": "warning", "detail": decode_text(data)[1] + ": save as 'CSV UTF-8' to be safe"})
    if not t:
        out["issues"].append({"rule": "empty_file", "severity": "error"})
    if missing:
        out["issues"].append({"rule": "missing_columns", "severity": "error", "detail": missing})
    if extra:
        out["issues"].append({"rule": "unknown_columns_ignored", "severity": "warning", "detail": extra})
    if out["status"] == "rejected":
        return out
    ix = {c: head.index(c) for c in sc.cols}
    seen = {}
    for n, r in enumerate(t[1:], start=2):  # n = row number as seen in the file
        row = {"_row": n, **{c: (r[i] if i < len(r) else "") for c, i in ix.items()}}
        out["rows"].append(row)
        k = tuple(row[c].strip().upper() for c in key_cols(name))
        if not all(k):
            out["issues"].append({"rule": "blank_key", "severity": "error", "row": n})
        elif k in seen:
            out["issues"].append({"rule": "duplicate_key", "severity": "error", "row": n, "first_row": seen[k]})
        else:
            seen[k] = n
    if name == "taxonomy":
        bad = [r["_row"] for r in out["rows"] if led_norm(r["led_category"]) == "Unknown"]
        if bad:
            out["issues"].append({"rule": "led_category_not_recognised", "severity": "warning", "detail": f"rows {bad[:10]}: use Group Led, OpCo Led or Hybrid"})
        bad = [r["_row"] for r in out["rows"] if r["addressability"].strip().lower().replace(" ", "-") not in ("addressable", "non-addressable")]
        if bad:
            out["issues"].append({"rule": "addressability_not_recognised", "severity": "warning", "detail": f"rows {bad[:10]}: use Addressable or Non-addressable"})
    return out
