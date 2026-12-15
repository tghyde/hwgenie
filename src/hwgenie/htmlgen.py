"""LaTeX → HTML conversion for hwgenie's document subset.

Structural elements (problems, solutions, lists, code listings, tables,
figures) are converted to semantic HTML.  Math is passed through verbatim
(HTML-escaped, delimiters intact) and rendered client-side by KaTeX.
"""

from __future__ import annotations

import html as html_mod
import re
import textwrap
import unicodedata
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

from pylatexenc.latexwalker import (
    LatexCharsNode,
    LatexCommentNode,
    LatexEnvironmentNode,
    LatexGroupNode,
    LatexMacroNode,
    LatexMathNode,
    LatexSpecialsNode,
)

from . import texscan
from .extensions import Extension, handler_tables


def esc(s: str) -> str:
    return html_mod.escape(s, quote=False)


# Macros producing plain characters.
CHAR_MACROS = {
    "#": "#", "%": "%", "&": "&amp;", "_": "_", "$": "$",
    "{": "{", "}": "}", " ": " ", ",": "&thinsp;",
    "ldots": "…", "dots": "…", "textbackslash": "\\",
}

# Inline wrappers: macroname -> (open, close).
WRAP_MACROS = {
    "textbf": ("<strong>", "</strong>"),
    "textit": ("<em>", "</em>"),
    "emph": ("<em>", "</em>"),
    "texttt": ("<code>", "</code>"),
    "textsc": ('<span class="smallcaps">', "</span>"),
    "underline": ("<u>", "</u>"),
    "blue": ('<span class="task">', "</span>"),
    "red": ('<span class="alert">', "</span>"),
    "hl": ("<mark>", "</mark>"),
    "keep": ("", ""),  # %CLEAR keep-marker: identity in rendered output
    "ul": ("<u>", "</u>"),
    "st": ("<s>", "</s>"),
}

# Macros to silently drop, with the number of {}-arguments to consume when
# pylatexenc has not already attached them.
SKIP_MACROS = {
    "vspace": 1, "hspace": 1, "vspace*": 1,
    "bigskip": 0, "medskip": 0, "smallskip": 0,
    "noindent": 0, "indent": 0, "centering": 0,
    "newpage": 0, "clearpage": 0, "solnewpage": 0, "handoutnewpage": 0,
    "hrule": 0,
    "pagestyle": 1, "thispagestyle": 1,
    "setcounter": 2, "addtocounter": 2, "numberwithin": 2,
    "setlength": 2, "addtolength": 2,
    # Body-level (re)definitions, e.g. the Row Reducer export's
    # \renewcommand{\arraystretch}{1.15}: drop name and body, not just the name.
    "newcommand": 2, "renewcommand": 2, "providecommand": 2,
    # Font-size switches have no HTML counterpart.
    "tiny": 0, "scriptsize": 0, "footnotesize": 0, "small": 0, "normalsize": 0,
    "large": 0, "Large": 0, "LARGE": 0, "huge": 0, "Huge": 0,
    "qed": 0, "pushQED": 1, "popQED": 0,
    "theoremstyle": 1,
    "hwnumber": 1, "hwtitle": 1, "hwsolutions": 1, "hwrelease": 1, "hwtype": 1,
    "hwdue": 1,
    "hwmaketitle": 0, "hwcourse": 0, "hwsemester": 0, "hwvariant": 1,
    "hwpreview": 1,
    # \handoutspace{2in}: blank writing space in the handout PDF only.
    "handoutspace": 1,
    "!": 0, ";": 0, ":": 0,
}

SPECIALS_MAP = {
    "--": "–", "---": "—", "~": "&nbsp;",
    "``": "“", "''": "”", "`": "‘", "'": "’",
}

# Accent macros: combining character applied to the next letter.
ACCENT_MACROS = {
    "'": "\u0301", "\"": "\u0308", "`": "\u0300", "^": "\u0302",
    "~": "\u0303", "=": "\u0304", ".": "\u0307",
    "u": "\u0306", "v": "\u030C", "c": "\u0327", "H": "\u030B",
}

# \newtheorem{name}[shared]{Label}  |  \newtheorem{name}{Label}[parent]
# \newtheorem*{name}{Label}
NEWTHEOREM_RE = re.compile(
    r"\\newtheorem(\*?)\s*\{([^{}]+)\}\s*"
    r"(?:\[([^\[\]]+)\]\s*)?\{([^{}]+)\}\s*(?:\[([^\[\]]+)\])?"
)
NUMBERWITHIN_RE = re.compile(r"\\numberwithin\s*\{equation\}\s*\{([^{}]+)\}")

# Display-math environments: KaTeX supports the *inner* (aligned/gathered)
# forms inside \[...\]; numbering is not preserved.
MATH_ENVS = {
    "align": "aligned", "align*": "aligned",
    "gather": "gathered", "gather*": "gathered",
    "equation": None, "equation*": None,
    "eqnarray": "aligned", "eqnarray*": "aligned",
    "multline": "gathered", "multline*": "gathered",
}

CODE_ENVS = ("lstlisting", "verbatim", "verbatim*", "Verbatim")

# Foldable displays: single line in the PDF, re-broken at \fold{rel} markers
# by the fold script in the page template when the viewport is too narrow.
FOLD_ENVS = ("foldeq", "foldeq*")


class Flow:
    """Accumulates inline content into paragraphs between block elements."""

    def __init__(self):
        self.blocks: List[str] = []
        self._buf: List[str] = []

    def inline(self, s: str) -> None:
        if s:
            self._buf.append(s)

    def parbreak(self) -> None:
        txt = "".join(self._buf).strip()
        self._buf = []
        if txt:
            self.blocks.append(f"<p>{txt}</p>")

    def block(self, s: str) -> None:
        self.parbreak()
        if s:
            self.blocks.append(s)

    def result(self) -> str:
        self.parbreak()
        return "\n".join(self.blocks)


