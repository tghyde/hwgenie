"""External grading server integration for the hwGenie app.

The instructor's local app can push grading folders to an always-on
"grading server" (a small VPS reached over Tailscale, running
``hwgenie grade --gui --grader-only``), watch the graders' progress,
and pull their grades/<slug>.json files back down for export.  All
transport is plain ssh/rsync using the user's own ssh config.

Configuration lives in ``~/.hwgenie/remote.json``::

    {
      "host": "hwgrader",                      # ssh destination (alias ok)
      "root": "/home/hwgrader/grading-lab",    # assignments dir on server
      "url": "https://.../grading",            # grader-facing site (link)
      "owner": "hwgrader:hwgrader",            # chown after push ("" = skip)
      "python": "/opt/hwgenie/bin/python"      # server python w/ hwgenie
    }

No file -> the External Grading section shows a "not configured" hint.

The push mirrors hwgrader-push.command: stage a copy without return/,
bundle the assignment's template.tex into the folder and relativize the
manifest's template path (an absolute local path means nothing on the
server), then ``rsync --delete`` — so the server copy is an exact
mirror.  Pull fetches grades/*.json and MERGES them into the local
files part by part.  The server never overrides a local grade by
itself: it fills parts that are empty here, and a part whose local and
server grades differ keeps the local grade and is listed in
grades/.pull/conflicts.json for the instructor to settle in the local
app (Keep local / Use server).  Each decision is saved with both grades
in grades/.pull/decisions.json, so the next pull doesn't ask again
unless either side changes.  Nothing local is deleted, and grades/.pull/
never leaves this machine.  Server-side assignment names: a folder literally named
``grading`` is listed under its parent's name (ps01/grading -> ps01).
"""

from __future__ import annotations

import inspect
import json
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .grade import GradeError, MANIFEST_NAME

CONFIG_PATH = Path.home() / ".hwgenie" / "remote.json"
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]

def grade_digest(data) -> str:
    """Fingerprint of one student's grade file as a pull sees it: the
    score and comments of every part (stamps, grader names and AI drafts
    don't count).  "" when nothing is graded.  Runs on the grading server
    too (its source is sent with the list script), so it must stay
    self-contained."""
    import hashlib
    import json
    parts = (data or {}).get("parts") or {}
    items = []
    for k in sorted(parts, key=str):
        p = parts[k] or {}
        cm = [[c.get("anchor") or None, str(c.get("text", ""))]
              for c in (p.get("comments") or []) if isinstance(c, dict)]
        if p.get("score") is None and not cm:
            continue
        items.append([str(k), p.get("score"), cm])
    if not items:
        return ""
    return hashlib.sha1(json.dumps(items, sort_keys=True)
                        .encode("utf-8")).hexdigest()[:12]


# runs on the server (its hwgenie venv) to describe each assignment;
# "digests" (slug -> grade_digest) lets the instructor's app tell what is
# new since the last pull without fetching the grades
_LIST_SCRIPT = r"""
import json, sys
from pathlib import Path
from hwgenie.grade import GradeStore, infer_n_parts, load_manifest, load_rubric
""" + inspect.getsource(grade_digest) + r"""
out = []
root = Path(sys.argv[1])
for d in sorted(p for p in root.iterdir() if p.is_dir()):
    if not (d / "manifest.json").is_file():
        continue
    try:
        m = load_manifest(d)
        units = m.get("units", [])
        n = infer_n_parts(m)
        store = GradeStore(d, load_rubric(d, n))
        g, t = store.progress([u["slug"] for u in units])
        digests = {}
        for f in sorted((d / "grades").glob("*.json")):
            try:
                dg = grade_digest(json.loads(f.read_text()))
            except Exception:
                continue
            if dg:
                digests[f.stem] = dg
        out.append({"name": d.name, "units": len(units),
                    "created": (m.get("created") or "")[:10],
                    "graded": g, "total": t, "digests": digests})
    except Exception as e:
        out.append({"name": d.name, "error": str(e)})
print(json.dumps(out))
"""


def load_config() -> dict | None:
    """The remote-server config, or None when not set up."""
    try:
        cfg = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict) or not cfg.get("host"):
        return None
    cfg.setdefault("root", "/home/hwgrader/grading-lab")
    cfg.setdefault("url", "")
    cfg.setdefault("owner", "hwgrader:hwgrader")
    cfg.setdefault("python", "/opt/hwgenie/bin/python")
    cfg.setdefault("service", "hwgrader")
    cfg.setdefault("port", 8461)
    # new pushes are graded anonymously unless remote.json says otherwise
    cfg.setdefault("anonymous", True)
    return cfg


