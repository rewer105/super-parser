"""Offline-safe reconciliation. Suggestions never override source records."""
from collections import Counter, defaultdict
import json
import re

from .analysis import assignments, clean
from .catalog import norm
from .calendar_check import check_dates
from .schedule import TYPE_NAMES, _parse_type_subject


def normalize(row):
    e = dict(row)
    if e["lesson_type"] == "диф":
        code, subject = _parse_type_subject("диф." + e["subject"].strip())
        if code == "диф.зач":
            e.update(subject=subject, lesson_type=code)
    if not e["lesson_type"] and not e["lesson_type_name"]:
        code, subject = _parse_type_subject(e["subject"].strip())
        if code in TYPE_NAMES:
            e.update(subject=subject, lesson_type=code)
    if e["lesson_type"] in TYPE_NAMES:
        e["lesson_type_name"] = TYPE_NAMES[e["lesson_type"]]
    # Version 2 omitted virtual rooms from assignments, but kept the original cell.
    e["assignments"] = list(assignments(e["teacher"], e["room"]))
    return e


def priority(event, periods):
    tags = {tag for source in event["source_ids"] for tag in periods.get(source, ())}
    kind = clean(event["lesson_type_name"])
    if kind in {"зачёт", "дифференцированный зачёт", "экзамен", "консультация"}:
        return bool(tags & {"Сессия", "Экзаменационная сессия", "Установочная сессия"})
    if kind in {"лекция", "практика", "лабораторная работа", "семинар"}:
        return bool(tags & {"Семестр 1", "Семестр 2"})
    return False


def collapse(events, periods):
    slots = defaultdict(dict)
    for row in events:
        if row["review"] or not row["faculty"]:
            continue
        e = normalize(row)
        key = (e["faculty"], norm(e["group"]), e["date"], e["lesson_number"])
        fingerprint = (e["start"], e["end"], clean(e["lesson_type_name"]),
                       clean(e["subject"]), clean(e["teacher"]), clean(e["room"]))
        if not e["start"]:
            fingerprint += (e["raw_time"],)
        variant = slots[key].setdefault(fingerprint, dict(e, event_ids=[], source_ids=[]))
        variant["event_ids"].append(e["id"])
        if e["source"] not in variant["source_ids"]:
            variant["source_ids"].append(e["source"])
        if e["time_basis"] == "bells":
            variant["time_basis"] = "bells"

    issues = []
    for variants in slots.values():
        group = list(variants.values())
        if len(group) < 2:
            continue
        # Teacher-only differences are not evidence of joint teaching.
        same = len({key[:4] + key[5:] for key in variants}) == 1
        reason = "TEACHER_CONFLICT" if same else "SLOT_REVIEW"
        preferred = [v for v in group if priority(v, periods)]
        for v in group:
            v["conflict"] = reason
            v["suggested"] = len(preferred) == 1 and preferred[0] is v
        first = group[0]
        issues.append((reason, first["faculty"], first["group"], first["date"],
                       first["lesson_number"], first["source"],
                       " ".join(str(v["source"]) for v in group[1:]),
                       " ".join(str(s) for s in preferred[0]["source_ids"])
                       if len(preferred) == 1 else "", " ".join(v["id"] for v in group)))
    return [v for slot in slots.values() for v in slot.values()], issues


def stream_key(e, a):
    teacher, room = clean(a["teacher"]), norm(a["room"])
    if (not teacher or not room or not clean(e["subject"]) or e.get("conflict")
            or room in {"сдо", "онлайн", "online"}):
        return None
    if not a["subgroup"] and len(e["assignments"]) > 1:
        return None
    return (e["date"], e["start"], e["end"], clean(e["subject"]),
            clean(e["lesson_type_name"]), teacher, room, a["mode"], bool(a["subgroup"]))


def gym(active, room):
    label = re.sub(r"[._–—-]", "", norm(room))
    shared = label in {"чспортком", "чспорткомплекс", "чспортивныйкомплекс", "оспортзал", "спортзал"}
    return (shared and len({x[0]["faculty"] + "/" + norm(x[0]["group"]) for x in active}) > 1
            and all(re.search(r"физическ\w*\s+культур|^физкультур", clean(e["subject"]))
                    and not e.get("conflict") for e, _ in active))


