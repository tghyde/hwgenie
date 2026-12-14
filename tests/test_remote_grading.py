"""Tests for the external grading server integration (remote_grading)."""

import json
import time

import pytest

from test_grade import _start_server, make_grading_folder

import hwgenie.remote_grading as rg
from hwgenie.grade import GradeError, GradeStore, load_rubric
from pathlib import Path


@pytest.fixture
def grading_folder(tmp_path):
    return make_grading_folder(tmp_path)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "remote.json"
    path.write_text(json.dumps({
        "host": "testhost", "root": "/srv/lab",
        "url": "https://example.test/grading",
        # the push tests below are about named pushes; anonymous ones
        # have their own tests (test_anon.py)
        "anonymous": False}))
    monkeypatch.setattr(rg, "CONFIG_PATH", path)
    return rg.load_config()


def test_load_config_defaults(cfg):
    assert cfg["host"] == "testhost"
    assert cfg["owner"] == "hwgrader:hwgrader"       # defaults filled in
    assert cfg["python"] == "/opt/hwgenie/bin/python"


def test_load_config_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(rg, "CONFIG_PATH", tmp_path / "nope.json")
    assert rg.load_config() is None


def test_server_name(tmp_path):
    assert rg.server_name(tmp_path / "ps01" / "grading") == "ps01"
    assert rg.server_name(tmp_path / "ps02-grading") == "ps02-grading"


def test_push_stages_and_bundles_template(grading_folder, cfg, monkeypatch,
                                          tmp_path):
    # the fixture manifest's template path is folder-relative; make it
    # absolute to exercise the bundling
    mf = grading_folder / "manifest.json"
    m = json.loads(mf.read_text())
    m["template"]["path"] = str(grading_folder / "template.tex")
    mf.write_text(json.dumps(m))
    (grading_folder / "return").mkdir()
    (grading_folder / "return" / "junk.txt").write_text("x")

    calls = []

    def fake_run(cmd, log, input_text=None, timeout=600):
        calls.append(cmd)
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            raise GradeError("no grades/ on the server yet")
        if cmd[0] == "rsync":
            # the staged copy is arg -2 (trailing slash) — check contents
            stage = cmd[-2].rstrip("/")
            staged = json.loads(
                (rg.Path(stage) / "manifest.json").read_text())
            assert staged["template"]["path"] == "template.tex"
            assert (rg.Path(stage) / "template.tex").is_file()
            assert not (rg.Path(stage) / "return").exists()
        return ""

    monkeypatch.setattr(rg, "_run", fake_run)
    name = rg.push(grading_folder, cfg)
    # the fixture folder is literally named "grading" -> parent's name
    assert name == grading_folder.parent.name
    assert calls[0][0] == "ssh" and "test -d" in calls[0][-1]  # grades?
    rs = calls[1]
    assert rs[0] == "rsync" and "--delete" in rs
    assert rs[-1] == f"testhost:/srv/lab/{name}/"
    assert "late.json" in rs and "grades/" not in rs   # first push seeds
    assert calls[2][0] == "ssh"       # chown follows
    assert "chown -R hwgrader:hwgrader" in calls[2][-1]


def test_repush_never_touches_server_grades(grading_folder, cfg, monkeypatch):
    calls = []

    def fake_run(cmd, log, input_text=None, timeout=600):
        calls.append(cmd)
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            return ""          # the server already has grades/
        return ""

    monkeypatch.setattr(rg, "_run", fake_run)
    rg.push(grading_folder, cfg)
    rs = next(c for c in calls if c[0] == "rsync")
    assert "grades/" in rs and rs[rs.index("grades/") - 1] == "--exclude"


def test_first_push_seeds_grades(grading_folder, cfg, monkeypatch):
    def fake_run(cmd, log, input_text=None, timeout=600):
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            raise GradeError("no such dir")
        return ""

    calls = []
    monkeypatch.setattr(rg, "_run", lambda *a, **k: (calls.append(a[0]),
                                                      fake_run(*a, **k))[1])
    rg.push(grading_folder, cfg)
    rs = next(c for c in calls if c[0] == "rsync")
    assert "grades/" not in rs


def test_push_rejects_non_grading_folder(tmp_path, cfg):
    with pytest.raises(GradeError, match="not a grading folder"):
        rg.push(tmp_path, cfg)


