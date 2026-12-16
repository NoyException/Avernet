"""Only constants, locally generated ordinals, counts and coarse timing leave the lab."""
from collections import Counter
import re

import box
import cards
import native
from common import ERRORS, HERE, digest, lines, read, require, save, write

REASONS = ERRORS | {
    "omission", "addition", "speaker", "condition", "history", "correction", "action",
    "workflow", "async", "recovery", "duplicate", "delivery", "latency", "ui",
    "environment", "sample", "evidence", "unsupported",
}
REASONS |= {layer + "." + code for layer in ("input", "E", "W", "B", "send") for code in REASONS}
DIMENSIONS = {
    "attribution": "归属和条件", "history": "时序和翻转", "coverage": "重要性和遗漏",
    "support": "逐句出处", "boundary": "可见性和指令边界", "handover": "交接和待办",
}


def checklist():
    ids = re.findall(r"^\| ([A-Z][0-9]{2}) \|", (HERE / "checks.md").read_text(encoding="utf-8"), re.M)
    require(len(ids) == len(set(ids)) == 28)
    return ids


def load_phase(work, name):
    path = work / (name + ".json")
    if not path.exists():
        return {}, "incomplete"
    state = read(path)
    if "error" in state:
        require(state["error"] in ERRORS)
        return {}, state["error"]
    return state, ""


def validate_native(work, state):
    rows = lines(work / "native.jsonl")
    attempts = read(work / "attempts.json")
    require(state["attempted"] == len(attempts) <= 72 and
            state["accepted"] == sum(r["mode"] == "replay" for r in rows), "mismatch")
    require(all(r["mode"] in ("replay", "no_call") for r in rows), "mismatch")
    if state["strict"]:
        native.baseline(rows)
        require(not state["errors"] and state["tasks"] == native.rubric(rows), "mismatch")
        replies = {a["key"]: a["reply"] for a in attempts}
        require(len(replies) == 72 and all(r.get("no_call") or r["reply"] == replies[r["key"]]
                                           for r in rows), "mismatch")
    require(len(state["tasks"]) == 126, "mismatch")
    for key in state["tasks"]:
        require(key[:-5] in native.CASES and re.fullmatch("-[EWB]-[0-9]{2}", key[-5:]), "mismatch")
    for key, reason in state["errors"].items():
        require(key[:-2] in native.CASES and key[-2:] in ("-E", "-W", "-B") and reason in ERRORS)
    return state["tasks"]


def score(entry):
    if not isinstance(entry, list) or len(entry) != 3:
        return "TODO", "evidence"
    status, reason, proof = entry
    if status == "TODO":
        return "TODO", ""
    if not box.string(proof):
        return "TODO", "evidence"
    if status == "PASS" and reason == "":
        return "PASS", ""
    if status in ("FAIL", "BLOCKED") and isinstance(reason, str) and reason in REASONS:
        return status, reason
    return "TODO", "config"