# ------------------------------------------------------ server version --

RELEASE_TARBALL = "https://github.com/tghyde/hwgenie/archive/refs/tags/v{v}.tar.gz"


def _version_cmd(cfg: dict) -> str:
    return (f"{cfg['python']} -c \"import importlib.metadata as m; "
            f"print(m.version('hwgenie'))\" 2>/dev/null || echo unknown; "
            f"systemctl is-active {cfg['service']} 2>/dev/null || echo unknown")


def server_version(cfg: dict, log=lambda s: None) -> dict:
    """{"version", "active", "error"} for the hwgenie install on the
    grading server (one ssh round trip)."""
    try:
        out = _run(["ssh", *SSH_OPTS, cfg["host"], _version_cmd(cfg)], log,
                   timeout=30)
    except GradeError as e:
        return {"version": None, "active": None, "error": str(e)}
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    version = lines[0] if lines and lines[0] != "unknown" else None
    active = lines[1] if len(lines) > 1 else "unknown"
    return {"version": version, "active": active, "error": None}


def upgrade_server(cfg: dict, version: str, log=lambda s: None) -> dict:
    """pip-install the tagged release into the server's venv and restart
    the service — the whole server-upgrade procedure — then re-read the
    version so the caller can confirm."""
    url = RELEASE_TARBALL.format(v=version)
    log(f"── grading server: upgrade hwgenie to v{version}")
    _run(["ssh", *SSH_OPTS, cfg["host"],
          f"{cfg['python']} -m pip install -q --upgrade '{url}'"], log,
         timeout=300)
    _run(["ssh", *SSH_OPTS, cfg["host"],
          f"systemctl restart {cfg['service']} && sleep 2 && "
          f"curl -s -o /dev/null -w 'grading page: %{{http_code}}\\n' "
          f"http://127.0.0.1:{cfg['port']}/grading"], log, timeout=120)
    info = server_version(cfg, log)
    log(f"server now runs hwgenie v{info.get('version') or '?'} "
        f"({info.get('active') or '?'})")
    return info


def server_name(folder: Path) -> str:
    """The assignment's name on the server (ps01/grading -> "ps01")."""
    folder = Path(folder)
    return (folder.parent.name
            if folder.name == "grading" and folder.parent.name
            else folder.name)


def _run(cmd: list[str], log, input_text: str | None = None,
         timeout: int = 600) -> str:
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              input=input_text, timeout=timeout)
    except FileNotFoundError:
        raise GradeError(f"{cmd[0]} not found on this machine")
    except subprocess.TimeoutExpired:
        raise GradeError(f"{cmd[0]} timed out")
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        raise GradeError(msg.splitlines()[-1] if msg
                         else f"{cmd[0]} failed ({proc.returncode})")
    return proc.stdout


def remote_list(cfg: dict, log=lambda s: None) -> list[dict]:
    """The assignments on the server, with grading progress."""
    out = _run(["ssh", *SSH_OPTS, cfg["host"], cfg["python"], "-",
                cfg["root"]], log, input_text=_LIST_SCRIPT, timeout=60)
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise GradeError("could not parse the server's assignment list")
    if not isinstance(data, list):
        raise GradeError("could not parse the server's assignment list")
    return data


def find_template(folder: Path, tmpl: str | None) -> Path | None:
    """The submission template for a grading folder: the manifest's path
    (absolute, or relative to the folder), else the newest
    ``<assignment>/build/*submission*.tex`` beside it."""
    folder = Path(folder)
    if tmpl:
        p = Path(tmpl).expanduser()
        for cand in ([p] if p.is_absolute() else [folder / p]):
            if cand.is_file():
                return cand
    from .collect import newest_tex
    return newest_tex(folder.parent / "build")


