"""Replay a decrypted full report locally, without network or database access."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import mkdtemp

from .analysis import analyze
from .full import csv_bytes


def read_table(folder, filename):
    with (folder / filename).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def replay(folder):
    manifest = json.loads((folder/"manifest.json").read_text(encoding="utf8"))
    if (manifest["mode"] != "full" or manifest["version"] not in (2, 3)
            or manifest["status"] not in ("complete", "partial")):
        raise ValueError("Expected a complete or partial full report v2/v3")
    periods = defaultdict(set)
    for row in read_table(folder, "bindings.csv"):
        periods[int(row["id"])].add(row["period"])
    expected = Counter({int(s["id"]): int(s["lessons"]) for s in read_table(folder, "sources.csv")})
    with (folder/"events.jsonl").open(encoding="utf8") as stream:
        events = [json.loads(line) for line in stream]
    if (not events or Counter(e["source"] for e in events) != expected
            or len({e["id"] for e in events}) != len(events)):
        raise ValueError("Missing or repeated source rows")
    files, lines = {}, ["# Повторный анализ", f"Исходных строк {len(events)}. "
                        f"Вне сопоставления {sum(bool(e['review']) for e in events)}."]
    issues = analyze(events, files, csv_bytes, lines.append, periods)
    files["slot_conflicts.csv"] = csv_bytes(
        "reason faculty group date pair source other suggested_sources event_ids", issues)
    for filename in ("teacher_conflicts.csv", "room_conflicts.csv"):
        old = sum(1 for _ in read_table(folder, filename))
        new = len(list(csv.DictReader(files[filename].decode("utf-8-sig").splitlines())))
        lines.append(f"{filename} — было {old}, теперь {new}.")
    lines.append("Исходные привязки и ошибки остаются в родительской папке.")
    files["summary.md"] = ("\n\n".join(lines)+"\n").encode()
    output = Path(mkdtemp(prefix="replay-", dir=folder))
    for name, data in files.items():
        (output/name).write_bytes(data)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    output = replay(parser.parse_args().folder.resolve(strict=True))
    print((output/"summary.md").read_text(encoding="utf8"))
    print(output)