class HtmlConverter:
    def __init__(self, text: str, include_solutions: bool = True,
                 section: Optional[str] = None, extra_preamble: str = "",
                 tikz_svgs: Optional[Dict[int, str]] = None,
                 copy_code: bool = False,
                 extensions: Sequence[Extension] = ()):
        self.text = text
        # Elements added from outside the converter (see extensions.py), and
        # the names of the extensions that handled something on this page.
        self.extensions = list(extensions)
        self._ext_macros, self._ext_envs = handler_tables(self.extensions)
        self.used_extensions: List[str] = []
        # The folder of the document being built (set by build_html), for
        # an extension that reads files kept beside it.
        self.source_dir = None
        # Give each code listing a Copy button (pages built by render_page,
        # which carries the button's script and style).
        self.copy_code = copy_code
        self.extra_preamble = extra_preamble  # e.g. a shared hwgenie.sty
        # {offset of \begin{tikzpicture|tikzcd} -> inline SVG markup}
        self.tikz_svgs = tikz_svgs or {}
        self.include_solutions = include_solutions
        self.section = section
        self.warnings: List[str] = []
        self.images: List[str] = []
        self.title_lines: List[str] = []
        self.footnotes: List[str] = []
        self.labels: Dict[str, Tuple[str, str]] = {}  # key -> (kind, display)
        self.problem_counter = 0
        self.subsec_counter = 0
        self._last_sec: Optional[Tuple[str, str]] = None
        self.counters: Dict[str, int] = defaultdict(int)
        self.eq_counter = 0
        self._label_ctx: List[Tuple[str, str]] = []
        # \label keys that name a list entry -> that entry's anchor id (an
        # entry's display, like "(a)", repeats across lists, so its anchor
        # cannot be derived from the display the way a theorem's is).
        self.label_anchors: Dict[str, str] = {}
        self._item_ids: List[str] = []    # anchors of the entries being walked
        self._enum_vals: List[int] = []   # counter of each enclosing enumerate
        self.item_counter = 0
        # Captioned table and figure environments, numbered as LaTeX does
        # (one counter each for the whole document).
        self.float_counts: Dict[str, int] = defaultdict(int)
        self._in_float = 0
        self._collecting = False
        self._saw_qedhere = False
        self._in_solution = False
        self.problem_anchors: List[Tuple[str, str]] = []  # (number, anchor id)
        # (level, number, title html, anchor id) per \section-family heading,
        # in document order — drives the page table of contents.
        self.sections: List[Tuple[int, str, str, str]] = []
        # The same, with problems interleaved (one level below the heading
        # they sit under) — the page outline shown in the sidebar ToC.
        self.outline: List[Tuple[int, str, str, str]] = []
        self._heading_level = 0
        self.theorems = self._parse_newtheorems()
        self.eq_prefix = self._parse_eq_prefix()

    def _parse_newtheorems(self) -> Dict[str, Dict[str, Optional[str]]]:
        thms: Dict[str, Dict[str, Optional[str]]] = {}
        for m in NEWTHEOREM_RE.finditer(self.extra_preamble + "\n" + self.text):
            star, name, shared, label, parent = m.groups()
            if name in ("problem", "solution"):
                continue  # handled specially
            if star:
                thms[name] = {"label": label, "counter": None, "parent": None}
            elif shared:
                owner = thms.get(shared, {})
                counter = owner.get("counter", shared) or shared
                thms[name] = {
                    "label": label,
                    "counter": counter,
                    "parent": owner.get("parent"),
                }
            else:
                thms[name] = {"label": label, "counter": name, "parent": parent}
        return thms

    def _parse_eq_prefix(self) -> str:
        m = NUMBERWITHIN_RE.search(self.extra_preamble + "\n" + self.text)
        sec = self.section or "1"
        if not m:
            return ""
        if m.group(1) == "section":
            return f"{sec}."
        if m.group(1) == "subsection":
            return f"{sec}.0."   # problem sets never increment subsections
        return ""

    # ------------------------------------------------------------- top level

    def _reset_pass_state(self) -> None:
        self.warnings = []
        self.images = []
        self.title_lines = []
        self.footnotes = []
        self.problem_counter = 0
        self.subsec_counter = 0
        self._last_sec = None
        self.counters = defaultdict(int)
        self.eq_counter = 0
        self._label_ctx = []
        self._item_ids = []
        self._enum_vals = []
        self.item_counter = 0
        self.float_counts = defaultdict(int)
        self._in_float = 0
        self.problem_anchors = []
        self.sections = []
        self.outline = []
        self._heading_level = 0

    def convert(self) -> str:
        masked = texscan.mask_verbatim(self.text)
        nodes = texscan.parse_nodes(masked)
        doc = next(iter(texscan.iter_envs(nodes, ("document",))), None)
        body = doc.nodelist if doc is not None else nodes

        # Pass 1: collect \label targets (numbers depend on document order).
        self._collecting = True
        self.walk(body, Flow())
        # Pass 2: real conversion with all labels resolvable.
        self._collecting = False
        self._reset_pass_state()
        flow = Flow()
        self.walk(body, flow)
        html = flow.result()

        if self.footnotes:
            items = "\n".join(
                f'<li id="fn-{k + 1}">{fn} '
                f'<a href="#fnref-{k + 1}" class="fn-back" '
                f'aria-label="Back to text">↩</a></li>'
                for k, fn in enumerate(self.footnotes)
            )
            html += (
                '\n<section class="footnotes"><hr class="sep">'
                f"<ol>\n{items}\n</ol></section>"
            )
        return _nowrap_ties(html)

    def convert_fragment(self, s: str) -> str:
        """Convert a standalone LaTeX fragment; returns inline-ish HTML."""
        sub = HtmlConverter(s, self.include_solutions, self.section,
                            extensions=self.extensions)
        sub.used_extensions = self.used_extensions
        sub.source_dir = self.source_dir
        sub.labels = self.labels
        sub.label_anchors = self.label_anchors
        nodes = texscan.parse_nodes(texscan.mask_verbatim(s))
        flow = Flow()
        sub.walk(nodes, flow)
        self.warnings.extend(sub.warnings)
        self.images.extend(sub.images)
        return _nowrap_ties(_unwrap_single_p(flow.result()))

    # ---------------------------------------------------------------- walker

    def walk(self, nodes, flow: Flow) -> None:
        nodes = [n for n in nodes if n is not None]
        i = 0
        while i < len(nodes):
            i = self.dispatch(nodes, i, flow)

    def dispatch(self, nodes, i: int, flow: Flow) -> int:
        n = nodes[i]
        if isinstance(n, LatexCommentNode):
            return i + 1
        if isinstance(n, LatexCharsNode):
            parts = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", n.chars)
            for k, part in enumerate(parts):
                if k:
                    flow.parbreak()
                flow.inline(esc(part))
            return i + 1
        if isinstance(n, LatexSpecialsNode):
            flow.inline(SPECIALS_MAP.get(n.specials_chars, esc(n.specials_chars)))
            return i + 1
        if isinstance(n, LatexMathNode):
            raw = self.text[n.pos : n.pos + n.len]
            # \[ \begin{tabular}...\end{tabular} \] is legal LaTeX (a text
            # box centred on its own line) but KaTeX has no tabular, so the
            # whole display would render as an error.  Show it as a centred
            # borderless table instead.
            tab = self._display_tabular_html(raw)
            if tab is not None:
                flow.block(tab)
                return i + 1
            raw, mathnotes = _extract_math_footnotes(raw)
            for note in mathnotes:
                self.footnotes.append(self.convert_fragment(note))
            if "\\qedhere" in raw:
                self._saw_qedhere = True
                raw = raw.replace("\\qedhere", "")
                if self._in_solution:
                    # HTML solutions carry no tombstone; drop the qed mark.
                    flow.inline(esc(raw))
                    return i + 1
                if raw.lstrip().startswith("\\["):
                    inner = raw[raw.find("\\[") + 2 : raw.rfind("\\]")]
                    raw = f"\\[{inner.rstrip()} \\tag*{{$\\square$}}\\]"
                    flow.inline(esc(raw))
                    return i + 1
                flow.inline(esc(raw) + '<span class="qedbox"></span>')
                return i + 1
            math_html = esc(raw)
            # Keep trailing punctuation glued to inline math so it can't wrap
            # onto its own line (KaTeX spans are inline-block).
            nxt = nodes[i + 1] if i + 1 < len(nodes) else None
            if (
                n.displaytype == "inline"
                and isinstance(nxt, LatexCharsNode)
                and nxt.chars
            ):
                m = re.match(r"[.,;:!?)\]'’\"]+", nxt.chars)
                if m:
                    flow.inline(
                        f'<span class="nw">{math_html}{esc(m.group(0))}</span>'
                    )
                    rest = nxt.chars[m.end():]
                    parts = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", rest)
                    for k, part in enumerate(parts):
                        if k:
                            flow.parbreak()
                        flow.inline(esc(part))
                    return i + 2
            flow.inline(math_html)
            for k in range(len(self.footnotes) - len(mathnotes) + 1,
                           len(self.footnotes) + 1):
                flow.inline(
                    f'<sup class="fn"><a href="#fn-{k}" id="fnref-{k}">{k}</a></sup>'
                )
            return i + 1
        if isinstance(n, LatexGroupNode):
            self.walk(n.nodelist, flow)
            return i + 1
        if isinstance(n, LatexMacroNode):
            return self.macro(nodes, i, flow)
        if isinstance(n, LatexEnvironmentNode):
            return self.env(nodes, i, flow)
        return i + 1

    # ------------------------------------------------------------ extensions

    @property
    def collecting(self) -> bool:
        """True during the first pass, which only gathers \\label targets."""
        return self._collecting

    def raw(self, node) -> str:
        """A node's source text."""
        return self.text[node.pos : node.pos + node.len]

    def macro_args(self, nodes, i: int, count: int) -> Tuple[List, int]:
        """Up to `count` argument groups of the macro at nodes[i], and the
        index of the node after them."""
        return self._macro_args(nodes, i, count)

    def starred_macro_args(self, nodes, i: int, count: int
                           ) -> Tuple[bool, List, int]:
        """macro_args for a macro with a starred form: whether the star
        was there, the argument groups, and the index of the next node."""
        return self._starred_macro_args(nodes, i, count)

    def _extension(self, hit, *args):
        """Run an extension's handler; NotImplemented when it declines."""
        ext, handler = hit
        out = handler(self, *args)
        if out is not NotImplemented and ext.name not in self.used_extensions:
            self.used_extensions.append(ext.name)
        return out

    # ---------------------------------------------------------------- macros

    def _parsed_group_args(self, n: LatexMacroNode) -> List:
        if n.nodeargd and n.nodeargd.argnlist:
            return [a for a in n.nodeargd.argnlist if isinstance(a, LatexGroupNode)]
        return []

    def _take_groups(self, nodes, j: int, count: int) -> Tuple[List, int]:
        """Consume up to `count` group nodes starting at index j (skipping
        whitespace-only chars nodes)."""
        taken: List = []
        while len(taken) < count and j < len(nodes):
            nx = nodes[j]
            if isinstance(nx, LatexCharsNode) and nx.chars.strip() == "":
                j += 1
                continue
            if isinstance(nx, LatexGroupNode):
                taken.append(nx)
                j += 1
                continue
            break
        return taken, j

    def _macro_args(self, nodes, i: int, count: int) -> Tuple[List, int]:
        """Argument groups of macro nodes[i]: parsed ones if available,
        otherwise consumed from the following nodes."""
        n = nodes[i]
        parsed = self._parsed_group_args(n)
        if parsed:
            return parsed[:count], i + 1
        return self._take_groups(nodes, i + 1, count)

    def _starred_macro_args(self, nodes, i: int, count: int
                            ) -> Tuple[bool, List, int]:
        """Like _macro_args, but also report whether the macro carried a
        star (\\subsection* etc.).  pylatexenc never puts the star in
        macroname: for macros it knows (\\section, \\subsection, ...) the
        star is a one-character chars node in the parsed argument list;
        for unknown macros it is the start of the chars node that follows
        the macro node, which is consumed here so the title group can be
        found."""
        n = nodes[i]
        starred = False
        if n.nodeargd and n.nodeargd.argnlist:
            for a in n.nodeargd.argnlist:
                if isinstance(a, LatexCharsNode) and a.chars.strip() == "*":
                    starred = True
            parsed = self._parsed_group_args(n)
            if parsed:
                return starred, parsed[:count], i + 1
        j = i + 1
        if j < len(nodes) and isinstance(nodes[j], LatexCharsNode):
            chars = nodes[j].chars
            if chars.lstrip().startswith("*"):
                starred = True
                rest = chars.lstrip()[1:]
                if rest.strip():
                    # "\\foo* text": keep the text as an ordinary chars node.
                    nodes[j] = LatexCharsNode(
                        parsing_state=nodes[j].parsing_state,
                        pos=nodes[j].pos, len=nodes[j].len, chars=rest)
                else:
                    j += 1
        args, j = self._take_groups(nodes, j, count)
        return starred, args, j

    def macro(self, nodes, i: int, flow: Flow) -> int:
        n = nodes[i]
        name = n.macroname

        hit = self._ext_macros.get(name)
        if hit is not None:
            j = self._extension(hit, nodes, i, flow)
            if j is not NotImplemented:
                return i + 1 if j is None else j
        if name == "\\":
            flow.inline("<br>")
            return i + 1
        if name in CHAR_MACROS:
            flow.inline(CHAR_MACROS[name])
            return i + 1
        if name in SKIP_MACROS:
            _, j = self._macro_args(nodes, i, SKIP_MACROS[name])
            return j
        if name in WRAP_MACROS:
            open_, close = WRAP_MACROS[name]
            args, j = self._macro_args(nodes, i, 1)
            inner = self.convert_inline(args[0].nodelist) if args else ""
            self._emit_wrapped(flow, open_, close, inner,
                               args[0].nodelist if args else None)
            return j
        if name == "textcolor":
            args, j = self._macro_args(nodes, i, 2)
            if len(args) == 2:
                color = _group_text(args[0]).strip()
                cls = {"blue": "task", "red": "alert"}.get(color)
                inner = self.convert_inline(args[1].nodelist)
                if cls:
                    open_ = f'<span class="{cls}">'
                else:
                    open_ = f'<span style="color:{esc(color)}">'
                self._emit_wrapped(flow, open_, "</span>", inner,
                                   args[1].nodelist)
            return j
        if name == "includegraphics":
            args, j = self._macro_args(nodes, i, 2)
            fname = None
            for a in reversed(args):
                t = _group_text(a).strip()
                if t and "=" not in t:
                    fname = t
                    break
            if fname is None and args:
                fname = _group_text(args[-1]).strip()
            if fname:
                self.images.append(fname)
                base = fname.rsplit("/", 1)[-1]
                flow.block(
                    f'<figure class="fig"><img src="{html_mod.escape(base)}" '
                    f'alt="{html_mod.escape(_alt_from_filename(fname))}"></figure>'
                )
            return j
        if name == "head":
            args, j = self._macro_args(nodes, i, 1)
            if args:
                self.title_lines = self._split_on_newline_macro(args[0].nodelist)
            return j
        if name == "separate":
            # Problem cards make the old horizontal-rule spacers redundant.
            return i + 1
        if name == "handoutonly":
            # \handoutonly{...}: student-facing content only (a blank grid
            # the solution redraws with the answer); dropped from solutions.
            args, j = self._macro_args(nodes, i, 1)
            if args and not self.include_solutions:
                self.walk(args[0].nodelist, flow)
            return j
        if name == "solbox":
            # \solbox{...}: the correct choice on a circle-the-answer
            # question -- boxed in the solutions, plain in the handout.
            args, j = self._macro_args(nodes, i, 1)
            if args:
                inner = self.convert_inline(args[0].nodelist)
                if self.include_solutions:
                    self._emit_wrapped(flow, '<span class="fbox">', "</span>",
                                       inner, args[0].nodelist)
                else:
                    lead, trail = _edge_spaces(args[0].nodelist)
                    flow.inline(lead + inner + trail)
            return j
        if name in ("fbox", "framebox"):
            args, j = self._macro_args(nodes, i, 1)
            if args:
                inner = self.convert_inline(args[-1].nodelist)
                self._emit_wrapped(flow, '<span class="fbox">', "</span>",
                                   inner, args[-1].nodelist)
            return j
        if name == "hrulefill":
            # "Name: \hrulefill" -- a rule that fills the rest of the line.
            flow.inline('<span class="hrulefill"></span>')
            return i + 1
        if name == "href":
            args, j = self._macro_args(nodes, i, 2)
            if len(args) == 2:
                url = _group_text(args[0]).strip()
                flow.inline(
                    f'<a href="{html_mod.escape(url)}">'
                    f"{self.convert_inline(args[1].nodelist)}</a>"
                )
            return j
        if name == "url":
            args, j = self._macro_args(nodes, i, 1)
            if args:
                url = _group_text(args[0]).strip()
                flow.inline(f'<a href="{html_mod.escape(url)}">{esc(url)}</a>')
            return j
        if name == "item":
            self.warnings.append("\\item found outside a list; ignored.")
            return i + 1
        if name in ACCENT_MACROS:
            return self._accent(nodes, i, flow)
        if name == "caption" and self._in_float:
            _arg, j = self._caption_arg(nodes, i)
            return j          # placed by the enclosing table/figure
        if name == "label":
            args, j = self._macro_args(nodes, i, 1)
            if args:
                key = _group_text(args[0]).strip()
                if self._label_ctx:
                    self.labels[key] = self._label_ctx[-1]
                    if self._label_ctx[-1][0] == "item":
                        self.label_anchors[key] = self._item_ids[-1]
                    else:
                        self.label_anchors.pop(key, None)
                elif self._last_sec:
                    # LaTeX semantics: a bare \label binds to the current
                    # sectional unit.
                    self.labels[key] = self._last_sec
                elif key not in self.labels:
                    self.warnings.append(
                        f"\\label{{{key}}} outside a numbered environment; "
                        "references to it will not resolve."
                    )
            return j
        if name in ("ref", "eqref"):
            args, j = self._macro_args(nodes, i, 1)
            key = _group_text(args[0]).strip() if args else ""
            target = self.labels.get(key)
            if target is None:
                if not self._collecting:
                    self.warnings.append(f"Unresolved \\{name}{{{key}}} rendered as '??'.")
                flow.inline("(??)" if name == "eqref" else "??")
                return j
            kind, display = target
            item_anchor = self.label_anchors.get(key)
            if item_anchor:
                # A list entry's display is already HTML (it may hold math).
                link = f'<a class="xref" href="#{item_anchor}">{display}</a>'
            else:
                anchor = f"{kind}-{_anchor_slug(display)}"
                link = f'<a class="xref" href="#{anchor}">{esc(display)}</a>'
            flow.inline(f"({link})" if name == "eqref" else link)
            return j
        if name == "footnote":
            args, j = self._macro_args(nodes, i, 1)
            if args:
                content = self.convert_inline(args[0].nodelist)
                self.footnotes.append(content)
                k = len(self.footnotes)
                flow.inline(
                    f'<sup class="fn"><a href="#fn-{k}" id="fnref-{k}">{k}</a></sup>'
                )
            return j
        if name in ("quad", "qquad"):
            flow.inline("&emsp;")
            return i + 1
        if name == "qedhere":
            self._saw_qedhere = True
            if not self._in_solution:
                flow.inline('<span class="qedbox"></span>')
            return i + 1
        if name == "epigraph":
            args, j = self._macro_args(nodes, i, 2)
            if len(args) == 2:
                quote = self.convert_inline(args[0].nodelist)
                attribution = self.convert_inline(args[1].nodelist)
                flow.block(
                    '<blockquote class="epigraph">'
                    f"<p>{quote}</p>"
                    f"<footer>{attribution}</footer></blockquote>"
                )
            return j
        if name in ("section", "subsection", "subsubsection"):
            starred, args, j = self._starred_macro_args(nodes, i, 1)
            title = self.convert_inline(args[0].nodelist) if args else ""
            base = name
            num = ""
            if base == "subsection" and not starred:
                self.subsec_counter += 1
                num = (f"{self.section}.{self.subsec_counter}"
                       if self.section else str(self.subsec_counter))
            tag = "h3" if base == "subsubsection" else "h2"
            num_html = f'<span class="sec-num">{esc(num)}</span>' if num else ""
            if num:
                sec_id = f"sec-{_anchor_slug(num)}"
                self._last_sec = ("sec", num)
            else:
                # Unnumbered headings get a title slug so the ToC can link
                # them; a counter keeps repeated titles distinct.
                plain = html_mod.unescape(re.sub(r"<[^>]+>", "", title))
                slug = _anchor_slug(plain).lower() or "section"
                sec_id = f"sec-{slug}"
                taken = {a for _l, _n, _t, a in self.sections}
                k = 2
                while sec_id in taken:
                    sec_id = f"sec-{slug}-{k}"
                    k += 1
            level = {"section": 1, "subsection": 2}.get(base, 3)
            self.sections.append((level, num, title, sec_id))
            self.outline.append((level, num, title, sec_id))
            self._heading_level = level
            flow.block(
                f'<{tag} class="sec-head" id="{sec_id}">{num_html}{title}</{tag}>')
            return j
        if name in self.theorems:
            self.warnings.append(f"\\{name} macro shadowing theorem name; dropped.")
            return i + 1

        self.warnings.append(f"Unknown macro \\{name} dropped (content kept).")
        for a in self._parsed_group_args(n):
            self.walk(a.nodelist, flow)
        return i + 1

    def _accent(self, nodes, i: int, flow: Flow) -> int:
        """Apply an accent macro (\\'e, \\\"o, ...) to the following letter."""
        n = nodes[i]
        combining = ACCENT_MACROS[n.macroname]
        # pylatexenc parses the argument itself: a group ({E}) or a bare
        # chars node (the single letter after \').
        if n.nodeargd and n.nodeargd.argnlist:
            for a in n.nodeargd.argnlist:
                if isinstance(a, LatexGroupNode):
                    inner = self.convert_inline(a.nodelist)
                    flow.inline(_apply_accent(inner, combining))
                    return i + 1
                if isinstance(a, LatexCharsNode) and a.chars:
                    flow.inline(
                        _apply_accent(esc(a.chars[0]), combining)
                        + esc(a.chars[1:])
                    )
                    return i + 1
        j = i + 1
        if j < len(nodes) and isinstance(nodes[j], LatexGroupNode):
            inner = self.convert_inline(nodes[j].nodelist)
            flow.inline(_apply_accent(inner, combining))
            return j + 1
        if j < len(nodes) and isinstance(nodes[j], LatexCharsNode) and nodes[j].chars:
            chars = nodes[j].chars
            flow.inline(_apply_accent(esc(chars[0]), combining))
            rest = chars[1:]
            if rest:
                parts = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", rest)
                for k, part in enumerate(parts):
                    if k:
                        flow.parbreak()
                    flow.inline(esc(part))
            return j + 1
        return i + 1

    def convert_inline(self, nodes) -> str:
        flow = Flow()
        self.walk(nodes, flow)
        return _unwrap_single_p(flow.result())

    def _emit_wrapped(self, flow: Flow, open_: str, close: str,
                      inner: str, nodes=None) -> None:
        """Emit inner HTML inside an inline wrapper such as \\blue{...}.

        `nodes` is the wrapper's argument node list. convert_inline strips
        the text it produces, so a space at either edge of the argument
        (\\textbf{Hint: }the ...) would otherwise vanish; TeX keeps it, so
        it is re-emitted here as a single space outside the tags.

        Usually the argument is a run of text and stays inline. When it
        holds block content (a list, a display environment, several
        paragraphs), a <span> around it would end up inside the enclosing
        <p>, and the browser closes both the paragraph and the span at the
        first nested block, so the wrapper silently stops applying. Such
        content is emitted as its own block instead, and a <span> wrapper
        becomes a <div> carrying the same class or style.
        """
        if not _BLOCK_HTML_RE.match(inner):
            lead, trail = _edge_spaces(nodes)
            flow.inline(lead + open_ + inner + close + trail)
            return
        if open_.startswith("<span"):
            open_ = "<div" + open_[len("<span"):]
            close = "</div>"
        flow.block(f"{open_}\n{inner}\n{close}")

    def _split_on_newline_macro(self, nodes) -> List[str]:
        segments: List[List] = [[]]
        for n in nodes:
            if isinstance(n, LatexMacroNode) and n.macroname == "\\":
                segments.append([])
            else:
                segments[-1].append(n)
        return [s for s in (self.convert_inline(seg).strip() for seg in segments) if s]

    # ---------------------------------------------------------- environments

    def env(self, nodes, i: int, flow: Flow) -> int:
        n = nodes[i]
        name = n.environmentname

        hit = self._ext_envs.get(name)
        if hit is not None and self._extension(hit, n, flow) is not NotImplemented:
            return i + 1
        if name == "document":
            self.walk(n.nodelist, flow)
        elif name == "problem":
            self.problem_counter += 1
            num = (
                f"{self.section}.{self.problem_counter}"
                if self.section
                else str(self.problem_counter)
            )
            self._label_ctx.append(("problem", num))
            self.problem_anchors.append((num, f"problem-{_anchor_slug(num)}"))
            # \begin{problem}[Optional Title] joins the summary line.
            title = ""
            if n.nodeargd and n.nodeargd.argnlist:
                for a in n.nodeargd.argnlist:
                    if a is not None and getattr(a, "nodelist", None):
                        title = self.convert_inline(a.nodelist).strip()
                        break
            if title:
                content_nodes = [c for c in (n.nodelist or []) if c is not None]
            else:
                content_nodes, title = self._extract_bracket_title(n.nodelist)
            inner = Flow()
            self.walk(content_nodes, inner)
            self._label_ctx.pop()
            title_html = (f' <span class="problem-note">· {title}</span>'
                          if title else "")
            note = f' <span class="toc-note">· {title}</span>' if title else ""
            self.outline.append((self._heading_level + 1, "",
                                 f"Problem {esc(num)}{note}",
                                 f"problem-{_anchor_slug(num)}"))
            flow.block(
                f'<details class="problem" open id="problem-{_anchor_slug(num)}">\n'
                f'<summary><h2 class="problem-title">Problem {esc(num)}'
                f"{title_html}</h2></summary>\n"
                f"{inner.result()}\n</details>"
            )
        elif name in ("solution", "solution*"):
            if self.include_solutions:
                outer = self._in_solution
                self._in_solution = True
                inner = Flow()
                self.walk(n.nodelist, inner)
                self._in_solution = outer
                flow.block(
                    '<details class="solution" open><summary>Solution</summary>\n'
                    f'<div class="solution-body">\n{inner.result()}\n</div></details>'
                )
        elif name in self.theorems:
            flow.block(self._theorem_html(n))
        elif name == "proof":
            outer_qed = self._saw_qedhere
            self._saw_qedhere = False
            # \begin{proof}[Proof of Theorem 3] overrides the label.
            label = ""
            if n.nodeargd and n.nodeargd.argnlist:
                for a in n.nodeargd.argnlist:
                    if a is not None and getattr(a, "nodelist", None):
                        label = self.convert_inline(a.nodelist).strip()
                        break
            if label:
                content_nodes = [c for c in (n.nodelist or []) if c is not None]
            else:
                content_nodes, label = self._extract_bracket_title(n.nodelist)
            inner = Flow()
            self.walk(content_nodes, inner)
            cls = "proof has-qedhere" if self._saw_qedhere else "proof"
            self._saw_qedhere = outer_qed
            flow.block(
                f'<div class="{cls}">\n'
                f'<p class="proof-label">{label or "Proof"}</p>\n'
                f"{inner.result()}\n</div>")
        elif name in ("enumerate", "itemize"):
            flow.block(self._list_html(n, ordered=(name == "enumerate")))
        elif name == "center":
            inner = Flow()
            self.walk(n.nodelist, inner)
            content = inner.result()
            if content:
                flow.block(f'<div class="center">\n{content}\n</div>')
        elif name in ("figure", "figure*"):
            flow.block(self._figure_html(n))
        elif name in ("table", "table*"):
            flow.block(self._table_html(n))
        elif name in ("tabular", "tabular*"):
            flow.block(self._tabular_html(n))
        elif name in CODE_ENVS:
            flow.block(self._code_html(n))
        elif name in FOLD_ENVS:
            flow.block(self._foldeq_html(n))
        elif name in MATH_ENVS:
            flow.block(self._math_env_html(n))
        elif name == "card":
            kids = [c for c in (n.nodelist or []) if c is not None]
            k = 0
            while (k < len(kids) and isinstance(kids[k], LatexCharsNode)
                   and not kids[k].chars.strip()):
                k += 1
            title = ""
            if k < len(kids) and isinstance(kids[k], LatexGroupNode):
                title = self.convert_inline(kids[k].nodelist).strip()
                kids = kids[:k] + kids[k + 1:]
            inner = Flow()
            self.walk(kids, inner)
            flow.block(
                f'<div class="htmlcard"><p class="card-title">{title}</p>\n'
                f"{inner.result()}\n</div>"
            )
        elif name in ("tikzpicture", "tikzcd"):
            svg = self.tikz_svgs.get(n.pos)
            if svg is not None:
                flow.block(f'<div class="tikz-figure">{svg}</div>')
            else:
                # No pre-rendered SVG; point readers at the PDF.
                flow.block(
                    '<div class="thmblock" style="text-align:center">'
                    "<em>(diagram — see the PDF version)</em></div>"
                )
                if not self._collecting:
                    self.warnings.append(
                        f"{{{name}}} rendered as a see-the-PDF placeholder."
                    )
        elif name == "htmlonly":
            inner = Flow()
            self.walk(n.nodelist, inner)
            flow.block(inner.result())
        elif name == "pdfonly":
            pass  # PDF-only content: skipped in HTML
        elif name in ("multicols", "minipage", "quote", "quotation"):
            inner = Flow()
            self.walk(n.nodelist, inner)
            flow.block(inner.result())
        else:
            self.warnings.append(
                f"Unknown environment {{{name}}}: contents converted, wrapper dropped."
            )
            inner = Flow()
            self.walk(n.nodelist, inner)
            flow.block(inner.result())
        return i + 1

    # ------------------------------------------------------------ list logic

    def _list_html(self, n, ordered: bool) -> str:
        items: List[Tuple[Optional[str], List]] = []
        for child in n.nodelist or []:
            if isinstance(child, LatexMacroNode) and child.macroname == "item":
                label = None
                if child.nodeargd and child.nodeargd.argnlist:
                    a0 = child.nodeargd.argnlist[0]
                    if isinstance(a0, LatexGroupNode):
                        label = self.convert_inline(a0.nodelist).strip()
                items.append((label, []))
            elif items:
                items[-1][1].append(child)
            # content before the first \item (whitespace, comments) is dropped

        # What a \label inside each entry refers to, as in LaTeX: an entry
        # with its own label (\item[(F1)]) is referred to by that label, and
        # a plain entry of an enumerate by its number; a plain itemize entry
        # is no target, so a \label there names the enclosing unit.
        targets: List[Optional[str]] = []
        if ordered:
            level = len(self._enum_vals) + 1
            outer = list(self._enum_vals)
            self._enum_vals.append(0)
        count = 0
        for label, _nl in items:
            if label is not None:
                targets.append(label)
            elif ordered:
                count += 1
                targets.append(_enum_ref(outer + [count], level))
            else:
                targets.append(None)

        def li(k: int, attrs: str = "", marker: str = "") -> str:
            label, item_nodes = items[k]
            target = targets[k]
            if ordered and label is None:
                self._enum_vals[-1] = sum(
                    1 for lb, _ in items[: k + 1] if lb is None)
            id_attr = ""
            if target is not None:
                self.item_counter += 1
                anchor = f"item-{self.item_counter}"
                self._label_ctx.append(("item", target))
                self._item_ids.append(anchor)
                if anchor in self.label_anchors.values():
                    id_attr = f' id="{anchor}"'
            inner = Flow()
            try:
                self.walk(item_nodes, inner)
            finally:
                if target is not None:
                    self._label_ctx.pop()
                    self._item_ids.pop()
            return f"<li{id_attr}{attrs}>{marker}{_unwrap_single_p(inner.result())}</li>"

        try:
            if not ordered:
                if all(label is None for label, _ in items):
                    lis = "\n".join(li(k) for k in range(len(items)))
                    return f"<ul>\n{lis}\n</ul>"
            else:
                parsed = [_parse_item_label(label) for label, _ in items]
                if all(p is not None for p in parsed) and items:
                    list_type = parsed[0][0]
                    lis = []
                    for k, (typ, value) in enumerate(parsed):
                        val = f' value="{value}"' if value is not None else ""
                        lis.append(li(k, val))
                    type_attr = f' type="{list_type}"' if list_type != "1" else ""
                    return f"<ol{type_attr}>\n" + "\n".join(lis) + "\n</ol>"

            # Own labels in an itemize, or mixed/unparseable ones in an
            # enumerate: a definition-style list showing each label.
            lis = []
            for k, (label, _nl) in enumerate(items):
                shown = label if label is not None else ("" if ordered else "•")
                marker = f'<span class="li-label">{shown}</span> ' if shown else ""
                lis.append(li(k, "", marker))
            return '<ul class="no-marker">\n' + "\n".join(lis) + "\n</ul>"
        finally:
            if ordered:
                self._enum_vals.pop()

    # ------------------------------------------------------------- fig/table

    def _find_caption(self, nodes) -> Optional[Tuple[List, int]]:
        """The first \\caption among `nodes` or inside their environments
        and groups, as (node list, index)."""
        for k, c in enumerate(nodes or []):
            if isinstance(c, LatexMacroNode) and c.macroname == "caption":
                return nodes, k
            if isinstance(c, (LatexEnvironmentNode, LatexGroupNode)):
                found = self._find_caption(c.nodelist)
                if found:
                    return found
        return None

    def _caption_arg(self, nodes, k: int) -> Tuple[Optional[LatexGroupNode], int]:
        """The long-form argument of the \\caption at nodes[k] (skipping a
        [short] form) and the index after it.  pylatexenc has no argument
        spec for \\caption, so the [short] form is read off the text."""
        n = nodes[k]
        parsed = self._parsed_group_args(n)
        if parsed:
            longs = [a for a in parsed
                     if getattr(a, "delimiters", ("{", "}"))[0] == "{"]
            return (longs or parsed)[-1], k + 1
        t, p = self.text, n.pos + n.len
        while p < len(t) and t[p] in " \t\n":
            p += 1
        if p < len(t) and t[p] == "[":
            depth, q = 0, p
            while q < len(t) and not (t[q] == "]" and depth == 0):
                depth += {"{": 1, "}": -1}.get(t[q], 0)
                q += 1
            p = q + 1
        j = k + 1
        while j < len(nodes) and nodes[j].pos is not None and nodes[j].pos < p:
            j += 1
        groups, j = self._take_groups(nodes, j, 1)
        return (groups[0] if groups else None), j

    def _caption_html(self, found: Tuple[List, int]) -> str:
        arg, _j = self._caption_arg(*found)
        return self.convert_inline(arg.nodelist).strip() if arg else ""

    def _start_float(self, kind: str, nodes) -> Tuple[Optional[str], str]:
        """Number a table or figure that has a caption, as LaTeX does, and
        make \\label inside it name it.  Returns (number, caption html);
        the caller pops the label context when the number is not None."""
        found = self._find_caption(nodes)
        if not found:
            return None, ""
        self.float_counts[kind] += 1
        num = str(self.float_counts[kind])
        self._label_ctx.append((kind, num))
        return num, self._caption_html(found)

    @staticmethod
    def _figcaption(name: str, num: Optional[str], caption: str) -> str:
        if num is None:
            return f"<figcaption>{caption}</figcaption>" if caption else ""
        return (f'<figcaption><span class="cap-label">{name}&nbsp;{num}:</span>'
                f"{' ' + caption if caption else ''}</figcaption>")

    def _table_html(self, n) -> str:
        kids = [c for c in (n.nodelist or []) if c is not None]
        num, caption = self._start_float("table", kids)
        self._in_float += 1
        inner = Flow()
        try:
            self.walk(kids, inner)
        finally:
            self._in_float -= 1
            if num is not None:
                self._label_ctx.pop()
        body = inner.result()
        if num is None:
            return f'<div class="center">\n{body}\n</div>' if body else ""
        # The caption goes where the source puts it: above the table when
        # \\caption comes before it, below otherwise.
        found = self._find_caption(kids)
        cap_pos = found[0][found[1]].pos
        content = [c.pos for c in kids
                   if not (isinstance(c, LatexCharsNode) and not c.chars.strip())
                   and not (isinstance(c, LatexMacroNode) and c.macroname in
                            ("caption", "label", "centering", "small",
                             "footnotesize", "scriptsize"))
                   and not isinstance(c, LatexCommentNode)]
        above = bool(content) and cap_pos < min(content)
        cap = self._figcaption("Table", num, caption)
        parts = [cap, body] if above else [body, cap]
        cls = "fig tablefig cap-above" if above else "fig tablefig"
        return (f'<figure class="{cls}" id="table-{num}">\n'
                + "\n".join(parts) + "\n</figure>")

    def _figure_html(self, n) -> str:
        imgs: List[str] = []
        nl = [c for c in (n.nodelist or []) if c is not None]
        num, caption = self._start_float("figure", nl)
        try:
            i = 0
            while i < len(nl):
                c = nl[i]
                if isinstance(c, LatexMacroNode) and c.macroname == "includegraphics":
                    args, i = self._macro_args(nl, i, 2)
                    for a in reversed(args):
                        t = _group_text(a).strip()
                        if t and "=" not in t:
                            imgs.append(t)
                            break
                    continue
                if isinstance(c, LatexMacroNode) and c.macroname == "label":
                    # Registers the label against this figure.
                    i = self.macro(nl, i, Flow())
                    continue
                i += 1
        finally:
            if num is not None:
                self._label_ctx.pop()
        id_attr = f' id="figure-{num}"' if num is not None else ""
        cap = self._figcaption("Figure", num, caption)
        self.images.extend(imgs)
        if not imgs and "tikzpicture" in self.text[n.pos : n.pos + n.len]:
            # A pre-rendered SVG for the embedded tikzpicture, if any.
            svgs = [self.tikz_svgs[p] for p in sorted(self.tikz_svgs)
                    if n.pos <= p < n.pos + n.len]
            if svgs:
                body = "".join(f'<div class="tikz-figure">{s}</div>'
                               for s in svgs)
                return f'<figure class="fig"{id_attr}>{body}{cap}</figure>'
            if not self._collecting:
                self.warnings.append(
                    "figure with tikzpicture rendered as a see-the-PDF "
                    "placeholder."
                )
            return (
                f'<div class="thmblock" style="text-align:center"{id_attr}>'
                "<em>(diagram — see the PDF version)</em></div>"
            )
        parts = [
            f'<img src="{html_mod.escape(f.rsplit("/", 1)[-1])}" '
            f'alt="{html_mod.escape(_alt_from_filename(f))}">'
            for f in imgs
        ]
        return f'<figure class="fig"{id_attr}>{"".join(parts)}{cap}</figure>'

    _DISPLAY_TABULAR_RE = re.compile(
        r"^\s*(?:\\(?:small|footnotesize|scriptsize|normalsize|large|"
        r"centering)\s*)*(\\begin\{tabular\*?\}.*\\end\{tabular\*?\})\s*$",
        re.S,
    )

    def _display_tabular_html(self, raw: str) -> Optional[str]:
        """If `raw` is display math (\\[...\\] or $$...$$) wrapping nothing
        but a tabular, return it rendered as a centred equation table
        (no header row, no cell borders); otherwise None."""
        r = raw.strip()
        if r.startswith("\\[") and r.endswith("\\]"):
            inner = r[2:-2]
        elif r.startswith("$$") and r.endswith("$$") and len(r) >= 4:
            inner = r[2:-2]
        else:
            return None
        m = self._DISPLAY_TABULAR_RE.match(inner)
        if not m:
            return None
        table = self._tabular_text_html(m.group(1), header=False, cls="eqtab")
        if not table:
            return None
        return f'<div class="center">\n{table}\n</div>'

    def _tabular_html(self, n) -> str:
        return self._tabular_text_html(self.text[n.pos : n.pos + n.len])

    def _tabular_text_html(self, env_text: str, *, header: bool = True,
                           cls: str = "") -> str:
        span = texscan.table_body_span(env_text)
        if span is None:
            return f'<pre class="code"><code>{esc(env_text)}</code></pre>'
        m = re.match(
            r"\\begin\{tabular\*?\}(?:\[[^\]]*\])?\s*(?:\{[^{}]*\}\s*)?\{([^{}]*)\}",
            env_text,
        ) or re.match(r"\\begin\{tabular\*?\}(?:\[[^\]]*\])?\s*\{([^{}]*)\}", env_text)
        aligns = [c for c in (m.group(1) if m else "")]
        aligns = [{"l": "left", "c": "center", "r": "right"}.get(c) for c in aligns if c in "lcr"]

        body = env_text[span[0] : span[1]]
        rows_raw = texscan.split_top_level(body, "\\\\")
        rows: List[List[str]] = []
        for row in rows_raw:
            # A row ending in \\[1.6em] leaves its optional spacing argument
            # at the start of the next chunk; it is layout, not a cell.
            cleaned = re.sub(r"^\s*\[[^\]]*\]", "", row)
            cleaned = re.sub(r"\\hline|\\cline\{[^{}]*\}", "", cleaned)
            if not cleaned.strip():
                continue
            cells = texscan.split_top_level(cleaned, "&")
            rows.append([self.convert_fragment(c.strip()) for c in cells])
        if not rows:
            return ""

        def tr(cells: List[str], tag: str) -> str:
            tds = []
            for k, c in enumerate(cells):
                al = aligns[k] if k < len(aligns) and aligns[k] else "center"
                tds.append(f'<{tag} class="al-{al}">{c}</{tag}>')
            return "<tr>" + "".join(tds) + "</tr>"

        wrap = f'<div class="table-wrap {cls}">' if cls else '<div class="table-wrap">'
        if not header:
            body_rows = "\n".join(tr(r, "td") for r in rows)
            return f"{wrap}<table>\n<tbody>\n{body_rows}\n</tbody>\n</table></div>"
        head = tr(rows[0], "th")
        rest = "\n".join(tr(r, "td") for r in rows[1:])
        return (
            f"{wrap}<table>\n"
            f"<thead>{head}</thead>\n<tbody>\n{rest}\n</tbody>\n"
            "</table></div>"
        )

    # ------------------------------------------------------------- code/math

    def _code_html(self, n) -> str:
        name = n.environmentname
        env_text = self.text[n.pos : n.pos + n.len]
        m = re.match(r"\\begin\{" + re.escape(name) + r"\}(\[[^\]]*\])?", env_text)
        end = env_text.rfind("\\end{")
        content = env_text[m.end() : end]
        content = textwrap.dedent(content.lstrip("\n").rstrip())
        lang = ""
        lm = re.search(r"language\s*=\s*([A-Za-z0-9+]+)", m.group(1) or "")
        if lm:
            lang = f' class="language-{lm.group(1).lower()}"'
        pre = f'<pre class="code"><code{lang}>{esc(content)}</code></pre>'
        if not self.copy_code:
            return pre
        return (
            '<div class="codeblock">'
            '<button type="button" class="copy-code" '
            'aria-label="Copy code to clipboard" title="Copy code">'
            f"{COPY_ICON}{DONE_ICON}</button>"
            f"{pre}</div>"
        )

    def _theorem_html(self, n) -> str:
        spec = self.theorems[n.environmentname]
        display = None
        if spec["counter"]:
            self.counters[spec["counter"]] += 1
            count = self.counters[spec["counter"]]
            display = (
                f"{self.section}.{count}"
                if spec["parent"] == "section" and self.section
                else str(count)
            )
        head = esc(spec["label"]) + (f" {esc(display)}" if display else "")
        title = ""
        # pylatexenc may have parsed [Title] as an environment argument.
        if n.nodeargd and n.nodeargd.argnlist:
            for a in n.nodeargd.argnlist:
                if a is not None and getattr(a, "nodelist", None):
                    title = self.convert_inline(a.nodelist).strip()
                    break
        if title:
            content_nodes = [c for c in (n.nodelist or []) if c is not None]
        else:
            content_nodes, title = self._extract_bracket_title(n.nodelist)
        if title:
            head += f' <span class="thm-note">({title})</span>'
        anchor = f' id="thm-{_anchor_slug(display)}"' if display else ""
        self._label_ctx.append(("thm", display or spec["label"]))
        inner = Flow()
        self.walk(content_nodes, inner)
        self._label_ctx.pop()
        return (f'<div class="thmblock"{anchor}>\n'
                f'<p class="thm-head">{head}</p>\n'
                f"{inner.result()}\n</div>")

    def _extract_bracket_title(self, nodelist):
        """Pull a leading [Optional Title] out of an environment's content.

        pylatexenc does not know our environments take an optional argument,
        so the title arrives as ordinary content: "[Lines]\n..." is a single
        chars node, but math or macros inside the title split it into
        several nodes ("[Case ", $P$, ": the first two lines]\n...").  Scan
        forward across nodes for the closing "]" (tracking nested brackets
        in the text), convert whatever sits between the brackets inline,
        and hand back the content with the title removed.
        """
        nodes = [c for c in (nodelist or []) if c is not None]
        k = 0
        while (
            k < len(nodes)
            and isinstance(nodes[k], LatexCharsNode)
            and not nodes[k].chars.strip()
        ):
            k += 1
        if not (k < len(nodes) and isinstance(nodes[k], LatexCharsNode)):
            return nodes, ""
        first = nodes[k].chars.lstrip()
        if not first.startswith("["):
            return nodes, ""

        title_nodes: List = []
        depth = 0
        j = k
        text = first  # the chars still to scan in nodes[j]
        while True:
            # Scan this chars node for the bracket that closes the title.
            close = -1
            for idx, ch in enumerate(text):
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                    if depth == 0:
                        close = idx
                        break
            if close >= 0:
                lead = text[1:close] if j == k else text[:close]
                if lead:
                    title_nodes.append(LatexCharsNode(
                        chars=lead, pos=nodes[j].pos, len=nodes[j].len))
                rest = LatexCharsNode(
                    chars=text[close + 1:], pos=nodes[j].pos, len=nodes[j].len)
                break
            # No closing bracket here: the whole node belongs to the title.
            title_nodes.append(LatexCharsNode(
                chars=text[1:] if j == k else text,
                pos=nodes[j].pos, len=nodes[j].len))
            j += 1
            # Swallow atomic nodes (math, groups, macros) until the next text.
            while j < len(nodes) and not isinstance(nodes[j], LatexCharsNode):
                if isinstance(nodes[j], LatexEnvironmentNode):
                    return nodes, ""  # a title never spans an environment
                title_nodes.append(nodes[j])
                j += 1
            if j >= len(nodes):
                return nodes, ""  # never closed: not a title after all
            text = nodes[j].chars

        # "[{Protected Title}]" — a group protects a ']' inside the title
        # (e.g. [{CRT for $\ZZ[i]$}]); render the group's contents.
        meaningful = [t for t in title_nodes
                      if not (isinstance(t, LatexCharsNode)
                              and not t.chars.strip())]
        if len(meaningful) == 1 and isinstance(meaningful[0], LatexGroupNode):
            title_nodes = list(meaningful[0].nodelist or [])
        title = self.convert_inline(title_nodes).strip()
        return nodes[:k] + [rest] + nodes[j + 1:], title

    def _math_env_html(self, n) -> str:
        name = n.environmentname
        inner_env = MATH_ENVS[name]
        env_text = self.text[n.pos : n.pos + n.len]
        body = env_text[
            len(f"\\begin{{{name}}}") : env_text.rfind(f"\\end{{{name}}}")
        ]
        body, mathnotes = _extract_math_footnotes(body)
        for note in mathnotes:
            self.footnotes.append(self.convert_fragment(note))
        label_keys = re.findall(r"\\label\s*\{([^{}]*)\}", body)
        body = re.sub(r"\\label\s*\{[^{}]*\}", "", body)
        has_qedhere = "\\qedhere" in body
        if has_qedhere:
            self._saw_qedhere = True
            if self._in_solution:
                body = body.replace("\\qedhere", "")
                has_qedhere = False  # no qed marks inside HTML solutions
            elif inner_env:
                # Keep the square on the line where \qedhere sits (amsthm-like).
                body = body.replace("\\qedhere", "\\qquad\\square")
            else:
                body = body.replace("\\qedhere", "")
        anchor = ""
        qed_tag = ""
        if name == "equation":
            self.eq_counter += 1
            display = f"{self.eq_prefix}{self.eq_counter}"
            for key in label_keys:
                self.labels[key.strip()] = ("eq", display)
            if has_qedhere:
                body = body.rstrip() + " \\;\\square"
            body = body.rstrip() + f" \\tag{{{display}}}"
            anchor = f' id="eq-{_anchor_slug(display)}"'
        else:
            if label_keys and not self._collecting:
                self.warnings.append(
                    f"\\label in {{{name}}}: equation numbers in this "
                    "environment are not preserved in HTML; references will "
                    "not resolve."
                )
            if has_qedhere and not inner_env:
                qed_tag = " \\tag*{$\\square$}"
        if inner_env:
            tex = f"\\[\\begin{{{inner_env}}}{body}\\end{{{inner_env}}}{qed_tag}\\]"
        else:
            tex = f"\\[{body}{qed_tag}\\]"
        marks = "".join(
            f'<sup class="fn"><a href="#fn-{k}" id="fnref-{k}">{k}</a></sup>'
            for k in range(len(self.footnotes) - len(mathnotes) + 1,
                           len(self.footnotes) + 1)
        )
        return f'<div class="math-display"{anchor}>{esc(tex)}</div>{marks}'

    def _foldeq_html(self, n) -> str:
        """foldeq/foldeq*: emit the raw body (with \\fold markers and the &
        anchor intact) in a data-tex attribute; the fold script in the page
        template picks a fold level and renders it with KaTeX."""
        name = n.environmentname
        env_text = self.text[n.pos : n.pos + n.len]
        body = env_text[
            len(f"\\begin{{{name}}}") : env_text.rfind(f"\\end{{{name}}}")
        ]
        body, mathnotes = _extract_math_footnotes(body)
        for note in mathnotes:
            self.footnotes.append(self.convert_fragment(note))
        label_keys = re.findall(r"\\label\s*\{([^{}]*)\}", body)
        body = re.sub(r"\\label\s*\{[^{}]*\}", "", body)
        if "\\qedhere" in body:
            self._saw_qedhere = True
            body = body.replace("\\qedhere", "")
            if not self._in_solution:  # no qed marks inside HTML solutions
                body = body.rstrip() + " \\;\\square"
        anchor = ""
        tag = ""
        if name == "foldeq":
            self.eq_counter += 1
            display = f"{self.eq_prefix}{self.eq_counter}"
            for key in label_keys:
                self.labels[key.strip()] = ("eq", display)
            tag = f"\\tag{{{display}}}"
            anchor = f' id="eq-{_anchor_slug(display)}"'
        elif label_keys and not self._collecting:
            self.warnings.append(
                f"\\label in {{{name}}}: equation numbers in this "
                "environment are not preserved in HTML; references will "
                "not resolve."
            )
        body = " ".join(body.split())
        marks = "".join(
            f'<sup class="fn"><a href="#fn-{k}" id="fnref-{k}">{k}</a></sup>'
            for k in range(len(self.footnotes) - len(mathnotes) + 1,
                           len(self.footnotes) + 1)
        )
        attr = html_mod.escape(body, quote=True)
        tag_attr = (f' data-tag="{html_mod.escape(tag, quote=True)}"'
                    if tag else "")
        return (f'<div class="math-display foldeq"{anchor}'
                f' data-tex="{attr}"{tag_attr}></div>{marks}')


