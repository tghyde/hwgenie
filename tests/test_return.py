"""Tests for hwgenie return (feedback packaging)."""

import csv
import shutil
import time
import zipfile

import pytest

from test_grade import _start_server, make_grading_folder

from hwgenie.cli import main
from hwgenie.feedback import build_feedback, display_name
from hwgenie.grade import GradeError, GradeStore, load_rubric


@pytest.fixture
def grading_folder(tmp_path):
    return make_grading_folder(tmp_path)


def _seed_grades(grading_folder):
    rubric = load_rubric(grading_folder, 3)
    store = GradeStore(grading_folder, rubric)
    store.update("Doe-Jane", 1, {
        "score": 4,
        "comments": [{"anchor": "inline body", "text": "uses $x^2$ well"},
                     {"anchor": None, "text": "general note"}]})
    store.update("Doe-Jane", 2, {"score": 2})
    store.update("Roe-Rick", 3, {"score": 0,
                                 "comments": [{"anchor": None, "text": "x"}]})
    return store


@pytest.fixture
def returned(grading_folder):
    _seed_grades(grading_folder)
    result = build_feedback(grading_folder, pdf=False)
    return grading_folder, result


def test_display_name():
    assert display_name("Doe-Jane") == "Jane Doe"
    assert display_name("Van Der Berg-Alex") == "Alex Van Der Berg"
    assert display_name("Smith-Jones-Ana") == "Ana Smith-Jones"
    assert display_name("Mononym") == "Mononym"


def test_return_outputs(returned):
    folder, result = returned
    assert sorted(result.exported) == ["Doe-Jane", "Roe-Rick"]
    assert result.skipped == ["Poe-Pat"]        # nothing graded
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    assert "Feedback — Jane Doe" in html         # Last-First unpacked
    assert "uses $x^2$ well" in html             # comment in the JSON blob
    assert "general note" in html                # and in the visible list
    assert 'class="fbcard"' in html              # labelled Feedback card
    assert ">Feedback</div>" in html
    assert '<span class="cmark">1</span>' in html  # list shares markers
    assert "Total: 6 / 11.5" in html             # 4 + 2 of 4+2.5+5
    assert "Second paragraph." in html           # rendered student work
    rick = (result.out_dir / "feedback" / "Roe-Rick" /
            "feedback.html").read_text()
    assert "transcribed from the" in rick        # reconstructed banner


def test_feedback_page_works_offline(grading_folder):
    """Math typeset and markers placed at export: a phone's file preview
    (no scripts, maybe no network) shows rendered math."""
    from hwgenie import prerender
    if not prerender.available():
        pytest.skip("quickjs not installed")
    store = _seed_grades(grading_folder)
    store.update("Doe-Jane", 1, {
        "score": 4,
        "comments": [{"anchor": "We have", "text": "uses $x^2$ well"}]})
    result = build_feedback(grading_folder, pdf=False)
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    assert 'data-static="1"' in html
    assert "cdn.jsdelivr" not in html and "https://" not in html.split(
        "<body")[0]
    assert "data:font/woff2" in html
    assert 'class="katex"' in html
    # the comment's $x^2$ is typeset in the visible list
    clist = html.split('class="clist"')[1].split("</ul>")[0]
    assert "$x^2$" not in clist and 'class="katex"' in clist
    # marker after its anchor in the student's work
    assert 'We have<sup class="cmark" data-ci="0">1</sup>' in html
    # the statement toggle needs no script
    assert 'class="stck"' in html and 'for="st-1"' in html


def test_feedback_page_falls_back_to_cdn(grading_folder, monkeypatch):
    from hwgenie import prerender
    monkeypatch.setattr(prerender, "available", lambda: False)
    _seed_grades(grading_folder)
    result = build_feedback(grading_folder, pdf=False)
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    assert 'data-static="0"' in html and "cdn.jsdelivr" in html
    assert any("quickjs" in w for w in result.warnings)


