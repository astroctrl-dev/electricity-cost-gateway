"""Conservative source metadata extraction for the published Arva wording."""
from datetime import date
from datetime import datetime
from html.parser import HTMLParser
import re

from .arva_parser import TariffError

MONTHS = "januar februar mars april mai juni juli august september oktober november desember".split()


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def resolve_effective_date(html, as_of=None):
    """Accept the explicit tariff announcement, not the article publication date."""
    parser = Text()
    parser.feed(html)
    parser.close()
    text = " ".join(" ".join(parser.parts).split())
    class YearHeadings(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.inside = False
            self.parts = []
            self.years = []

        def handle_starttag(self, tag, attrs):
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.inside = True
                self.parts = []

        def handle_data(self, data):
            if self.inside:
                self.parts.append(data)

        def handle_endtag(self, tag):
            if self.inside and tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                heading = " ".join("".join(self.parts).split())
                match = re.fullmatch(r"Nettleien\s+(20\d{2})", heading)
                if match:
                    self.years.append(int(match[1]))
                self.inside = False

    headings = YearHeadings()
    headings.feed(html)
    headings.close()
    heading_years = set(headings.years)
    stable = re.findall(
        r"Arva holder nettleia stabil fra (\d{1,2})\.\s*([a-z]+)\s+(\d{4})",
        text, re.IGNORECASE)
    announced = re.findall(
        r"Fra\s+(\d{1,2})\.\s*([a-z]+)\s+(\d{4})\s+øker Arva nettleien",
        text, re.IGNORECASE)
    if heading_years:
        if as_of is not None:
            current_date = as_of.date() if isinstance(as_of, datetime) else as_of
            if type(current_date) is date and current_date.year in heading_years:
                return date(current_date.year, 1, 1)
            raise TariffError("metadata_effective_date")
        if len(heading_years) == 1:
            return date(next(iter(heading_years)), 1, 1)
        # Without an applicable clock date, only a single explicit
        # announcement can establish the effective date.
        if len(announced) != 1:
            raise TariffError("metadata_effective_date")
        day, month, year = announced[0]
    else:
        matches = stable or announced
        if len(matches) != 1:
            raise TariffError("metadata_effective_date")
        day, month, year = matches[0]
    try:
        return date(int(year), MONTHS.index(month.lower()) + 1, int(day))
    except ValueError as exc:
        raise TariffError("metadata_effective_date") from exc
