"""Validate calendar continuity inside one source before grouping lessons."""
from collections import defaultdict
from datetime import date, timedelta

from .catalog import norm

DAYS = {name: i for i, labels in enumerate((
    ("пнд", "пн", "понедельник"), ("втр", "вт", "вторник"),
    ("срд", "ср", "среда"), ("чтв", "чт", "четверг"),
    ("птн", "пт", "пятница"), ("сбт", "сб", "суббота"),
    ("вск", "вс", "воскресенье"))) for name in labels}
DAY = timedelta(days=1)


def check_dates(events, files, csv_bytes, emit):
    anchors = defaultdict(set)
    blocks = defaultdict(list)
    changes = {}
    report = []
    for e in events:
        actual = date.fromisoformat(e["date"])
        weekday = DAYS.get(e["weekday"].strip().casefold().rstrip("."))
        key = (e["source"], norm(e["group"]))
        week = e["week_number"]
        if weekday is None:
            changes[e["id"]] = dict(e, review=[*e["review"], "DATE_REVIEW"])
            report.append((e["id"], e["source"], e["group"], week, e["weekday"],
                           actual.isoformat(), "", "DATE_REVIEW"))
            continue
        monday = actual - weekday * DAY
        blocks[key, week].append((e, actual, weekday, monday))
        if actual.weekday() == weekday and 1 <= week <= 54:
            anchors[key].add(monday - (week-1)*7*DAY)

    fixed, pending = 0, len(report)
    for (key, week), rows in blocks.items():
        starts = {r[3] for r in rows}
        ends = {r[0].get("week_end") for r in rows if r[0].get("week_end")}
        starts_in_html = {r[0].get("week_start") for r in rows if r[0].get("week_start")}
        monday = rows[0][3]
        if (len(starts) == 1 and monday.weekday() == 0
                and (not ends or ends == {(monday+6*DAY).isoformat()})
                and (not starts_in_html or starts_in_html == {monday.isoformat()})):
            continue
        candidate = None
        if (len(starts) == 1 and monday.weekday() != 0 and monday.month == 12
                and monday.day >= 26 and 1 <= week <= 54 and monday.year > 1
                and (not starts_in_html or starts_in_html == {monday.isoformat()})):
            prior = monday.replace(year=monday.year-1)
            aligned = anchors[key] == {prior - (week-1)*7*DAY}
            end_matches = ends == {(prior+6*DAY).isoformat()}
            if prior.weekday() == 0 and (aligned or (end_matches and not anchors[key])):
                candidate = prior
        for e, actual, weekday, _ in rows:
            if candidate:
                corrected = (candidate + weekday*DAY).isoformat()
                changes[e["id"]] = dict(e, date=corrected, original_date=e["date"])
                reason = "YEAR_BY_SEQUENCE" if anchors[key] else "YEAR_BY_HEADER"
                fixed += 1
            else:
                corrected = ""
                reason = "DATE_REVIEW"
                changes[e["id"]] = dict(e, review=[*e["review"], reason])
                pending += 1
            report.append((e["id"], e["source"], e["group"], week, e["weekday"],
                           actual.isoformat(), corrected, reason))
    files["date_corrections.csv"] = csv_bytes(
        "event source group week weekday original_date corrected_date reason", report)
    emit(f"Исправлено дат {fixed}. Отложено до проверки дат {pending}.")
    return [changes.get(e["id"], e) for e in events]