def test_return_overview_and_nav(returned):
    folder, result = returned
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    # score overview: one column per template problem, cards jump to parts
    assert 'class="scoregrid"' in html
    assert ">P1</div>" in html and ">P2</div>" in html
    assert 'href="#part-1"' in html and 'id="part-1"' in html
    assert html.count('class="pie"') >= 3
    assert "pie-ok" in html          # 4/4 -> green
    # sticky nav: jump chips carry pies, no student name, top button last
    assert 'id="fnav"' in html and 'class="jump"' in html
    assert 'id="totop"' in html
    fnav = html.split('id="fnav"')[1].split("</div>")[0]
    assert 'class="pie"' in fnav
    assert 'class="nm"' not in fnav
    # part headers say "Problem <label>", and the template statement is
    # folded into each card behind the header toggle
    assert "Problem 1.1</span>" in html
    assert 'class="stoggle"' in html and 'class="pstmt"' in html
    assert "Do part one." in html          # segment for box 1
    assert "Do part two." in html          # segment for box 2


def test_return_zip_uses_moodle_folders(returned):
    folder, result = returned
    with zipfile.ZipFile(result.out_dir / "moodle-feedback.zip") as z:
        names = sorted(z.namelist())
    assert names == ["Doe-Jane_111_x/feedback.html",
                     "Roe-Rick_222_x/feedback.html"]


def test_return_gradebook_fans_out_groups(returned):
    folder, result = returned
    rows = list(csv.reader(
        (result.out_dir / "gradebook.csv").open()))
    assert rows[0] == ["submission", "moodle_id", "student",
                       "1.1", "1.2", "2.1a", "total", "out_of"]
    # Doe-Jane is a group of two: one row per member, same scores
    jane_rows = [r for r in rows if r[0] == "Doe-Jane"]
    assert [r[2] for r in jane_rows] == ["Jane Doe", "Extra Member"]
    assert jane_rows[0][3:] == ["4", "2", "", "6", "11.5"]
    rick = next(r for r in rows if r[0] == "Roe-Rick")
    assert rick[2] == "Rick Roe"                 # no group: unpacked slug
    assert rick[3:] == ["", "", "0", "0", "11.5"]


WORKSHEET_HEADER = ["Identifier", "Full name", "Email address", "Status",
                    "Grade", "Maximum grade", "Grade can be changed",
                    "Last modified (submission)", "Last modified (grade)"]


def _write_worksheet(folder, max_grade="11.50"):
    rows = [
        ["Participant 111", "Jane Doe", "jd@x.edu", "Submitted", "",
         max_grade, "Yes", "-", "-"],
        ["Participant 222", "Rick Roe", "rr@x.edu", "Submitted", "3.00",
         max_grade, "No", "-", "-"],
        ["Participant 333", "Pat Poe", "pp@x.edu", "Submitted", "",
         max_grade, "Yes", "-", "-"],
        ["Participant 999", "No Submission", "ns@x.edu", "No submission",
         "", max_grade, "Yes", "-", "-"],
    ]
    path = folder / "Grades-TEST-Problem Set 1--42.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(WORKSHEET_HEADER)
        w.writerows(rows)
    return path


def test_worksheet_fill(grading_folder):
    _seed_grades(grading_folder)
    _write_worksheet(grading_folder)          # auto-detected
    result = build_feedback(grading_folder)
    ws = result.worksheet
    assert ws is not None and ws["filled"] == 1     # Jane
    assert ws["locked"] == ["Roe-Rick"]             # "changeable" = No
    assert ws["unmatched"] == []
    out = (result.out_dir / "grading-worksheet-upload.csv")
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")          # BOM survives
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    assert rows[0] == WORKSHEET_HEADER
    jane = next(r for r in rows if r[0] == "Participant 111")
    assert jane[4] == "6.00"                        # total filled
    assert jane[1] == "Jane Doe"                    # rest untouched
    rick = next(r for r in rows if r[0] == "Participant 222")
    assert rick[4] == "3.00"                        # locked: unchanged
    pat = next(r for r in rows if r[0] == "Participant 333")
    assert pat[4] == ""                             # ungraded: untouched


