"""Anonymous external grading: numbering, scrubbing, push and pull."""

import json
import random
import re
import shutil
from pathlib import Path

import pytest

from test_grade import make_grading_folder

import hwgenie.anon as anon
import hwgenie.remote_grading as rg
from hwgenie.grade import GradeError, GradeStore, load_rubric


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    path = tmp_path / "remote.json"
    path.write_text(json.dumps({"host": "testhost", "root": "/srv/lab"}))
    monkeypatch.setattr(rg, "CONFIG_PATH", path)
    return rg.load_config()          # anonymous defaults to on


@pytest.fixture
def folder(tmp_path):
    f = make_grading_folder(tmp_path / "ps05")
    # give the students names in their tex and a Moodle worksheet
    for slug, name in (("Doe-Jane", "Jane {\\'E}lise Doe"),
                       ("Roe-Rick", "Rick Roe")):
        p = f / "submissions" / slug / "submission.tex"
        p.write_text(p.read_text().replace(
            r"\newcommand{\yourcollaborators}{None}",
            "\\newcommand{\\yourname}{" + name + "}\n"
            r"\newcommand{\yourcollaborators}{Jane D., course notes}"))
    (f / "submissions" / "Roe-Rick" / "original.tex").write_text(
        "% Rick Roe's own tex\n")
    (f / "Grades-MATH-1-Problem Set 5-1.csv").write_text(
        "Identifier,Full name,Email address,Grade\n"
        "Participant 111,Jane Doe,jdoe@x.edu,\n"
        "Participant 222,Rick Roe,rroe@x.edu,\n"
        "Participant 333,Pat Poe,ppoe@x.edu,\n")
    store = GradeStore(f, load_rubric(f, 3))
    store.update("Doe-Jane", 1, {"score": 3})
    return f


def fake_pdf(monkeypatch):
    built = []

    def fake(folder, slug, tex, inputs):
        out = Path(folder) / anon.CACHE_DIR / f"{slug}.pdf"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"%PDF-1.4 rebuilt " + re.search(
            r"yourname\}\{([^}]*)\}", tex).group(1).encode())
        built.append(slug)
        return out
    monkeypatch.setattr(anon, "anon_pdf", fake)
    return built


def fake_server(monkeypatch, tmp_path, exists=False):
    """rsync into a local "server" folder; ssh test -d answers by
    ``exists``; other ssh calls succeed."""
    server = tmp_path / "server"
    calls = []

    def run(cmd, log, input_text=None, timeout=600):
        calls.append(cmd)
        if cmd[0] == "ssh" and "test -d" in cmd[-1]:
            if exists and cmd[-1].rstrip("'").endswith("ps05"):
                return ""
            raise GradeError("missing")
        if cmd[0] == "rsync" and cmd[-1].startswith("testhost:"):
            if server.exists():
                shutil.rmtree(server)
            shutil.copytree(cmd[-2].rstrip("/"), server)
        elif cmd[0] == "rsync":
            dest = Path(cmd[-1])
            for f in (server / "grades").glob("*.json"):
                shutil.copy(f, dest / f.name)
        return ""
    monkeypatch.setattr(rg, "_run", run)
    return server, calls


# ------------------------------------------------------------ numbering --

def test_assign_shuffles_and_adds_late_students_after():
    data = {}
    anon.assign(data, ["a", "b", "c", "d"], random.Random(1))
    assert sorted(data["map"].values()) == [1, 2, 3, 4]
    assert anon.label(data, 3) == "Student-03"
    anon.assign(data, ["a", "b", "c", "d", "late"], random.Random(1))
    assert data["map"]["late"] == 5
    back = anon.from_server(data)
    assert all(back[anon.label(data, n)] == s
               for s, n in data["map"].items())


def test_orders_differ_between_assignments():
    slugs = [f"s{i}" for i in range(30)]
    a, b = {}, {}
    anon.assign(a, slugs)
    anon.assign(b, slugs)
    assert a["map"] != b["map"]


def test_scrub_tex_balanced_braces_and_collaborators():
    tex = ("\\newcommand{\\yourname}{Jane {\\'E}lise Doe}\n"
           "\\newcommand{\\yourcollaborators}{Rick}\nbody \\yourname")
    out = anon.scrub_tex(tex, "Student-07")
    assert "\\newcommand{\\yourname}{Student 07}" in out
    assert "Rick" not in out and anon.HIDDEN_COLLAB in out
    assert "Jane" not in out and out.endswith("body \\yourname")


def test_find_names_points_at_the_part():
    tex = ("\\begin{document}\\begin{solution}x\\end{solution}"
           "\\begin{solution}As Jane showed\\end{solution}\\end{document}")
    hits = anon.find_names(tex, anon.name_terms("Doe-Jane", "YOUR NAME HERE"))
    assert hits == [("Jane", "part 2")]


# ----------------------------------------------------------------- push --

