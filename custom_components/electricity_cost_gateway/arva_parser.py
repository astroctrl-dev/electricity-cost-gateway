"""Arva residential tariff table parser (development candidate).

Source semantics and effective dates require independent verification.
"""
from datetime import date
from decimal import Decimal
from html.parser import HTMLParser
import re

SOURCE = "https://arva.no/ny-nettleie/Priser"
HEADERS = ("Kapasitetstrinn", "Fastledd måned", "Fastledd årlig",
           "Energiledd per kWh*")
# Inline markup does not split words; block and table edges separate text.
_TEXT_BREAKS = frozenset(
    "address article aside blockquote br caption dd details div dl dt fieldset "
    "figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol "
    "p pre section summary table td th tr ul".split()
)


class TariffError(ValueError):
    """Incomplete or ambiguous tariff data."""


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.notes = []
        self.text = []
        self.hidden = 0
        self.table = self.row = self.cell = None
        self.awaiting_note = False
        self.paragraph_start = None

    def handle_starttag(self, tag, attrs):
        if tag in _TEXT_BREAKS:
            self.handle_data(" ")
        if tag in ("script", "style"):
            self.hidden += 1
        if self.awaiting_note and tag == "p":
            if self.paragraph_start is not None:
                self.awaiting_note = False  # Previous paragraph never closed.
            self.paragraph_start = len(self.text)
        if tag == "table":
            self.awaiting_note = False
            self.paragraph_start = None
            if self.table is not None:
                raise TariffError("nested table")
            self.table = []
        elif tag == "tr" and self.table is not None:
            if self.row is not None:
                raise TariffError("unclosed row")
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            if self.cell is not None:
                raise TariffError("unclosed cell")
            if any(k in ("rowspan", "colspan") and v != "1" for k, v in attrs):
                raise TariffError("merged table cells")
            self.cell = []

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)
            if self.awaiting_note and self.paragraph_start is None and data.strip():
                self.awaiting_note = False  # Intervening visible text outside a p.
            if self.cell is not None:
                self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in _TEXT_BREAKS:
            self.handle_data(" ")
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag == "p" and self.awaiting_note and self.paragraph_start is not None:
            paragraph = "".join(self.text[self.paragraph_start:])
            self.paragraph_start = None
            if paragraph.strip():
                self.notes[-1] = " ".join(paragraph.split())
                self.awaiting_note = False
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.cell is not None:
                raise TariffError("unclosed cell")
            self.table.append(tuple(self.row))
            self.row = None
        elif tag == "table" and self.table is not None:
            if self.row is not None:
                raise TariffError("unclosed row")
            self.tables.append(self.table)
            self.notes.append("")
            if self.table:
                normalized = tuple(" ".join(cell.split())
                                   for cell in self.table[0])
                self.awaiting_note = (
                    normalized == HEADERS or normalized == (
                        "Kapasitetstrinn", "Fastledd måned",
                        "Energiledd per kWh*") or normalized == (
                        "Kapasitetstrinn", "Fastledd måned",
                        "Energiledd per kilowattime (kWh)*"))
            else:
                self.awaiting_note = False
            self.table = None


def _money(text):
    m = re.fullmatch(r"(\d+|\d{1,3}(?: \d{3})+) kr", text)
    if not m:
        raise TariffError("invalid NOK amount")
    return int(m[1].replace(" ", ""))


_NOTE_HOUR = r"([01]\d|2[0-3])(?::00)?"
_WINDOW_NOTE = re.compile(
    rf"\*\s*dag er kl\.\s*{_NOTE_HOUR}\s*[-–]\s*{_NOTE_HOUR}"
    rf"\s+og natt er kl\.\s*{_NOTE_HOUR}\s*[-–]\s*{_NOTE_HOUR}",
    re.IGNORECASE)


def _window_observation(note):
    default = ((6, 22), (22, 6))
    if not note:
        return {
            "status": "not_found",
            "reported_day_window": None,
            "reported_night_window": None,
            "reported_change": False,
        }
    if not re.search(r"\*\s*dag\b", note, re.IGNORECASE):
        return {
            "status": "not_found",
            "reported_day_window": None,
            "reported_night_window": None,
            "reported_change": False,
        }
    found = _WINDOW_NOTE.fullmatch(note)
    if not found:
        return {
            "status": "unreadable",
            "reported_day_window": None,
            "reported_night_window": None,
            "reported_change": None,
        }
    values = tuple(map(int, found.groups()))
    day, night = values[:2], values[2:]
    return {
        "status": "reported",
        "reported_day_window": list(day),
        "reported_night_window": list(night),
        "reported_change": (day, night) != default,
    }


