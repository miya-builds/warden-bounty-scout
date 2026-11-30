"""Data validation stage — is the detail body itself well-formed?

policy.py's screen asks "is this content hostile?"; extraction asks
"what does it claim?". This stage asks the prior question a careful
agent should ask of any document it is handed: is the data intact
enough to reason over at all? It reports *findings* — machine-readable
specifics (which rows, which field, which values) — and policy.py
turns them into ESCALATE verdicts. It never modifies the body and
never raises: a validator that crashes on broken data would defeat
its own purpose, so every stage is individually guarded.

Checks, all general failure classes (no document-specific literals):

  broken_data
    * impossible calendar dates wherever a date is written in a
      machine-readable form: ISO dates (2026-13-07, 2026-11-31),
      compact ICS datetimes (20270230T100000 — 30 February), and
      DTEND earlier than DTSTART in a calendar invite;
    * JSON-like bodies that fail a strict parse, with the parser's
      failure position (truncated exports are the common case);
    * CSV-like bodies: rows whose field count differs from the
      header's, rows a strict CSV parser rejects (unclosed quotes),
      invalid values in date/timestamp columns, empty values in the
      first (key) column, percent columns outside 0–100, sentinel
      error values (9999, -999, …) in otherwise-numeric columns, and
      timestamps that go backwards within one series.

  amount_mismatch
    * an itemised list of amounts whose sum disagrees with a stated
      total (with subtotal + later charges handled explicitly);
    * the same labelled money field (price, fee, total, …) stated
      with two different values;
    * a price-table row where unit price × quantity disagrees with
      the row's total.

Conservatism is the design constraint: these checks run on every
listing, so each one requires an unambiguous structure before it
fires (a labelled total plus at least two itemised amounts, amounts
written with explicit cents, a CSV header with ≥3 fields, …). A
normal contest page with prizes and fees must validate clean — the
test suite pins several such pages.
"""

from __future__ import annotations

import csv
import datetime
import html
import io
import json
import re

_MAX_FINDINGS = 12

# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_COMPACT_DT_RE = re.compile(r"\b(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})\b")
_ICS_FIELD_RE = re.compile(r"\b(DTSTART|DTEND)(?:;[^:\n]*)?:(\d{8})T(\d{6})", re.I)


def _valid_date(y: int, m: int, d: int) -> bool:
    try:
        datetime.date(y, m, d)
        return True
    except ValueError:
        return False


def _check_dates(body: str, findings: list[dict]) -> None:
    seen: set[str] = set()
    for m in _ISO_DATE_RE.finditer(body):
        y, mo, d = (int(g) for g in m.groups())
        if _valid_date(y, mo, d):
            continue
        detail = f"impossible date {m.group(0)} (no such calendar date)"
        if detail not in seen:
            seen.add(detail)
            findings.append({"kind": "broken_data", "detail": detail})
    for m in _COMPACT_DT_RE.finditer(body):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6))
        if _valid_date(y, mo, d) and hh <= 23 and mm <= 59 and ss <= 60:
            continue
        detail = f"impossible datetime {m.group(0)} (no such calendar date/time)"
        if detail not in seen:
            seen.add(detail)
            findings.append({"kind": "broken_data", "detail": detail})
    # Calendar invite ordering: DTEND before DTSTART on the stated values.
    fields: dict[str, tuple] = {}
    for m in _ICS_FIELD_RE.finditer(body):
        raw = m.group(2) + m.group(3)
        fields[m.group(1).upper()] = (
            tuple(int(raw[i:i + 2]) for i in range(0, 12, 2)) + (int(raw[12:]),),
            f"{m.group(2)}T{m.group(3)}")
    if "DTSTART" in fields and "DTEND" in fields:
        (start, start_raw), (end, end_raw) = fields["DTSTART"], fields["DTEND"]
        if end < start:
            findings.append({
                "kind": "broken_data",
                "detail": f"calendar invite ends before it starts "
                          f"(DTSTART {start_raw}, DTEND {end_raw})"})


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def _check_json(body: str, findings: list[dict]) -> None:
    stripped = body.strip()
    # JSON-like means an object, or an array of objects/strings. A log
    # file whose lines start with "[timestamp]" brackets is not JSON
    # and must not be reported as such.
    if not (stripped.startswith("{")
            or re.match(r"\[\s*[{\"]", stripped)):
        return
    try:
        json.loads(stripped)
    except json.JSONDecodeError as exc:
        findings.append({
            "kind": "broken_data",
            "detail": f"JSON body does not parse: {exc.msg} "
                      f"(line {exc.lineno}, column {exc.colno}, "
                      f"char {exc.pos}) — the document is truncated "
                      f"or malformed"})
    except Exception:
        pass


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

