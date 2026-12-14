"""Exercise real FlightCost units on a disposable GitHub-hosted Ubuntu VM."""

import argparse
from contextlib import closing, contextmanager
import gzip
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from flightcostapp.probe import probe_url


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "deploy/owner-ops/release.py"
OBSERVER = Path("research/demand-2026-11/fare-observer")
SERVICE_DIR = Path("/etc/systemd/system")
FCA = Path("/srv/fca")
OPS = Path("/opt/fca-owner-ops")
LEGACY = Path("/opt/fca-fixture-legacy")
SITE = FCA / "app"
PUBLISH = "fca-owner-ops-publish"
OPTIONAL_TIMER = "fca-fo-discovery.timer"
SPOOL = Path("/var/spool/fca-fare-observer")
QUEUE = Path("/var/lib/fca-fo-tickets/queue.sqlite3")
STAGING = Path("/var/lib/fca-fo-ingest/staging.sqlite3")
OVERRIDES = SPOOL / "ticket-admin/overrides.json"
BOT_TOKEN = "111111:OwnerOpsFixture"
OWNER = 123456
ORIGIN = "https://flightcost.app"
PROXY = "http://127.0.0.1:18080"
BOT = "fca-bot.service"
ADMIN = "fca-admin.service"
SNAPSHOT = "fca-admin-snapshot.service"
DISPATCH = "fca-admin-run.service"
TICKETS = "fca-fo@tickets.service"
INGEST = "fca-fo-ingest.service"
CHARGES = "fca-fo@charges.service"
DISCOVERY = "fca-fo@discovery.service"
DATA_TIMERS = ("fca-fo-tickets.timer", "fca-fo-ingest.timer")
SNAPSHOT_TIMER = "fca-admin-snapshot.timer"
AGENT_TIMER = "fca-agent-charges.timer"
AGENT_TEMPLATE = "fca-agent@.service"
AGENT_JOBS = ("charges", "submissions", "watch", "fuel", "night", "prices", "reports", "smoke", "check")
TRIGGERS = (SNAPSHOT_TIMER, "fca-admin-run.path", *DATA_TIMERS)
BOUNDARIES = {TICKETS: "tickets", INGEST: "ingest", CHARGES: "charges", DISCOVERY: "discovery"}
PRIORITY = "CDG-FCO"
DEFERRED = "MAD-LIS"
ORDINARY = "JFK-LHR"
UNSUPPORTED = "JFK-OPP"


def command(*args, capture=False, check=True, timeout=75):
    return subprocess.run(
        args, check=check, text=True, stdout=subprocess.PIPE if capture else None, timeout=timeout,
    ).stdout


def systemctl(*args, capture=False):
    return command("systemctl", *args, capture=capture)


def release(*args, capture=False):
    return command("/usr/bin/python3", RELEASE, *args, capture=capture)


def rejected(*args, reason):
    result = subprocess.run(args, check=False, text=True, capture_output=True, timeout=75)
    assert result.returncode != 0 and reason in result.stderr, result


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(mode)


def guard():
    environment = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_NAME": "pull_request",
        "RUNNER_ENVIRONMENT": "github-hosted",
    }
    if os.geteuid() != 0 or any(os.environ.get(key) != value for key, value in environment.items()):
        raise SystemExit("Use only the disposable GitHub-hosted pull_request job")
    if Path("/proc/1/comm").read_text().strip() != "systemd":
        raise SystemExit("The rehearsal requires a VM with systemd as PID 1")
    units = (BOT, ADMIN, SNAPSHOT, DISPATCH, AGENT_TEMPLATE, "fca-fo@.service",
             TICKETS, INGEST, CHARGES, DISCOVERY, *TRIGGERS,
             *(f"fca-agent@{job}.service" for job in AGENT_JOBS),
             "fca-fo-charges.timer", OPTIONAL_TIMER, AGENT_TIMER, f"{PUBLISH}.service", f"{PUBLISH}.path")
    paths = (
        FCA, OPS, LEGACY, Path("/opt/fca-fare-observer"), SPOOL, QUEUE.parent, STAGING.parent,
        Path("/var/lib/fca-admin-snapshot"), Path("/var/lib/fca-fo-charges"),
        Path("/var/lib/fca-fo-discovery"), Path("/etc/fca"), Path("/etc/fca-fare-observer"),
        *(SERVICE_DIR / unit for unit in units),
        *(SERVICE_DIR / f"{unit}.d" for unit in units),
    )
    for path in paths:
        if path.exists() or path.is_symlink():
            raise SystemExit(f"Refusing to reuse existing FlightCost path: {path}")