def parse_tariff(html, effective_from):
    """Parse a complete tariff table; date must be verified by caller.

    Rates are Decimal in ore/kWh. Bounds are published labels, not
    an assertion of exact threshold inclusivity. Tax/time semantics
    must be verified before use in calculations.
    """
    if type(effective_from) is not date:
        raise TariffError("verified effective date required")
    parser = _Tables()
    parser.feed(html)
    parser.close()
    if parser.table is not None:
        raise TariffError("unclosed table")
    matches = []
    heading_by_table = []
    # Map each table to the most recent explicit year-section heading.
    # Old single-section pages have no such headings and retain legacy behavior.
    class _YearHeadings(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.heading = None
            self.in_heading = False
            self.current = []
            self.tables = []

        def handle_starttag(self, tag, attrs):
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.in_heading = True
                self.current = []

        def handle_data(self, data):
            if self.in_heading:
                self.current.append(data)

        def handle_endtag(self, tag):
            if self.in_heading and tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                value = " ".join("".join(self.current).split())
                match = re.fullmatch(r"Nettleien\s+(20\d{2})", value)
                self.heading = int(match[1]) if match else None
                self.in_heading = False
            elif tag == "table":
                self.tables.append(self.heading)

    headings = _YearHeadings()
    headings.feed(html)
    headings.close()
    heading_by_table = headings.tables
    oslo_year = effective_from.year
    has_year_sections = any(year is not None for year in heading_by_table)
    if has_year_sections:
        if not heading_by_table or oslo_year not in heading_by_table:
            raise TariffError("tariff_table_footnote")
        selected_year = oslo_year
    else:
        selected_year = None
    for table_index, table in enumerate(parser.tables):
        if not table:
            continue
        if has_year_sections and (
                table_index >= len(heading_by_table) or
                heading_by_table[table_index] != selected_year):
            continue
        headers = tuple(re.sub(r"\s+", " ", cell).strip() for cell in table[0])
        legacy = headers == HEADERS
        short = headers == (
            "Kapasitetstrinn", "Fastledd måned",
            "Energiledd per kWh*")
        short = short or headers == (
            "Kapasitetstrinn", "Fastledd måned",
            "Energiledd per kilowattime (kWh)*")
        if legacy or short:
            matches.append((table_index, table, short))
    if len(matches) != 1:
        raise TariffError("tariff_table_footnote")
    table_index, selected, short = matches[0]
    source_observation = _window_observation(parser.notes[table_index])
    rows = []
    for cells in selected[1:]:
        if len(cells) != (3 if short else 4):
            raise TariffError("invalid column count")
        if short:
            label, month, energy = cells
            year = None
        else:
            label, month, year, energy = cells
        if m := re.fullmatch(r"Fra (\d+)(?: kW)? til (\d+)(?: kW)?", label):
            lo, hi = map(int, m.groups())
        elif m := re.fullmatch(r"Mindre enn (\d+) kW", label):
            lo, hi = 0, int(m[1])
        elif re.fullmatch(r"Fra (\d+) kW og større", label):
            m = re.fullmatch(r"Fra (\d+) kW og større", label)
            lo, hi = int(m[1]), None
        elif re.fullmatch(r"Fra (\d+) kW", label):
            m = re.fullmatch(r"Fra (\d+) kW", label)
            lo, hi = int(m[1]), None
        else:
            raise TariffError("invalid tier label")
        m = re.fullmatch(
            r"dag (\d+(?:,\d+)?) øre\s*[-–]\s*natt (\d+(?:,\d+)?) øre",
            energy)
        if not m:
            raise TariffError("invalid energy rates")
        rates = tuple(Decimal(x.replace(",", ".")) for x in m.groups())
        rows.append((lo, hi, _money(month),
                     _money(year) if year is not None else None, *rates))
    if not rows or rows[0][0] != 0 or rows[-1][1] is not None:
        raise TariffError("incomplete tier coverage")
    for i, row in enumerate(rows):
        if i < len(rows) - 1:
            if row[1] is None or not row[0] < row[1] == rows[i+1][0]:
                raise TariffError("non-contiguous tiers")
        if row[4:] != rows[0][4:]:
            raise TariffError("inconsistent energy rates")
    return {"source": SOURCE, "currency": "NOK",
            "effective_from": effective_from, "tiers": tuple(rows),
            "day_window": (6, 22),
            "night_window": (22, 6),
            "source_window_observation": source_observation}
