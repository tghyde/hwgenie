"""Interactive figures: a figure the reader can drag, with the static
figure it replaces kept for the PDF, for print and for a page without
JavaScript.

course.yml:

    extensions: interactive

In the document, wrap the figure and name a script:

    \\begin{interactive}{open-interval}
      \\begin{figure}[H]
        \\centering
        \\begin{tikzpicture} ... \\end{tikzpicture}
        \\caption{Here \\iwhen*{left}{$x<1-x$}\\iwhen{right}{$x>1-x$}.}
      \\end{figure}
    \\end{interactive}

The PDF typesets the contents as they are.  On the page the script
``interactives/open-interval.js`` draws in place of the picture (the first
TikZ diagram or image inside); the caption and everything else stay.  The
script is looked for in an ``interactives`` folder beside the document and
then in each folder above it, up to the course root.  When it is missing
the page keeps the static figure and the build warns.

``\\iwhen{state}{text}`` is text shown only while the figure is in that
state; ``\\iwhen*`` marks the state the figure starts in, which is also
what the PDF prints.  The script moves between states with ``fig.state``.

The script
----------
A script is the body of a function of one argument, ``fig``:

    fig.root               the element around the figure
    fig.state(name)        show the \\iwhen text of this state
    fig.hint(text)         a line under the picture until the first drag
    fig.stage(w, h)        start a drawing w by h units; returns a stage

    stage.svg                      the <svg> element
    stage.add(tag, attrs, parent)  a new SVG element (parent: default svg)
    stage.set(el, attrs)           set attributes
    stage.label(tex, size)         a KaTeX label; .at(x, y) centres it
                                   there, .tex(s) changes it, .show(bool)
    stage.drag(el, move, opts)     call move(x, y), in drawing units, while
                                   the pointer drags from `el`.  opts.keys
                                   is called as keys(dx, dy) for arrow keys
                                   when `el` has focus; opts.label names
                                   `el` for a screen reader.

Colours: ``currentColor`` is the text colour and ``var(--accent)`` the
accent, in both light and dark mode.  A script that throws leaves the
static figure in place.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from pylatexenc.latexwalker import LatexGroupNode

from .courseconfig import find_course_config
from .extensions import Extension
from .htmlgen import Flow, esc

FOLDER = "interactives"
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


def find_script(name: str, source_dir: Optional[Path]) -> Optional[Path]:
    """interactives/<name>.js beside the document or in a folder above it,
    no higher than the course root."""
    if source_dir is None:
        return None
    start = Path(source_dir).resolve()
    cfg = find_course_config(start)
    top = cfg.parent.resolve() if cfg else start
    d = start
    while True:
        p = d / FOLDER / f"{name}.js"
        if p.is_file():
            return p
        if d == top or d.parent == d:
            return None
        d = d.parent


def _interactive(conv, node, flow):
    kids = [c for c in (node.nodelist or []) if c is not None]
    k = 0
    while k < len(kids) and not isinstance(kids[k], LatexGroupNode) \
            and not conv.raw(kids[k]).strip():
        k += 1
    name = ""
    if k < len(kids) and isinstance(kids[k], LatexGroupNode):
        m = _NAME_RE.search(conv.raw(kids[k]))
        name = m.group(0) if m else ""
        kids = kids[k + 1:]
    inner = Flow()
    conv.walk(kids, inner)
    static = inner.result()

    script = find_script(name, getattr(conv, "source_dir", None)) if name else None
    if script is None:
        if not conv.collecting:
            conv.warnings.append(
                f"interactive '{name}': no {FOLDER}/{name}.js found; "
                "the static figure is shown." if name else
                "interactive without a name; the static figure is shown.")
        flow.block(static)
        return
    code = script.read_text(encoding="utf-8").replace("</", "<\\/")
    flow.block(
        f'<div class="hw-interactive" data-hw-needs="hwInteractive" '
        f'data-interactive="{esc(name)}">\n'
        f"{static}\n"
        f'<script type="text/plain" class="hw-interactive-src">{code}</script>\n'
        "</div>")


def _iwhen(conv, nodes, i, flow):
    starred, args, j = conv.starred_macro_args(nodes, i, 2)
    if len(args) < 2:
        return NotImplemented
    m = _NAME_RE.search(conv.raw(args[0]))
    state = m.group(0) if m else ""
    hidden = "" if starred else " hidden"
    flow.inline(f'<span class="hw-when" data-when="{esc(state)}"{hidden}>'
                f"{conv.convert_inline(args[1].nodelist)}</span>")
    return j


CSS = """<style>
.hw-interactive.is-live .hw-static { display: none; }
.hw-stage {
  position: relative; container-type: inline-size;
  margin: 1.4rem auto; color: var(--fg);
  touch-action: pan-y; user-select: none; -webkit-user-select: none;
}
.hw-stage svg { display: block; width: 100%; height: auto; overflow: visible; }
.hw-stage .hw-label {
  position: absolute; transform: translate(-50%, -50%);
  white-space: nowrap; pointer-events: none; line-height: 1;
}
.hw-stage [data-drag] { cursor: grab; outline: none; }
.hw-stage.is-dragging, .hw-stage.is-dragging [data-drag] { cursor: grabbing; }
.hw-stage [data-drag]:focus-visible { stroke: var(--accent); stroke-width: 2; }
.hw-hint {
  text-align: center; font-size: .85rem; color: var(--muted);
  margin: -.8rem 0 .6rem; transition: opacity .4s;
}
.hw-hint.is-done { opacity: 0; }
@media print {
  .hw-interactive.is-live .hw-static { display: block; }
  .hw-stage, .hw-hint { display: none; }
  .hw-interactive.is-live .hw-when:not([data-first]) { display: none !important; }
  .hw-interactive.is-live .hw-when[data-first] { display: inline !important; }
}
</style>"""

JS = r"""<script>
(function () {
  var NS = "http://www.w3.org/2000/svg";
  function set(el, attrs) {
    for (var k in attrs || {}) el.setAttribute(k, attrs[k]);
    return el;
  }
  function tex(el, s) {
    if (window.katex) {
      try {
        window.katex.render(s, el, {macros: window.katexMacros || {}, throwOnError: false});
        return;
      } catch (e) {}
    }
    el.textContent = s;
  }
  function Stage(fig, w, h) {
    var box = document.createElement("div");
    box.className = "hw-stage";
    box.style.maxWidth = w + "px";
    var svg = set(document.createElementNS(NS, "svg"), {viewBox: "0 0 " + w + " " + h});
    box.appendChild(svg);
    var stage = {
      el: box, svg: svg, set: set,
      add: function (tag, attrs, parent) {
        return (parent || svg).appendChild(set(document.createElementNS(NS, tag), attrs));
      },
      label: function (s, size) {
        var el = document.createElement("span");
        el.className = "hw-label";
        el.style.fontSize = ((size || 18) / w * 100) + "cqw";
        box.appendChild(el);
        var now = null;
        var label = {
          el: el,
          tex: function (t) { if (t !== now) { now = t; tex(el, t); } return label; },
          at: function (x, y) {
            el.style.left = (x / w * 100) + "%";
            el.style.top = (y / h * 100) + "%";
            return label;
          },
          show: function (on) { el.style.display = on === false ? "none" : ""; return label; }
        };
        return label.tex(s);
      },
      point: function (ev) {
        var r = svg.getBoundingClientRect();
        return [(ev.clientX - r.left) / r.width * w, (ev.clientY - r.top) / r.height * h];
      },
      drag: function (el, move, opts) {
        opts = opts || {};
        el.setAttribute("data-drag", "");
        var active = null;
        function go(ev) { var p = stage.point(ev); move(p[0], p[1]); }
        el.addEventListener("pointerdown", function (ev) {
          if (ev.button) return;
          active = ev.pointerId;
          try { el.setPointerCapture(active); } catch (e) {}
          box.classList.add("is-dragging");
          fig.touched();
          go(ev);
          ev.preventDefault();
        });
        el.addEventListener("pointermove", function (ev) {
          if (ev.pointerId === active) go(ev);
        });
        function end(ev) {
          if (ev.pointerId !== active) return;
          active = null;
          box.classList.remove("is-dragging");
        }
        el.addEventListener("pointerup", end);
        el.addEventListener("pointercancel", end);
        if (opts.keys) {
          set(el, {tabindex: "0", role: "slider"});
          if (opts.label) el.setAttribute("aria-label", opts.label);
          el.addEventListener("keydown", function (ev) {
            var d = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[ev.key];
            if (!d) return;
            var n = ev.shiftKey ? 10 : 1;
            fig.touched();
            opts.keys(d[0] * n, d[1] * n);
            ev.preventDefault();
          });
        }
      }
    };
    return stage;
  }
  function start(root) {
    if (root.hwLive) return;
    var src = root.querySelector("script.hw-interactive-src");
    if (!src) return;
    root.hwLive = true;
    var whens = Array.prototype.slice.call(root.querySelectorAll(".hw-when"));
    whens.forEach(function (el) { if (!el.hidden) el.setAttribute("data-first", ""); });
    var stat = root.querySelector(".tikz-figure, img");
    var stages = [], hint = null;
    var fig = {
      root: root,
      state: function (name) {
        whens.forEach(function (el) { el.hidden = el.getAttribute("data-when") !== name; });
      },
      stage: function (w, h) {
        var s = Stage(fig, w, h);
        stages.push(s);
        return s;
      },
      hint: function (text) {
        hint = document.createElement("div");
        hint.className = "hw-hint";
        hint.textContent = text;
      },
      touched: function () { if (hint) hint.classList.add("is-done"); }
    };
    try {
      new Function("fig", src.textContent)(fig);
    } catch (err) {
      if (window.console) console.error("interactive " + root.getAttribute("data-interactive") + ":", err);
      whens.forEach(function (el) { el.hidden = !el.hasAttribute("data-first"); });
      root.hwLive = "failed";
      return;
    }
    var before = stat || root.firstChild;
    stages.forEach(function (s) { before.parentNode.insertBefore(s.el, before); });
    if (hint) before.parentNode.insertBefore(hint, before);
    if (stat) stat.classList.add("hw-static");
    root.classList.add("is-live");
  }
  function scan(scope) {
    var all = (scope || document).querySelectorAll(".hw-interactive");
    for (var i = 0; i < all.length; i++) start(all[i]);
  }
  window.hwInteractive = {scan: scan};
  // A drag is not a click on the page around the figure.
  document.addEventListener("click", function (ev) {
    if (ev.target.closest && ev.target.closest(".hw-stage")) ev.stopPropagation();
  }, true);
  function ready() {
    scan();
    // Figures added to the page later (a page patched in place).
    new MutationObserver(function () { scan(); })
      .observe(document.body, {childList: true, subtree: true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready);
  else ready();
})();
</script>"""

extension = Extension(
    name="interactive",
    envs={"interactive": _interactive},
    macros={"iwhen": _iwhen},
    head=CSS,
    body_end=JS,
)