def _bundle_template(stage: Path, log, folder: Path | None = None) -> None:
    """Copy the submission template into the staged folder and point the
    manifest at the copy, so the server can render the problem
    statements.  ``folder`` is the real grading folder (relative manifest
    paths and the ../build fallback resolve against it, not the stage)."""
    mf = stage / MANIFEST_NAME
    try:
        m = json.loads(mf.read_text())
    except (OSError, ValueError):
        return
    tmpl = (m.get("template") or {}).get("path")
    if tmpl and not Path(tmpl).is_absolute() and (stage / tmpl).is_file():
        return                       # already bundled in the folder itself
    found = find_template(folder or stage, tmpl)
    if found is not None:
        shutil.copy2(found, stage / "template.tex")
        m.setdefault("template", {})["path"] = "template.tex"
        mf.write_text(json.dumps(m, indent=2) + "\n")
        log(f"bundled the submission template ({found.name}) into the push")
    else:
        log(f"note: template {tmpl or '(none in manifest)'} not found and "
            "nothing in ../build — the problem-statement pane will be empty "
            "on the server")


def _render_diagrams(folder: Path, log) -> None:
    """Render the template's TikZ diagrams into tikz-svgs.json before a
    push: the grading server has no TeX, so this file is how graders see
    the diagrams in the problem and solution panes."""
    from .grade_gui import TIKZ_CACHE, load_or_render_tikz
    try:
        m = json.loads((folder / MANIFEST_NAME).read_text())
        tmpl = find_template(folder, (m.get("template") or {}).get("path"))
        if tmpl is not None:
            n = len(load_or_render_tikz(folder, tmpl))
            if n:
                log(f"{n} diagram(s) rendered into {TIKZ_CACHE}")
    except Exception as e:           # never block a push over pictures
        log(f"note: diagrams not rendered ({e})")


def anonymity_for_push(folder: Path, cfg: dict, wanted: bool | None,
                       log) -> dict:
    """Decide (once per assignment) whether it is graded anonymously and
    return its anon record.  An assignment already on the server under
    real names stays named — converting it mid-grading would orphan the
    graders' files and links.  Otherwise ``wanted`` (the Push row's
    checkbox), else remote.json's "anonymous" (default on)."""
    from . import anon
    data = anon.load(folder)
    if data is not None:
        if wanted is not None and bool(wanted) != bool(data.get("enabled")):
            log("note: this assignment was first pushed "
                + ("anonymously" if data.get("enabled") else "with names")
                + " — that stays as it is")
        return data
    name = server_name(folder)
    on = (bool(wanted) if wanted is not None
          else bool(cfg.get("anonymous", True)))
    if on and _remote_exists(cfg, name, log):
        data = {"enabled": False, "map": {},
                "note": "already on the server with names before "
                        "anonymous grading"}
        log("note: this assignment is already on the server under real "
            "names — it stays named")
    else:
        data = {"enabled": on, "map": {}}
    anon.save(folder, data)
    return data


def push(folder: Path, cfg: dict, log=lambda s: None,
         anonymous: bool | None = None) -> str:
    """Mirror a grading folder (minus return/) to the server; returns
    the server-side assignment name.  Anonymous assignments are rewritten
    on the way (see anon.anonymize_stage)."""
    from . import anon
    folder = Path(folder).resolve()
    if not (folder / MANIFEST_NAME).is_file():
        raise GradeError(f"{folder} is not a grading folder")
    name = server_name(folder)
    adata = anonymity_for_push(folder, cfg, anonymous, log)
    _render_diagrams(folder, log)
    with tempfile.TemporaryDirectory(prefix="hwgenie-push-") as tmp:
        stage = Path(tmp) / "stage"
        shutil.copytree(folder, stage,
                        ignore=shutil.ignore_patterns(
                            "return", anon.ANON_FILE, anon.CACHE_DIR))
        _bundle_template(stage, log, folder)
        if adata.get("enabled"):
            summ = anon.anonymize_stage(stage, folder, adata, log)
            log(f"anonymous: {summ['pdfs']} PDF(s) rebuilt without names")
            for w in summ["warnings"]:
                log("check: " + w)
        # Once graders have started, the server's grades/ is the source
        # of truth: never overwrite it on a re-push (late additions,
        # rubric tweaks).  The first push seeds it; late.json holds the
        # instructor's late-work decisions and stays local.
        remote = f"{cfg['host']}:{cfg['root']}/{name}/"
        has_grades = _remote_has_grades(cfg, name, log)
        excl = ["--exclude", "late.json", "--exclude", "gradebook.*",
                # the instructor's pull-review bookkeeping stays local
                "--exclude", f"/grades/{PULL_DIR}/",
                "--exclude", f"/grades/{PRE_PULL_DIR}/"]
        if has_grades:
            excl += ["--exclude", "grades/"]
            log("server already has grades/ — leaving it untouched")
        _run(["rsync", "-rlt", "--delete", *excl, f"{stage}/", remote], log)
        if not has_grades:
            # the first push seeds the server with exactly these grades
            save_synced(folder / "grades", dir_digests(folder / "grades"),
                        "push")
    # touching the manifest makes a running grader server rebuild its
    # cached view of the assignment even when only submissions changed
    post = f"touch '{cfg['root']}/{name}/{MANIFEST_NAME}'"
    if cfg.get("owner"):
        post += f" && chown -R {cfg['owner']} '{cfg['root']}/{name}'"
    _run(["ssh", *SSH_OPTS, cfg["host"], post], log)
    log(f"pushed '{name}'")
    return name


