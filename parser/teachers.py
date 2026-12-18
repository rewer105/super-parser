"""Pure decoding of timetable cells, including subgroup labels."""
from dataclasses import dataclass
import re

PREFIX = re.compile(r"^(\d+)\s*п\s*/\s*г\.?\s*(.+)$", re.I)
NAME = re.compile(r"([а-яё]+(?:-[а-яё]+)*)\s+([а-яё])\.\s*([а-яё])\.\s*(.*)", re.I)
SEP = re.compile(r"\s+/\s+(?![гГ]\b)|\s*/\s*(?=\d+\s*п\s*/\s*г)", re.I)
PLACEHOLDER = re.compile(r"Преподаватель РАНХиГС (\d+)(?: (.*))?", re.I)
ROOM_ONLY = re.compile(r"(?:[А-ЯЁ]_\d+[-–]\d+|СДО\d+)", re.I)


@dataclass(frozen=True)
class Assignment:
    name: str
    subgroup: str
    room: str
    raw: str

    @property
    def key(self):
        return self.name.casefold()


def parse_line(line):
    line = " ".join(line.split())
    prefix = PREFIX.fullmatch(line)
    number, text = prefix.groups() if prefix else ("", line)
    placeholder = PLACEHOLDER.fullmatch(text)
    if placeholder:
        return Assignment(f"Преподаватель РАНХиГС {placeholder[1]}", number, placeholder[2] or "", line)
    if ROOM_ONLY.fullmatch(text):
        return Assignment("", number, text, line)
    match = NAME.fullmatch(text)
    if not match:
        return Assignment("", number, "", line)
    surname, first, second, room = match.groups()
    name = f"{surname.title()} {first.upper()}.{second.upper()}."
    return Assignment(name, number, room.strip(), line)