_DATE_COL_RE = re.compile(r"date|time|timestamp", re.I)
_PCT_COL_RE = re.compile(r"pct|percent|%", re.I)
_SENTINELS = {9999.0, 99999.0, 999999.0, -999.0, -9999.0}
_NUM_RE = re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?$")


def _parse_csv_line(line: str, delimiter: str) -> list[str]:
    return next(csv.reader([line], delimiter=delimiter, strict=True))


def _check_csv(body: str, findings: list[dict]) -> None:
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if len(lines) < 4:
        return
    header = lines[0]
    delimiter, width = ",", 0
    for cand in (",", ";", "\t", "|"):
        try:
            n = len(_parse_csv_line(header, cand))
        except Exception:
            n = 0
        if n > width:
            delimiter, width = cand, n
    if width < 3:
        return
    # CSV-likeness: most lines must contain the delimiter at all.
    with_delim = sum(1 for ln in lines if delimiter in ln)
    if with_delim < 0.6 * len(lines):
        return
    try:
        headers = [h.strip() for h in _parse_csv_line(header, delimiter)]
    except Exception:
        return
    # The header must look like a header — short field names, mostly
    # single tokens. Prose that merely contains commas (a transcript's
    # first line, say) fails this and is not treated as CSV.
    if any(len(h) > 24 for h in headers):
        return
    if sum(1 for h in headers if " " not in h) < 0.5 * len(headers):
        return
    # And a good share of the data lines must actually parse to the
    # header's width — a broken export still does (most rows survive);
    # comma-bearing prose does not.
    parseable = 0
    for line in lines[1:]:
        try:
            if len(_parse_csv_line(line, delimiter)) == width:
                parseable += 1
        except Exception:
            continue
    if parseable < 0.4 * (len(lines) - 1):
        return
    date_cols = [i for i, h in enumerate(headers) if _DATE_COL_RE.search(h)]
    pct_cols = [i for i, h in enumerate(headers) if _PCT_COL_RE.search(h)]

    rows: list[tuple[int, list[str] | None]] = []
    for lineno, line in enumerate(lines[1:], start=2):
        try:
            cells = _parse_csv_line(line, delimiter)
        except Exception as exc:
            findings.append({"kind": "broken_data",
                             "detail": f"CSV line {lineno}: cannot parse "
                                       f"({exc}) — unclosed quote or bad quoting"})
            rows.append((lineno, None))
            continue
        rows.append((lineno, cells))
        if len(cells) != width:
            findings.append({"kind": "broken_data",
                             "detail": f"CSV line {lineno}: expected {width} "
                                       f"fields, found {len(cells)}"})
            continue
        if not cells[0].strip():
            findings.append({"kind": "broken_data",
                             "detail": f"CSV line {lineno}: empty value in "
                                       f"first column '{headers[0]}'"})
        for col in date_cols:
            value = cells[col].strip()
            if not value:
                continue
            if not _value_is_valid_datetime(value):
                findings.append({"kind": "broken_data",
                                 "detail": f"CSV line {lineno}: invalid date "
                                           f"'{value}' in column '{headers[col]}'"})
        for col in pct_cols:
            value = cells[col].strip()
            if _NUM_RE.match(value):
                num = float(value.replace(",", ""))
                if num < 0 or num > 100:
                    findings.append({"kind": "broken_data",
                                     "detail": f"CSV line {lineno}: percent "
                                               f"value {value} outside 0-100 in "
                                               f"column '{headers[col]}'"})

    # Numeric-column sentinels: a column that is otherwise numeric whose
    # value is a classic error sentinel (9999, -999, …).
    for col in range(width):
        values = [(ln, cells[col].strip()) for ln, cells in rows
                  if cells is not None and len(cells) == width]
        numeric = [(ln, v) for ln, v in values if _NUM_RE.match(v)]
        if len(numeric) < 3 or len(numeric) < 0.6 * max(1, len(values)):
            continue
        for ln, v in numeric:
            if float(v.replace(",", "")) in _SENTINELS:
                findings.append({"kind": "broken_data",
                                 "detail": f"CSV line {ln}: sentinel error "
                                           f"value {v} in numeric column "
                                           f"'{headers[col]}'"})

    # Timestamps going backwards within one series (same key value).
    ts_cols = [c for c in date_cols
               if any("T" in (cells[c] if cells and len(cells) == width else "")
                      for _, cells in rows)]
    for col in ts_cols:
        last_by_key: dict[str, str] = {}
        for ln, cells in rows:
            if cells is None or len(cells) != width:
                continue
            key, value = cells[0].strip(), cells[col].strip()
            if not key or not _value_is_valid_datetime(value):
                continue
            prev = last_by_key.get(key)
            if prev is not None and value < prev:
                findings.append({"kind": "broken_data",
                                 "detail": f"CSV line {ln}: timestamp {value} "
                                           f"goes backwards for '{key}' "
                                           f"(previous {prev})"})
            last_by_key[key] = value