def test_pull_syncs_grades_only(grading_folder, cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(
        rg, "_run",
        lambda cmd, log, input_text=None, timeout=600: calls.append(cmd))
    rg.pull(grading_folder, cfg)
    (cmd,) = calls
    assert cmd[0] == "rsync" and "--delete" not in cmd
    assert cmd[-2] == (f"testhost:/srv/lab/{grading_folder.parent.name}"
                       "/grades/")
    assert cmd[-1].endswith("/grades/")
    assert (grading_folder / "grades").is_dir()


def test_remote_list_parses_json(cfg, monkeypatch):
    monkeypatch.setattr(
        rg, "_run",
        lambda cmd, log, input_text=None, timeout=600:
            '[{"name": "ps01", "units": 3, "graded": 1, "total": 9}]\n')
    lst = rg.remote_list(cfg)
    assert lst[0]["name"] == "ps01"


def test_remote_list_bad_output(cfg, monkeypatch):
    monkeypatch.setattr(
        rg, "_run",
        lambda cmd, log, input_text=None, timeout=600: "garbage")
    with pytest.raises(GradeError, match="parse"):
        rg.remote_list(cfg)


# ----------------------------------------------------------- api / server --

def _wait_idle(client, tries=100):
    for _ in range(tries):
        st = client.get("/api/remote")
        if not st["running"]:
            return st
        time.sleep(0.05)
    raise AssertionError("remote job never finished")


@pytest.fixture
def fresh_state(monkeypatch):
    monkeypatch.setattr(rg, "REMOTE", rg._State())
    return rg.REMOTE


def test_api_remote_endpoints(grading_folder, cfg, fresh_state,
                              monkeypatch):
    from hwgenie.grade_gui import AppHolder

    monkeypatch.setattr(
        rg, "remote_list",
        lambda c, log=None: [{"name": "grading", "units": 3,
                              "graded": 2, "total": 9}])
    pulled = []
    monkeypatch.setattr(rg, "pull",
                        lambda folder, c, log: pulled.append(folder))

    holder = AppHolder(root=grading_folder)
    server, client = _start_server(holder)
    try:
        st = client.get("/api/remote")
        assert st["configured"] is True and st["assignments"] is None
        assert client.post("/api/remote/scan", {})["ok"] is True
        st = _wait_idle(client)
        assert st["error"] is None
        assert st["assignments"][0]["name"] == "grading"
        assert st["age"] is not None

        r = client.post("/api/remote/pull",
                        {"path": str(grading_folder)})
        assert r["ok"] is True
        st = _wait_idle(client)
        assert st["error"] is None
        assert pulled == [grading_folder]
    finally:
        server.shutdown()


def test_api_remote_unconfigured(grading_folder, fresh_state, monkeypatch,
                                 tmp_path):
    from hwgenie.grade_gui import AppHolder

    monkeypatch.setattr(rg, "CONFIG_PATH", tmp_path / "none.json")
    holder = AppHolder(root=grading_folder)
    server, client = _start_server(holder)
    try:
        st = client.get("/api/remote")
        assert st["configured"] is False
        err = client.post("/api/remote/scan", {}, expect=400)
        assert "no grading server configured" in err["error"]
    finally:
        server.shutdown()


def test_api_remote_hidden_in_grader_mode(grading_folder, cfg,
                                          fresh_state):
    from hwgenie.grade_gui import AppHolder

    holder = AppHolder(root=grading_folder, grader_only=True)
    holder.current = holder.get_app(grading_folder)
    server, client = _start_server(holder)
    try:
        client.get("/api/remote", expect=404)
        client.post("/api/remote/scan", {}, expect=404)
        client.post("/api/remote/push",
                    {"path": str(grading_folder)}, expect=404)
        client.get("/api/remote/conflicts?path=" + str(grading_folder),
                   expect=404)
        client.post("/api/remote/resolve",
                    {"path": str(grading_folder), "keep": "server"},
                    expect=404)
    finally:
        server.shutdown()


def test_api_remote_job_error_surfaces(grading_folder, cfg, fresh_state,
                                       monkeypatch):
    from hwgenie.grade_gui import AppHolder

    def boom(c, log=None):
        raise GradeError("ssh: connection refused")

    monkeypatch.setattr(rg, "remote_list", boom)
    holder = AppHolder(root=grading_folder)
    server, client = _start_server(holder)
    try:
        assert client.post("/api/remote/scan", {})["ok"] is True
        st = _wait_idle(client)
        assert "connection refused" in st["error"]
        assert st["running"] is None      # not stuck
    finally:
        server.shutdown()


def test_push_bundles_template_from_relative_or_build(grading_folder, cfg,
                                                       monkeypatch):
    """A manifest with a relative (cwd-dependent) template path, or none
    that resolves, still ships the ../build template to the server."""
    mf = grading_folder / "manifest.json"
    m = json.loads(mf.read_text())
    m["template"]["path"] = "../somewhere/else/PS1-submission.tex"
    mf.write_text(json.dumps(m))
    (grading_folder / "template.tex").unlink()
    build = grading_folder.parent / "build"
    build.mkdir()
    (build / "PS1-submission-Math.tex").write_text("TEMPLATE FROM BUILD")
    staged = {}

    def fake_run(cmd, log, input_text=None, timeout=600):
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            raise GradeError("no grades yet")
        if cmd[0] == "rsync":
            stage = rg.Path(cmd[-2].rstrip("/"))
            staged["manifest"] = json.loads((stage / "manifest.json").read_text())
            staged["template"] = (stage / "template.tex").read_text()
        return ""

    monkeypatch.setattr(rg, "_run", fake_run)
    rg.push(grading_folder, cfg)
    assert staged["manifest"]["template"]["path"] == "template.tex"
    assert staged["template"] == "TEMPLATE FROM BUILD"


def test_server_version_and_upgrade(monkeypatch):
    cfg = rg.load_config.__wrapped__() if hasattr(rg.load_config, "__wrapped__") else {
        "host": "testhost", "python": "/opt/hwgenie/bin/python",
        "service": "hwgrader", "port": 8461}
    calls = []

    def fake_run(cmd, log, input_text=None, timeout=600):
        calls.append(cmd)
        if "importlib.metadata" in cmd[-1]:
            return "0.44.0\nactive\n"
        return ""

    monkeypatch.setattr(rg, "_run", fake_run)
    assert rg.server_version(cfg) == {"version": "0.44.0", "active": "active",
                                      "error": None}
    info = rg.upgrade_server(cfg, "0.44.0")
    assert info["version"] == "0.44.0"
    pip = next(c for c in calls if "pip install" in c[-1])
    assert "refs/tags/v0.44.0.tar.gz" in pip[-1] and cfg["python"] in pip[-1]
    restart = next(c for c in calls if "systemctl restart" in c[-1])
    assert "hwgrader" in restart[-1] and ":8461/grading" in restart[-1]

    def dead_run(cmd, log, input_text=None, timeout=600):
        raise GradeError("ssh: connect to host timed out")

    monkeypatch.setattr(rg, "_run", dead_run)
    info = rg.server_version(cfg)
    assert info["version"] is None and "timed out" in info["error"]


# ------------------------------------------------------- merging pulls --

def _gf(parts: dict, updated: str) -> dict:
    return {"parts": {k: {"score": sc, "max": 5.0, "ec": False,
                          "status": "graded", "comments": [],
                          "ai_draft": None, "by": by, **extra}
                      for k, (sc, by, extra) in parts.items()},
            "updated": updated}


T1, T2 = "2026-09-26T10:00:00+00:00", "2026-09-27T19:00:00+00:00"


def test_merge_flags_differences_instead_of_overwriting():
    """A non-empty local grade that differs from the server's is kept and
    flagged, whatever the time stamps say — even a much newer server
    edit doesn't override it."""
    server = _gf({"1": (5, "Taj", {"updated": T2}),
                  "2": (4, "Taj", {"updated": T2})}, T2)
    local = _gf({"1": (5, "Taj", {"updated": T1}),
                 "2": (5, "Taj", {"updated": T1})}, T1)
    merged, rep = rg.merge_grade_file(local, server)
    assert merged == local
    assert rep == {"taken": [], "decided": [], "conflicts": ["2"]}


def test_merge_takes_server_only_where_local_is_empty():
    server = _gf({"1": (4, "Taj", {}), "2": (3, "Taj", {})}, T2)
    local = _gf({"1": (None, None, {})}, T1)
    merged, rep = rg.merge_grade_file(local, server)
    assert [merged["parts"][k]["score"] for k in ("1", "2")] == [4, 3]
    assert rep["taken"] == ["1", "2"] and rep["conflicts"] == []
    assert rg.merge_grade_file(None, server)[0] == server


def test_merge_server_empty_keeps_local_silently():
    server = _gf({"1": (None, None, {})}, T2)
    local = _gf({"1": (5, "Trevor", {})}, T1)
    merged, rep = rg.merge_grade_file(local, server)
    assert merged == local
    assert rep == {"taken": [], "decided": [], "conflicts": []}


def test_merge_ignores_stamps_drafts_and_grader_names():
    server = _gf({"1": (5, "Taj", {"updated": T2, "ai_draft": {"s": 1}})}, T2)
    local = _gf({"1": (5, "Trevor", {"updated": T1})}, T1)
    merged, rep = rg.merge_grade_file(local, server)
    assert merged == local and rep["conflicts"] == rep["taken"] == []


def test_merge_comment_change_is_a_difference():
    server = _gf({"1": (5, "Taj", {"comments": [{"anchor": None,
                                                 "text": "nice"}]})}, T2)
    local = _gf({"1": (5, "Taj", {})}, T1)
    assert rg.merge_grade_file(local, server)[1]["conflicts"] == ["1"]


def test_merge_decision_only_covers_the_exact_pair():
    decisions = {"1": {"local": {"score": 5, "comments": []},
                       "server": {"score": 4, "comments": []},
                       "keep": "local"}}
    local = _gf({"1": (5, "Trevor", {})}, T1)
    server = _gf({"1": (4, "Taj", {})}, T2)
    assert rg.merge_grade_file(local, server, decisions)[1]["decided"] == ["1"]
    # the grader changes it again -> back to review
    server = _gf({"1": (3, "Taj", {})}, T2)
    assert rg.merge_grade_file(local, server, decisions)[1][
        "conflicts"] == ["1"]
    # or the local grade changes -> back to review too
    local = _gf({"1": (2, "Trevor", {})}, T1)
    server = _gf({"1": (4, "Taj", {})}, T2)
    assert rg.merge_grade_file(local, server, decisions)[1][
        "conflicts"] == ["1"]


def _write(d, slug, data):
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{slug}.json").write_text(json.dumps(data))


def _score(grades, slug, k="1"):
    return json.loads((grades / f"{slug}.json").read_text())["parts"][k]["score"]


def test_merge_grades_flags_then_remembers_decisions(tmp_path):
    stage, grades = tmp_path / "stage", tmp_path / "grades"
    # A: differs -> flagged; C: only on server -> new; D: identical
    _write(stage, "A", _gf({"1": (4, "Taj", {}), "2": (3, "Taj", {})}, T2))
    _write(grades, "A", _gf({"1": (5, "T", {}), "2": (2, "T", {})}, T1))
    _write(stage, "C", _gf({"1": (4, "Taj", {})}, T1))
    _write(stage, "D", _gf({"1": (4, "Taj", {})}, T1))
    _write(grades, "D", _gf({"1": (4, "Taj", {})}, T1))
    log = []
    summary = rg.merge_grades(stage, grades, log.append)
    assert summary["new"] == ["C"] and summary["unchanged"] == 1
    assert summary["conflicts"] == {"A": ["1", "2"]}
    assert summary["taken"] == {} and summary["decided"] == {}
    assert _score(grades, "A") == 5                      # local kept
    assert any("flagged for review" in l for l in log)
    conf = json.loads((grades / ".pull" / "conflicts.json").read_text())
    assert conf["A"]["1"]["server"]["score"] == 4
    # a re-pull before deciding still flags them
    assert rg.merge_grades(stage, grades)["conflicts"] == {"A": ["1", "2"]}

    # decide: keep local for part 1, take the server's for part 2
    folder = tmp_path                       # grades/ lives right here
    assert rg.resolve_conflicts(folder, "local", "A", "1") == 1
    assert rg.resolve_conflicts(folder, "server", "A", "2") == 0
    assert _score(grades, "A", "1") == 5 and _score(grades, "A", "2") == 3
    assert not (grades / ".pull" / "conflicts.json").exists()
    assert (grades / rg.PRE_PULL_DIR / "A.json").is_file()   # backup
    dec = json.loads((grades / ".pull" / "decisions.json").read_text())
    assert dec["A"]["1"]["local"]["score"] == 5
    assert dec["A"]["1"]["server"]["score"] == 4
    assert dec["A"]["1"]["keep"] == "local"

    # pulling again asks nothing ...
    s2 = rg.merge_grades(stage, grades)
    assert s2["conflicts"] == {} and s2["decided"] == {"A": ["1"]}
    assert _score(grades, "A", "1") == 5
    # ... until a grader changes the part on the server: still not
    # overridden, but back up for review
    _write(stage, "A", _gf({"1": (3, "Taj", {}), "2": (3, "Taj", {})}, T2))
    assert rg.merge_grades(stage, grades)["conflicts"] == {"A": ["1"]}
    assert _score(grades, "A", "1") == 5


def test_merge_grades_never_takes_a_newer_server_regrade(tmp_path):
    """Pulled once, untouched locally, then the grader regrades: the old
    local grade stays and the change goes to review."""
    stage, grades = tmp_path / "stage", tmp_path / "grades"
    _write(stage, "B", _gf({"1": (3, "Taj", {"updated": T1})}, T1))
    rg.merge_grades(stage, grades)                       # first pull: new
    _write(stage, "B", _gf({"1": (4, "Taj", {"updated": T2})}, T2))
    s = rg.merge_grades(stage, grades)
    assert s["taken"] == {} and s["conflicts"] == {"B": ["1"]}
    assert _score(grades, "B") == 3


def test_list_conflicts_labels_and_self_clears(grading_folder):
    grades = grading_folder / "grades"
    stage = grading_folder.parent / "stage"
    _write(stage, "Doe-Jane", _gf({"1": (3, "Taj", {}), "2": (2, "Taj", {})},
                                  T2))
    _write(grades, "Doe-Jane", _gf({"1": (4, "Trevor", {}),
                                    "2": (1, "Trevor", {})}, T1))
    rg.merge_grades(stage, grades)
    items = rg.list_conflicts(grading_folder)
    assert [(x["slug"], x["part"], x["label"], x["max"]) for x in items] == [
        ("Doe-Jane", "1", "1.1", 4.0), ("Doe-Jane", "2", "1.2", 2.5)]
    assert items[0]["local"]["score"] == 4 and items[0]["server"]["score"] == 3
    # fixed in hwGrader to match the server: the flag clears itself
    store = GradeStore(grading_folder, load_rubric(grading_folder, 3))
    store.update("Doe-Jane", 1, {"score": 3})
    assert [x["part"] for x in rg.list_conflicts(grading_folder)] == ["2"]
    assert rg.resolve_conflicts(grading_folder, "local") == 0
    assert rg.list_conflicts(grading_folder) == []
    with pytest.raises(GradeError):
        rg.resolve_conflicts(grading_folder, "both")


def test_api_conflicts_and_resolve(grading_folder, cfg, fresh_state):
    from hwgenie.grade_gui import AppHolder
    grades = grading_folder / "grades"
    stage = grading_folder.parent / "stage"
    _write(stage, "Roe-Rick", _gf({"1": (3, "Taj", {})}, T2))
    _write(grades, "Roe-Rick", _gf({"1": (4, "Trevor", {})}, T1))
    rg.merge_grades(stage, grades)
    holder = AppHolder(root=grading_folder)
    server, client = _start_server(holder)
    try:
        import urllib.parse
        r = client.get("/api/remote/conflicts?path=" +
                       urllib.parse.quote(str(grading_folder)))
        assert r["ok"] and r["conflicts"][0]["slug"] == "Roe-Rick"
        r = client.post("/api/remote/resolve",
                        {"path": str(grading_folder), "keep": "server",
                         "slug": "Roe-Rick", "part": "1"})
        assert r == {"ok": True, "remaining": 0}
        assert _score(grades, "Roe-Rick") == 3
    finally:
        server.shutdown()


def test_pull_merges_from_a_staging_copy(grading_folder, cfg, monkeypatch):
    """The rsync lands in a temp dir, and the merge writes grades/."""
    store = GradeStore(grading_folder, load_rubric(grading_folder, 3))
    store.update("Alice-A", 1, {"score": 5}, by="Trevor")     # local edit
    local_before = json.loads(store.path("Alice-A").read_text())
    assert local_before["parts"]["1"]["updated"]              # per-part stamp

    def fake_run(cmd, log, input_text=None, timeout=600):
        assert cmd[0] == "rsync"
        dest = Path(cmd[-1])
        assert dest.name == "grades" and "hwgenie-pull-" in str(dest)
        stale = _gf({"1": (2, "Taj", {"updated": "2026-01-01T00:00:00+00:00"})},
                    "2026-01-01T00:00:00+00:00")
        (dest / "Alice-A.json").write_text(json.dumps(stale))
        (dest / "Bob-B.json").write_text(json.dumps(stale))

    monkeypatch.setattr(rg, "_run", fake_run)
    log = []
    rg.pull(grading_folder, cfg, log.append)
    after = json.loads(store.path("Alice-A").read_text())
    assert after["parts"]["1"]["score"] == 5                  # kept
    assert json.loads(store.path("Bob-B").read_text())["parts"]["1"]["score"] == 2
    assert any("1 new," in l and "1 part(s) where local and server grades "
               "differ need review" in l for l in log)


def test_grader_page_has_no_server_tools():
    from hwgenie.grade_gui import render_picker
    local, grader = render_picker(False), render_picker(True)
    assert 'id="remreview"' in local and 'id="sec-remote"' in local
    for marker in ('id="remreview"', 'id="sec-remote"', "Keep local",
                   "Use server", "Push to server"):
        assert marker not in grader


def test_push_never_sends_review_bookkeeping(grading_folder, cfg,
                                             monkeypatch):
    calls = []

    def fake_run(cmd, log, input_text=None, timeout=600):
        calls.append(cmd)
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            raise GradeError("no grades/ on the server yet")
        return ""

    monkeypatch.setattr(rg, "_run", fake_run)
    rg.push(grading_folder, cfg)
    rs = next(c for c in calls if c[0] == "rsync")
    assert "/grades/.pull/" in rs and "/grades/.pre-pull/" in rs


# ------------------------------------------------- what's new to pull --

def test_grade_digest_counts_only_score_and_comments():
    a = _gf({"1": (5, "Taj", {"updated": T1})}, T1)
    b = _gf({"1": (5, "Trevor", {"updated": T2, "ai_draft": {"x": 1}})}, T2)
    assert rg.grade_digest(a) == rg.grade_digest(b) != ""
    c = _gf({"1": (4, "Taj", {})}, T1)
    assert rg.grade_digest(c) != rg.grade_digest(a)
    assert rg.grade_digest(_gf({"1": (None, "", {})}, T1)) == ""
    assert rg.grade_digest({}) == ""


def test_list_script_carries_the_digest_and_compiles():
    assert "def grade_digest" in rg._LIST_SCRIPT
    assert '"digests": digests' in rg._LIST_SCRIPT
    compile(rg._LIST_SCRIPT, "<list>", "exec")


def test_pull_status_counts_server_changes_since_the_last_pull(
        grading_folder, cfg, monkeypatch):
    server = {"Alice-A": _gf({"1": (3, "Taj", {})}, T1),
              "Bob-B": _gf({"1": (2, "Taj", {})}, T1)}

    def fake_run(cmd, log, input_text=None, timeout=600):
        dest = Path(cmd[-1])
        for slug, data in server.items():
            (dest / f"{slug}.json").write_text(json.dumps(data))

    monkeypatch.setattr(rg, "_run", fake_run)
    digests = lambda: {s: rg.grade_digest(d) for s, d in server.items()}

    # before any pull: compared with the local grades (none here)
    st = rg.pull_status(grading_folder, digests())
    assert st["basis"] == "local" and st["new"] == 2

    rg.pull(grading_folder, cfg)
    st = rg.pull_status(grading_folder, digests())
    assert st == {"new": 0, "slugs": [], "basis": "pull",
                  "at": st["at"], "server_graded": 2}

    # a grader regrades Bob on the server; a local edit doesn't count
    server["Bob-B"] = _gf({"1": (4, "Taj", {})}, T2)
    store = GradeStore(grading_folder, load_rubric(grading_folder, 3))
    store.update("Alice-A", 1, {"score": 5})
    st = rg.pull_status(grading_folder, digests())
    assert st["new"] == 1 and st["slugs"] == ["Bob-B"]

    rg.pull(grading_folder, cfg)
    assert rg.pull_status(grading_folder, digests())["new"] == 0


def test_api_conflicts_reports_freshness(grading_folder, cfg, fresh_state):
    name = rg.server_name(grading_folder)
    rg.REMOTE.assignments = [{"name": name, "digests": {"Zed-Z": "abc"}}]
    res, code = rg.api_get("/api/remote/conflicts",
                           {"path": [str(grading_folder)]})
    assert code == 200 and res["fresh"]["new"] == 1
    rg.REMOTE.assignments = [{"name": name}]        # older server: no digests
    res, _ = rg.api_get("/api/remote/conflicts",
                        {"path": [str(grading_folder)]})
    assert res["fresh"] is None
