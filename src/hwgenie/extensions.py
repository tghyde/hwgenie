"""Renderer extensions: elements the converter does not know, added from
outside it.

The converter (htmlgen) covers the LaTeX a course document is written in.
Anything beyond that -- an interactive figure, an embedded widget, a new
kind of block -- is an Extension: handlers for the macros and environments
it adds, and the markup its pages need in <head> or before </body>.  A page
that never uses an extension's elements carries none of its markup.

    from hwgenie.render import Extension, register

    def reveal(conv, node, flow):
        inner = Flow()
        conv.walk(node.nodelist, inner)
        flow.block(f'<details class="reveal">{inner.result()}</details>')

    register(Extension(name="reveal", envs={"reveal": reveal},
                       head="<style>.reveal{...}</style>"))

A course turns extensions on in course.yml:

    extensions: reveal, mypackage.widgets

Each entry is a registered name, one of hwgenie's own extensions
(``interactive``: figures the reader can drag, see interactive.py;
``checkpoint``: questions the reader answers, see checkpoint.py), or a
module to import that defines ``extension`` (one Extension) or
``extensions`` (several).  A caller of
build_html can also pass Extension objects directly.

Handlers
--------
A macro handler is called as ``handler(conv, nodes, i, flow)`` with the
macro at ``nodes[i]`` and returns the index of the next node to convert
(``conv.macro_args(nodes, i, count)`` returns the argument groups and that
index).  An environment handler is called as ``handler(conv, node, flow)``.
Either writes its HTML to ``flow`` (``flow.inline`` / ``flow.block``), and
may return ``NotImplemented`` to leave the element to the converter.

Handlers take precedence over the converter's own handling of the same
name, and run in both of its passes; ``conv.collecting`` is true in the
first, which only gathers \\label targets.  ``conv.raw(node)`` is a node's
source text, for an element whose content is not LaTeX.
``conv.starred_macro_args(nodes, i, count)`` is macro_args for a macro
with a starred form: (starred, groups, next index).  ``conv.source_dir``
is the folder of the document being built, or None.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Mapping, Tuple, Union

MacroHandler = Callable[..., object]   # (conv, nodes, i, flow) -> next index
EnvHandler = Callable[..., object]     # (conv, node, flow) -> None


class ExtensionError(ValueError):
    pass


@dataclass(frozen=True)
class Extension:
    name: str
    macros: Mapping[str, MacroHandler] = field(default_factory=dict)
    envs: Mapping[str, EnvHandler] = field(default_factory=dict)
    head: str = ""        # markup for <head> on pages that use the extension
    body_end: str = ""    # markup before </body> on those pages
    always: bool = False  # add head/body_end even when no handler ran


_REGISTRY: Dict[str, Extension] = {}

# Extensions that come with hwgenie, by the module that defines each.
# Imported only when a course asks for one.
BUILTIN = {"interactive": "hwgenie.interactive",
           "checkpoint": "hwgenie.checkpoint"}


def register(ext: Extension) -> Extension:
    """Make `ext` available by name (to course.yml's ``extensions:``)."""
    _REGISTRY[ext.name] = ext
    return ext


def registered() -> Dict[str, Extension]:
    return dict(_REGISTRY)


def _from_module(name: str) -> List[Extension]:
    try:
        mod = importlib.import_module(name)
    except ImportError as e:
        raise ExtensionError(
            f"Unknown extension '{name}': not registered, and not an "
            f"importable module ({e}).") from e
    found = getattr(mod, "extensions", None)
    if found is None:
        one = getattr(mod, "extension", None)
        found = [one] if one is not None else None
    if found is None:
        raise ExtensionError(
            f"Module '{name}' defines neither `extension` nor `extensions`.")
    return list(found)


def resolve(items: Iterable[Union[str, Extension]]) -> List[Extension]:
    """Extension objects for a mixed list of objects and names, in order,
    each extension once."""
    out: List[Extension] = []
    for item in items:
        if isinstance(item, Extension):
            found = [item]
        elif item in _REGISTRY:
            found = [_REGISTRY[item]]
        else:
            found = _from_module(BUILTIN.get(item, item))
        for ext in found:
            if all(ext.name != e.name for e in out):
                out.append(ext)
    return out


def config_names(cfg: Mapping[str, str]) -> List[str]:
    """The names listed under course.yml's ``extensions:`` key."""
    raw = cfg.get("extensions", "") or ""
    return [s for s in (p.strip() for p in raw.replace(";", ",").split(","))
            if s]


def handler_tables(extensions: Iterable[Extension]
                   ) -> Tuple[Dict[str, tuple], Dict[str, tuple]]:
    """({macro name: (extension, handler)}, the same for environments).
    When two extensions claim a name, the one listed first keeps it."""
    macros: Dict[str, tuple] = {}
    envs: Dict[str, tuple] = {}
    for ext in extensions:
        for name, fn in ext.macros.items():
            macros.setdefault(name, (ext, fn))
        for name, fn in ext.envs.items():
            envs.setdefault(name, (ext, fn))
    return macros, envs


def assets(extensions: Iterable[Extension], used: Iterable[str]
           ) -> Tuple[str, str]:
    """(head markup, end-of-body markup) for a page on which the extensions
    named in `used` handled something."""
    used = set(used)
    on = [e for e in extensions if e.always or e.name in used]
    return ("\n".join(e.head for e in on if e.head),
            "\n".join(e.body_end for e in on if e.body_end))