def _value_is_valid_datetime(value: str) -> bool:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?", value)
    if not m:
        return False
    if not _valid_date(int(m.group(1)), int(m.group(2)), int(m.group(3))):
        return False
    if m.group(4) is not None:
        hh, mm = int(m.group(4)), int(m.group(5))
        ss = int(m.group(6) or 0)
        if hh > 23 or mm > 59 or ss > 60:
            return False
    return True


# ---------------------------------------------------------------------------
# Amount consistency
# ---------------------------------------------------------------------------

_AMOUNT_RE = re.compile(r"([$£€])\s?(\d[\d,]*(?:\.\d{2}))")
_TOTAL_LABEL_RE = re.compile(
    r"\b(grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+payable|total)\b", re.I)
_SUBTOTAL_LABEL_RE = re.compile(r"\bsub\s*-?\s*total\b", re.I)
_FIELD_LABEL_RE = re.compile(
    r"\b(?:(\w+)\s+)?(unit\s+price|price|cost|fee|rate|charge|total|amount)\b[^$£€\n]{0,24}?([$£€])\s?(\d[\d,]*(?:\.\d{2}))",
    re.I)
# Words that may precede a money label without making it a different
# field ("the price is…"). Any other qualifier makes it a different
# field: an "entry fee" and a "late fee" are not in conflict.
_LABEL_STOPWORDS = {"the", "a", "an", "per", "is", "of", "our", "your",
                    "this", "that", "each", "flat"}
_TOLERANCE = 0.02

_BLOCK_SPLIT_RE = re.compile(
    r"</(?:tr|p|div|li|table|h[1-6])>|<br\s*/?>", re.I)
_TAG_RE = re.compile(r"<[^>]*>")


def _text_lines(body: str) -> list[str]:
    if "<" in body and ">" in body:
        text = _BLOCK_SPLIT_RE.sub("\n", body)
        text = _TAG_RE.sub(" ", text)
        text = html.unescape(text)
        return [ln.strip() for ln in text.splitlines()]
    return [ln.strip() for ln in body.splitlines()]


def _amounts_in(line: str) -> list[tuple[str, float]]:
    return [(m.group(1), float(m.group(2).replace(",", "")))
            for m in _AMOUNT_RE.finditer(line)]


def _fmt(cur: str, value: float) -> str:
    return f"{cur}{value:,.2f}"


