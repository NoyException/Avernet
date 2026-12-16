"""No network beyond a loopback stub. No real model, credential or session required."""
import contextlib
import io
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

import box
from common import HERE, Problem, digest, encode, lines, read, save, url, write
import native
import report
import run

SECRET = "private-text"
TOKEN = "dummy"
AUTH = {"ME_AUTH_MANAGER": encode({"Authorization": TOKEN}),
        "ME_AUTH_OUTSIDER": encode({"Authorization": "other"})}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data):
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encode(data).encode())

    def do_POST(self):
        if self.path == "/model":
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append(request)
            text = self.server.replies.get(encode(request), "stub reply")
            self.reply(200, {"choices": [{"message": {"content": text}}]})
        elif self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/model")
            self.end_headers()
        else:
            self.do_GET()

    def do_GET(self):
        code, data = 200, None
        c = self.server.case
        route = self.path.split("?")[0].split("/")[-1]
        if self.headers.get("Authorization") == "other":
            code, data = 403, {"error_code": "forbidden"}
        elif route == "minutes":
            data = document(self.command == "POST" or self.server.started)
            if self.command == "POST":
                self.server.started = True
        elif route == "sources":
            if "revision=2" in self.path or "wrong-document" in self.path:
                code, data = 409, {"error_code": "minutes_view_changed"}
            else:
                data = [dict(e, context=False, activity=None) for e in c["events"]]
        elif route == "join-brief":
            data = {"enabled": False}
        elif route == "bot-brief":
            data = brief()
        self.reply(code, {"code": code * 100, "data": data, "request_id": SECRET})


def document(started):
    text = SECRET if started else ""
    return dict(status="observing" if started else "not_started", revision=int(started),
                evidence_count=int(started), document_id="key" if started else "",
                blocks=[dict(fixed=False, markdown=text)] if started else [],
                fixed_markdown="", editable_markdown=text, limited_coverage=False,
                **{k: 3 if started else 0 for k in box.FIELDS})


def brief():
    return dict(status="ready", protocol="matter-handover-v1", bot_id="lab-bot", cutoff_seq=2,
                matters=[dict(subject="topic", summary=dict(text="change", refs=["S1"]), remaining=[])],
                evidence_count=1, markdown="topic change", references={"S1": ["m1", "m2"]})


