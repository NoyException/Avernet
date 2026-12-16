"""Singlebox assertions against an independent, post-import visibility manifest."""
import json
import os
import re
import time
import traceback
from urllib.parse import quote, urlencode

from common import Problem, digest, encode, env, lines, request, require, save, url, write

SIM = ("change", "noise", "scope", "machine")
INTERNAL = ("short", "long", "reversal", "multi", "restricted")
FAMILIES = SIM + INTERNAL
FIELDS = ("rendered_through_seq", "extracted_through_seq", "observed_through_seq")
STEPS = ("start", "wait", "citations", "negative", "brief")
DENIED = (403, 404)


def string(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) is int and value > 0


def headers(name):
    require(re.fullmatch("ME_AUTH_[A-Z0-9_]+", name))
    data = json.loads(env(name))
    require(isinstance(data, dict) and data)
    for key, value in data.items():
        require(re.fullmatch("[a-zA-Z0-9-]+", key) and string(value))
        require(key.lower() not in ("host", "content-length", "transfer-encoding", "connection"))
        require("\n" not in value and "\r" not in value)
    return data


def manifest(work):
    cases = lines(work / "cases.jsonl")
    require(cases and len({c["session"] for c in cases}) == len(cases))
    for c in cases:
        require(set(c) <= {"family", "session", "auth", "head", "complete", "limited",
                           "events", "view_bot_id", "deny", "forbid", "brief", "manager"})
        require(c["family"] in FAMILIES and number(c["head"]) and string(c["session"]))
        require(c["session"] not in (".", ".."))
        require(type(c["limited"]) is bool and type(c["complete"]) is bool)
        require(type(c.get("manager", False)) is bool)
        if c["family"] == "long":
            require(c["head"] > 20)
        if c["family"] == "scope":
            require(c.get("deny") and c.get("forbid") and c.get("brief", {}).get("forbid"))
        if c["family"] == "change":
            require(c.get("manager") and c["brief"]["cutoff"] < c["head"])
        if c["family"] == "machine":
            require(not c["limited"] and any(e.get("activity") for e in c["events"]))
        if "view_bot_id" in c:
            require(string(c["view_bot_id"]))
        if c.get("deny"):
            require(c["deny"] != c["auth"])
        events = c["events"]
        require(events and len({e["event_id"] for e in events}) == len(events))
        require(len({e["seq"] for e in events}) == len(events))
        for e in events:
            require(all(string(e[k]) for k in ("event_id", "speaker", "text")))
            require(number(e["occurred_at"]) and number(e["seq"]) and e["seq"] <= c["head"])
        if "brief" in c:
            b = c["brief"]
            require(set(b) <= {"bot_id", "auth", "cutoff", "marker", "visible", "forbid", "empty"})
            require(string(b["bot_id"]) and number(b["cutoff"]) and b["cutoff"] <= min(c["head"], 2000))
            require("marker" not in b or string(b["marker"]))
            require(b["cutoff"] == c["head"] or "marker" in b)
            require(type(b.get("empty", False)) is bool)
            require(isinstance(b["visible"], dict) and (b["visible"] or b.get("empty")))
            require(all(string(k) and number(v) and v <= b["cutoff"] for k, v in b["visible"].items()))
            if "marker" in b:
                require(b["visible"].get(b["marker"]) == b["cutoff"])
        for part in [c, c.get("brief", {})]:
            require(isinstance(part.get("forbid", []), list) and all(map(string, part.get("forbid", []))))
    return cases


