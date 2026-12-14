"""The renderer: LaTeX source in, an HTML page out.

hwgenie is two things in one package.  The renderer turns a document into
a page; the course application (site, grading, feedback, collection,
course administration) is built on it.  This module is the renderer's
public face.  Code outside hwgenie -- another tool that renders the same
documents -- should import from here and from nowhere else in the package,
so that everything else stays free to change.

    Converting      HtmlConverter, Flow, esc, anchor_slug
    Building pages  build_html, BuildResult, render_page, katex_block,
                    extract_macros, read_preamble, make_variants
    Extending       Extension, register, ExtensionError

Two ways to render something the converter does not:

  * An Extension adds elements (macros, environments, and the scripts and
    styles they need) to any document.  See extensions.py.
  * A subclass of HtmlConverter, passed to build_html as `converter`,
    changes how a whole kind of document is numbered or laid out.

The modules behind this face are htmlgen, htmltemplate, katexmacros,
prerender, texscan, transforms, tikzsvg, extensions and build, with the
small modules build leans on (compile, courseconfig, metadata, themes,
examplegallery).  None of them imports the course application;
tests/test_render_api.py holds that line.
"""

from __future__ import annotations

from .build import BuildResult, build_html, make_variants, read_preamble
from .extensions import Extension, ExtensionError, register, registered
from .htmlgen import Flow, HtmlConverter, anchor_slug, esc
from .htmltemplate import katex_block, render_page
from .katexmacros import extract_macros

__all__ = [
    "HtmlConverter", "Flow", "esc", "anchor_slug",
    "build_html", "BuildResult", "render_page", "katex_block",
    "extract_macros", "read_preamble", "make_variants",
    "Extension", "ExtensionError", "register", "registered",
]