def test_worksheet_max_mismatch_warns(grading_folder):
    _seed_grades(grading_folder)
    _write_worksheet(grading_folder, max_grade="100.00")
    result = build_feedback(grading_folder)
    assert any("Maximum grade" in w for w in result.warnings)


def _rescale(grading_folder):
    # 1.1 graded out of 4, counts 2; 2.1a out of 5, counts 10
    (grading_folder / "rubric.yml").write_text(
        "parts:\n- 1.1: 4 -> 2\n- 1.2: 2.5\n- 2.1a: 5 -> 10\n")


def test_rescaled_export(grading_folder):
    _rescale(grading_folder)
    store = _seed_grades(grading_folder)
    store.update("Roe-Rick", 1, {"score": 3})
    _write_worksheet(grading_folder, max_grade="14.50")
    result = build_feedback(grading_folder)
    assert not any("Maximum grade" in w for w in result.warnings)
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    assert "Total: 4 / 14.5" in html             # 4→2 of 2, plus 2 of 2.5
    assert '<span class="pscore">2 / 2</span>' in html
    assert '<span class="pscore">2 / 2.5</span>' in html
    rick = (result.out_dir / "feedback" / "Roe-Rick" /
            "feedback.html").read_text()
    assert '<span class="pscore">1.5 / 2</span>' in rick
    assert '<span class="pscore">0 / 10</span>' in rick
    rows = list(csv.reader((result.out_dir / "gradebook.csv").open()))
    jane = next(r for r in rows if r[0] == "Doe-Jane")
    assert jane[3:] == ["2", "2", "", "4", "14.5"]
    rick = next(r for r in rows if r[0] == "Roe-Rick")
    assert rick[3:] == ["1.5", "", "0", "1.5", "14.5"]
    ws = list(csv.reader((result.out_dir / "grading-worksheet-upload.csv")
                         .open(encoding="utf-8-sig")))
    assert next(r for r in ws if r[0] == "Participant 111")[4] == "4.00"
    # the graders' files keep the raw scores
    raw = store.load("Doe-Jane")["parts"]
    assert raw["1"]["score"] == 4 and raw["1"]["max"] == 4


def test_rescaled_worksheet_max_checks_new_total(grading_folder):
    _rescale(grading_folder)
    _seed_grades(grading_folder)
    _write_worksheet(grading_folder, max_grade="11.50")   # the raw total
    result = build_feedback(grading_folder)
    assert any("Maximum grade" in w and "totals 14.5" in w
               for w in result.warnings)


def test_rescaled_view_late_context(grading_folder):
    from hwgenie.feedback import scaled_view
    from hwgenie.grade_gui import GradingApp
    app = GradingApp(grading_folder)
    assert scaled_view(app) is app                  # nothing rescaled
    _rescale(grading_folder)
    view = scaled_view(GradingApp(grading_folder))
    ctx, err = view.late_context()
    assert err is None and ctx.out_of == 14.5


def test_worksheet_bad_file_warns_not_fails(grading_folder):
    _seed_grades(grading_folder)
    (grading_folder / "Grades-bad.csv").write_text("just,some,junk\n1,2,3\n")
    result = build_feedback(grading_folder)
    assert result.ok
    assert result.worksheet is None
    assert any("worksheet not filled" in w for w in result.warnings)


def test_return_nothing_graded(grading_folder):
    with pytest.raises(GradeError, match="nothing to export"):
        build_feedback(grading_folder, pdf=False)


def test_return_include_ungraded(grading_folder):
    _seed_grades(grading_folder)
    result = build_feedback(grading_folder, pdf=False,
                            include_ungraded=True)
    assert "Poe-Pat" in result.exported


def test_return_cli(grading_folder, capsys):
    _seed_grades(grading_folder)
    assert main(["return", str(grading_folder)]) == 0
    out = capsys.readouterr().out
    assert "Exported 2 submissions" in out
    assert "1 submissions had nothing graded" in out


@pytest.mark.skipif(shutil.which("pdflatex") is None,
                    reason="pdflatex not installed")