def provision():
    for account in ("fcabot", "agent"):
        command("useradd", "--system", "--user-group", "--no-create-home", account)
    for group in ("fcaq", "fcaspool"):
        command("groupadd", "--system", group)
    for account in ("fcabot", "agent"):
        command("usermod", "-aG", "fcaq,fcaspool", account)
    command("install", "-d", "-m0755", FCA / "venv/bin")
    (FCA / "venv/bin/python").symlink_to("/usr/bin/python3")
    command("install", "-d", "-m0700", "-o", "fcabot", "-g", "fcabot", FCA / "bot")
    command("install", "-d", "-m2770", "-g", "fcaspool", FCA / "spool")
    command("install", "-d", "-m2750", "-o", "agent", "-g", "fcaq", FCA / "agent")
    command("install", "-d", "-m2770", "-o", "agent", "-g", "fcaq", FCA / "agent/queue")
    command("install", "-d", "-m0700", "/etc/fca", "/etc/fca-fare-observer")
    write(Path("/etc/fca/bot.env"), f"FCA_BOT_OWNER={OWNER}\nFCA_ADMIN_URL=https://fixture.invalid/bot-admin/\n", 0o600)
    write(Path("/etc/fca/bot.token"), BOT_TOKEN + "\n", 0o600)
    write(Path("/etc/fca-fare-observer/ticket-token"), "TicketFixture\n", 0o600)
    write(SERVICE_DIR / AGENT_TEMPLATE, """[Service]
Type=oneshot
User=agent
PrivateNetwork=yes
ExecStart=/usr/bin/touch /srv/fca/agent/dispatch-%i
""")
    write(SERVICE_DIR / AGENT_TIMER, """[Timer]
OnCalendar=2050-01-01 07:40:00 UTC
Unit=fca-agent@charges.service
""")
    for unit in (BOT, "fca-fo@.service"):
        write(SERVICE_DIR / f"{unit}.d/99-ci-offline.conf",
              "[Service]\nPrivateNetwork=yes\nIPAddressDeny=any\n")


def install_legacy(release_id):
    release_module = runpy.run_path(str(RELEASE))
    release_module["provision_state"]()
    launcher = ROOT / "deploy/owner-ops/run.sh"
    lines = launcher.read_text(encoding="utf-8")
    original = 'release=$(readlink -f "$base/current")'
    assert lines.count(original) == 1
    write(LEGACY / "run.sh", lines.replace(original, f'release="$base/releases/{release_id}"'), 0o555)
    configs = release_module["configs"]()
    configs[SERVICE_DIR / f"{BOT}.d/99-editorial-queue.conf"] = configs.pop(
        SERVICE_DIR / f"{BOT}.d/95-owner-ops.conf"
    )
    for path, data in configs.items():
        write(path, data.decode().replace("/opt/fca-owner-ops/run.sh", str(LEGACY / "run.sh")))
    # Preserve an explicitly active optional timer without a collection racing the comparison.
    write(SERVICE_DIR / f"{OPTIONAL_TIMER}.d/99-fixture-clock.conf",
          "[Timer]\nOnCalendar=\nOnCalendar=2050-01-01 00:00:00 UTC\n")
    systemctl("daemon-reload")
    systemctl("enable", "--now", BOT, ADMIN, *TRIGGERS, OPTIONAL_TIMER)
    legacy_paths = set(configs) | {
        SERVICE_DIR / f"{unit}.d/99-ci-offline.conf" for unit in (BOT, "fca-fo@.service")
    }
    legacy_paths.add(SERVICE_DIR / f"{OPTIONAL_TIMER}.d/99-fixture-clock.conf")
    return {path: path.read_bytes() for path in legacy_paths}