FOOTNOTE_RE = re.compile(r"\\footnote\{((?:[^{}]|\{[^{}]*\})*)\}")


def _extract_math_footnotes(raw: str):
    """KaTeX cannot render \footnote inside math; pull the notes out."""
    notes = [m.group(1) for m in FOOTNOTE_RE.finditer(raw)]
    return _matrix_colspec_to_array(FOOTNOTE_RE.sub("", raw)), notes


# amsmath matrix environments with a column spec, \begin{bmatrix}[rr|r] ...
# (course preambles patch \env@matrix for this; stock amsmath accepts a
# single alignment letter).  KaTeX has no such option and typesets the "[r]"
# as the first entry.  A uniform alignment becomes KaTeX's starred form,
# \begin{bmatrix*}[r], which keeps native matrix spacing; anything else
# (dividers, mixed alignments) becomes the equivalent delimited array.
MATRIX_DELIMS = {
    "matrix": ("", ""),
    "pmatrix": ("(", ")"),
    "bmatrix": ("[", "]"),
    "Bmatrix": ("\\{", "\\}"),
    "vmatrix": ("|", "|"),
    "Vmatrix": ("\\|", "\\|"),
}
MATRIX_OPT_RE = re.compile(
    r"\\begin\{(" + "|".join(MATRIX_DELIMS) + r")\}\s*\[([^\[\]{}]*)\]"
)


