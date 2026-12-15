"""The renderer's public face (hwgenie.render) and its extension hook."""

import subprocess
import sys
from pathlib import Path

from hwgenie import extensions as rext
from hwgenie.metadata import Metadata
from hwgenie.render import (BuildResult, Extension, Flow, HtmlConverter,
                            build_html, esc, register)


def convert(body: str, exts=(), **kw):
    conv = HtmlConverter("\\begin{document}\n" + body + "\n\\end{document}",
                         extensions=exts, **kw)
    return conv, conv.convert()


def _reveal(conv, node, flow):
    inner = Flow()
    conv.walk(node.nodelist, inner)
    flow.block(f'<details class="reveal">{inner.result()}</details>')


def _slider(conv, nodes, i, flow):
    args, j = conv.macro_args(nodes, i, 1)
    name = conv.raw(args[0])[1:-1] if args else ""
    flow.inline(f'<input type="range" data-name="{esc(name)}">')
    return j


WIDGETS = Extension(
    name="widgets",
    envs={"reveal": _reveal},
    macros={"slider": _slider},
    head="<style>.reveal{margin:1em 0}</style>",
    body_end="<script>/* widgets */</script>",
)


def test_extension_environment_and_macro():
    conv, html = convert(
        "\\begin{reveal}\nHidden $x$ and \\textbf{bold}.\n\\end{reveal}\n\n"
        "Drag \\slider{t} now.", [WIDGETS])
    assert '<details class="reveal"><p>Hidden $x$ and <strong>bold</strong>.</p>' in html
    assert 'Drag <input type="range" data-name="t"> now.' in html
    assert conv.used_extensions == ["widgets"]
    assert not conv.warnings


def test_without_the_extension_nothing_changes():
    conv, html = convert("\\begin{reveal}\nHidden.\n\\end{reveal}")
    assert "reveal" not in html and "Hidden." in html
    assert any("Unknown environment {reveal}" in w for w in conv.warnings)
    assert conv.used_extensions == []


def test_extension_takes_precedence_and_can_decline():
    def shout(conv, nodes, i, flow):
        args, j = conv.macro_args(nodes, i, 1)
        if "plain" in conv.raw(args[0]):
            return NotImplemented
        flow.inline("<b>!" + conv.convert_inline(args[0].nodelist) + "</b>")
        return j

    ext = Extension(name="shout", macros={"textbf": shout})
    conv, html = convert("\\textbf{loud} and \\textbf{plain}", [ext])
    assert "<b>!loud</b>" in html
    assert "<strong>plain</strong>" in html
    assert conv.used_extensions == ["shout"]


def test_extension_reaches_fragments():
    # A footnote inside display math is converted as a separate fragment.
    conv, html = convert("\\[ x \\footnote{See \\slider{u}.} \\]", [WIDGETS])
    assert 'data-name="u"' in html
    assert conv.used_extensions == ["widgets"]


def test_first_listed_extension_keeps_a_contested_name():
    a = Extension(name="a", macros={"m": lambda c, n, i, f: f.inline("A")})
    b = Extension(name="b", macros={"m": lambda c, n, i, f: f.inline("B")})
    _c, html = convert("\\m", [a, b])
    assert "A" in html and "B" not in html