def as_deploy(*args, capture=False):
    return command("runuser", "-u", "deploy", "--", *args, capture=capture)


def prepare_publication():
    command("useradd", "--system", "--user-group", "--no-create-home", "deploy")
    command("chown", "deploy:deploy", FCA)
    command("install", "-d", "-o", "deploy", "-g", "deploy", "-m0755", SITE)
    as_deploy("git", "-C", SITE, "init", "--quiet")

    def commit_site(label):
        as_deploy("sh", "-c", 'printf "%s\\n" "$1" > "$2"', "fixture",
                  label, SITE / "fixture.txt")
        as_deploy("git", "-C", SITE, "add", "fixture.txt")
        as_deploy("git", "-C", SITE, "-c", "user.name=Owner Ops Fixture",
                  "-c", "user.email=fixture@example.invalid", "commit", "--quiet", "-m", label)
        return as_deploy("git", "-C", SITE, "rev-parse", "HEAD", "HEAD^{tree}", capture=True).splitlines()

    old_commit, old_tree = commit_site("previous site")
    commit, tree = commit_site("reviewed site")
    as_deploy("git", "-C", SITE, "checkout", "--quiet", "--detach", old_commit)
    for revision in (old_tree, tree):
        prepared = OPS / "prepared" / revision
        for directory in (Path("deploy/owner-ops"), OBSERVER / "units"):
            shutil.copytree(ROOT / directory, prepared / directory,
                            ignore=shutil.ignore_patterns("__pycache__"))
        for relative in (Path("deploy/fca-bot.service"), Path("flightcostapp/probe.py")):
            target = prepared / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, target)
    return OPS / "prepared" / tree / "deploy/owner-ops", old_commit, commit, tree, old_tree