def _matrix_colspec_to_array(tex: str) -> str:
    """Rewrite \\begin{Xmatrix}[spec]...\\end{Xmatrix} as a delimited array."""
    matches = list(MATRIX_OPT_RE.finditer(tex))
    # Last match first: its body holds no further optioned matrix, and
    # earlier bodies see the already-rewritten text.
    for m in reversed(matches):
        name, spec = m.group(1), m.group(2).strip()
        begin_tok, end_tok = f"\\begin{{{name}}}", f"\\end{{{name}}}"
        depth, j = 1, m.end()
        while j < len(tex):
            if tex.startswith(begin_tok, j):
                depth += 1
                j += len(begin_tok)
            elif tex.startswith(end_tok, j):
                depth -= 1
                if depth == 0:
                    break
                j += len(end_tok)
            else:
                j += 1
        else:
            continue  # unbalanced; leave for KaTeX to complain about
        body = tex[m.end() : j]
        if spec and spec[0] in "lcr" and spec == spec[0] * len(spec):
            inner = f"\\begin{{{name}*}}[{spec[0]}]{body}\\end{{{name}*}}"
        else:
            left, right = MATRIX_DELIMS[name]
            inner = f"\\begin{{array}}{{{spec}}}{body}\\end{{array}}"
            if left:
                inner = f"\\left{left}{inner}\\right{right}"
        tex = tex[: m.start()] + inner + tex[j + len(end_tok) :]
    return tex