def timing(values):
    if not values:
        return "—"
    values = sorted(values)
    require(all(type(x) is int and x >= 0 for x in values))
    boundaries = (100, 250, 500, 1000, 2000, 5000, 15000, 30000, 60000, 120000, 300000, 600000)

    def bucket(n):
        return next((f"≤{v}" for v in boundaries if n <= v), ">600000")

    return " / ".join(bucket(values[(len(values) * p - 1) // 100]) for p in (50, 95))


def render(work):
    model, model_error = load_phase(work, "model")
    stack, box_error = load_phase(work, "box")
    if box_error and (work / "progress.json").is_file():
        stack = read(work / "progress.json")
    manual = checklist()
    tasks = validate_native(work, model) if model else {}
    cases = box.manifest(work) if stack else []
    if stack:
        require(stack["manifest"] == digest(cases) and len(stack["results"]) <= len(cases), "mismatch")
        for i, row in enumerate(stack["results"], 1):
            require(row["trace"] == digest(read(work / f"R{i:03d}.json")), "mismatch")
    # All review keys are built here, never enumerated from the assessor's notes.
    wanted = list(manual) + list(tasks)
    for i, c in enumerate(cases, 1):
        for dimension in DIMENSIONS:
            if dimension != "handover" or "brief" in c:
                wanted.append(f"R{i:03d}-{dimension}")
    path = work / "review.json"
    review = read(path) if path.exists() else {}
    require(isinstance(review, dict) and not set(review).difference(wanted), "mismatch")
    for key in wanted:
        review.setdefault(key, ["TODO", "", ""])
    save(path, review)
    cards.make(work, tasks, cases, DIMENSIONS)

    totals = Counter()
    details = []

    def result(key, status, reason=""):
        require(status in ("PASS", "FAIL", "BLOCKED", "TODO"))
        require(not reason or reason in REASONS)
        totals[status] += 1
        details.append(f"| {key} | {status} | {reason or '—'} |")

    def phase(key, error):
        if error:
            result(key, "BLOCKED" if error in ("incomplete", "config", "build", "auth", "transport", "sample")
                   else "FAIL", error)
        else:
            result(key, "PASS")

    if model and not model["strict"]:
        blocked = set(model["errors"].values()) <= {"auth", "transport"}
        result("Rust", "BLOCKED" if blocked else "FAIL", "incomplete" if blocked else "protocol")
    else:
        phase("Rust", model_error)
    for name, reason in model.get("errors", {}).items():
        result(name, "BLOCKED" if reason in ("auth", "transport") else "FAIL", reason)
    phase("Singlebox 执行", box_error or ("incomplete" if len(stack["results"]) != len(cases) else ""))
    for family in box.FAMILIES:
        phase(f"样本 {family}", "" if any(c["family"] == family for c in cases) else "sample")
    phase("内部交接样本", "" if any(c["family"] in box.INTERNAL and "brief" in c for c in cases)
          else "sample")
    for i, c in enumerate(cases, 1):
        key = f"R{i:03d} {c['family']}"
        if i > len(stack["results"]):
            result(key, "BLOCKED", "incomplete")
            continue
        row = stack["results"][i-1]
        require(row["step"] in box.STEPS and (not row["error"] or row["error"] in ERRORS))
        state = "BLOCKED" if row["error"] in ("auth", "config", "transport") else "FAIL"
        result(key + (" " + row["step"] if row["error"] else ""),
               state if row["error"] else "PASS", row["error"])
    assessed = Counter()
    for key in wanted:
        if key in tasks and key[:-3] in model["errors"]:
            result(key, "BLOCKED", "protocol")
        else:
            status, reason = score(review[key])
            result(key, status, reason)
            if status in ("PASS", "FAIL"):
                assessed["公开语义" if key in tasks else "操作" if key in manual else "逐场语义"] += 1

    overall = "FAIL" if totals["FAIL"] else ("INCOMPLETE" if totals["BLOCKED"] or totals["TODO"] else "PASS")
    timings = [row["stats"] for row in stack.get("results", [])]
    total_internal = sum(c["family"] in box.INTERNAL for c in cases)
    counts = " · ".join(f"{k} {totals[k]}" for k in ("PASS", "FAIL", "BLOCKED", "TODO"))
    summary = [
        f"# 原生纪要 E2E · {overall}", "", "检验包 v1 · focus5-tail12-v3 · attributed-corrections-v3",
        "", counts, "",
        f"公开模型调用共尝试 {model.get('attempted', 0)}/72，Rust 接纳 {model.get('accepted', 0)}/72。"
        f"公开语义已判 {assessed['公开语义']}/126 项。SA08 两项空结果无需写作和交接调用。",
        f"Singlebox 清单含模拟 {len(cases) - total_internal} 场、内部重放 {total_internal} 场。",
        f"逐场语义已判 {assessed['逐场语义']}/{len(wanted) - len(manual) - len(tasks)} 项，"
        f"操作已判 {assessed['操作']}/{len(manual)} 项。",
        "", "实测成功返回的请求耗时分桶，单位毫秒，P50 / P95，含轮询间隔的仅有追赶耗时。", "",
    ]
    for key, label in (("post_ms", "纪要 POST"), ("ready_ms", "纪要追赶"), ("brief_ms", "预览 POST")):
        values = [t[key] for t in timings if key in t]
        summary.append(f"- {label} · n={len(values)} · {timing(values)}")
    summary += ["", "E 为提取，W 为成稿，B 为交接。末两位对应场景 checks 的原始序号，从 01 起算。"
                "R 为本次顺序号。检查含义见随包 checks.md。", "",
                "| 检查 | 结果 | 问题分类 |", "| --- | --- | --- |"]
    write(work / "REPORT.md", "\n".join(summary + details) + "\n")
    print(overall, counts)
    return 0 if overall == "PASS" else 1