def _remote_exists(cfg: dict, name: str, log) -> bool:
    try:
        _run(["ssh", *SSH_OPTS, cfg["host"],
              f"test -d '{cfg['root']}/{name}'"], log)
        return True
    except GradeError:
        return False


def _remote_has_grades(cfg: dict, name: str, log) -> bool:
    try:
        _run(["ssh", *SSH_OPTS, cfg["host"],
              f"test -d '{cfg['root']}/{name}/grades'"], log)
        return True
    except GradeError:
        return False


def pull(folder: Path, cfg: dict, log=lambda s: None) -> str:
    """Fetch the server's grades/*.json for this assignment and merge them
    into the local grading folder, part by part (see merge_grade_file):
    the server only fills parts that are empty here; a local grade that
    differs from the server's is kept and flagged for review unless that
    exact pair was reviewed before.  Deletes nothing."""
    folder = Path(folder).resolve()
    if not (folder / MANIFEST_NAME).is_file():
        raise GradeError(f"{folder} is not a grading folder")
    name = server_name(folder)
    (folder / "grades").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hwgenie-pull-") as tmp:
        stage = Path(tmp) / "grades"
        stage.mkdir()
        _run(["rsync", "-rlt", f"{cfg['host']}:{cfg['root']}/{name}/grades/",
              f"{stage}/"], log)
        unanonymize_grades(folder, stage, log)
        summary = merge_grades(stage, folder / "grades", log)
        save_synced(folder / "grades", dir_digests(stage), "pull")
    log(pull_summary_line(name, summary))
    return name


def unanonymize_grades(folder: Path, stage: Path, log=lambda s: None) -> None:
    """Rename a pulled anonymous grades/ copy back to real slugs
    (Student-13.json -> Ahn-Chloe.json).  A file with no key entry is
    dropped with a note rather than merged under a number."""
    from . import anon
    data = anon.load(folder)
    if not data or not data.get("enabled"):
        return
    back = anon.from_server(data)
    for f in sorted(Path(stage).glob("*.json")):
        slug = back.get(f.stem)
        if slug is None:
            log(f"{f.stem}: not in this assignment's anonymity key — skipped")
            f.unlink()
            continue
        try:
            g = json.loads(f.read_text())
            if isinstance(g, dict):
                g["slug"] = slug
            (Path(stage) / f"{slug}.tmp").write_text(json.dumps(g))
        except ValueError:
            shutil.copyfile(f, Path(stage) / f"{slug}.tmp")
        f.unlink()
    for t in Path(stage).glob("*.tmp"):
        t.rename(t.with_suffix(".json"))


def server_digests_local(folder: Path, digests: dict | None) -> dict:
    """The server list's digests keyed by real slugs."""
    from . import anon
    digests = digests or {}
    data = anon.load(folder)
    if not data or not data.get("enabled"):
        return digests
    back = anon.from_server(data)
    return {back[k]: v for k, v in digests.items() if k in back}


def pull_summary_line(name: str, summary: dict) -> str:
    n_conf = sum(len(v) for v in summary["conflicts"].values())
    n_dec = sum(len(v) for v in summary["decided"].values())
    line = (f"pulled grades for '{name}': {len(summary['new'])} new, "
            f"{len(summary['taken'])} filled in from the server, "
            f"{summary['unchanged']} unchanged")
    if n_dec:
        line += f", {n_dec} part(s) kept as you decided earlier"
    if n_conf:
        line += (f" — {n_conf} part(s) where local and server grades "
                 "differ need review (local grades kept until you decide)")
    return line