def validate_doc(doc, c, previous):
    seq = [doc[k] for k in FIELDS]
    require(all(type(v) is int for v in seq) and
            0 <= seq[0] <= seq[1] <= seq[2] <= c["head"], "progress")
    require(string(doc["document_id"]) and type(doc["revision"]) is int and doc["revision"] >= 0,
            "document")
    blocks = doc["blocks"]
    require(isinstance(blocks, list) and all(type(x["fixed"]) is bool and
            isinstance(x["markdown"], str) for x in blocks), "document")
    fixed = [x for x in blocks if x["fixed"]]
    require(blocks[:len(fixed)] == fixed, "document")
    for part, flag in [("fixed_markdown", True), ("editable_markdown", False)]:
        require(doc[part] == "".join(x["markdown"] for x in blocks if x["fixed"] == flag), "document")
    if previous:
        require(doc["document_id"] == previous["document_id"] and
                all(doc[f] >= previous[f] for f in (*FIELDS, "revision", "evidence_count")), "progress")
        frozen = [x for x in previous["blocks"] if x["fixed"]]
        require(fixed[:len(frozen)] == frozen, "document")
    status = doc["status"]
    require(status != "blocked", "blocked")
    require(status in ("pending", "retrying", "observing", "complete"), "progress")
    if status in ("pending", "retrying"):
        return False
    require(status == ("complete" if c["complete"] else "observing") and seq[0] == c["head"], "progress")
    require(doc["limited_coverage"] is c["limited"], "document")
    require(not c["complete"] or blocks == fixed, "document")
    if c["family"] == "noise":
        require(not blocks and doc["evidence_count"] == 0, "empty")
    else:
        require(blocks and number(doc["evidence_count"]) and
                (doc["fixed_markdown"] + doc["editable_markdown"]).strip(), "empty")
    return True


def validate_sources(rows, events):
    require(isinstance(rows, list) and rows, "source")
    seqs = [r["seq"] for r in rows]
    require(seqs == sorted(set(seqs)), "source")
    for r in rows:
        require(r["event_id"] in events, "disclosure")
        e = events[r["event_id"]]
        require(all(r[k] == e[k] for k in ("seq", "speaker", "text", "occurred_at")), "source")
        require(type(r["context"]) is bool and r["activity"] == e.get("activity"), "source")
        if "speaker_name" in e:
            require(e["speaker_name"] == r.get("speaker_name"), "source")


def validate_brief(data, b):
    require(data["cutoff_seq"] == b["cutoff"] and data["bot_id"] == b["bot_id"], "cutoff")
    require(data["protocol"] == "matter-handover-v1", "brief")
    status = data["status"]
    require(status != "blocked", "blocked")
    if status in ("pending", "retrying"):
        return False
    require(status == "ready", "brief")
    matters, refs = data["matters"], data["references"]
    require(isinstance(matters, list) and isinstance(refs, dict), "brief")
    require(bool(matters) != b.get("empty", False) and bool(data["markdown"].strip()) == bool(matters),
            "empty")
    used = set()
    for matter in matters:
        require(string(matter["subject"]) and matter["subject"] in data["markdown"], "brief")
        for item in [matter["summary"], *matter["remaining"]]:
            require(string(item["text"]) and item["text"] in data["markdown"], "brief")
            ids = item["refs"]
            require(isinstance(ids, list) and ids and len(ids) == len(set(ids)), "brief")
            for ref in ids:
                require(re.fullmatch(r"S[1-9][0-9]*", ref) and int(ref[1:]) <= data["evidence_count"],
                        "brief")
                used.add(ref)
    require(set(refs) == used, "brief")
    for ids in refs.values():
        require(isinstance(ids, list) and ids and all(i in b["visible"] for i in ids), "disclosure")
    return True


