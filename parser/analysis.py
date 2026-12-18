"""Conservative group matching and event diagnostics. No publication."""
from collections import defaultdict
from dataclasses import asdict
import json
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
        if norm(place) in {"—", "-", "сдо", "онлайн", "аудиториянеуточнена"} or re.fullmatch(r"сдо\d+", norm(place)):
            place = ""
        yield {"teacher": "" if PLACEHOLDER.fullmatch(person.name) else person.name,
               "subgroup": person.subgroup, "room": place}


def record(event, source, index, faculty, reasons):
    start, end, basis = interval(event.raw_time, faculty, event.lesson_number)
    return dict(asdict(event), source=source, id=f"{source}.{index}", faculty=faculty,
                review=reasons, start=start, end=end, time_basis=basis,
                assignments=list(assignments(event.teacher, event.room)))


def clean(value):
    return " ".join(value.casefold().split())


def analyze(events, files, csv_bytes, emit):
    """Keep original events for replay. Only analyze matched, distinct rows."""
    resources = {"teacher": defaultdict(list), "room": defaultdict(list)}
    streams = defaultdict(list)
    subgroup_rows = []
    seen = set()
    for e in events:
        if e["review"] or not e["faculty"]:
            continue
        key = (e["faculty"], norm(e["group"]))
        date, start, end = e["date"], e["start"], e["end"]
        signature = (key, date, e["lesson_number"], start, end, e["lesson_type"],
                     e["subject"], e["teacher"], e["room"])
        if signature in seen:
            continue
        seen.add(signature)
        team = []
        for a in e["assignments"]:
            if a["subgroup"]:
                subgroup_rows.append((e["id"], date, e["faculty"], e["group"],
                                      a["subgroup"], a["teacher"], a["room"]))
            team.append((clean(a["teacher"]), norm(a["room"]), a["subgroup"]))
        if not start or not end:
            continue
        window = (date, start, end)
        candidate = None
        if (e["lesson_type_name"] and clean(e["subject"]) and team
                and all(t and r and not sub for t, r, sub in team)):
            candidate = (window, clean(e["subject"]), clean(e["lesson_type_name"]),
                         tuple(sorted(team)))
            streams[candidate].append((key, e))
        for kind, idx in (("teacher", 0), ("room", 1)):
            for name in {member[idx] for member in team if member[idx]}:
                resources[kind][date, name].append((start, end, key, candidate, e["id"]))

    rows = []
    for (window, subject, kind, team), matches in streams.items():
        if len({key for key, _ in matches}) < 2:
            continue
        labels = sorted({e["faculty"] + " / " + e["group"] for _, e in matches})
        basis = "bells" if any(e["time_basis"] == "bells" for _, e in matches) else "document"
        rows.append((*window, basis, subject, kind, json.dumps(team, ensure_ascii=False),
                     " | ".join(labels), " ".join(e["id"] for _, e in matches)))
    files["streams.csv"] = csv_bytes("date start end basis subject type team groups event_ids", rows)
    files["subgroups.csv"] = csv_bytes("event date faculty group subgroup teacher room", subgroup_rows)
    emit(f"Кандидатов на поток {len(rows)}, назначений подгрупп {len(subgroup_rows)}.")
    for kind, buckets in resources.items():
        conflicts = []
        for (day, resource), items in buckets.items():
            # Report a shared window once even if hundreds of events use the resource.
            boundaries = sorted({t for item in items for t in item[:2]})
            for start, end in zip(boundaries, boundaries[1:]):
                active = [x for x in items if x[0] <= start and x[1] >= end]
                if len(active) < 2:
                    continue
                candidate = active[0][3]
                if (candidate and all(x[3] == candidate for x in active)
                        and len({x[2] for x in active}) == len(active)):
                    continue
                conflicts.append((day, start, end, resource, len(active),
                                  " ".join(x[4] for x in active)))
        files[kind+"_conflicts.csv"] = csv_bytes(
            "date overlap_start overlap_end resource count event_ids", conflicts)
        emit(f"Интервалов для проверки ({kind}) {len(conflicts)}.")