PRE_PULL_DIR = ".pre-pull"     # inside grades/: local files a pull replaced
PULL_DIR = ".pull"             # inside grades/: review bookkeeping (local)
CONFLICTS_NAME = "conflicts.json"  # .pull/conflicts.json: parts to review
DECISIONS_NAME = "decisions.json"  # .pull/decisions.json: review choices
SYNCED_NAME = "synced.json"    # .pull/synced.json: server grades last seen


def dir_digests(grades_dir: Path) -> dict:
    """slug -> grade_digest for every graded ``<slug>.json`` in a folder."""
    out = {}
    for f in sorted(Path(grades_dir).glob("*.json")):
        try:
            dg = grade_digest(json.loads(f.read_text()))
        except (OSError, json.JSONDecodeError):
            continue
        if dg:
            out[f.stem] = dg
    return out


def save_synced(grades_dir: Path, digests: dict, how: str) -> None:
    """Remember what the server's grades were at this pull (or first
    push), so the External grading page can show what is new since."""
    _write_json(Path(grades_dir) / PULL_DIR / SYNCED_NAME,
                {"at": _now(), "how": how, "digests": digests})


def pull_status(folder: Path, server_digests: dict | None) -> dict:
    """What the grading server has that this folder hasn't pulled yet:
    the students whose server grades changed since the last pull.
    Before the first pull under this scheme, the baseline is the local
    grades themselves (``basis: "local"``)."""
    grades_dir = Path(folder) / "grades"
    synced = _read_json(grades_dir / PULL_DIR / SYNCED_NAME, None)
    if isinstance(synced, dict) and isinstance(synced.get("digests"), dict):
        base, basis, at = synced["digests"], synced.get("how") or "pull", \
            synced.get("at")
    else:
        base, basis, at = dir_digests(grades_dir), "local", None
    known: set = set()
    if basis == "local":
        # differences already flagged or reviewed in an earlier pull are
        # not news
        for name in (CONFLICTS_NAME, DECISIONS_NAME):
            known |= set(_read_json(grades_dir / PULL_DIR / name, {}) or {})
    server_digests = server_digests or {}
    new = sorted(slug for slug, dg in server_digests.items()
                 if dg and base.get(slug) != dg and slug not in known)
    return {"new": len(new), "slugs": new, "basis": basis, "at": at,
            "server_graded": sum(1 for dg in server_digests.values() if dg)}


def _part_key(k: str):
    return (0, int(k)) if k.isdigit() else (1, k)


def _grade(part: dict | None) -> tuple:
    """What a part's grade IS for merging: the score and the comments.
    Stamps, the grader's name, AI drafts and derived fields don't count."""
    if not part:
        return (None, ())
    comments = tuple((c.get("anchor") or None, str(c.get("text", "")))
                     for c in (part.get("comments") or [])
                     if isinstance(c, dict))
    return (part.get("score"), comments)


def _empty(part: dict | None) -> bool:
    return _grade(part) == (None, ())


def _snap(part: dict | None) -> dict:
    """The grade alone, as saved with a review decision."""
    score, comments = _grade(part)
    return {"score": score,
            "comments": [{"anchor": a, "text": t} for a, t in comments]}


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def merge_grade_file(local: dict | None, server: dict,
                     decisions: dict | None = None) -> tuple[dict, dict]:
    """Merge one student's server grade file into the local one.

    The server never overrides a local grade on its own.  Part by part:

    * the server has nothing for it -> keep local;
    * local has nothing (no score, no comments) -> take the server's;
    * same grade on both sides -> keep local;
    * different grades, and the instructor already reviewed exactly this
      pair (``decisions[part]`` records both grades) -> keep local;
    * different grades otherwise -> keep local AND flag the part for
      review (``conflicts``), however the edit times compare.

    Returns ``(merged, report)``, report = ``{"taken": [...], "decided":
    [...], "conflicts": [...]}`` (part keys).
    """
    report: dict = {"taken": [], "decided": [], "conflicts": []}
    if local is None:
        return json.loads(json.dumps(server)), report
    decisions = decisions or {}
    lparts = local.get("parts") or {}
    sparts = server.get("parts") or {}
    merged_parts: dict = {}
    for k in sorted(set(lparts) | set(sparts), key=_part_key):
        lp, sp = lparts.get(k), sparts.get(k)
        if sp is None or _empty(sp):
            merged_parts[k] = lp if lp is not None else sp
        elif _empty(lp):
            merged_parts[k] = sp
            report["taken"].append(k)
        elif _grade(lp) == _grade(sp):
            merged_parts[k] = lp
        else:
            merged_parts[k] = lp                 # never overridden
            d = decisions.get(k) or {}
            if (d and _grade(d.get("local")) == _grade(lp)
                    and _grade(d.get("server")) == _grade(sp)):
                report["decided"].append(k)
            else:
                report["conflicts"].append(k)
    merged = dict(local)
    merged["parts"] = merged_parts
    if report["taken"]:
        stamps = [x for x in (local.get("updated"), server.get("updated"))
                  if x]
        if stamps:
            merged["updated"] = max(str(x) for x in stamps)
    return json.loads(json.dumps(merged)), report


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def _conflicts_path(grades_dir: Path) -> Path:
    return Path(grades_dir) / PULL_DIR / CONFLICTS_NAME