# ------------------------------------------------------------------- helpers

def _group_text(group) -> str:
    """Raw-ish text of a group node (chars, specials and simple macros).

    Specials such as `~` and `--` are kept as typed: this text is a URL, a
    label key, a color or a file name, where TeX reads them literally
    (\\url{https://host/~user/} must keep its tilde)."""
    out = []
    for c in group.nodelist or []:
        if isinstance(c, LatexCharsNode):
            out.append(c.chars)
        elif isinstance(c, LatexSpecialsNode):
            out.append(c.specials_chars)
        elif isinstance(c, LatexMacroNode) and c.macroname in CHAR_MACROS:
            out.append({"&amp;": "&"}.get(CHAR_MACROS[c.macroname], CHAR_MACROS[c.macroname]))
    return "".join(out)


# HTML that must not sit inside a <p>: what Flow.block() and the paragraph
# builder produce, as opposed to inline spans, math and text.
_BLOCK_HTML_RE = re.compile(
    r"\s*<(p|ol|ul|div|table|figure|blockquote|details|pre|h[1-6])\b"
)


def _edge_spaces(nodes) -> Tuple[str, str]:
    """(" " or "", " " or ""): whether the node list starts/ends with
    whitespace. A single newline counts (TeX reads it as a space); a
    paragraph break does not matter here because such content is emitted
    as a block anyway."""
    if not nodes:
        return "", ""
    first, last = nodes[0], nodes[-1]
    lead = (isinstance(first, LatexCharsNode) and first.chars[:1].isspace())
    trail = (isinstance(last, LatexCharsNode) and last.chars[-1:].isspace())
    return (" " if lead else ""), (" " if trail else "")


