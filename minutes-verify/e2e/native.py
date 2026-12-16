"""Exercise the Rust fixture producer and parser with a real, non-streaming model."""
import json
import os
import subprocess
import tempfile
from collections import Counter

from common import APP, BCS, Problem, encode, env, lines, read, request, require, save, url, write

CASES = ([f"SA{i:02d}" for i in range(1, 11)] + [f"N{i:02d}" for i in range(1, 9)]
         + ["slip", "two-facts", "acted"])
LAYERS = {"extraction": "E", "minutes": "W", "brief": "B"}
TEST = "minutes_dispatch::acceptance::native_minutes_acceptance"


def group(row):
    return row["case"] + "-" + LAYERS[row["layer"]]


def baseline(rows):
    require(set(r["case"] for r in rows) == set(CASES), "native")
    sent = [r for r in rows if not r.get("no_call")]
    require(Counter(r["layer"] for r in sent) ==
            {"extraction": 24, "minutes": 31, "brief": 17}, "native")
    require(len(set(r["key"] for r in sent)) == 72, "native")
    require(sorted(group(r) for r in rows if r.get("no_call")) == ["SA08-B", "SA08-W"], "native")
    require(all(r["algorithm"] == "focus5-tail12-v3" and
                r["prompts"] == "attributed-corrections-v3" for r in rows), "native")


def rubric(rows):
    tasks = {}
    for case in CASES:
        selected = [r for r in rows if r["case"] == case]
        for layer in LAYERS:
            matches = [r for r in selected if r["layer"] == layer]
            if not matches:
                continue
            name = group(matches[0])
            for i, check in enumerate(selected[0]["checks"], 1):
                if isinstance(check, dict) and layer not in check["layers"]:
                    continue
                tasks[f"{name}-{i:02d}"] = check
    return tasks


def build(work):
    require((APP / "src/minutes_acceptance.rs").is_file(), "build")
    cmd = ["cargo", "test", "--locked", "--offline", "-p", "bcs-app-session",
           "--lib", "--no-run", "--message-format=json"]
    with (work / "cargo.log").open("wb") as log:
        proc = subprocess.run(cmd, cwd=BCS, stdout=subprocess.PIPE, stderr=log)
        log.write(proc.stdout)
    require(proc.returncode == 0, "build")
    targets = []
    for line in proc.stdout.splitlines():
        if line.startswith(b"{"):
            obj = json.loads(line)
            if (obj.get("executable") and obj["target"]["name"] == "bcs_app_session"
                    and obj["profile"]["test"]):
                targets.append(obj["executable"])
    require(len(targets) == 1, "build")
    return targets[0]


def harness(work, binary, model, replies, strict):
    with tempfile.TemporaryDirectory(dir=work) as path:
        args = {k: v for k, v in os.environ.items()
                if not k.startswith(("BCS_MINUTES_ACCEPTANCE_", "ME_"))}
        output = work / path / "out.jsonl"
        args.update(BCS_MINUTES_ACCEPTANCE_MODEL=model, BCS_MINUTES_ACCEPTANCE_OUTPUT=str(output))
        if replies or strict:
            replay = output.with_name("in.jsonl")
            write(replay, "".join(encode({"key": k, "reply": v}) + "\n" for k, v in replies.items()))
            args["BCS_MINUTES_ACCEPTANCE_REPLAY"] = str(replay)
        if not strict:
            args["BCS_MINUTES_ACCEPTANCE_DRAFT"] = "1"
        with (work / "rust.log").open("ab") as log:
            result = subprocess.run([binary, "--exact", TEST], cwd=APP, env=args,
                                    stdout=log, stderr=log, timeout=120)
        require(result.returncode == 0 and output.is_file(), "native")
        rows = lines(output)
        baseline(rows)
        require({r["key"] for r in rows if r["mode"] == "replay"} == set(replies), "native")
        if strict:
            require(all(r["mode"] in ("replay", "no_call") for r in rows), "native")
        return rows


def complete(payload):
    headers = {"Authorization": "Bearer " + env("ME_MODEL_KEY")}
    # The Rust DTO serializes optional response_format as null.
    body = {k: v for k, v in payload.items() if v is not None}
    status, _, data = request("POST", url(env("ME_MODEL_URL")), headers, body)
    require(status not in (401, 403), "auth")
    require(status == 200, "http")
    try:
        reply = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise Problem("model") from error
    require(isinstance(reply, str) and reply.strip(), "model")
    return reply


def collect(work, replay, call):
    rows = replay({}, False)
    tasks = rubric(rows)
    valid, errors, attempts = {}, {}, []
    save(work / "criteria.json", tasks)

    # Requests in the same writer stream depend on its last committed tail.
    # Advance at most one step per stream, then ask Rust for the new requests.
    def accept(batch):
        if not batch:
            return
        try:
            replay({**valid, **dict(batch)}, False)
            valid.update(batch)
        except Problem as error:
            if error.code != "native":
                raise
            if len(batch) == 1:
                key = batch[0][0]
                errors[group(next(r for r in rows if r.get("key") == key))] = "protocol"
            else:
                mid = len(batch) // 2
                accept(batch[:mid])
                accept(batch[mid:])

    for _ in range(len(rows)):
        pending = {}
        for row in rows:
            if row["mode"] == "synthetic" and group(row) not in errors:
                pending.setdefault(group(row), row)
        if not pending:
            break
        batch = []
        for name, row in pending.items():
            item = {k: row[k] for k in ("case", "layer", "key", "request")}
            try:
                item["reply"] = call(row["request"])
                batch.append((row["key"], item["reply"]))
            except Problem as error:
                errors[name] = item["error"] = error.code
            attempts.append(item)
            save(work / "attempts.json", attempts)
            print(f"model {len(attempts)}/72 {name}", flush=True)
        accept(batch)
        rows = replay(valid, False)
    if not errors:
        rows = replay(valid, True)
        require(len(valid) == len(attempts) == 72, "native")
    # A partially parsed run must never supply synthetic answers for grading.
    evidence = [r for r in rows if r["mode"] in ("replay", "no_call")]
    write(work / "native.jsonl", "".join(encode(r) + "\n" for r in evidence))
    return {"strict": not errors, "accepted": len(valid), "attempted": len(attempts),
            "errors": errors, "tasks": tasks}


def run(work):
    model = env("ME_MODEL")
    require(model != "synthetic")
    url(env("ME_MODEL_URL"))
    env("ME_MODEL_KEY")
    binary = build(work)

    def replay(replies, strict):
        return harness(work, binary, model, replies, strict)

    return collect(work, replay, complete)