def _decisions_path(grades_dir: Path) -> Path:
    return Path(grades_dir) / PULL_DIR / DECISIONS_NAME


def _save_conflicts(cpath: Path, conflicts: dict) -> None:
    if conflicts:
        _write_json(cpath, conflicts)
    elif cpath.is_file():
        cpath.unlink()


def merge_grades(stage: Path, grades_dir: Path, log=lambda s: None) -> dict:
    """Merge every ``<slug>.json`` in ``stage`` (a fresh copy of the
    server's grades/) into ``grades_dir`` with merge_grade_file.  Parts
    whose local and server grades differ are listed in
    ``grades/.pull/conflicts.json`` for review (see list_conflicts)."""
    stage, grades_dir = Path(stage), Path(grades_dir)
    grades_dir.mkdir(parents=True, exist_ok=True)
    summary: dict = {"new": [], "taken": {}, "decided": {}, "conflicts": {},
                     "unchanged": 0}
    cpath = _conflicts_path(grades_dir)
    conflicts = _read_json(cpath, {})
    decisions = _read_json(_decisions_path(grades_dir), {})
    for sf in sorted(stage.glob("*.json")):
        slug = sf.stem
        try:
            server = json.loads(sf.read_text())
        except json.JSONDecodeError as e:
            log(f"{slug}: server file is not valid JSON ({e}) — skipped")
            continue
        lf = grades_dir / sf.name
        local = None
        if lf.is_file():
            try:
                local = json.loads(lf.read_text())
            except json.JSONDecodeError:
                log(f"{slug}: local file is not valid JSON — replaced by "
                    f"the server's (old copy in grades/{PRE_PULL_DIR}/)")
                _backup(lf, grades_dir)
        merged, rep = merge_grade_file(local, server, decisions.get(slug))
        conflicts.pop(slug, None)
        if rep["conflicts"]:
            sparts = server.get("parts") or {}
            conflicts[slug] = {k: {"server": sparts[k], "pulled": _now()}
                               for k in rep["conflicts"]}
            summary["conflicts"][slug] = rep["conflicts"]
            log(f"{slug}: part(s) {', '.join(rep['conflicts'])} differ "
                "from the server — local grade kept, flagged for review")
        if rep["decided"]:
            summary["decided"][slug] = rep["decided"]
        if local is None:
            summary["new"].append(slug)
            log(f"{slug}: new")
        if local is not None and merged == local:
            if not rep["conflicts"] and not rep["decided"]:
                summary["unchanged"] += 1
            continue                      # nothing to write
        if rep["taken"] and local is not None:
            summary["taken"][slug] = rep["taken"]
            log(f"{slug}: filled part(s) {', '.join(rep['taken'])} from "
                "the server (empty here)")
        _write_json(lf, merged)
    _save_conflicts(cpath, conflicts)
    return summary


def _backup(lf: Path, grades_dir: Path) -> None:
    bdir = grades_dir / PRE_PULL_DIR
    bdir.mkdir(exist_ok=True)
    shutil.copy2(lf, bdir / lf.name)


# ------------------------------------------------------- pull conflicts --
# Instructor-only: reachable from the local app, never the graders' server
# (grade_gui serves /api/remote/* only outside --grader-only), and the
# grades/.pull/ bookkeeping is never pushed.