class Session:
    def __init__(self, c, origin, timeout):
        self.case = c
        self.base = origin + "/openapi/v1/collaboration/sessions/" + quote(c["session"], safe="")
        self.query = {"view_bot_id": c["view_bot_id"]} if "view_bot_id" in c else {}
        self.timeout = timeout
        self.trace = []
        self.step = "start"
        self.stats = {}

    def api(self, path, query, *, post=False, auth="", denied=()):
        c = self.case
        is_brief = path == "bot-brief"
        part = c["brief"] if is_brief else c
        identity = auth or part.get("auth", c["auth"])
        endpoint = self.base + "/" + path + ("?" + urlencode(query) if query else "")
        method = "POST" if post else "GET"
        start = time.monotonic()
        status, cache, envelope = request(method, endpoint, headers(identity), timeout=30)
        ms = round((time.monotonic() - start) * 1000)
        record = dict(path=path, method=method, query=query, ms=ms, http=status, response=envelope)
        if (not self.trace or self.trace[-1]["path"] != path or self.trace[-1]["method"] != method
                or self.trace[-1]["query"] != query or denied or not isinstance(envelope, dict)
                or self.trace[-1]["response"].get("data") != envelope.get("data")):
            self.trace.append(record)
        require(not any(s in encode(envelope) for s in part.get("forbid", [])), "disclosure")
        if denied:
            require(status in denied, "auth" if status == 401 else
                    ("permission" if status == 200 else "stale" if 409 in denied else "http"))
            require(isinstance(envelope, dict) and envelope.get("code") == status * 100
                    and envelope.get("request_id") and isinstance(envelope.get("data"), dict)
                    and set(envelope["data"]) == {"error_code"}, "disclosure")
            if status == 409:
                require(envelope["data"]["error_code"] == "minutes_view_changed", "stale")
            return
        require(status not in (401, 403), "auth")
        require(status == 200, "http")
        require("no-store" in cache.lower().replace(" ", "").split(","), "cache")
        require(isinstance(envelope, dict) and envelope.get("code") == 20000 and
                envelope.get("request_id") and "data" in envelope, "envelope")
        if post:
            self.stats["brief_ms" if is_brief else "post_ms"] = ms
        return envelope["data"]

    def poll(self, path, query, validate):
        start = time.monotonic()
        while True:
            data = self.api(path, query)
            if validate(data):
                return data
            require(time.monotonic() - start < self.timeout, "timeout")
            time.sleep(2)

    def run(self):
        c, q = self.case, self.query
        if "deny" in c:
            require(headers(c["deny"]) != headers(c["auth"]))
        first = self.api("minutes", q)
        require(first["status"] == "not_started" and not first["blocks"] and
                not first["fixed_markdown"] and not first["editable_markdown"] and
                not first["document_id"] and all(first[k] == 0 for k in FIELDS), "mismatch")
        if c.get("manager"):
            require(self.api("minutes/join-brief", {})["enabled"] is False, "policy")
        start = time.monotonic()
        previous = self.api("minutes", q, post=True)
        validate_doc(previous, c, None)
        self.step = "wait"

        def arrived(data):
            nonlocal previous
            done = validate_doc(data, c, previous)
            previous = data
            return done

        doc = self.poll("minutes", q, arrived)
        self.stats["ready_ms"] = round((time.monotonic() - start) * 1000)
        self.step = "citations"
        sources = "minutes/sources"
        ref = dict(q, document_id=doc["document_id"], revision=doc["revision"], block=0)
        events = {e["event_id"]: e for e in c["events"]}
        for i in range(len(doc["blocks"])):
            validate_sources(self.api(sources, dict(ref, block=i)), events)
        self.step = "negative"
        if doc["blocks"]:
            self.api(sources, dict(ref, revision=doc["revision"] + 1), denied=(409,))
            self.api(sources, dict(ref, document_id="wrong-document"), denied=(409,))
            if c.get("deny"):
                self.api("minutes", q, auth=c["deny"], denied=DENIED)
                self.api(sources, ref, auth=c["deny"], denied=DENIED)
        self.step = "brief"
        if "brief" in c:
            b = c["brief"]
            prepare = {"bot_id": b["bot_id"]}
            if "marker" in b:
                prepare["after_message_id"] = b["marker"]
            validate_brief(self.api("bot-brief", prepare, post=True), b)
            read = dict(bot_id=b["bot_id"], cutoff_seq=b["cutoff"])
            self.poll("bot-brief", read, lambda data: validate_brief(data, b))
            if c.get("deny"):
                self.api("bot-brief", read, auth=c["deny"], denied=DENIED)
        if c.get("manager"):
            require(self.api("minutes/join-brief", {})["enabled"] is False, "policy")


def run(work):
    cases = manifest(work)
    origin = url(env("ME_BOX_URL"), origin=True)
    timeout = int(os.environ.get("ME_TIMEOUT", "1200"))
    require(timeout > 0)
    results = []
    state = {"results": results, "manifest": digest(cases)}
    for i, c in enumerate(cases, 1):
        name = f"R{i:03d}"
        session = Session(c, origin, timeout)
        error = ""
        try:
            session.run()
        except Exception as exc:
            error = exc.code if isinstance(exc, Problem) else "unexpected"
            write(work / (name + ".log"), traceback.format_exc())
        save(work / (name + ".json"), session.trace)
        results.append(dict(error=error, step=session.step, stats=session.stats,
                            trace=digest(session.trace)))
        save(work / "progress.json", state)
        print(name, error or "OK", flush=True)
        if error in ("permission", "disclosure"):
            break
    return state