def _unwrap_single_p(html: str) -> str:
    m = re.fullmatch(r"<p>(.*)</p>", html, re.DOTALL)
    return m.group(1) if m and "<p>" not in m.group(1) else html


# A TeX tie `~` becomes &nbsp; (SPECIALS_MAP), but Charter, the default body
# font, draws U+00A0 twice as wide as its ordinary space on macOS, so
# "Theorem~\ref{...}" showed a double-width gap.  _nowrap_ties puts the two
# tied words in a no-wrap span with an ordinary space instead, which keeps
# them on one line in any font.  (A word joiner after a plain space does not
# work: Chrome still breaks after the space.)  The right side may be a link,
# as \ref produces.  A tie whose neighbor is not a plain word or link, or
# whose words hold an odd number of `$` (wrapping them would cut inline math
# in two), keeps its &nbsp;.
_TIE_WORD = r"(?:(?!&nbsp;)[^\s<>\"=])+"
_TIE_RE = re.compile(
    rf"(?<![^\s>])({_TIE_WORD})((?:&nbsp;(?:<a\b[^>]*>[^<]*</a>|{_TIE_WORD}))+)"
)
_TIE_OPAQUE_RE = re.compile(
    r"(<script\b.*?</script>|<style\b.*?</style>|<pre\b.*?</pre>)", re.S
)