def test_resolve_names_modules_and_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(rext, "_REGISTRY", {})
    register(WIDGETS)
    (tmp_path / "coursewidgets.py").write_text(
        "from hwgenie.render import Extension\n"
        "extension = Extension(name='cw')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    got = rext.resolve([WIDGETS, "widgets", "coursewidgets"])
    assert [e.name for e in got] == ["widgets", "cw"]
    try:
        rext.resolve(["no_such_extension_anywhere"])
    except rext.ExtensionError as e:
        assert "no_such_extension_anywhere" in str(e)
    else:
        raise AssertionError("an unknown name must not resolve")


def _page(tmp_path, body, **kw):
    meta = Metadata(number="4", course="Math 999", semester="Fall 2026",
                    doc_type="lesson", title="Widgets")
    result = BuildResult(meta=meta, out_dir=tmp_path)
    out = tmp_path / "page.html"
    build_html("\\begin{document}\n" + body + "\n\\end{document}", meta,
               False, out, tmp_path, result, **kw)
    return out.read_text(encoding="utf-8"), result


def test_page_carries_assets_only_when_used(tmp_path):
    used, _r = _page(tmp_path, "\\begin{reveal}\nA.\n\\end{reveal}",
                     extensions=[WIDGETS])
    assert ".reveal{margin:1em 0}" in used
    assert used.index("/* widgets */") < used.index("</body>")
    unused, _r = _page(tmp_path, "Plain text.", extensions=[WIDGETS])
    assert ".reveal{margin" not in unused and "/* widgets */" not in unused


def test_always_extension_adds_assets_regardless(tmp_path):
    ext = Extension(name="skin", head="<style>.skin{}</style>", always=True)
    page, _r = _page(tmp_path, "Plain text.", extensions=[ext])
    assert ".skin{}" in page


def test_course_yml_turns_extensions_on(tmp_path, monkeypatch):
    monkeypatch.setattr(rext, "_REGISTRY", {})
    register(WIDGETS)
    (tmp_path / "course.yml").write_text(
        "course: Math 999\nextensions: widgets, not_a_real_one\n",
        encoding="utf-8")
    page, result = _page(tmp_path, "\\begin{reveal}\nA.\n\\end{reveal}")
    assert '<details class="reveal">' in page
    assert any("not_a_real_one" in w for w in result.warnings)


def test_converter_subclass_is_used(tmp_path):
    class Loud(HtmlConverter):
        def convert(self):
            return super().convert().upper()

    page, _r = _page(tmp_path, "quiet words", converter=Loud)
    assert "QUIET WORDS" in page


def test_renderer_does_not_load_the_course_application():
    code = (
        "import sys, hwgenie.render\n"
        "app = ['grade_gui', 'grade', 'site', 'feedback', 'collect', 'late',\n"
        "       'remote_grading', 'course_admin', 'problem_sets', 'rubric',\n"
        "       'new_course', 'new_course_gui', 'cli']\n"
        "print(','.join(m for m in app if 'hwgenie.' + m in sys.modules))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, check=True,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == ""


# ------------------------------------------------- the interactive extension

INTERACTIVE = (
    "\\begin{interactive}{slide}\n"
    "\\begin{figure}[H]\n"
    "\\caption{Here \\iwhen*{left}{$a$ first}\\iwhen{right}{$b$ second}.}\n"
    "\\end{figure}\n"
    "\\end{interactive}\n")


def _interactive_conv(tmp_path, body=INTERACTIVE, script="fig.state('right'); // </b>"):
    (tmp_path / "course.yml").write_text("course: X\n", encoding="utf-8")
    src = tmp_path / "source" / "lessons"
    src.mkdir(parents=True)
    if script is not None:
        (tmp_path / "interactives").mkdir()
        (tmp_path / "interactives" / "slide.js").write_text(script, encoding="utf-8")
    conv = HtmlConverter("\\begin{document}\n" + body + "\\end{document}",
                         extensions=rext.resolve(["interactive"]))
    conv.source_dir = src
    return conv, conv.convert()


def test_interactive_wraps_the_figure_with_its_script(tmp_path):
    conv, html = _interactive_conv(tmp_path)
    assert ('<div class="hw-interactive" data-hw-needs="hwInteractive" '
            'data-interactive="slide">') in html
    assert '<figure class="fig"' in html
    # The script is found at the course root and cannot close its element.
    assert "fig.state('right'); // <\\/b></script>" in html
    assert '<span class="hw-when" data-when="left">$a$ first</span>' in html
    assert '<span class="hw-when" data-when="right" hidden>$b$ second</span>' in html
    assert conv.used_extensions == ["interactive"] and not conv.warnings


def test_interactive_without_its_script_stays_static(tmp_path):
    conv, html = _interactive_conv(tmp_path, script=None)
    assert "hw-interactive" not in html and '<figure class="fig"' in html
    assert any("no interactives/slide.js" in w for w in conv.warnings)


# -------------------------------------------------- the checkpoint extension

CHECKPOINT = (
    "\\begin{checkpoint}\n"
    "Is $[0,1]$ open?\n"
    "\\begin{choices}\n"
    "\\choice Yes, \\textbf{always}.\n"
    "\\correct No.\n"
    "\\end{choices}\n"
    "\\begin{explanation}\nBalls around $0$.\n\\end{explanation}\n"
    "\\end{checkpoint}\n")


def test_checkpoint_question_choices_and_explanation():
    conv, html = convert(CHECKPOINT, rext.resolve(["checkpoint"]))
    assert '<div class="thmblock hw-check" data-hw-needs="hwCheck">' in html
    assert '<p class="thm-head">Gut Check</p>' in html
    assert "<p>Is $[0,1]$ open?</p>" in html
    assert html.count('class="hw-choice"') == 2 and html.count("data-right") == 1
    assert ('<span class="hw-choice-letter">(a)</span>'
            '<span class="hw-choice-text">Yes, <strong>always</strong>.</span>') in html
    assert ('data-right><span class="hw-choice-letter">(b)</span>'
            '<span class="hw-choice-text">No.</span>') in html
    assert html.index("hw-check-explain") < html.index("Balls around")
    assert conv.used_extensions == ["checkpoint"] and not conv.warnings


def test_checkpoint_yes_no_questions():
    conv, html = convert(
        "\\begin{checkpoint}\n"
        "\\yesno{yes}{Is $a$ open?}\n"
        "\\yesno{no}{Is $b$ open?}\n"
        "\\begin{explanation}\nWhy.\n\\end{explanation}\n"
        "\\end{checkpoint}\n", rext.resolve(["checkpoint"]))
    assert html.count('class="hw-q hw-q-yesno"') == 2
    assert "hw-choice-letter" not in html
    first, second = html.split('class="hw-q hw-q-yesno"')[1:]
    assert "Is $a$ open?" in first and "Is $b$ open?" in second
    yes = 'data-right><span class="hw-choice-text">Yes</span>'
    no = 'data-right><span class="hw-choice-text">No</span>'
    assert yes in first and no not in first
    assert no in second and yes not in second
    assert html.count("hw-check-submit") == 1 and not conv.warnings


def test_checkpoint_warns_without_one_right_answer():
    conv, _ = convert(CHECKPOINT.replace("\\correct", "\\choice"),
                      rext.resolve(["checkpoint"]))
    assert any("exactly one choice" in w for w in conv.warnings)