class Lab(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.case = read(HERE / "example.json")
        self.case["deny"] = "ME_AUTH_OUTSIDER"
        self.case["session"] = SECRET
        self.case["events"][0]["text"] = SECRET
        write(self.work / "cases.jsonl", encode(self.case))

    @contextlib.contextmanager
    def stub(self):
        server = HTTPServer(("127.0.0.1", 0), Stub)
        server.case = self.case
        server.replies = {}
        server.requests = []
        server.started = False
        origin = "http://127.0.0.1:" + str(server.server_port)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, dict(AUTH, ME_MODEL_KEY=TOKEN, ME_MODEL_URL=origin + "/model",
                                             ME_BOX_URL=origin, ME_MODEL="test-lab-model")):
                yield server
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_session_and_private_report(self):
        with self.stub():
            run.phase(self.work, "box", box.run)
        self.assertEqual(read(self.work / "box.json")["results"][0]["error"], "")
        raw = (self.work / "R001.json").read_text()
        self.assertIn(SECRET, raw)
        self.assertNotIn(TOKEN, raw)
        self.assertEqual(report.render(self.work), 1)
        review = read(self.work / "review.json")
        review["R001-support"] = ["FAIL", "source", SECRET]
        review["R001-handover"] = ["FAIL", TOKEN, SECRET]
        review["R001-attribution"] = ["PASS", "", ""]
        save(self.work / "review.json", review)
        self.assertEqual(report.render(self.work), 1)
        text = (self.work / "REPORT.md").read_text()
        for s in (TOKEN, SECRET, "actor-A", "lab-bot", "周四", "m1", "预约"):
            self.assertNotIn(s, text)
        self.assertIn("R001-support | FAIL | source", text)
        self.assertIn("R001-handover | TODO", text)
        self.assertIn("R001-attribution | TODO", text)
        with self.assertRaises(Problem):
            run.phase(self.work, "box", box.run)
        write(self.work / "cases.jsonl", encode(dict(self.case, head=4)))
        with self.assertRaisesRegex(Problem, "mismatch"):
            report.render(self.work)

    def test_cannot_pass_without_actual_cases(self):
        report.render(self.work)
        review = read(self.work / "review.json")
        save(self.work / "review.json", {k: ["PASS", "", SECRET] for k in review})
        self.assertEqual(report.render(self.work), 1)
        self.assertIn("INCOMPLETE", (self.work / "REPORT.md").read_text())

    def test_no_redirect_or_remote_plaintext(self):
        for unsafe in ("http://example.invalid", "https://user:pw@example.invalid",
                       "https://example.invalid?key=secret"):
            with self.assertRaises(Problem):
                url(unsafe)
        with self.stub() as stub:
            os.environ["ME_MODEL_URL"] = os.environ["ME_BOX_URL"] + "/redirect"
            with self.assertRaisesRegex(Problem, "http"):
                native.complete({"messages": []})
            self.assertEqual(stub.requests, [])

    def test_canary_stops_later_sessions(self):
        c = dict(self.case, forbid=[SECRET])
        write(self.work / "cases.jsonl", encode(c) + "\n" + encode(dict(c, session="other")))
        with self.stub():
            state = box.run(self.work)
        self.assertEqual(len(state["results"]), 1)
        self.assertEqual(state["results"][0]["error"], "disclosure")
        save(self.work / "box.json", {"error": "incomplete"})
        self.assertEqual(report.render(self.work), 1)
        self.assertIn("FAIL | disclosure", (self.work / "REPORT.md").read_text())
        save(self.work / "R001.json", [])
        with self.assertRaisesRegex(Problem, "mismatch"):
            report.render(self.work)

    def test_bad_marker_and_incomplete_manifest(self):
        self.case["brief"]["marker"] = "m3"
        write(self.work / "cases.jsonl", encode(self.case))
        with self.assertRaises(Problem):
            box.manifest(self.work)
        write(self.work / "cases.jsonl", encode(dict(self.case, family="scope", deny="")))
        with self.assertRaises(Problem):
            box.manifest(self.work)

    def test_expired_credentials_not_permission_success(self):
        with patch.dict(os.environ, AUTH), patch.object(box, "request", return_value=(401, "", {})):
            with self.assertRaisesRegex(Problem, "auth"):
                box.Session(self.case, "https://example.invalid", 1).api(
                    "minutes", {}, auth=self.case["deny"], denied=box.DENIED)

    def test_poll_retries_and_timeout(self):
        session = box.Session(self.case, "https://example.invalid", 1)
        with patch.object(session, "api", side_effect=[False, True]), patch.object(box.time, "sleep"):
            self.assertTrue(session.poll("minutes", {}, bool))
        with patch.object(session, "api", return_value=False), patch.object(
                box.time, "monotonic", side_effect=[0, 2]):
            with self.assertRaisesRegex(Problem, "timeout"):
                session.poll("minutes", {}, bool)

    def test_documents_sources_and_cutoffs(self):
        c = self.case
        src = dict(c["events"][0], context=False, activity=None)
        for change in (dict(text="other"), dict(seq=2), dict(speaker="B"),
                       dict(occurred_at=1), dict(activity={"node": []}), dict(event_id="unknown")):
            with self.assertRaises(Problem):
                box.validate_sources([dict(src, **change)], {"m1": c["events"][0]})
        for change in (dict(observed_through_seq=2), dict(fixed_markdown="other"),
                       dict(limited_coverage=True), dict(status="blocked"),
                       dict(revision=0), dict(evidence_count=0)):
            with self.assertRaises(Problem):
                box.validate_doc(dict(document(True), **change), c, document(True))
        for change in (dict(bot_id="other"), dict(references={"S1": ["m3"]}),
                       dict(cutoff_seq=3), dict(references={}), dict(matters=[])):
            with self.assertRaises(Problem):
                box.validate_brief(dict(brief(), **change), c["brief"])

    def test_public_archive_only(self):
        dest = self.work / "kit.zip"
        run.pack(dest)
        with zipfile.ZipFile(dest) as z:
            self.assertEqual(z.namelist(), ["minutes-verify/e2e/" + f for f in run.FILES])

    def test_collect_isolates_bad_reply_and_refreshes_tail(self):
        def replay(replies, strict):
            self.assertFalse(strict)
            if "bad" in replies:
                raise Problem("native")
            keys = ["bad", "first", "live" if "first" in replies else "stale"]
            return [dict(case="SA01", layer="extraction" if k == "bad" else "minutes",
                         key=k, checks=[], request=k, mode="replay" if k in replies else "synthetic")
                    for k in keys]
        result = native.collect(self.work, replay, str)
        self.assertEqual(result["errors"], {"SA01-E": "protocol"})
        self.assertEqual([r["key"] for r in lines(self.work / "native.jsonl")], ["first", "live"])

    @unittest.skipUnless(os.environ.get("ME_TEST_RUST") == "1", "requires cached BCS toolchain")
    def test_real_rust_with_loopback_fixture_replies(self):
        with self.stub() as stub, contextlib.redirect_stdout(io.StringIO()):
            binary = native.build(self.work)
            rows = native.harness(self.work, binary, os.environ["ME_MODEL"], {}, False)
            for row in rows:
                if "request" in row:
                    dto = {k: v for k, v in row["request"].items() if v is not None}
                    stub.replies[encode(dto)] = row["reply"]
            with patch.object(native, "build", return_value=binary):
                state = native.run(self.work)
            self.assertTrue(state["strict"])
            self.assertEqual(len(stub.requests), 72)
            self.assertNotIn(SECRET, encode(stub.requests))
            self.assertEqual(len(report.validate_native(self.work, state)), 126)
            self.assertEqual(len(lines(self.work / "native.jsonl")), 74)
            save(self.work / "model.json", state)
            self.assertEqual(report.render(self.work), 1)
            self.assertIn("two-facts-W-03", read(self.work / "review.json"))
            # Exercise the report gate alone with generated, local-only test records.
            cases, results = [], []
            for i, family in enumerate(box.FAMILIES, 1):
                c = dict(self.case, family=family, session=SECRET + str(i), forbid=[SECRET])
                if family == "long":
                    c["head"] = 22
                if family == "machine":
                    c["events"] = [dict(e, activity={"run_id": SECRET}) for e in c["events"]]
                cases.append(c)
                trace = [{"http": 200, "response": {"data": SECRET}, "path": "minutes"}]
                save(self.work / f"R{i:03d}.json", trace)
                results.append(dict(trace=digest(trace), step="brief", stats={}, error=""))
            write(self.work / "cases.jsonl", "\n".join(map(encode, cases)))
            save(self.work / "box.json", dict(manifest=digest(cases), results=results))
            self.assertEqual(report.render(self.work), 1)
            review = {k: ["PASS", "", SECRET] for k in read(self.work / "review.json")}
            save(self.work / "review.json", review)
            self.assertEqual(report.render(self.work), 0)
            review["R005-support"] = ["FAIL", "W.source", SECRET]
            save(self.work / "review.json", review)
            self.assertEqual(report.render(self.work), 1)
            text = (self.work / "REPORT.md").read_text()
            self.assertNotIn(SECRET, text)
            self.assertIn("FAIL | W.source", text)


if __name__ == "__main__":
    unittest.main()