def test_return_pdf_sheet(grading_folder):
    _seed_grades(grading_folder)
    result = build_feedback(grading_folder, pdf=True)
    pdf = result.out_dir / "feedback" / "Doe-Jane" / "feedback.pdf"
    assert result.pdf_failures == [] and pdf.is_file()
    assert pdf.read_bytes()[:5] == b"%PDF-"
    with zipfile.ZipFile(result.out_dir / "moodle-feedback.zip") as z:
        assert "Doe-Jane_111_x/feedback.pdf" in z.namelist()


def test_api_export(grading_folder):
    from hwgenie.grade_gui import AppHolder, GradingApp

    _seed_grades(grading_folder)
    holder = AppHolder(root=grading_folder)
    holder.current = GradingApp(grading_folder)
    server, client = _start_server(holder)
    try:
        assert client.post("/api/export", {"pdf": False})["ok"] is True
        for _ in range(100):
            st = client.get("/api/export")
            if not st["running"]:
                break
            time.sleep(0.05)
        assert st["error"] is None
        assert st["summary"]["exported"] == 2
        assert (grading_folder / "return" / "moodle-feedback.zip").is_file()
    finally:
        server.shutdown()


# ------------------------------------------------------------- extra credit --

EC_RUBRIC = "parts:\n- 1.1: 4\n- 1.2: 2.5\n- 2.1a: 5 ec\n"


def test_extra_credit_export(grading_folder):
    (grading_folder / "rubric.yml").write_text(EC_RUBRIC)
    rubric = load_rubric(grading_folder, 3)
    store = GradeStore(grading_folder, rubric)
    store.update("Doe-Jane", 1, {"score": 4})
    store.update("Doe-Jane", 3, {"score": 3})     # the EC part
    store.update("Roe-Rick", 1, {"score": 2})
    _write_worksheet(grading_folder, max_grade="6.50")   # base max = 4+2.5
    result = build_feedback(grading_folder)

    # feedback page: base total, EC broken out, part badge
    html = (result.out_dir / "feedback" / "Doe-Jane" /
            "feedback.html").read_text()
    assert "4 / 6.5 (+3 extra credit)" in html
    assert 'class="ecbadge"' in html

    # the Moodle worksheet gets the base total only (assignment grades
    # cannot exceed the activity max)
    rows = list(csv.reader((result.out_dir / "grading-worksheet-upload.csv")
                           .open(encoding="utf-8-sig")))
    jane = next(r for r in rows if r[0] == "Participant 111")
    assert jane[4] == "4.00"
    assert not any("Maximum grade" in w for w in result.warnings)

    # gradebook.csv: EC column, base total/out_of
    rows = list(csv.reader((result.out_dir / "gradebook.csv").open()))
    assert rows[0][3:6] == ["1.1", "1.2", "2.1a (EC)"]
    assert rows[0][-3:] == ["total", "out_of", "extra_credit"]
    jane = next(r for r in rows if r[0] == "Doe-Jane")
    assert jane[-3:] == ["4", "6.5", "3"]
    rick = next(r for r in rows if r[0] == "Roe-Rick")
    assert rick[-3:] == ["2", "6.5", "0"]

    # extra-credit CSV for Moodle's gradebook import, matched by email
    ec = result.extra_credit
    assert ec is not None and ec["rows"] == 2 and ec["no_email"] == 0
    rows = list(csv.reader((result.out_dir / "extra-credit-upload.csv")
                           .open(encoding="utf-8-sig")))
    assert rows[0] == ["Email address", "Full name", "Extra credit"]
    assert ["jd@x.edu", "Jane Doe", "3"] in rows
    assert ["rr@x.edu", "Rick Roe", "0"] in rows


def test_extra_credit_without_worksheet_warns(grading_folder):
    (grading_folder / "rubric.yml").write_text(EC_RUBRIC)
    rubric = load_rubric(grading_folder, 3)
    store = GradeStore(grading_folder, rubric)
    store.update("Doe-Jane", 3, {"score": 2})
    result = build_feedback(grading_folder)
    assert result.extra_credit["rows"] == 1        # only Jane was graded
    assert result.extra_credit["no_email"] == 1
    assert any("extra-credit CSV" in w for w in result.warnings)
    rows = list(csv.reader((result.out_dir / "extra-credit-upload.csv")
                           .open(encoding="utf-8-sig")))
    assert rows[1] == ["", "Jane Doe", "2"]        # name fallback, no email