def intervals(resources, shared, files, csv_bytes, emit):
    gyms = []
    for kind, buckets in resources.items():
        conflicts = []
        for (day, resource), items in buckets.items():
            boundaries = sorted({e[field] for e, _ in items for field in ("start", "end")})
            for start, end in zip(boundaries, boundaries[1:]):
                active = [(e, ref) for e, ref in items if e["start"] <= start and e["end"] >= end]
                ids = list(dict.fromkeys(e["id"] for e, _ in active))
                if len(ids) < 2:
                    continue
                groups = {shared.get(ref) for _, ref in active}
                if len(groups) == 1 and None not in groups:
                    continue
                row = day, start, end, resource, len(ids), " ".join(ids)
                if kind == "room" and gym(active, resource):
                    gyms.append(row)
                else:
                    conflicts.append(row)
        fields = "date overlap_start overlap_end resource count event_ids"
        files[kind+"_conflicts.csv"] = csv_bytes(fields, conflicts)
        emit(f"Интервалов для проверки ({kind}) {len(conflicts)}.")
    files["shared_rooms.csv"] = csv_bytes(fields, gyms)
    emit(f"Возможное совместное использование спортзала — {len(gyms)} интервалов. Зал занят.")


def process(events, files, csv_bytes, emit, periods):
    checked = check_dates(events, files, csv_bytes, emit)
    variants, issues = collapse(checked, periods)
    resources = {"teacher": defaultdict(list), "room": defaultdict(list)}
    streams = defaultdict(list)
    subgroup_rows = []
    for e in variants:
        for i, a in enumerate(e["assignments"]):
            if a["subgroup"]:
                subgroup_rows.append((e["id"], e["date"], e["faculty"], e["group"],
                                      a["subgroup"], a["teacher"], a["room"]))
            if not e["start"] or not e["end"]:
                continue
            ref = e["id"], i
            candidate = stream_key(e, a)
            if candidate:
                streams[candidate].append((e, a, ref))
            if a["teacher"]:
                resources["teacher"][e["date"], clean(a["teacher"])].append((e, ref))
            if a["mode"] == "OFFLINE":
                resources["room"][e["date"], norm(a["room"])].append((e, ref))

    rows, shared = [], {}
    counts = Counter()
    for key, matches in streams.items():
        if len(matches) < 2 or len({(e["faculty"], norm(e["group"])) for e, _, _ in matches}) != len(matches):
            continue
        date, start, end, subject, kind, teacher, room, mode, subgroup = key
        tag = "SHARED_SUBGROUP" if subgroup else ("ONLINE_STREAM" if mode == "ONLINE" else "STREAM")
        counts[tag] += 1
        labels = []
        sid = len(rows)+1
        for e, a, ref in matches:
            label = e["faculty"] + " / " + e["group"]
            if subgroup:
                label += " · " + a["subgroup"] + " п/г"
            labels.append(label)
            shared[ref] = sid
            a["stream_id"] = sid
        basis = "bells" if any(e["time_basis"] == "bells" for e, _, _ in matches) else "document"
        rows.append((sid, tag, date, start, end, basis, subject, kind, teacher, room, mode,
                     " | ".join(labels), " ".join(e["id"] for e, _, _ in matches)))
    files["streams.csv"] = csv_bytes(
        "id classification date start end basis subject type teacher room mode groups event_ids", rows)
    files["subgroups.csv"] = csv_bytes("event date faculty group subgroup teacher room", subgroup_rows)
    files["merged.jsonl"] = b"".join((json.dumps(e, ensure_ascii=False, separators=(",", ":")) +
                                    "\n").encode() for e in variants)
    total = sum(len(e["event_ids"]) for e in variants)
    emit(f"Сопоставлено строк {total}, после объединения {len(variants)}, повторов {total-len(variants)}.")
    emit(f"Кандидаты на поток {len(rows)}, из них совместных подгрупп {counts['SHARED_SUBGROUP']}, "
         f"дистанционных без деления {counts['ONLINE_STREAM']}. Назначений подгрупп {len(subgroup_rows)}.")
    emit(f"Спорных пар {len(issues)}, из них расхождений преподавателя "
         f"{sum(x[0]=='TEACHER_CONFLICT' for x in issues)}.")
    intervals(resources, shared, files, csv_bytes, emit)
    return issues