def _nowrap_ties(html: str) -> str:
    def text_only(chunk: str) -> str:
        out, pos = [], 0
        for m in _TIE_RE.finditer(chunk):
            # Skip a tie inside a tag (an attribute value) or one that would
            # cut inline math in two.
            if (chunk.rfind("<", 0, m.start()) > chunk.rfind(">", 0, m.start())
                    or re.sub(r"<[^>]*>", "", m.group(0)).count("$") % 2):
                continue
            joined = m.group(1) + m.group(2).replace("&nbsp;", " ")
            out += [chunk[pos:m.start()], f'<span class="nw">{joined}</span>']
            pos = m.end()
        return "".join(out) + chunk[pos:]

    if "&nbsp;" not in html:
        return html
    # split() alternates text and opaque blocks.
    return "".join(
        p if i % 2 else text_only(p)
        for i, p in enumerate(_TIE_OPAQUE_RE.split(html)))


def anchor_slug(s: Optional[str]) -> str:
    """The form a number or title takes inside an element id."""
    return _anchor_slug(s)


def _anchor_slug(s: Optional[str]) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "-", s or "").strip("-")


def _apply_accent(inner: str, combining: str) -> str:
    """Apply a combining accent to the first character of (possibly escaped)
    HTML text, normalizing to a precomposed character."""
    if not inner:
        return inner
    m = re.match(r"&[a-zA-Z]+;|&#\d+;|.", inner, re.DOTALL)
    first = m.group(0)
    rest = inner[m.end():]
    if len(first) == 1:
        first = unicodedata.normalize("NFC", first + combining)
        return first + rest
    return inner