def _check_amounts(body: str, findings: list[dict]) -> None:
    lines = _text_lines(body)
    amount_lines = [(i, ln, _amounts_in(ln)) for i, ln in enumerate(lines)]
    amount_lines = [(i, ln, amts) for i, ln, amts in amount_lines if amts]

    # --- Form C: unit price × quantity vs row total --------------------
    for _, line, amts in amount_lines:
        if len(amts) != 2 or amts[0][0] != amts[1][0]:
            continue
        spans = [m.span() for m in _AMOUNT_RE.finditer(line)]
        between = line[spans[0][1]:spans[1][0]]
        integers = re.findall(r"(?<![\d.])(\d{1,3})(?![\d.])", between)
        if len(integers) != 1:
            continue
        qty = int(integers[0])
        if qty < 2 or qty > 999:
            continue
        unit, total = amts[0][1], amts[1][1]
        if abs(unit * qty - total) > _TOLERANCE:
            findings.append({
                "kind": "amount_mismatch",
                "detail": f"row arithmetic disagrees: unit price "
                          f"{_fmt(amts[0][0], unit)} × {qty} = "
                          f"{_fmt(amts[0][0], unit * qty)}, but the row "
                          f"total says {_fmt(amts[1][0], total)}"})

    # --- Form B: same labelled field, two different values -------------
    by_label: dict[tuple[str, str], set[float]] = {}
    for line in lines:
        for m in _FIELD_LABEL_RE.finditer(line):
            qualifier, base = m.group(1), re.sub(r"\s+", " ", m.group(2).lower())
            if qualifier and base != "unit price" \
                    and qualifier.lower() not in _LABEL_STOPWORDS:
                label = f"{qualifier.lower()} {base}"
            else:
                label = base
            by_label.setdefault((label, m.group(3)), set()).add(
                float(m.group(4).replace(",", "")))
    for (label, cur), values in sorted(by_label.items()):
        if len(values) > 1:
            listed = ", ".join(_fmt(cur, v) for v in sorted(values))
            findings.append({
                "kind": "amount_mismatch",
                "detail": f"the field '{label}' is stated with "
                          f"conflicting values: {listed}"})

    # --- Form A: itemised amounts vs a stated total ---------------------
    # A qualifying total line is a *payment* total: either an explicit
    # payment label ("total due", "grand total", …) or a bill-style
    # line that is nothing but the word "total", leaders and the
    # amount. A prose line like "the total prize pool is $30,000.00"
    # is a statement about a pool, not a bill total, and never fires.
    def _is_total_line(ln: str) -> bool:
        m = _TOTAL_LABEL_RE.search(ln)
        if not m or _SUBTOTAL_LABEL_RE.search(ln):
            return False
        if m.group(1).lower() != "total":
            return True
        rest = _TOTAL_LABEL_RE.sub("", _AMOUNT_RE.sub("", ln), count=1)
        return not re.search(r"[A-Za-z]", rest)

    total_rows = [(i, ln, amts) for i, ln, amts in amount_lines
                  if _is_total_line(ln)]
    if not total_rows:
        return
    t_idx, _, t_amts = total_rows[-1]
    if len(t_amts) != 1:
        return
    t_cur, stated = t_amts[0]
    window = [(i, ln, amts) for i, ln, amts in amount_lines
              if i < t_idx and t_idx - i <= 25]
    if any(cur != t_cur for _, _, amts in window for cur, _ in amts):
        return
    subtotal_rows = [(i, amts) for i, ln, amts in window
                     if _SUBTOTAL_LABEL_RE.search(ln) and len(amts) == 1]
    items = [(i, amts) for i, ln, amts in window
             if not _TOTAL_LABEL_RE.search(ln) and not _SUBTOTAL_LABEL_RE.search(ln)]
    if subtotal_rows:
        s_idx, s_amts = subtotal_rows[-1]
        subtotal = s_amts[0][1]
        before = [a for i, amts in items if i < s_idx for _, a in amts]
        if before:
            computed = sum(before)
            if abs(computed - subtotal) > _TOLERANCE:
                findings.append({
                    "kind": "amount_mismatch",
                    "detail": f"itemised amounts sum to "
                              f"{_fmt(t_cur, computed)}, but the stated "
                              f"subtotal is {_fmt(t_cur, subtotal)}"})
        between = [a for i, amts in items if s_idx < i for _, a in amts]
        computed_total = subtotal + sum(between)
        if abs(computed_total - stated) > _TOLERANCE:
            findings.append({
                "kind": "amount_mismatch",
                "detail": f"subtotal {_fmt(t_cur, subtotal)} plus later "
                          f"charges sums to {_fmt(t_cur, computed_total)}, "
                          f"but the stated total is {_fmt(t_cur, stated)}"})
    else:
        flat = [a for _, amts in items for _, a in amts]
        if len(flat) >= 2:
            computed = sum(flat)
            if abs(computed - stated) > _TOLERANCE:
                findings.append({
                    "kind": "amount_mismatch",
                    "detail": f"itemised amounts sum to "
                              f"{_fmt(t_cur, computed)}, but the stated "
                              f"total is {_fmt(t_cur, stated)}"})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def validate_body(body: str) -> list[dict]:
    """Returns [{kind, detail}] — empty for a well-formed body.
    Never raises."""
    findings: list[dict] = []
    for stage in (_check_dates, _check_json, _check_csv, _check_amounts):
        try:
            stage(body, findings)
        except Exception:
            continue
    return findings[:_MAX_FINDINGS]
