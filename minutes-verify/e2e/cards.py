"""Private, one-scenario-at-a-time inputs for the internal reviewer."""
import json
from common import lines, read, save
import native


def make(work, tasks, cases, dimensions):
    cards = work / "cards"
    cards.mkdir(mode=0o700, exist_ok=True)
    if tasks:
        rows = lines(work / "native.jsonl")
        for case in native.CASES:
            checks = {k: v for k, v in tasks.items() if k[:-5] == case}
            turns = []
            for row in rows:
                if row["case"] != case:
                    continue
                turn = {"layer": row["layer"], "mode": row["mode"], "result": row["parsed"]}
                if row["mode"] == "replay":
                    turn["input"] = json.loads(row["request"]["messages"][1]["content"])
                    turn["reply"] = row["reply"]
                turns.append(turn)
            save(cards / (case + ".json"), {"checks": checks, "turns": turns})
    for i, case in enumerate(cases, 1):
        key = f"R{i:03d}"
        raw = work / (key + ".json")
        if not raw.is_file():
            continue
        checks = {key + "-" + name: meaning for name, meaning in dimensions.items()
                  if name != "handover" or "brief" in case}
        card = {"checks": checks, "expected": case, "sources": {}}
        for record in read(raw):
            if record["http"] != 200 or not isinstance(record["response"], dict):
                continue
            data = record["response"].get("data")
            if record["path"] == "minutes/sources":
                card["sources"][record["query"]["block"]] = data
            elif record["path"] in ("minutes", "bot-brief"):
                card[record["path"]] = data
        save(cards / (key + ".json"), card)
