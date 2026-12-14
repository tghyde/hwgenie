"""Anonymous external grading.

Student graders are often the peers of the students they grade, so an
assignment can be pushed to the grading server *anonymously*: every
student becomes "Student-13" there, numbered in a fresh random order for
each assignment.  Nothing that names a student leaves the instructor's
Mac:

* the key (real slug -> number) lives in ``<grading>/anon.json``, which is
  never pushed;
* the staged copy is rewritten before the rsync (see anonymize_stage):
  folder and file names, the manifest (Moodle folder and id, original
  file names, collaborators), groups.yml, grade files, ``\\yourname`` and
  ``\\yourcollaborators`` in the tex, and the PDF, which is rebuilt from
  the anonymized tex (cached in ``<grading>/.anon/``) because blacking out
  a name would leave the text underneath;
* files graders don't need and that carry names (the Moodle worksheet
  CSV, a reconstructed student's original.tex) are left out.

A pull maps the numbers back (remote_grading.pull), so grades, export and
Moodle uploads never see the numbers.  The push log warns when a student's
name still appears in their tex (typed into an answer, an ``\\author``…),
which only the instructor can judge.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ANON_FILE = "anon.json"     # in the grading folder; never pushed
CACHE_DIR = ".anon"         # rebuilt PDFs; never pushed
PREFIX = "Student-"
HIDDEN_COLLAB = "(hidden for anonymous grading)"
NO_NAME = "YOUR NAME HERE"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------- the key --

def load(folder: Path) -> dict | None:
    """The assignment's anonymity record, or None before its first push:
    ``{"enabled": bool, "width": int, "map": {slug: number}, ...}``."""
    try:
        data = json.loads((Path(folder) / ANON_FILE).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    data.setdefault("map", {})
    return data


def save(folder: Path, data: dict) -> None:
    path = Path(folder) / ANON_FILE
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def enabled(folder: Path) -> bool:
    d = load(folder)
    return bool(d and d.get("enabled"))


def label(data: dict, n: int) -> str:
    return f"{PREFIX}{n:0{int(data.get('width') or 2)}d}"


def assign(data: dict, slugs: list[str], rng=None) -> list[str]:
    """Give every slug a number: a random order of 1..N the first time;
    students added later (late work) take the next unused numbers.
    Returns the newly numbered slugs."""
    rng = rng or random.SystemRandom()
    amap = data.setdefault("map", {})
    new = [s for s in slugs if s not in amap]
    if not new:
        return []
    if not amap:
        nums = list(range(1, len(new) + 1))
        rng.shuffle(nums)
        data["width"] = max(2, len(str(len(new))))
    else:
        start = max(amap.values()) + 1
        nums = list(range(start, start + len(new)))
        rng.shuffle(nums)
    for s, n in zip(new, nums):
        amap[s] = n
    return new


def to_server(data: dict) -> dict:
    """slug -> server label."""
    return {s: label(data, n) for s, n in data.get("map", {}).items()}


def from_server(data: dict) -> dict:
    """server label -> slug."""
    return {label(data, n): s for s, n in data.get("map", {}).items()}


def key_rows(folder: Path) -> dict:
    """The number <-> name table for the instructor (the Key button)."""
    from .feedback import _worksheet_people, display_name, find_worksheet
    from .grade import load_manifest
    data = load(folder)
    if not data or not data.get("enabled"):
        return {"enabled": False, "rows": []}
    try:
        units = {u["slug"]: u for u in load_manifest(Path(folder))["units"]}
    except Exception:
        units = {}
    ws = find_worksheet(Path(folder))
    people = _worksheet_people(ws) if ws is not None else {}
    rows = []
    for slug, n in sorted(data["map"].items(), key=lambda kv: kv[1]):
        u = units.get(slug) or {}
        person = people.get(str(u.get("moodle_id", ""))) or {}
        rows.append({"n": n, "label": label(data, n), "slug": slug,
                     "name": person.get("name") or display_name(slug)})
    return {"enabled": True, "rows": rows, "created": data.get("created")}


# ------------------------------------------------------------ tex scrub --

def _macro_value_span(text: str, macro: str) -> list[tuple[int, int]]:
    """Spans of the VALUE in every ``\\newcommand{\\macro}{value}`` (or
    renewcommand / providecommand), braces balanced."""
    out = []
    pat = re.compile(r"\\(?:new|renew|provide)command\*?\s*\{\s*\\"
                     + re.escape(macro) + r"\s*\}\s*\{")
    for m in pat.finditer(text):
        i, depth = m.end(), 1
        while i < len(text) and depth:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            i += 1
        if depth == 0:
            out.append((m.end(), i - 1))
    return out


def macro_value(text: str, macro: str) -> str | None:
    spans = _macro_value_span(text, macro)
    return text[spans[0][0]:spans[0][1]] if spans else None


def replace_macro_value(text: str, macro: str, value: str) -> str:
    for s, e in reversed(_macro_value_span(text, macro)):
        text = text[:s] + value + text[e:]
    return text


def scrub_tex(text: str, lab: str) -> str:
    text = replace_macro_value(text, "yourname", lab.replace("-", " "))
    return replace_macro_value(text, "yourcollaborators", HIDDEN_COLLAB)


def name_terms(slug: str, *names: str | None) -> list[str]:
    """Words that would identify a student: the parts of their slug and of
    any name they or Moodle gave (3+ letters; placeholder text skipped)."""
    words = set(slug.split("-"))
    for nm in names:
        if nm and nm.strip().upper() != NO_NAME:
            words.update(re.findall(r"[^\W\d_]{3,}", nm))
    return sorted(w for w in words if len(w) >= 3 and w.upper() != "YOUR")


def find_names(text: str, terms: list[str]) -> list[tuple[str, str]]:
    """[(term, where)] for every identifying word left in the tex — where
    = "part N" (an answer box) or "outside the answer boxes"."""
    from .grade import extract_solution_bodies
    hits = []
    if not terms:
        return hits
    # names as written (Jane) or shouted (JANE) — not the word "will" for
    # a student called Will
    forms = sorted({f for t in terms for f in (t, t.upper(), t.capitalize())})
    pat = re.compile(r"\b(" + "|".join(map(re.escape, forms)) + r")\b")
    bodies = extract_solution_bodies(text)
    seen = set()
    for k, body in enumerate(bodies, start=1):
        for m in pat.finditer(body):
            key = (m.group(1).lower(), f"part {k}")
            if key not in seen:
                seen.add(key)
                hits.append((m.group(1), f"part {k}"))
    rest = text
    for body in bodies:
        rest = rest.replace(body, "", 1)
    # the template's own instructions mention "name" etc., never a student
    for m in pat.finditer(rest):
        key = (m.group(1).lower(), "outside")
        if key not in seen:
            seen.add(key)
            hits.append((m.group(1), "outside the answer boxes"))
    return hits


# ------------------------------------------------------------- PDF build --

def _build_pdf(tex: str, out: Path, inputs: Path | None) -> bool:
    """Compile the anonymized tex (pdflatex twice, errors tolerated the way
    Overleaf tolerates them: a PDF that comes out is used)."""
    env = os.environ.copy()
    if inputs is not None:
        env["TEXINPUTS"] = f".:{Path(inputs).resolve()}:"
    with tempfile.TemporaryDirectory(prefix="hwgenie-anon-") as tmp:
        t = Path(tmp)
        (t / "submission.tex").write_text(tex, encoding="utf-8")
        for _ in range(2):
            try:
                subprocess.run(["pdflatex", "-interaction=nonstopmode",
                                "submission.tex"], cwd=t, env=env,
                               capture_output=True, timeout=180)
            except (OSError, subprocess.TimeoutExpired):
                return False
        pdf = t / "submission.pdf"
        if not pdf.is_file() or pdf.stat().st_size == 0:
            return False
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pdf, out)
    return True


def anon_pdf(folder: Path, slug: str, tex: str,
             inputs: Path | None) -> Path | None:
    """The rebuilt PDF for one student, from the cache when the anonymized
    tex hasn't changed."""
    cache = Path(folder) / CACHE_DIR
    sha = hashlib.sha256(tex.encode("utf-8")).hexdigest()
    pdf, stamp = cache / f"{slug}.pdf", cache / f"{slug}.sha256"
    if pdf.is_file() and stamp.is_file() and stamp.read_text() == sha:
        return pdf
    if shutil.which("pdflatex") is None:
        return None
    if not _build_pdf(tex, pdf, inputs):
        return None
    stamp.write_text(sha)
    return pdf


