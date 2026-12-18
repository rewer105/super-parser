"""Conservative group matching and event diagnostics. No publication."""
from dataclasses import asdict
import re

from .catalog import norm
from .teachers import parse_line, PLACEHOLDER

UNIVERSITY = ("08:00-09:20", "09:40-11:00", "11:30-12:50", "13:10-14:30",
              "14:50-16:10", "16:40-18:00", "18:20-19:40", "20:00-21:20")
COLLEGE = ("08:00-09:30", "09:40-11:10", "11:40-13:10", "13:20-14:50",
           "15:00-16:30", "17:00-18:30", "18:40-20:10", "20:20-21:50")
ACCEPTED = {"OK", "EXTRA_BRACKET", "POSTGRAD_SUFFIX", "NAME_SEPARATOR"}


def match_group(faculty, label, document):
    a, b = norm(label), norm(document)
    if faculty == "ГИА":
        return "GIA_REVIEW"
    if not a or not b:
        return "EMPTY_NAME"
    if a == b:
        return "OK"
    if a == b + ")" and b.endswith(")") and b.count("(") == b.count(")"):
        return "EXTRA_BRACKET"
    if (faculty == "Аспирантура" and re.fullmatch(r"\d+[а-яё]+", a)
            and b == a + "(а)"):
        return "POSTGRAD_SUFFIX"
    suffix = re.fullmatch(r"(\d+\s*[а-яё]+)\s+([а-яё]+)", label.strip().casefold())
    if (faculty == "Юридический" and suffix
            and b == norm(suffix[1]) + "-" + suffix[2]):
        return "NAME_SEPARATOR"
    levels = [re.search(r"\(([бма])\)$", value) for value in (a, b)]
    if all(levels) and levels[0][1] != levels[1][1]:
        return "LEVEL_MISMATCH"
    return "GROUP_MISMATCH"


def interval(raw, faculty, pair):
    values = re.fullmatch(r"([01]?\d|2[0-3])[:.]([0-5]\d)\s*[-–—]\s*([01]?\d|2[0-3])[:.]([0-5]\d)", raw)
    if values:
        start = values[1].zfill(2) + ":" + values[2]
        end = values[3].zfill(2) + ":" + values[4]
        if start < end:
            return start, end, "document"
    if not faculty or (raw and not re.fullmatch(r"00:00\s*[-–—]\s*00:00", raw)):
        return "", "", "unknown"
    bells = COLLEGE if faculty == "Колледж" else UNIVERSITY
    start, end = bells[pair-1].split("-")
    return start, end, "bells"


def assignments(teacher, room):
    labels = teacher.split(" / ")
    rooms = room.split(" / ") if room else [""] * len(labels)
    for i, label in enumerate(labels):
        person = parse_line(label)
        place = rooms[i] if len(rooms) == len(labels) else ""
        if norm(place) in {"—", "-", "аудиториянеуточнена"}:
            place = ""
        virtual = re.fullmatch(r"(?:сдо\d*|онлайн|online)", norm(place))
        mode = "ONLINE" if virtual else ("OFFLINE" if place else "UNKNOWN")
        yield {"mode": mode, "teacher": "" if PLACEHOLDER.fullmatch(person.name) else person.name,
               "subgroup": person.subgroup, "room": place}


def record(event, source, index, faculty, reasons):
    start, end, basis = interval(event.raw_time, faculty, event.lesson_number)
    return dict(asdict(event), source=source, id=f"{source}.{index}", faculty=faculty,
                review=reasons, start=start, end=end, time_basis=basis,
                assignments=list(assignments(event.teacher, event.room)))


def clean(value):
    return " ".join(value.casefold().split())


def analyze(events, files, csv_bytes, emit, periods=None):
    from .merge import process
    return process(events, files, csv_bytes, emit, periods or {})
