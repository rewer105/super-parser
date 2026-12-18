"""Build the full audit in memory. All source-derived values stay inside the report."""
import csv
import hashlib
import io
import json
import re
import time
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from urllib.parse import urlsplit, unquote

from .catalog import inspect_html, norm
from .pilot import discover


def csv_bytes(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields.split())
    for row in rows:
        writer.writerow("'" + v if isinstance(v, str) and
                        v.lstrip().startswith(("=", "+", "-", "@")) else v for v in row)
    return stream.getvalue().encode("utf-8-sig")


def category(faculty, section, url):
    path = unquote(urlsplit(url).path).lower()
    text = (section.lower() + " " + path).replace("-", " ").replace("_", " ")
    if faculty == "ГИА":
        return "ГИА"
    if re.search("установоч|ustanovoch", text):
        return "Установочная сессия"
    if re.search("экзаменацион|ekzamen", text):
        return "Экзаменационная сессия"
    if re.search("сесси|sessi", text):
        return "Сессия"
    term = re.search(r"([12])\s*(?:семестр|semestr)", text)
    if term:
        return "Семестр " + term[1]
    return "Период не определён"


def full_audit(fetch, emit, files):
    started = time.monotonic()
    refs = []
    links, issues, pages = discover(fetch, refs)
    bindings = defaultdict(list)
    periods = defaultdict(set)
    for faculty, url, label, section, parent in dict.fromkeys(refs):
        tag = category(faculty, section, url)
        periods[tag].add(url)
        bindings[url].append((faculty, label, section, tag, parent))

    sources, errors, conflicts, associations = [], [], [], []
    groups = defaultdict(set)
    slots = defaultdict(dict)
    names = {}
    signatures = {}
    checks = Counter()
    total = duplicates = 0
    emit("# Полное обследование каталога")
    for key, items in links.items():
        if not items:
            issues[key].add("NO_LINKS")
        for code in sorted(issues[key]):
            errors.append((key, "", code))
        emit(f"- {key} | страниц {pages[key]} | документов {len(items)}")
    for number, (url, refs_for_url) in enumerate(bindings.items(), 1):
        before = time.monotonic()
        ext = PurePosixPath(urlsplit(url).path).suffix.lower()
        status, html, final = ("UNSUPPORTED", "", url)
        if ext in ("", ".htm", ".html", ".php"):
            status, html, final = fetch(url)
        group, events = "", []
        if status == "OK":
            status, group, events = inspect_html(html)
        checks[status] += 1
        if status != "OK":
            errors.append((number, url, status))
        targets = set()
        for faculty, label, section, tag, parent in refs_for_url:
            decision = status
            if status == "OK":
                if not norm(group) or norm(label) != norm(group):
                    decision = "GROUP_MISMATCH"
                elif faculty == "ГИА":
                    decision = "GIA_REVIEW"
                else:
                    targets.add((faculty, norm(group)))
                if decision != "OK":
                    conflicts.append((decision, faculty, label, "", "", number, ""))
            associations.append((number, faculty, label, section, tag, parent, decision))
        if len(targets) > 1:
            conflicts.append(("AMBIGUOUS", "", group, "", "", number, ""))
            targets.clear()
        dates = [e.date for e in events]
        total += len(events)
        duplicate_of = ""
        if events:
            rows = sorted((e.date, e.lesson_number, e.lesson_type, e.subject,
                           e.teacher, e.room) for e in events)
            digest = hashlib.sha256(json.dumps([norm(group), rows]).encode()).hexdigest()
            first = signatures.setdefault(digest, number)
            if first != number:
                duplicate_of = first
                conflicts.append(("DUPLICATE_DOCUMENT", "", group, "", "", first, number))
        sources.append((number, url, final, status, group, len(events), min(dates, default=""),
                        max(dates, default=""), duplicate_of, round(time.monotonic()-before, 2)))
        for key in targets:
            names[key] = group
            groups[key].add(number)
            for e in events:
                slot = slots[key, e.date, e.lesson_number]
                fields = (e.lesson_type, e.subject, e.teacher, e.room)
                fingerprint = hashlib.sha256(json.dumps(fields).encode()).digest()
                if fingerprint in slot:
                    duplicates += 1
                else:
                    if slot:
                        conflicts.append(("SLOT_REVIEW", key[0], group, e.date, e.lesson_number,
                                          next(iter(slot.values())), number))
                    slot[fingerprint] = number
    files["groups.csv"] = csv_bytes("faculty group source_count source_ids", (
        (key[0], names[key], len(ids), " ".join(map(str, sorted(ids))))
        for key, ids in sorted(groups.items())))
    files["sources.csv"] = csv_bytes(
        "id url final status detected_group lessons first last duplicate_of seconds", sources)
    files["bindings.csv"] = csv_bytes("id faculty label section period parent decision", associations)
    files["conflicts.csv"] = csv_bytes("reason faculty group date pair source other", conflicts)
    files["errors.csv"] = csv_bytes("source url status", errors)
    emit(f"Уникальных документов {len(sources)}, строк занятий до объединения {total}.")
    emit(f"Кандидатов на группы по факультету и названию {len(groups)}. "
         f"Из них с несколькими документами {sum(len(x)>1 for x in groups.values())}.")
    emit(f"Различных строк у сопоставленных групп {sum(map(len, slots.values()))}, "
         f"точных повторов {duplicates}.")
    emit("Совпадение номера пары требует проверки подгрупп. Периоды определены по подписям и пути.")
    for key, urls in sorted(periods.items()):
        emit(f"- {key} | {len(urls)}")
    for key, count in sorted(checks.items()):
        emit(f"- {key} | {count}")
    emit(f"Ошибок {len(errors)}, записей для проверки {len(conflicts)}.")
    emit(f"Длительность обследования {round(time.monotonic()-started, 1)} с.")
    return bool(groups) and not errors