def _alt_from_filename(fname: str) -> str:
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", fname.rsplit("/", 1)[-1])
    return stem.replace("_", " ").replace("-", " ")


# The code listings' Copy button: the usual two-sheets icon, and a check
# shown for a moment once the code is on the clipboard.
_ICON_ATTRS = ('viewBox="0 0 24 24" width="16" height="16" fill="none" '
               'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
               'stroke-linejoin="round" aria-hidden="true" focusable="false"')
COPY_ICON = (f'<svg class="icon-copy" {_ICON_ATTRS}>'
             '<rect x="9" y="9" width="13" height="13" rx="2"/>'
             '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
             '</svg>')
DONE_ICON = (f'<svg class="icon-done" {_ICON_ATTRS}>'
             '<path d="M20 6 9 17l-5-5"/></svg>')


def _roman(n: int) -> str:
    out = ""
    for value, numeral in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"),
                           (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                           (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= value:
            out += numeral
            n -= value
    return out


def _alph(n: int) -> str:
    return chr(ord("a") + n - 1) if 1 <= n <= 26 else str(n)


def _enum_ref(vals: List[int], level: int) -> str:
    """What \\ref prints for a plain enumerate entry, with LaTeX's default
    counters: 3 at the top level, then 3b, 3(b)ii and 3(b)iiD below it."""
    vals = (vals + [0, 0, 0, 0])[:4]
    if level <= 1:
        return str(vals[0])
    if level == 2:
        return f"{vals[0]}{_alph(vals[1])}"
    if level == 3:
        return f"{vals[0]}({_alph(vals[1])}){_roman(vals[2])}"
    return f"{vals[0]}({_alph(vals[1])}){_roman(vals[2])}{_alph(vals[3]).upper()}"


def _parse_item_label(label: Optional[str]) -> Optional[Tuple[str, Optional[int]]]:
    """Parse '2.', '(a)', 'iii.' → (ol type, value).  None if unparseable."""
    if label is None:
        return ("1", None)
    text = re.sub(r"<[^>]+>", "", label).strip()
    m = re.fullmatch(r"\(?(\d+)[.)]?\)?", text)
    if m:
        return ("1", int(m.group(1)))
    m = re.fullmatch(r"\(?([a-z])[.)]?\)?", text)
    if m:
        return ("a", ord(m.group(1)) - ord("a") + 1)
    m = re.fullmatch(r"\(?([A-Z])[.)]?\)?", text)
    if m:
        return ("A", ord(m.group(1)) - ord("A") + 1)
    return None
