"""Gut checks: quick questions the reader answers on the page.

course.yml:

    extensions: checkpoint

In the document:

    \\begin{checkpoint}
      \\yesno{yes}{Is $[0,1]$ open in $\\RR$ with the discrete metric?}
      \\yesno{no}{Is it open with the usual metric?}
      \\begin{explanation}
        Every ball around $0$ contains negative numbers.
      \\end{explanation}
    \\end{checkpoint}

    \\begin{checkpoint}
      Which of these is a metric on $\\RR$?
      \\begin{choices}
        \\choice $d(x,y) = x-y$
        \\correct $d(x,y) = |x-y|$
      \\end{choices}
      \\begin{explanation} ... \\end{explanation}
    \\end{checkpoint}

A card holds one or more questions.  ``\\yesno{yes}{question}`` (or
``{no}``) is a question with a Yes and a No button.  A ``choices``
environment is a multiple-choice question, lettered (a), (b), ...:
``\\correct`` begins the right answer and ``\\choice`` each of the others;
the text before it is its question.

On the page each answer is a button that stays highlighted when clicked.
Once every question has an answer the reader presses Check: each pick is
marked right or wrong, the right ones are shown, and the explanation
appears.  The PDF prints the card with the questions, "Yes / No" or the
lettered choices, and the explanation under them.  A page without
JavaScript shows the explanation from the start.
"""

from __future__ import annotations

from pylatexenc.latexwalker import LatexEnvironmentNode, LatexMacroNode

from .extensions import Extension
from .htmlgen import Flow

TITLE = "Gut Check"


def _html(conv, nodes) -> str:
    flow = Flow()
    conv.walk(nodes, flow)
    html = flow.result()
    # One paragraph sits in its button or row without the paragraph.
    if html.startswith("<p>") and html.endswith("</p>") and html.count("<p") == 1:
        html = html[3:-4]
    return html


def _button(html: str, right: bool, letter: str = "") -> str:
    mark = " data-right" if right else ""
    tag = f'<span class="hw-choice-letter">({letter})</span>' if letter else ""
    return (f'<button type="button" class="hw-choice" aria-pressed="false"{mark}>'
            f'{tag}<span class="hw-choice-text">{html}</span></button>')


def _choices(conv, node) -> str:
    """A multiple-choice question's lettered buttons."""
    items = []
    for c in node.nodelist or []:
        if c is None:
            continue
        if isinstance(c, LatexMacroNode) and c.macroname in ("choice", "correct"):
            items.append((c.macroname == "correct", []))
        elif items:
            items[-1][1].append(c)
    if not conv.collecting:
        if len(items) < 2:
            conv.warnings.append("checkpoint: fewer than two choices.")
        elif sum(1 for right, _ in items if right) != 1:
            conv.warnings.append(
                "checkpoint: exactly one choice should be \\correct.")
    rows = [_button(_html(conv, nodes), right, chr(97 + k))
            for k, (right, nodes) in enumerate(items)]
    return ('<div class="hw-q hw-q-choices" role="group">\n'
            + "\n".join(rows) + "\n</div>")


def _yesno(conv, answer: str, question_nodes) -> str:
    answer = answer.strip().lower()
    if answer not in ("yes", "no") and not conv.collecting:
        conv.warnings.append(
            f"checkpoint: \\yesno{{{answer}}} should be yes or no.")
    return ('<div class="hw-q hw-q-yesno" role="group">'
            f'<div class="hw-q-text">{_html(conv, question_nodes)}</div>'
            '<div class="hw-q-buttons">'
            + _button("Yes", answer == "yes") + _button("No", answer == "no")
            + "</div></div>")


def _checkpoint(conv, node, flow):
    kids = [c for c in (node.nodelist or []) if c is not None]
    parts = ['<div class="thmblock hw-check" data-hw-needs="hwCheck">',
             f'<p class="thm-head">{TITLE}</p>']
    text, explain, questions = [], None, 0

    def flush():
        if text:
            inner = Flow()
            conv.walk(text, inner)
            parts.append(inner.result())
            del text[:]

    i = 0
    while i < len(kids):
        c = kids[i]
        name = c.environmentname if isinstance(c, LatexEnvironmentNode) else ""
        if isinstance(c, LatexMacroNode) and c.macroname == "yesno":
            args, j = conv.macro_args(kids, i, 2)
            if len(args) == 2:
                flush()
                parts.append(_yesno(conv, conv.raw(args[0])[1:-1],
                                    args[1].nodelist))
                questions += 1
                i = j
                continue
        if name == "choices":
            flush()
            parts.append(_choices(conv, c))
            questions += 1
        elif name == "explanation" and explain is None:
            explain = c
        else:
            text.append(c)
        i += 1
    flush()
    if questions:
        parts.append(
            '<p class="hw-check-actions">'
            '<button type="button" class="hw-check-submit" hidden disabled>Check</button>'
            '<span class="hw-check-result" role="status"></span></p>')
    elif not conv.collecting:
        conv.warnings.append("checkpoint: no \\yesno question and no choices.")
    if explain is not None:
        inner = Flow()
        conv.walk(explain.nodelist or [], inner)
        parts.append('<div class="hw-check-explain">'
                     '<p class="hw-check-explain-head">Explanation</p>\n'
                     f"{inner.result()}\n</div>")
    parts.append("</div>")
    flow.block("\n".join(p for p in parts if p))