# ----------------------------------------------------------- the stage --

def anonymize_stage(stage: Path, folder: Path, data: dict,
                    log=lambda s: None) -> dict:
    """Rewrite a staged copy of ``folder`` (already copied, template
    bundled) so it names no student.  Numbers new students first and
    saves the key.  Returns a summary {"pdfs", "no_pdf", "warnings"}."""
    from .collect import find_course_dir
    from .feedback import _worksheet_people, find_worksheet
    stage, folder = Path(stage), Path(folder)
    mf = stage / "manifest.json"
    manifest = json.loads(mf.read_text())
    units = manifest.get("units", [])
    fresh = assign(data, [u["slug"] for u in units])
    data.setdefault("created", _now())
    save(folder, data)
    if fresh:
        log(f"anonymous: numbered {len(fresh)} student(s) "
            f"({'shuffled' if len(fresh) == len(units) else 'added'})")
    names = to_server(data)
    ws = find_worksheet(folder)
    people = _worksheet_people(ws) if ws is not None else {}
    course = find_course_dir(None, folder)
    summary: dict = {"pdfs": 0, "no_pdf": [], "warnings": []}

    # files graders never need that carry names (the push excludes the
    # late decisions and gradebook anyway; drop them here too)
    for f in list(stage.iterdir()):
        if f.is_file() and (f.suffix.lower() == ".csv"
                            or f.name == "late.json"
                            or f.name.startswith("gradebook.")):
            f.unlink()

    jobs = []
    for u in units:
        slug, lab = u["slug"], names[u["slug"]]
        sdir, ndir = stage / "submissions" / slug, stage / "submissions" / lab
        if sdir.is_dir():
            sdir.rename(ndir)
        (ndir / "original.tex").unlink(missing_ok=True)
        moodle_name = (people.get(str(u.get("moodle_id", ""))) or {}).get(
            "name")
        tex_path = ndir / "submission.tex"
        tex = None
        if tex_path.is_file():
            raw = tex_path.read_text(errors="replace")
            own = macro_value(raw, "yourname")
            tex = scrub_tex(raw, lab)
            tex_path.write_text(tex, encoding="utf-8")
            for term, where in find_names(
                    tex, name_terms(slug, own, moodle_name)):
                summary["warnings"].append(
                    f"{lab}: \"{term}\" appears {where} — check it doesn't "
                    "name the student")
        pdf_path = ndir / "submission.pdf"
        if pdf_path.is_file():
            pdf_path.unlink()            # the student's own PDF names them
            if tex is None:
                summary["no_pdf"].append(lab)
                u["pdf"] = None
            else:
                jobs.append((u, slug, lab, tex, pdf_path))
        # the manifest entry: nothing that names the student
        u["slug"] = lab
        u["moodle_folder"] = lab
        u["moodle_id"] = ""
        u["collaborators"] = None
        if u.get("tex"):
            u["tex"] = "submission.tex"
        if u.get("pdf"):
            u["pdf"] = "submission.pdf"
        for k in ("sha256", "source_sha256", "extras"):
            u.pop(k, None)
        terms = name_terms(slug, moodle_name)
        u["anomalies"] = [_redact(a, terms, lab) for a in
                          u.get("anomalies") or []]
        for k in ("note", "tex_note"):
            if isinstance(u.get(k), str):
                u[k] = _redact(u[k], terms, lab)

    def build(job):
        u, slug, lab, tex, pdf_path = job
        built = anon_pdf(folder, slug, tex, course)
        return job, built

    if jobs:
        log(f"anonymous: rebuilding {len(jobs)} PDF(s) without names…")
        with ThreadPoolExecutor(max_workers=4) as pool:
            for (u, slug, lab, tex, pdf_path), built in pool.map(build, jobs):
                if built is None:
                    u["pdf"] = None
                    summary["no_pdf"].append(lab)
                else:
                    shutil.copyfile(built, pdf_path)
                    summary["pdfs"] += 1

    units.sort(key=lambda u: u["slug"])
    manifest["units"] = units
    mf.write_text(json.dumps(manifest, indent=2) + "\n")

    # grades (seeding a first push) and groups
    gdir = stage / "grades"
    if gdir.is_dir():
        for f in list(gdir.glob("*.json")):
            lab = names.get(f.stem)
            if lab is None:
                f.unlink()
                continue
            try:
                g = json.loads(f.read_text())
                g["slug"] = lab
                (gdir / f"{lab}.json").write_text(json.dumps(g, indent=2)
                                                  + "\n")
            except ValueError:
                pass
            if f.name != f"{lab}.json":
                f.unlink()
    groups = stage / "groups.yml"
    if groups.is_file():
        from .grade import load_groups
        lines = ["# anonymous grading: members are numbered, not named"]
        for slug, members in load_groups(folder).items():
            lab = names.get(slug)
            if lab is None:
                continue
            lines.append(f"{lab}:")
            lines += [f"  - member {i}" for i in range(1, len(members) + 1)]
        groups.write_text("\n".join(lines) + "\n")

    for lab in summary["no_pdf"]:
        summary["warnings"].append(
            f"{lab}: no anonymized PDF (its tex didn't compile, or there is "
            "no tex) — graders see the tex only")
    return summary


def _redact(s: str, terms: list[str], lab: str) -> str:
    if not terms:
        return s
    return re.sub(r"\b(" + "|".join(map(re.escape, terms)) + r")\b", lab, s,
                  flags=re.I)