def _side(part: dict | None) -> dict:
    part = part or {}
    return {"score": part.get("score"),
            "comments": [str(c.get("text", ""))
                         for c in (part.get("comments") or [])
                         if isinstance(c, dict)],
            "by": part.get("by"), "updated": part.get("updated")}


def list_conflicts(folder: Path) -> list[dict]:
    """The parts a pull flagged, for review: what the local file holds
    now beside the server's version.  A flag whose local grade has since
    been made equal to the server's (edited in hwGrader) clears itself."""
    from .grade import infer_n_parts, load_manifest, load_rubric
    folder = Path(folder).resolve()
    gdir = folder / "grades"
    cpath = _conflicts_path(gdir)
    conflicts = _read_json(cpath, {})
    if not conflicts:
        return []
    try:
        manifest = load_manifest(folder)
        rubric = load_rubric(folder, infer_n_parts(manifest))
        names = {u["slug"]: u.get("name") or u["slug"]
                 for u in manifest.get("units", [])}
    except (GradeError, OSError, KeyError, ValueError):
        rubric, names = [], {}
    from . import anon
    adata = anon.load(folder)
    if adata and adata.get("enabled"):
        # graders know these students only by number: show both
        for slug, n in adata.get("map", {}).items():
            names[slug] = f"#{n} · {names.get(slug, slug)}"
    out: list[dict] = []
    changed = False
    for slug in sorted(conflicts):
        local = _read_json(gdir / f"{slug}.json", {})
        lparts = local.get("parts") or {}
        for k in sorted(conflicts[slug], key=_part_key):
            sp = conflicts[slug][k]["server"]
            lp = lparts.get(k)
            if _grade(lp) == _grade(sp):          # settled in the grader
                del conflicts[slug][k]
                changed = True
                continue
            i = int(k) - 1 if k.isdigit() else -1
            rp = rubric[i] if 0 <= i < len(rubric) else None
            out.append({"slug": slug, "name": names.get(slug, slug),
                        "part": k,
                        "label": rp.label if rp else f"Part {k}",
                        "max": rp.max if rp else None,
                        "local": _side(lp), "server": _side(sp)})
        if not conflicts[slug]:
            del conflicts[slug]
            changed = True
    if changed:
        _save_conflicts(cpath, conflicts)
    return out


def resolve_conflicts(folder: Path, keep: str, slug: str | None = None,
                      part: str | None = None) -> int:
    """Settle flagged parts (all of them, one student's, or one part):
    ``keep="server"`` copies the server's grade into the local file
    (backing it up to grades/.pre-pull/ first), ``keep="local"`` leaves it.
    The pair of grades decided on is saved in grades/.pull/decisions.json,
    so a later pull doesn't ask again unless either grade changes.
    Returns how many flagged parts remain."""
    if keep not in ("local", "server"):
        raise GradeError(f"keep must be 'local' or 'server', not {keep!r}")
    folder = Path(folder).resolve()
    gdir = folder / "grades"
    cpath = _conflicts_path(gdir)
    conflicts = _read_json(cpath, {})
    dpath = _decisions_path(gdir)
    decisions = _read_json(dpath, {})
    for s in [s for s in sorted(conflicts) if slug in (None, s)]:
        ks = [k for k in conflicts[s] if part in (None, str(k))]
        if not ks:
            continue
        lf = gdir / f"{s}.json"
        local = _read_json(lf, {})
        local.setdefault("parts", {})
        for k in ks:
            sp = conflicts[s][k]["server"]
            decisions.setdefault(s, {})[k] = {
                "local": _snap(local["parts"].get(k)), "server": _snap(sp),
                "keep": keep, "at": _now()}
        if keep == "server":
            if lf.is_file():
                _backup(lf, gdir)
            for k in ks:
                local["parts"][k] = json.loads(
                    json.dumps(conflicts[s][k]["server"]))
            local["updated"] = _now()
            _write_json(lf, local)
        for k in ks:
            del conflicts[s][k]
        if not conflicts[s]:
            del conflicts[s]
    _write_json(dpath, decisions)
    _save_conflicts(cpath, conflicts)
    return sum(len(v) for v in conflicts.values())


# ------------------------------------------------------------- app state --

