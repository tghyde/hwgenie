"""Check-your-understanding questions the reader answers on the page.

course.yml:

    extensions: checkpoint

In the document:

    \\begin{checkpoint}
      Is $[0,1]$ open in $\\RR$?
      \\begin{choices}
        \\choice Yes.
        \\correct No.
        \\choice It depends on the day.
      \\end{choices}
      \\begin{explanation}
        Every ball around $0$ contains negative numbers.
      \\end{explanation}
    \\end{checkpoint}

``\\correct`` begins the right answer and ``\\choice`` each of the others.
On the page the reader picks one and presses Check: the choice is marked
right or wrong, the right one is shown, and the explanation appears.  The
PDF prints the question as a card with lettered choices and the
explanation under them.  A page without JavaScript shows the explanation
from the start.
"""

from __future__ import annotations

from pylatexenc.latexwalker import LatexEnvironmentNode, LatexMacroNode

from .extensions import Extension
from .htmlgen import Flow

TITLE = "Check your understanding"


def _choices(conv, node):
    """[(is the right answer, html)] for the items of a choices environment."""
    items = []
    for c in node.nodelist or []:
        if c is None:
            continue
        if isinstance(c, LatexMacroNode) and c.macroname in ("choice", "correct"):
            items.append((c.macroname == "correct", []))
        elif items:
            items[-1][1].append(c)
    out = []
    for right, nodes in items:
        flow = Flow()
        conv.walk(nodes, flow)
        html = flow.result()
        # A one-paragraph choice sits in its row without the paragraph.
        if html.startswith("<p>") and html.endswith("</p>") and html.count("<p") == 1:
            html = html[3:-4]
        out.append((right, html))
    return out


def _checkpoint(conv, node, flow):
    stem, choices, explain = [], None, None
    for c in node.nodelist or []:
        if c is None:
            continue
        name = c.environmentname if isinstance(c, LatexEnvironmentNode) else ""
        if name == "choices" and choices is None:
            choices = c
        elif name == "explanation" and explain is None:
            explain = c
        else:
            stem.append(c)
    stem_flow = Flow()
    conv.walk(stem, stem_flow)
    items = _choices(conv, choices) if choices is not None else []
    if not conv.collecting:
        if len(items) < 2:
            conv.warnings.append("checkpoint: fewer than two choices.")
        elif sum(1 for right, _ in items if right) != 1:
            conv.warnings.append(
                "checkpoint: exactly one choice should be \\correct.")
    group = f"hwc-{node.pos}"
    rows = []
    for k, (right, html) in enumerate(items):
        mark = " data-right" if right else ""
        rows.append(
            f'<li><label><input type="radio" name="{group}"{mark}>'
            f'<span class="hw-choice-letter">({chr(97 + k)})</span>'
            f'<span class="hw-choice-text">{html}</span></label></li>')
    parts = [f'<div class="thmblock hw-check" data-hw-needs="hwCheck">',
             f'<p class="thm-head">{TITLE}</p>',
             stem_flow.result()]
    if rows:
        parts.append('<ol class="hw-choices">\n' + "\n".join(rows) + "\n</ol>")
        parts.append(
            '<p class="hw-check-actions">'
            '<button type="button" class="hw-check-submit" hidden disabled>Check</button>'
            '<span class="hw-check-result" role="status"></span></p>')
    if explain is not None:
        inner = Flow()
        conv.walk(explain.nodelist or [], inner)
        parts.append('<div class="hw-check-explain">'
                     '<p class="hw-check-explain-head">Explanation</p>\n'
                     f"{inner.result()}\n</div>")
    parts.append("</div>")
    flow.block("\n".join(p for p in parts if p))


CSS = """<style>
.hw-choices { list-style: none; padding: 0; margin: .7rem 0 .8rem; }
.hw-choices li { margin: 0 0 .4rem; }
.hw-choices label {
  display: flex; align-items: baseline; gap: .55rem;
  padding: .45rem .7rem; border: 1px solid var(--border); border-radius: 6px;
  background: var(--bg); cursor: pointer;
}
.hw-choices label:hover { border-color: var(--accent); }
.hw-choices input { margin: 0; accent-color: var(--accent); flex: none; position: relative; top: .1em; }
.hw-choices label:has(input:checked) { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
.hw-choice-letter { color: var(--muted); flex: none; }
.hw-choice-text { flex: 1; min-width: 0; }
.hw-choice-text > p { margin: 0; }
.hw-choices li.is-right label { border-color: var(--sol-accent); box-shadow: 0 0 0 1px var(--sol-accent); background: var(--sol-bg); }
.hw-choices li.is-wrong label { border-color: var(--alert); box-shadow: 0 0 0 1px var(--alert); }
.hw-choices li.is-right label::after { content: "\\2713"; color: var(--sol-accent); font-weight: 700; }
.hw-choices li.is-wrong label::after { content: "\\2717"; color: var(--alert); font-weight: 700; }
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
  function parts(box) {
    return {
      items: Array.prototype.slice.call(box.querySelectorAll(".hw-choices li")),
      button: box.querySelector(".hw-check-submit"),
      result: box.querySelector(".hw-check-result"),
      explain: box.querySelector(".hw-check-explain")
    };
  }
  function clear(p) {
    p.items.forEach(function (li) { li.classList.remove("is-right", "is-wrong"); });
    if (p.result) { p.result.textContent = ""; p.result.className = "hw-check-result"; }
  }
  function scan() {
    var all = document.querySelectorAll(".hw-check:not(.is-ready)");
    for (var i = 0; i < all.length; i++) {
      var p = parts(all[i]);
      if (!p.button) continue;
      all[i].classList.add("is-ready");
      p.button.hidden = false;
      p.button.disabled = !all[i].querySelector(".hw-choices input:checked");
    }
  }
  document.addEventListener("change", function (ev) {
    var box = ev.target.closest && ev.target.closest(".hw-check.is-ready");
    if (!box || !ev.target.matches(".hw-choices input")) return;
    var p = parts(box);
    // A new pick is a new attempt: the marks go, the explanation stays.
    clear(p);
    p.button.disabled = false;
  });
  document.addEventListener("click", function (ev) {
    var button = ev.target.closest && ev.target.closest(".hw-check-submit");
    var box = button && button.closest(".hw-check.is-ready");
    if (!box) return;
    var p = parts(box), picked = null;
    p.items.forEach(function (li) { if (li.querySelector("input").checked) picked = li; });
    if (!picked) return;
    clear(p);
    var right = picked.querySelector("input").hasAttribute("data-right");
    picked.classList.add(right ? "is-right" : "is-wrong");
    p.items.forEach(function (li) {
      if (li.querySelector("input").hasAttribute("data-right")) li.classList.add("is-right");
    });
    p.result.textContent = right ? "Correct." : "Not quite.";
    p.result.classList.add(right ? "is-right" : "is-wrong");
    p.button.disabled = true;
    if (p.explain) p.explain.classList.add("is-shown");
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
