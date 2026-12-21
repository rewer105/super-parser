from __future__ import annotations

from .teachers import SEP, parse_line

import re
from dataclasses import dataclass
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import List, Optional


TYPE_NAMES = {
    "л": "лекция",
    "лек": "лекция",
    "пр": "практика",
    "фк": "физическая культура",
    "лаб": "лабораторная работа",
    "сем": "семинар",
    "конс": "консультация",
    "зач": "зачёт",
    "диф.зач": "дифференцированный зачёт",
    "экз": "экзамен",
}

HEADER_RE = re.compile(
    r"учебной группы:\s*(?P<group>.+?)\s*Неделя:\s*(?P<week>\d+)-я\s*"
    r"\(\s*(?P<date_from>\d{2}\.\d{2}\.\d{4})\s*-\s*(?P<date_to>\d{2}\.\d{2}\.\d{4})\s*\)",
    re.S,
)
TYPE_SUBJECT_RE = re.compile(r"^(?P<type>[а-яёА-ЯЁ]{1,6})\.\s*(?P<subject>.+)$")
TYPE_SUBJECT_NO_DOT_RE = re.compile(r"^(?P<type>фк)(?P<subject>.+)$", re.I)
PAIR_COLUMNS = 8  # столбцы 1-я..8-я в таблице; лишний 9-й столбец — служебный, игнорируется
DAY_ROWS = 7  # Пнд..Вск


def _normalize_ws(text: str) -> str:
    """Схлопывает пробелы/переносы строк внутри одной строки текста."""
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class Lesson:
    group: str
    week_number: int
    date: str
    weekday: str
    lesson_number: int
    lesson_type: str
    lesson_type_name: str
    subject: str
    teacher: str
    room: str
    raw_time: str = ""
    week_start: str = ""
    week_end: str = ""


