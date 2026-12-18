"""Read-only timetable discovery and conservative source matching."""
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, quote, unquote

from .schedule import _parse_block, _ScheduleHTMLParser, _parse_header

HOST = "orel.ranepa.ru"
BASE = "https://" + HOST
ROOTS = {
    "ГИА": "raspisanie-gosudarstvennoy-itogovoy-attestatsii",
    "ГМУ": "raspisanie-gosudarstvennoe-i-munitsipalnoe-upravlenie",
    "Юридический": "yuridicheskiy-fakultet",
    "Экономика и менеджмент": "ekonomicheskiy-fakultet",
    "ТТиС": "tekhnologicheskiy-fakultet",
    "Колледж": "kolledzh",
    "Аспирантура": "aspirantura",
}
ROOTS = {k: BASE + "/raspisanie/" + v + "/" for k, v in ROOTS.items()}
DOC = "/upload/orel/raspisanie/"
SECTION = re.compile(r"(очная|очно[- ]заочная|заочная|установочная|экзаменационная|сессия|аспирантура|[12] семестр|гиа)\b", re.I)


def norm(value):
    return re.sub(r"\s+", "", value.casefold().translate(str.maketrans("–—‑", "---")))


def address(parent, ref):
    if not ref or ref.startswith("#") or len(ref) > 2048 or "\\" in ref:
        return ""
    try:
        u = urlsplit(urljoin(parent, ref))
        if u.scheme != "https" or u.netloc.lower() not in (HOST, HOST + ":443"):
            return ""
        path = unquote(u.path, errors="strict")
        if ("%" in path or "\\" in path or ".." in path.split("/") or
                not path.isprintable() or not path.startswith((DOC, "/raspisanie/"))):
            return ""
        if path.startswith("/raspisanie/") and "." not in path.rsplit("/", 1)[-1]:
            path = path.rstrip("/") + "/"
        return BASE + quote(path, safe="/-._~()") + ("?" + u.query if u.query else "")
    except ValueError:
        return ""


class Index(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.links = []
        self.skip = 0
        self.link = None
        self.section = ""
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "header", "noscript"):
            self.skip += 1
        if self.skip:
            return
        if tag == "a":
            self.link = dict(attrs).get("href", "")
            self.parts = []
        if tag == "img" and self.link is not None:
            self.parts.append(dict(attrs).get("alt", ""))

    def handle_data(self, data):
        if self.skip:
            return
        text = " ".join(data.split())
        if self.link is not None:
            self.parts.append(text)
        elif SECTION.match(text) and len(text) <= 90:
            self.section = text

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "header", "noscript"):
            self.skip = max(0, self.skip - 1)
        if tag == "a" and self.link is not None:
            url = address(self.base, self.link)
            if url:
                self.links.append((url, " ".join(self.parts).strip(), self.section))
            self.link = None


def inspect_html(html):
    parser = _ScheduleHTMLParser()
    try:
        parser.feed(html)
        if not parser.blocks:
            return "PLACEHOLDER", "", []
        headers = [_parse_header(b["header"]) for b in parser.blocks]
        lessons = [event for block in parser.blocks for event in _parse_block(block)]
    except (ValueError, IndexError, KeyError, OverflowError):
        return "PARSE_ERROR", "", []
    group = headers[0][0]
    if any(norm(g) != norm(group) for g, _, _ in headers):
        return "MULTIPLE_GROUPS", "", []
    if not lessons:
        return "EMPTY_REVIEW", group, []
    return "OK", group, lessons