def test_anonymous_push_leaves_no_name_on_the_server(folder, cfg, tmp_path,
                                                      monkeypatch):
    built = fake_pdf(monkeypatch)
    server, _ = fake_server(monkeypatch, tmp_path)
    log = []
    rg.push(folder, cfg, log.append)

    data = anon.load(folder)
    assert data["enabled"] and set(data["map"]) == {
        "Doe-Jane", "Roe-Rick", "Poe-Pat"}
    labels = anon.to_server(data)
    assert sorted(p.name for p in (server / "submissions").iterdir()) == \
        sorted(labels.values())
    # nothing anywhere on the server names a student
    for f in server.rglob("*"):
        if f.is_file():
            text = f.read_bytes().decode("utf-8", "replace")
            for word in ("Doe", "Jane", "Roe", "Rick", "Poe", "jdoe",
                         "_111_", "Participant"):
                assert word not in text, (f, word)
    assert not (server / anon.ANON_FILE).exists()
    assert not list(server.glob("*.csv"))
    m = json.loads((server / "manifest.json").read_text())
    assert [u["slug"] for u in m["units"]] == sorted(labels.values())
    assert all(u["moodle_id"] == "" and u["collaborators"] is None
               for u in m["units"])
    jane = labels["Doe-Jane"]
    assert (server / "submissions" / jane / "submission.pdf").read_bytes() \
        .endswith(jane.replace("-", " ").encode())
    assert not (server / "submissions" / labels["Roe-Rick"]
                / "original.tex").exists()
    # Pat sent only a PDF: it can't be anonymized, so it stays off
    pat = labels["Poe-Pat"]
    assert not (server / "submissions" / pat / "submission.pdf").exists()
    assert sorted(built) == ["Doe-Jane", "Roe-Rick"]
    assert any(pat in l and "no anonymized PDF" in l for l in log)
    # the first push seeds the graders' grades under the numbers
    g = json.loads((server / "grades" / f"{jane}.json").read_text())
    assert g["slug"] == jane and g["parts"]["1"]["score"] == 3
    groups = (server / "groups.yml").read_text()
    assert f"{jane}:" in groups and "member 2" in groups
    # local copy untouched
    assert (folder / "submissions" / "Doe-Jane" / "submission.tex"
            ).read_text().count("Jane") >= 1


def test_already_named_on_server_stays_named(folder, cfg, tmp_path,
                                             monkeypatch):
    fake_pdf(monkeypatch)
    server, _ = fake_server(monkeypatch, tmp_path, exists=True)
    rg.push(folder, cfg)
    assert anon.load(folder)["enabled"] is False
    assert (server / "submissions" / "Doe-Jane").is_dir()


def test_checkbox_off_pushes_named(folder, cfg, tmp_path, monkeypatch):
    server, calls = fake_server(monkeypatch, tmp_path)
    rg.push(folder, cfg, anonymous=False)
    assert anon.load(folder)["enabled"] is False
    assert (server / "submissions" / "Roe-Rick").is_dir()
    assert not any("test -d '/srv/lab/ps05'" in c[-1] for c in calls)


def test_repush_keeps_numbers(folder, cfg, tmp_path, monkeypatch):
    fake_pdf(monkeypatch)
    fake_server(monkeypatch, tmp_path)
    rg.push(folder, cfg)
    first = dict(anon.load(folder)["map"])
    rg.push(folder, cfg, anonymous=False)        # setting is per assignment
    assert anon.load(folder)["map"] == first


# ----------------------------------------------------------------- pull --

def test_pull_maps_numbers_back(folder, cfg, tmp_path, monkeypatch):
    fake_pdf(monkeypatch)
    server, _ = fake_server(monkeypatch, tmp_path)
    rg.push(folder, cfg)
    labels = anon.to_server(anon.load(folder))
    rick = labels["Roe-Rick"]
    # a grader grades Rick (only Jane had a grade at the first push)
    g = json.loads((server / "grades" / f"{labels['Doe-Jane']}.json")
                   .read_text())
    g["slug"] = rick
    g["parts"]["1"]["score"] = None
    g["parts"]["2"]["score"] = 2
    (server / "grades" / f"{rick}.json").write_text(json.dumps(g))
    (server / "grades" / "Student-99.json").write_text(json.dumps(g))
    log = []
    rg.pull(folder, cfg, log.append)
    local = json.loads((folder / "grades" / "Roe-Rick.json").read_text())
    assert local["slug"] == "Roe-Rick" and local["parts"]["2"]["score"] == 2
    assert not list((folder / "grades").glob("Student-*.json"))
    assert any("Student-99" in l and "skipped" in l for l in log)
    # freshness compares in real slugs
    dg = {rick: rg.grade_digest(g)}
    assert rg.server_digests_local(folder, dg) == {"Roe-Rick": dg[rick]}
    assert rg.pull_status(folder, rg.server_digests_local(folder, dg))[
        "new"] == 0


def test_key_and_conflict_rows_show_numbers(folder, cfg, tmp_path,
                                            monkeypatch):
    fake_pdf(monkeypatch)
    fake_server(monkeypatch, tmp_path)
    rg.push(folder, cfg)
    data = anon.load(folder)
    rows = anon.key_rows(folder)["rows"]
    assert [r["n"] for r in rows] == sorted(data["map"].values())
    jane = next(r for r in rows if r["slug"] == "Doe-Jane")
    assert jane["name"] == "Jane Doe" and jane["label"].startswith("Student-")
    res, code = rg.api_get("/api/remote/key", {"path": [str(folder)]})
    assert code == 200 and res["enabled"] and len(res["rows"]) == 3


def test_local_grader_state_shows_numbers(folder, cfg, tmp_path,
                                          monkeypatch):
    from hwgenie.grade_gui import GradingApp
    fake_pdf(monkeypatch)
    fake_server(monkeypatch, tmp_path)
    rg.push(folder, cfg)
    st = GradingApp(folder).state_payload()
    assert st["anonymous"] is True
    nums = {u["slug"]: u["anon"] for u in st["units"]}
    assert nums == anon.load(folder)["map"]