class _State:
    """One background job at a time + the last server scan."""

    def __init__(self):
        self.lock = threading.Lock()
        self.running: str | None = None    # "scan" | "push" | "pull"
        self.log: list[str] = []
        self.error: str | None = None
        self.assignments: list[dict] | None = None
        self.scanned_at: float | None = None

    def snapshot(self) -> dict:
        cfg = load_config()
        with self.lock:
            return {
                "configured": cfg is not None,
                "host": (cfg or {}).get("host"),
                "anonymous": bool((cfg or {}).get("anonymous", True)),
                "url": (cfg or {}).get("url"),
                "running": self.running,
                "log": list(self.log),
                "error": self.error,
                "assignments": self.assignments,
                "age": (None if self.scanned_at is None
                        else round(time.monotonic() - self.scanned_at)),
            }

    def start(self, action: str, work) -> tuple[dict, int]:
        cfg = load_config()
        if cfg is None:
            return {"ok": False, "error": "no grading server configured "
                    f"(create {CONFIG_PATH})"}, 400
        with self.lock:
            if self.running:
                return {"ok": False,
                        "error": f"{self.running} already running"}, 409
            self.running = action
            self.log = []
            self.error = None

        def logline(s: str) -> None:
            with self.lock:
                self.log.append(str(s))

        def worker():
            try:
                work(cfg, logline)
                err = None
            except (GradeError, OSError) as e:
                err = str(e)
            except Exception as e:      # never leave the job stuck
                err = f"{type(e).__name__}: {e}"
            # a push/pull changes server state: rescan while we're at it
            if err is None and action != "scan":
                try:
                    assignments = remote_list(cfg, lambda s: None)
                    with self.lock:
                        self.assignments = assignments
                        self.scanned_at = time.monotonic()
                except (GradeError, OSError):
                    pass
            with self.lock:
                self.error = err
                self.running = None

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}, 200


REMOTE = _State()


def _do_scan(cfg: dict, log) -> None:
    assignments = remote_list(cfg, log)
    with REMOTE.lock:
        REMOTE.assignments = assignments
        REMOTE.scanned_at = time.monotonic()
    log(f"found {len(assignments)} assignment(s) on {cfg['host']}")


def api_get(path: str, q: dict | None = None):
    if path == "/api/remote":
        return REMOTE.snapshot(), 200
    if path == "/api/remote/conflicts":
        folder = Path(str(((q or {}).get("path") or [""])[0]))
        if not (folder / MANIFEST_NAME).is_file():
            return {"ok": False,
                    "error": f"{folder} is not a grading folder"}, 400
        name = server_name(folder)
        with REMOTE.lock:
            entry = next((a for a in (REMOTE.assignments or [])
                          if a.get("name") == name), None)
        fresh = (pull_status(folder, server_digests_local(
                     folder, entry.get("digests")))
                 if entry and "digests" in entry else None)
        from . import anon
        return {"ok": True, "conflicts": list_conflicts(folder),
                "fresh": fresh, "anonymous": anon.enabled(folder)}, 200
    if path == "/api/remote/key":
        from . import anon
        folder = Path(str(((q or {}).get("path") or [""])[0]))
        if not (folder / MANIFEST_NAME).is_file():
            return {"ok": False,
                    "error": f"{folder} is not a grading folder"}, 400
        return {"ok": True, **anon.key_rows(folder)}, 200
    return None


def api_post(path: str, data: dict):
    if path == "/api/remote/scan":
        return REMOTE.start("scan", _do_scan)
    if path == "/api/remote/push":
        folder = Path(str(data.get("path", "")))
        wanted = data.get("anonymous")
        wanted = None if wanted is None else bool(wanted)
        return REMOTE.start(
            "push", lambda cfg, log: push(folder, cfg, log, wanted))
    if path == "/api/remote/resolve":
        folder = Path(str(data.get("path", "")))
        if not (folder / MANIFEST_NAME).is_file():
            return {"ok": False,
                    "error": f"{folder} is not a grading folder"}, 400
        with REMOTE.lock:
            if REMOTE.running == "pull":
                return {"ok": False, "error": "a pull is running — "
                        "try again when it finishes"}, 409
        try:
            left = resolve_conflicts(
                folder, str(data.get("keep", "")),
                data.get("slug") or None,
                None if data.get("part") in (None, "") else str(data["part"]))
        except GradeError as e:
            return {"ok": False, "error": str(e)}, 400
        return {"ok": True, "remaining": left}, 200
    if path == "/api/remote/pull":
        folder = Path(str(data.get("path", "")))
        return REMOTE.start(
            "pull", lambda cfg, log: pull(folder, cfg, log))
    return None