class _ScheduleHTMLParser(HTMLParser):
    """Извлекает пары (заголовок-параграф, таблица) из HTML-экспорта Word."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[dict] = []

        self._in_table = False
        self._capturing_header = False
        self._header_parts: List[str] = []

        self._current_block: Optional[dict] = None
        self._current_row: Optional[List[str]] = None
        self._in_cell = False
        self._cell_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self._in_table = True
            self._current_block = {
                "header": "".join(self._header_parts),
                "rows": [],
            }
            self._header_parts = []
            self._capturing_header = False
        elif tag == "tr" and self._in_table:
            self._current_row = []
        elif tag == "td" and self._in_table:
            self._in_cell = True
            self._cell_parts = []
        elif tag == "br":
            if self._in_cell:
                self._cell_parts.append("\n")
            elif self._capturing_header:
                self._header_parts.append("\n")
        elif tag == "p" and not self._in_table:
            self._capturing_header = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._in_cell:
            if self._current_row is None:
                raise ValueError("Malformed row")
            self._current_row.append("".join(self._cell_parts))
            self._in_cell = False
            self._cell_parts = []
        elif tag == "tr" and self._current_row is not None:
            if self._current_block is None:
                raise ValueError("Malformed table")
            self._current_block["rows"].append(self._current_row)
            self._current_row = None
        elif tag == "table" and self._current_block is not None:
            self.blocks.append(self._current_block)
            self._current_block = None
            self._in_table = False
        elif tag == "p" and self._capturing_header:
            self._capturing_header = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)
        elif self._capturing_header:
            self._header_parts.append(data)


def _parse_header(header_text: str) -> tuple[str, int, date]:
    match = HEADER_RE.search(_normalize_ws(header_text))
    if not match:
        raise ValueError(f"Не удалось разобрать заголовок недели: {header_text!r}")
    group = match.group("group").strip()
    week_number = int(match.group("week"))
    week_start = _parse_date(match.group("date_from"))
    return group, week_number, week_start


def _parse_date(raw: str) -> date:
    day, month, year = (int(part) for part in raw.split("."))
    return date(year, month, day)


def _split_cell_lines(cell_text: str) -> List[str]:
    lines = [_normalize_ws(part) for part in cell_text.split("\n")]
    return [line for line in lines if line and line != "_"]


# Glued prefixes require a capitalized subject. Never split words like "Лекарства".
PREFIX_TYPE = re.compile(r"^(?i:зач|экз|конс|лек)(?:\s+|(?=[А-ЯЁ][а-яё]))(.+)$")


def _parse_type_subject(line: str) -> tuple[str, str]:
    diff = re.match(r"^(?i:диф\s*\.?\s*зач)(?:\.\s*|\s+|(?=[А-ЯЁA-Z0-9]))(.+)$", line)
    if diff:
        return "диф.зач", _normalize_ws(diff[1])
    match = TYPE_SUBJECT_RE.match(line)
    if match:
        return match.group("type").lower(), _normalize_ws(match.group("subject"))
    match = PREFIX_TYPE.match(line)
    if match:
        return line[:match.start(1)].strip().lower(), _normalize_ws(match[1])
    match = TYPE_SUBJECT_NO_DOT_RE.match(line)
    if match:
        return match.group("type").lower(), _normalize_ws(match.group("subject"))
    return "", line


def _parse_teacher_room(line: str) -> tuple[str, str]:
    a = parse_line(line)
    return (a.name, a.room) if a.name else (line, "")


def _parse_subgroup_line(line: str) -> tuple[str, str]:
    a = parse_line(line)
    if not a.name:
        return line, ""
    label = f"{a.subgroup} п/г {a.name}" if a.subgroup else a.name
    return label, a.room


def _parse_teacher_room_cell(cell_lines: List[str]) -> tuple[str, str]:
    """Keep the original slot of a missing room in multi-teacher lessons."""
    if len(cell_lines) == 2:
        only = parse_line(cell_lines[1])
        if only.room and not only.name and not only.subgroup:
            return "", only.room
    pairs = []
    for line in cell_lines[1:]:
        pieces = SEP.split(line)
        if not all(parse_line(p).name for p in pieces):
            pieces = [line]
        pairs.extend(_parse_subgroup_line(p) for p in pieces if p.strip())
    labels = " / ".join(t for t, _ in pairs)
    rooms = " / ".join(r or "—" for _, r in pairs) if any(r for _, r in pairs) else ""
    return labels, rooms


def _parse_block(block: dict) -> List[Lesson]:
    group, week_number, week_start = _parse_header(block["header"])
    header = HEADER_RE.search(_normalize_ws(block["header"]))
    week_end = _parse_date(header.group("date_to")).isoformat()
    rows = [row for row in block["rows"] if row and row[0].strip()]
    times = rows[1] if len(rows) > 1 else []
    day_rows = rows[2:]

    lessons: List[Lesson] = []
    for day_index, row in enumerate(day_rows[:DAY_ROWS]):
        weekday_label = _normalize_ws(row[0]).split(",")[0]
        lesson_date = week_start + timedelta(days=day_index)

        for pair_index in range(1, PAIR_COLUMNS + 1):
            if pair_index >= len(row):
                break
            cell_lines = _split_cell_lines(row[pair_index])
            if not cell_lines:
                continue  # пустая ячейка — пропускаем

            lesson_type, subject = _parse_type_subject(cell_lines[0])
            teacher, room = _parse_teacher_room_cell(cell_lines)

            lessons.append(
                Lesson(
                    group=group,
                    week_number=week_number,
                    week_start=week_start.isoformat(), week_end=week_end,
                    date=lesson_date.isoformat(),
                    weekday=weekday_label,
                    lesson_number=pair_index,
                    lesson_type=lesson_type,
                    lesson_type_name=TYPE_NAMES.get(lesson_type, lesson_type),
                    subject=subject,
                    teacher=teacher,
                    room=room,
                    raw_time=_normalize_ws(times[pair_index]) if pair_index < len(times) else "",
                )
            )
    return lessons