CSS = """<style>
.hw-q { margin: .7rem 0 .8rem; }
.hw-choice {
  font: inherit; color: inherit; text-align: left; cursor: pointer;
  padding: .45rem .8rem; border: 1px solid var(--border); border-radius: 6px;
  background: var(--bg);
}
.hw-choice:hover { border-color: var(--accent); }
.hw-choice[aria-pressed="true"] {
  border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent);
  background: var(--hover-bg);
}
.hw-q-choices .hw-choice {
  display: flex; align-items: baseline; gap: .55rem; width: 100%; margin: 0 0 .4rem;
}
.hw-choice-letter { color: var(--muted); flex: none; }
.hw-choice-text { flex: 1; min-width: 0; }
.hw-choice-text > p { margin: 0; }
.hw-q-yesno { display: flex; align-items: center; gap: .6rem 1rem; flex-wrap: wrap; }
.hw-q-text { flex: 1 1 16rem; min-width: 0; }
.hw-q-text > p { margin: 0; }
.hw-q-buttons { display: flex; gap: .45rem; flex: none; }
.hw-q-yesno .hw-choice { min-width: 4.2rem; text-align: center; }
.hw-q-yesno .hw-choice-text { flex: none; }
.hw-choice.is-right, .hw-choice.is-right[aria-pressed="true"] {
  border-color: var(--sol-accent); box-shadow: 0 0 0 1px var(--sol-accent); background: var(--sol-bg);
}
.hw-choice.is-wrong, .hw-choice.is-wrong[aria-pressed="true"] {
  border-color: var(--alert); box-shadow: 0 0 0 1px var(--alert); background: var(--bg);
}
.hw-choice.is-right::after { content: " \\2713"; color: var(--sol-accent); font-weight: 700; }
.hw-choice.is-wrong::after { content: " \\2717"; color: var(--alert); font-weight: 700; }
.hw-check-actions { display: flex; align-items: center; gap: .9rem; margin: 0 0 .2rem; }
.hw-check-submit {
  font: 600 .9rem system-ui, -apple-system, "Segoe UI", sans-serif;
  padding: .4rem 1.1rem; border-radius: 6px; cursor: pointer;
  border: 1px solid var(--accent); background: var(--accent); color: var(--bg);
}
.hw-check-submit:disabled { opacity: .45; cursor: default; }
.hw-check-result { font: 600 .9rem system-ui, -apple-system, "Segoe UI", sans-serif; }
.hw-check-result.is-right { color: var(--sol-accent); }
.hw-check-result.is-wrong { color: var(--alert); }
.hw-check-explain { margin-top: .9rem; padding-top: .8rem; border-top: 1px solid var(--border); }
.hw-check-explain > :last-child { margin-bottom: 0; }
.hw-check-explain-head {
  font: 700 .8rem system-ui, -apple-system, "Segoe UI", sans-serif;
  letter-spacing: .06em; text-transform: uppercase; color: var(--muted); margin: 0 0 .4rem;
}
.hw-check.is-ready .hw-check-explain:not(.is-shown) { display: none; }
@media print {
  .hw-check-actions { display: none; }
}
</style>"""

JS = r"""<script>
(function () {
  function all(root, sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); }
  function picked(q) { return q.querySelector('.hw-choice[aria-pressed="true"]'); }
  function clear(box) {
    all(box, ".hw-choice").forEach(function (b) { b.classList.remove("is-right", "is-wrong"); });
    var result = box.querySelector(".hw-check-result");
    if (result) { result.textContent = ""; result.className = "hw-check-result"; }
  }
  function answered(box) {
    return all(box, ".hw-q").every(function (q) { return !!picked(q); });
  }
  function scan() {
    all(document, ".hw-check:not(.is-ready)").forEach(function (box) {
      var button = box.querySelector(".hw-check-submit");
      if (!button) return;
      box.classList.add("is-ready");
      button.hidden = false;
      button.disabled = !answered(box);
    });
  }
  function check(box) {
    clear(box);
    var ok = true;
    all(box, ".hw-q").forEach(function (q) {
      var mine = picked(q);
      var right = mine.hasAttribute("data-right");
      if (!right) { ok = false; mine.classList.add("is-wrong"); }
      all(q, ".hw-choice[data-right]").forEach(function (b) { b.classList.add("is-right"); });
    });
    var result = box.querySelector(".hw-check-result");
    result.textContent = ok ? "Correct." : "Not quite.";
    result.classList.add(ok ? "is-right" : "is-wrong");
    box.querySelector(".hw-check-submit").disabled = true;
    var explain = box.querySelector(".hw-check-explain");
    if (explain) explain.classList.add("is-shown");
  }
  document.addEventListener("click", function (ev) {
    if (!ev.target.closest) return;
    var box = ev.target.closest(".hw-check.is-ready");
    if (!box) return;
    var choice = ev.target.closest(".hw-choice");
    if (choice) {
      // A new pick is a new attempt: the marks go, the explanation stays.
      clear(box);
      all(choice.closest(".hw-q"), ".hw-choice").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === choice));
      });
      box.querySelector(".hw-check-submit").disabled = !answered(box);
    } else if (ev.target.closest(".hw-check-submit") && answered(box)) {
      check(box);
    }
  });
  window.hwCheck = {scan: scan};
  function ready() {
    scan();
    new MutationObserver(scan).observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
})();
</script>"""

extension = Extension(
    name="checkpoint",
    envs={"checkpoint": _checkpoint},
    head=CSS,
    body_end=JS,
)