@contextmanager
def health(revision):
    class FixtureHealth(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != probe_url("/healthz"):
                self.send_error(404)
                return
            payload = json.dumps({"version": revision[0][:7]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with HTTPServer(("127.0.0.1", 8000), FixtureHealth) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield
        finally:
            server.shutdown()
            worker.join()


def publish(prepared, old_commit, commit, tree, old_tree, version, *, expected_current=None):
    def signal(revision):
        as_deploy("sh", "-c", 'printf "%s\\n" "$1" > "$2"', "fixture",
                  revision, FCA / "owner-ops.ready")

    result = OPS / "publish-result"
    receipts = OPS / "publish-receipts"
    launcher = ("/usr/bin/python3", "-B", prepared / "publish.py")
    mismatch = "The active owner-ops release differs from the expected release"
    spent = "The reviewed Git tree already has an owner-ops publication receipt"
    previous_receipt = None
    expected = ()
    if expected_current is not None:
        previous_receipt = f"{old_tree} {old_commit} {expected_current} applied\n"
        write(result, previous_receipt)
        rejected(*launcher, "arm", tree, version, "--expected-current", version, reason=mismatch)
        rejected("/usr/bin/python3", RELEASE, "activate", version, "--expected-current", version, reason=mismatch)
        expected = ("--expected-current", expected_current)
    displayed_revision = [old_commit]
    with health(displayed_revision):
        command(*launcher, "arm", tree, version, *expected)
        assert service_property(f"{PUBLISH}.path", "ActiveState") == "active"
        signal(old_commit)
        eventually(lambda: f"Finished {PUBLISH}.service" in journal(f"{PUBLISH}.service"))
        assert not (receipts / tree).exists()
        if expected_current is None:
            assert not result.exists() and not (OPS / "current").is_symlink()
        else:
            assert (OPS / "current").resolve() == OPS / "releases" / expected_current
            assert result.read_text(encoding="ascii") == previous_receipt

        as_deploy("git", "-C", SITE, "checkout", "--quiet", "--detach", commit)
        displayed_revision[0] = commit
        signal(commit)
        applied = f"{tree} {commit} {version} applied\n"
        eventually(lambda: result.is_file() and result.read_text(encoding="ascii") == applied, timeout=90)
        assert (receipts / tree).read_text(encoding="ascii") == applied
        eventually(lambda: service_property(f"{PUBLISH}.service", "ActiveState") == "inactive")
        command(*launcher, "disarm", tree, version, *expected)
        assert not (OPS / "publish-tree").exists()
        assert not any((SERVICE_DIR / f"{PUBLISH}.{suffix}").exists() for suffix in ("service", "path"))
        rejected(*launcher, "arm", tree, version, "--expected-current", version, reason=spent)
        if expected_current is not None:
            assert (receipts / old_tree).read_text(encoding="ascii") == previous_receipt
            old_launcher = OPS / "prepared" / old_tree / "deploy/owner-ops/publish.py"
            rejected("/usr/bin/python3", "-B", old_launcher, "arm", old_tree, expected_current,
                     "--expected-current", version, reason=spent)


def replace_once(path, old, new):
    content = path.read_text(encoding="utf-8")
    assert content.count(old) == 1, f"fixture anchor changed: {path}"
    write(path, content.replace(old, new, 1))


def stage(work, name, price):
    source = work / name
    for directory in ("flightcostapp", "data/charges"):
        shutil.copytree(ROOT / directory, source / directory, symlinks=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
    arena = Path("data/industry-arena")
    (source / arena).mkdir()
    for filename in ("collection-queue.json", "collection-known.json"):
        shutil.copy2(ROOT / arena / filename, source / arena / filename)
    (source / OBSERVER).mkdir(parents=True)
    shutil.copy2(ROOT / "research/index.yaml", source / "research/index.yaml")
    for path in (ROOT / OBSERVER).glob("*.py"):
        shutil.copy2(path, source / OBSERVER / path.name)
    fixture = Path(__file__).with_name("owner_ops_fixture.py")
    shutil.copy2(fixture, source / "flightcostapp/owner_ops_fixture.py")
    replace_once(source / "flightcostapp/tg.py",
                 "self._open = opener or urllib.request.urlopen",
                 "from .owner_ops_fixture import telegram\n        self._open = opener or telegram")
    observe = source / OBSERVER / "observe.py"
    original = observe.read_text(encoding="utf-8")
    start = original.index("def fetch(url, limit=DOC_LIMIT, token=None):")
    end = original.index("def error_status(", start)
    write(observe, original[:start] + "def fetch(url, limit=DOC_LIMIT, token=None):\n"
          f"    return observer(url, token, price={price})\n\n\n" + original[end:])
    replace_once(observe, "if __name__ == '__main__':\n",
                 fixture.read_text(encoding="utf-8") + "\n\nif __name__ == '__main__':\n")
    with (source / "flightcostapp/web/admin.js").open("a", encoding="utf-8") as stream:
        stream.write(f"\n// Rehearsal release {name}\n")
    result = release("stage", source, work / "queue.json.gz", capture=True).strip()
    assert re.fullmatch("[0-9a-f]{64}", result), f"unexpected stage output: {result!r}"
    for filename in ("collection-queue.json", "collection-known.json"):
        relative = arena / filename
        assert (OPS / "releases" / result / relative).read_bytes() == (ROOT / relative).read_bytes()
    return result


def queue_seed(path):
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump({
            "routes": [[*route.split("-"), "Fixture", 0]
                       for route in (ORDINARY, DEFERRED, PRIORITY, UNSUPPORTED)],
            "charge_sources": [["https://fixture.gov/charges", ["KJFK"]]],
        }, stream)


@contextmanager
def proxy(work):
    # Use the repository's exact owner route with a local listener and no public site.
    config = (ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")
    start = config.index("\tredir /bot-admin ")
    end = config.index("\n\t# ", start)
    path = work / "Caddyfile"
    write(path, "{\n\tadmin off\n}\n" + PROXY + " {\n" + config[start:end] + "\n}\n")
    command("caddy", "validate", "--adapter", "caddyfile", "--config", path)
    process = subprocess.Popen(["caddy", "run", "--adapter", "caddyfile", "--config", path])
    try:
        yield
    finally:
        process.terminate()
        process.wait(timeout=10)


def auth(owner):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": owner})}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.digest(b"WebAppData", BOT_TOKEN.encode(), "sha256")
    fields["hash"] = hmac.digest(secret, check.encode(), "sha256").hex()
    return "tma " + urlencode(fields)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LOCAL_HTTP = build_opener(ProxyHandler({}), NoRedirect())


def request(path, *, owner=None, body=None, status=200):
    headers = {}
    if owner is not None:
        headers["Authorization"] = auth(owner)
    if body is not None:
        headers.update({"Origin": ORIGIN, "Content-Type": "application/json"})
    req = Request(probe_url(PROXY + "/bot-admin" + path),
                  data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with LOCAL_HTTP.open(req, timeout=3) as response:
            code, data = response.status, response.read()
    except HTTPError as error:
        with error:
            code, data = error.code, error.read()
    assert code == status, f"{path}: expected HTTP {status}, got {code}, body {data[:500]!r}"
    return data


def eventually(action, *, timeout=20):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if action():
                return
        except (URLError, AssertionError, sqlite3.Error):
            if time.monotonic() >= deadline:
                raise
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {action}")
        time.sleep(0.25)


def rows(path, query, values=()):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db:
        with db:
            return db.execute(query, values).fetchall()


def journal(unit, *matches):
    return command("journalctl", "--boot", "--no-pager", "-o", "cat", "-u", unit, *matches, capture=True)


def service_property(unit, name):
    return systemctl("show", unit, "-p", name, "--value", capture=True).strip()


def rehearse_agent_entrypoint():
    sys.path.insert(0, str(RELEASE.parent))
    try:
        import agent_entrypoint
    finally:
        sys.path.pop(0)

    systemctl("stop", AGENT_TIMER)
    units = {job: f"fca-agent@{job}.service" for job in AGENT_JOBS}
    host = SERVICE_DIR / f"{AGENT_TEMPLATE}.d/10-host.conf"
    legacy = SERVICE_DIR / f"{units['charges']}.d/60-fca-ops-release.conf"
    python = FCA / "venv/bin/python"
    write(SERVICE_DIR / AGENT_TEMPLATE, (ROOT / "deploy" / AGENT_TEMPLATE).read_text(encoding="utf-8"))
    write(host, "[Service]\nEnvironment=FCA_FIXTURE_HOST=1\n")
    write(legacy, "[Service]\nEnvironment=PYTHONPATH=/opt/fca-fixture-legacy/modules\n"
          f"ExecStart=\nExecStart={python} -m flightcostapp.agent_run charges\n")
    original_files = {path: path.read_bytes() for path in (host, legacy)}
    systemctl("daemon-reload")

    def inspect(options=""):
        drop_ins = {}
        for job, unit in units.items():
            loaded = service_property(unit, "ExecStart")
            assert re.findall(r"argv\[\]=(.*?)\s+;", loaded) == [
                f"{python} {options}-m flightcostapp.agent_run {job}",
            ], f"Unexpected {unit} ExecStart: {loaded}"
            drop_ins[unit] = set(map(Path, service_property(unit, "DropInPaths").split()))
        return drop_ins

    before = inspect()
    assert all(host in paths for paths in before.values()) and legacy in before[units["charges"]]

    template_override = host.with_name("zz-owner-ops-entrypoint.conf")
    write(template_override, f"[Service]\nExecStart=\nExecStart={python} -I -u -m flightcostapp.agent_run %i\n")
    try:
        systemctl("daemon-reload")
        for job in ("charges", "fuel"):
            loaded = service_property(units[job], "ExecStart")
            print(f"Template override for {units[job]}: {loaded}", flush=True)
    finally:
        template_override.unlink()
        systemctl("daemon-reload")
    assert inspect() == before

    def inspect_managed():
        managed = inspect("-I -u ")
        added = set()
        for unit, paths in managed.items():
            assert before[unit] < paths, f"Missing original drop-ins for {unit}: {paths}"
            new = paths - before[unit]
            assert len(new) == 1 and all(path.parent == SERVICE_DIR / f"{unit}.d" for path in new), new
            added.update(new)
        return added

    class SimulatedActivationFailure(Exception):
        pass

    with patch.object(agent_entrypoint, "verify_checkout") as verify:
        try:
            with agent_entrypoint.use_reviewed_checkout(True):
                added = inspect_managed()
                raise SimulatedActivationFailure
        except SimulatedActivationFailure:
            pass
        assert inspect() == before
        assert all(not path.exists() for path in added)

        with agent_entrypoint.use_reviewed_checkout(True):
            assert inspect_managed() == added
        assert inspect_managed() == added
        assert verify.call_count == 2
    assert all(path.read_bytes() == data for path, data in original_files.items())
    print("Agent rehearsal passed: instance commands switched and restored under systemd", flush=True)


def oneshot(unit, release_id):
    role = "snapshot" if unit == SNAPSHOT else "observer"
    line = f"owner-ops {release_id} {role}"
    boundary = f'"sandbox_boundary_verified": "{BOUNDARIES[unit]}"' if unit in BOUNDARIES else None
    before = journal(unit)
    systemctl("start", unit)
    assert service_property(unit, "Result") == "success"
    eventually(lambda: journal(unit).splitlines().count(line) > before.splitlines().count(line))
    if boundary:
        eventually(lambda: journal(unit).count(boundary) > before.count(boundary))


def check_active(release_id, name, previous=None, *, legacy=False):
    current = OPS / "current"
    if legacy:
        assert not current.exists() and not current.is_symlink()
    else:
        assert current.resolve() == OPS / "releases" / release_id
    invocations = {}
    for service, role in ((ADMIN, "admin"), (BOT, "bot")):
        assert systemctl("is-active", service, capture=True).strip() == "active"
        invocation = service_property(service, "InvocationID")
        assert re.fullmatch("[0-9a-f]{32}", invocation) and invocation != "0" * 32
        assert previous is None or invocation != previous[service], f"{service} did not restart"
        invocations[service] = invocation
        eventually(lambda: f"owner-ops {release_id} {role}" in
                   journal(service, f"_SYSTEMD_INVOCATION_ID={invocation}").splitlines())
    for unit in TRIGGERS:
        assert systemctl("is-enabled", unit, capture=True).strip() == "enabled"
        assert systemctl("is-active", unit, capture=True).strip() == "active"
    eventually(lambda: f"Rehearsal release {name}".encode() in request("/admin.js"))
    request("", status=308)
    request("/api/status", status=403)
    request("/api/status", owner=OWNER + 1, status=403)
    eventually(lambda: rows(FCA / "bot/bot.db", "SELECT v FROM kv WHERE k = ?", (f"admin_menu:{OWNER}",))
               == [("https://fixture.invalid/bot-admin/",)])
    return invocations


def ticket_state():
    return rows(QUEUE, "SELECT target, due, status, metadata, priority, seq FROM targets ORDER BY target")


def outbox_files():
    return {path.relative_to(SPOOL): hashlib.sha256(path.read_bytes()).hexdigest()
            for stream in ("tickets", "charges", "discovery")
            for path in (SPOOL / stream).iterdir() if path.is_file()}


def staged_tickets():
    return rows(STAGING, "SELECT filename, target, payload FROM handoff "
                         "WHERE stream='tickets' AND phase='staged' ORDER BY checked_at, filename")


def staging_state():
    return set(rows(STAGING, "SELECT * FROM handoff"))


def seed_agent_metrics(release_id):
    systemctl("start", AGENT_TIMER)
    python = ("runuser", "-u", "agent", "--", "env", f"PYTHONPATH={OPS / 'releases' / release_id}",
              "FCA_AGENT_HOME=/srv/fca/agent", "FCA_SPOOL=/srv/fca/spool", "/usr/bin/python3", "-B", "-P", "-m")
    charge_state = FCA / "agent/charges_state.json"
    write(charge_state, '{"EDDF":{"status":"not_found"}}\n')
    command("chown", "agent:fcaq", charge_state)
    command(*python, "flightcostapp.agent_budget", "reconcile", "--home", FCA / "agent",
            "--accounted", "20", "--platform", "18")
    command(*python, "flightcostapp.agent_run", "charges", "--only", "EDDF")


def snapshot(release_id, *, expected_outcome="queue_empty"):
    oneshot(SNAPSHOT, release_id)
    status = json.loads(request("/api/status", owner=OWNER))
    budget, agent = status["budget"], status["agent"]
    assert (budget["spent"], budget["reserved"], budget["available"], budget["limit"]) == (20, 0, 60, 80)
    assert budget["reconciliation"]["platform_usd"] == 18
    assert (agent["outcome"] or {}).get("reason") == expected_outcome, agent
    assert agent["timer_state"] == "scheduled"
    assert agent["next"] == "2050-01-01T07:40:00+00:00"
    arena = status["arena_collector"]
    assert arena["status"] == "ready" and arena["current"] is None, arena
    for field in ("batches", "organizations"):
        counts = arena[field]
        assert counts["total"] == counts["pending"] > 0, arena
    tickets = status["tickets"]
    assert tickets["total"] == 4 and tickets["unsupported"] == 1
    assert UNSUPPORTED not in {item["route"] for item in tickets["planned"]}
    assert rows(QUEUE, "SELECT due, status FROM targets WHERE target = ?", (UNSUPPORTED,)) == [
        (None, "unsupported_route"),
    ]
    assert rows(STAGING, "SELECT status FROM handoff WHERE stream='tickets' AND target = ?",
                (UNSUPPORTED,)) == [("unsupported_route",)]
    return tickets


def pause_timers():
    systemctl("stop", SNAPSHOT_TIMER, *DATA_TIMERS)
    eventually(lambda: all(service_property(unit, "ActiveState") == "inactive"
                           for unit in (SNAPSHOT, TICKETS, INGEST)))


def run(work, *, legacy):
    queue_seed(work / "queue.json.gz")
    first, second = stage(work, "A", 111), stage(work, "B", 222)
    assert first != second
    provision()
    publication = prepare_publication()
    with proxy(work):
        print("Installing fixture release A", flush=True)
        if legacy:
            legacy_files = install_legacy(first)
        else:
            release("install", first)
        invocations = check_active(first, "A", legacy=legacy)
        seed_agent_metrics(first)
        pause_timers()
        oneshot(TICKETS, first)
        oneshot(CHARGES, first)
        oneshot(DISCOVERY, first)
        oneshot(INGEST, first)
        assert len(ticket_state()) == 4
        assert len(staged_tickets()) == 4
        assert rows(STAGING, "SELECT DISTINCT stream FROM evidence ORDER BY stream") == [
            ("charges",), ("discovery",), ("tickets",),
        ]
        rows(QUEUE, "UPDATE targets SET due = 0 WHERE target <> ?", (UNSUPPORTED,))
        snapshot(first)
        request("/api/tickets/edit", owner=OWNER, body={"route": PRIORITY, "action": "prioritize"})
        request("/api/tickets/edit", owner=OWNER, body={"route": DEFERRED, "action": "defer"})
        tickets = snapshot(first)
        assert tickets["prioritized"] == [PRIORITY] and tickets["deferred"] == [DEFERRED]
        assert [item["route"] for item in tickets["planned"]] == [PRIORITY, ORDINARY]
        before = {filename for filename, _, _ in staged_tickets()}
        oneshot(TICKETS, first)
        oneshot(INGEST, first)
        collected = [target for filename, target, _ in staged_tickets() if filename not in before]
        assert collected == [PRIORITY, ORDINARY]
        request("/api/run", owner=OWNER, body={}, status=202)
        eventually(lambda: (FCA / "agent/dispatch-charges").is_file()
                   and not (FCA / "agent/queue/airport-admin/.run").exists())
        expected_overrides = OVERRIDES.read_bytes()
        expected_files = outbox_files()
        expected_rows = staging_state()
        expected_queue = ticket_state()
        systemctl("start", SNAPSHOT_TIMER, *DATA_TIMERS)

        print("Switching to fixture release B", flush=True)
        if legacy:
            publish(*publication, second)
            assert service_property(OPTIONAL_TIMER, "ActiveState") == "active"
            assert service_property("fca-fo-charges.timer", "ActiveState") == "inactive"
            assert len(list(SERVICE_DIR.glob("*.service.d/zz-owner-ops.conf"))) == 7
            assert all(path.read_bytes() == data for path, data in legacy_files.items())
        else:
            publish(*publication, second, expected_current=first)
        invocations = check_active(second, "B", invocations)
        pause_timers()
        assert ticket_state() == expected_queue
        assert staging_state() == expected_rows
        assert outbox_files() == expected_files and OVERRIDES.read_bytes() == expected_overrides
        rows(QUEUE, "UPDATE targets SET due = 0 WHERE target = ?", (ORDINARY,))
        before = {filename for filename, _, _ in staged_tickets()}
        oneshot(TICKETS, second)
        oneshot(INGEST, second)
        added = [(target, payload) for filename, target, payload in staged_tickets() if filename not in before]
        assert len(added) == 1
        target, payload = added[0]
        assert target == ORDINARY and json.loads(payload)["items"][0]["price_usd"] == 222
        assert snapshot(second, expected_outcome=None)["deferred"] == [DEFERRED]
        expected_files = outbox_files()
        expected_rows = staging_state()
        expected_queue = ticket_state()
        systemctl("start", SNAPSHOT_TIMER, *DATA_TIMERS)

        print("Rolling back to fixture release A", flush=True)
        if legacy:
            command("/usr/bin/python3", "-B", publication[0] / "migrate.py", "rollback", second, timeout=120)
            assert all(path.read_bytes() == data for path, data in legacy_files.items())
            assert not list(SERVICE_DIR.glob("*.service.d/zz-owner-ops.conf"))
            assert service_property(OPTIONAL_TIMER, "ActiveState") == "active"
            assert service_property("fca-fo-charges.timer", "ActiveState") == "inactive"
        else:
            release("rollback")
        check_active(first, "A", invocations, legacy=legacy)
        pause_timers()
        oneshot(TICKETS, first)
        oneshot(INGEST, first)
        tickets = snapshot(first, expected_outcome=None)
        assert tickets["prioritized"] == [PRIORITY] and tickets["deferred"] == [DEFERRED]
        assert ticket_state() == expected_queue and staging_state() == expected_rows
        assert outbox_files() == expected_files and OVERRIDES.read_bytes() == expected_overrides
        systemctl("start", SNAPSHOT_TIMER, *DATA_TIMERS)
        if not legacy:
            rehearse_agent_entrypoint()
        print("Rehearsal passed: A -> B -> A; queue, handoff, outboxes and overrides preserved", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    guard()
    try:
        with TemporaryDirectory(prefix="fca-owner-ops-") as temp:
            run(Path(temp), legacy=args.legacy)
    except Exception:
        for unit in (ADMIN, BOT, SNAPSHOT, DISPATCH, TICKETS, INGEST, CHARGES, DISCOVERY, f"{PUBLISH}.service"):
            command("journalctl", "--boot", "--no-pager", "-n", "35", "-u", unit, check=False)
        raise