def test_no_ec_csv_without_ec_parts(returned):
    folder, result = returned
    assert result.extra_credit is None
    assert not (result.out_dir / "extra-credit-upload.csv").exists()


def test_find_worksheet_prefers_newest(tmp_path):
    """Each re-collect copies its worksheet into the grading folder, so
    after late work there are several; the export must fill the newest
    (the old rule — exactly one, else none — silently skipped the
    worksheet and only the feedback zip came out)."""
    import os
    from hwgenie.feedback import find_worksheet
    a = tmp_path / "Grades-X--1.csv"; a.write_text("Identifier,Grade\n")
    b = tmp_path / "Grades-X--1 (2).csv"; b.write_text("Identifier,Grade\n")
    os.utime(a, (1_000_000, 1_000_000)); os.utime(b, (2_000_000, 2_000_000))
    assert find_worksheet(tmp_path) == b
    os.utime(a, (3_000_000, 3_000_000))
    assert find_worksheet(tmp_path) == a
    assert find_worksheet(tmp_path / "empty") is None


def test_missing_worksheet_warns(grading_folder):
    _seed_grades(grading_folder)
    result = build_feedback(grading_folder, pdf=False)
    assert result.worksheet is None
    assert any("grading-worksheet-upload.csv not written" in w
               for w in result.warnings)


# ------------------------------------------- return files in the course clone --

def test_return_files_land_in_the_course_clone_git_ignored(tmp_path):
    """With a course clone next to the grading lab, Export writes to
    <clone>/returns/<psNN>/, and git never sees any of it."""
    import subprocess
    from hwgenie.feedback import course_returns_dir, return_dir

    clone = tmp_path / "math221-fall2026"
    clone.mkdir()
    (clone / "hwgenie.sty").write_text("% sty\n")
    (clone / "README.md").write_text("course\n")
    subprocess.run(["git", "init", "-q"], cwd=clone, check=True)
    folder = make_grading_folder(tmp_path / "lab" / "math221" / "ps09")

    assert return_dir(folder) == (clone / "returns" / "ps09").resolve()
    assert course_returns_dir(tmp_path / "lab" / "math221") == \
        (clone / "returns").resolve()

    _seed_grades(folder)
    result = build_feedback(folder, pdf=False)
    out = clone / "returns" / "ps09"
    assert result.out_dir.resolve() == out.resolve()
    assert (out / "moodle-feedback.zip").is_file()
    assert (out / "feedback" / "Doe-Jane" / "feedback.html").is_file()
    assert not (folder / "return").exists()
    st = subprocess.run(["git", "status", "--porcelain", "--ignored=no",
                         "--untracked-files=all"], cwd=clone,
                        capture_output=True, text=True, check=True).stdout
    assert "returns" not in st and "README.md" in st


def test_return_dir_falls_back_to_the_grading_folder(grading_folder):
    from hwgenie.feedback import return_dir
    assert return_dir(grading_folder) == grading_folder.resolve() / "return"


def test_api_reveal_opens_the_return_folder(grading_folder, monkeypatch):
    import hwgenie.grade_gui as gg
    from hwgenie.grade_gui import AppHolder, GradingApp

    opened = []
    monkeypatch.setattr(gg.subprocess, "Popen",
                        lambda cmd, *a, **k: opened.append(cmd))
    holder = AppHolder(root=grading_folder)
    holder.current = GradingApp(grading_folder)
    server, client = _start_server(holder)
    try:
        res = client.post("/api/reveal", {}, expect=400)   # not exported
        assert "nothing exported" in res["error"]
        (grading_folder / "return").mkdir()
        assert client.post("/api/reveal", {})["ok"] is True
        assert opened and opened[-1][-1] == str(
            grading_folder.resolve() / "return")
    finally:
        server.shutdown()
