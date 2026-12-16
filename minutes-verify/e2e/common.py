"""Local-only state and transports for the minutes acceptance CLI."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import urllib.error
import urllib.parse
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BCS = ROOT / "apps/bcs"
APP = BCS / "crates/application/v1/bcs-app-session"
ERRORS = {
    "config", "transport", "auth", "http", "envelope", "cache", "permission",
    "disclosure", "progress", "document", "source", "stale", "policy", "brief",
    "cutoff", "timeout", "blocked", "empty", "build", "native", "model",
    "protocol", "incomplete", "mismatch", "unexpected",
}


class Problem(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def require(condition, code="config"):
    if not condition:
        raise Problem(code)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def digest(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]


def write(path, data):
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def save(path, data):
    write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def env(name):
    value = os.environ.get(name, "")
    require(value.strip())
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def url(value, *, origin=False):
    p = urllib.parse.urlsplit(value)
    require(p.hostname and not (p.username or p.password or p.query or p.fragment))
    require(p.scheme == "https" or
            (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")))
    if origin:
        require(p.path in ("", "/"))
    return value.rstrip("/")


def request(method, endpoint, headers, body=None, timeout=45):
    # Neither credentials nor model/user content may follow a redirect.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    data = None if body is None else encode(body).encode()
    req = urllib.request.Request(endpoint, method=method, data=data, headers=headers)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        try:
            response = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read(32 * 1024 * 1024 + 1)
            require(len(raw) <= 32 * 1024 * 1024, "http")
            try:
                result = json.loads(raw)
            except (UnicodeError, ValueError):
                result = None
            return response.status, response.headers.get("Cache-Control", ""), result
    except (OSError, urllib.error.URLError) as error:
        raise Problem("transport") from error
