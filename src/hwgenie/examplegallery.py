"""Opt-in example galleries, preserving the renderer's original source blocks.

course.yml: example_galleries: sec-a-gallery-of-metric-spaces
The value is a comma-separated list of heading IDs. Each example and its
following discussion become one slide, up to the next example or section.
PDF sources are untouched; without JS, and when printing, every slide is shown.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
from html.parser import HTMLParser
import re
from typing import List, Tuple


@dataclass
class Block:
    start: int
    end: int
    tag: str
    attrs: dict
    text: str = ""


class Blocks(HTMLParser):
    """Find top-level element offsets without serializing or changing their HTML."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.offsets = [0]
        for match in re.finditer("\n", source):
            self.offsets.append(match.end())
        self.stack: List[str] = []
        self.blocks: List[Block] = []
        self.current = None
        self.feed(source)

    def position(self):
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def handle_starttag(self, tag, attrs):
        start = self.position()
        if not self.stack:
            self.current = Block(start, start, tag, dict(attrs))
        if tag in self.VOID:
            if not self.stack:
                self.current.end = start + len(self.get_starttag_text())
                self.blocks.append(self.current)
                self.current = None
            return
        self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if not self.stack:
            start = self.position()
            self.blocks.append(Block(start, start + len(self.get_starttag_text()),
                                     tag, dict(attrs)))

    def handle_endtag(self, tag):
        if not self.stack:
            return
        if self.stack[-1] != tag:
            return
        self.stack.pop()
        if not self.stack:
            self.current.end = self.source.index(">", self.position()) + 1
            self.blocks.append(self.current)
            self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current.text += data


def _plain(source: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", source)).strip()


def _example_title(source: str):
    head = re.search(r'<p class="thm-head">(.*?)</p>', source, re.S)
    if not head or not re.match(r"Example(?:\s|$)", _plain(head[1])):
        return None
    note = re.search(r'<span class="thm-note">(.*?)</span>', head[1], re.S)
    return _plain(note[1]).strip("()") if note else _plain(head[1])


def _marker_only(block: Block) -> bool:
    # Preserve source-map marker paragraphs with the block they introduce.
    # They are absent in a normal hwgenie build.
    return block.tag == "p" and bool(re.fullmatch(
        r"(?:\s|[\ue000-\uf8ff]\d*[\ue000-\uf8ff])+", block.text))


def group_examples(body: str, heading_ids: str) -> Tuple[str, bool]:
    """Wrap configured sections without changing the HTML inside any slide."""
    wanted = {s.strip() for s in heading_ids.split(",") if s.strip()}
    if not wanted:
        return body, False
    blocks = Blocks(body).blocks
    replacements = []
    for i, heading in enumerate(blocks):
        if heading.attrs.get("id") not in wanted or heading.tag not in {
                "h1", "h2", "h3", "h4", "h5", "h6"}:
            continue
        stop = next((j for j in range(i + 1, len(blocks))
                     if re.fullmatch(r"h[1-6]", blocks[j].tag)
                     and int(blocks[j].tag[1]) <= int(heading.tag[1])), len(blocks))
        examples = []
        for j in range(i + 1, stop):
            block = blocks[j]
            if "thmblock" not in block.attrs.get("class", "").split():
                continue
            title = _example_title(body[block.start:block.end])
            if title is not None:
                first = j - 1 if j > i + 1 and _marker_only(blocks[j - 1]) else j
                examples.append((blocks[first].start, title))
        if len(examples) < 2:
            continue
        end = blocks[stop].start if stop < len(blocks) else len(body)
        if stop > i + 1 and _marker_only(blocks[stop - 1]):
            end = blocks[stop - 1].start
        gallery_id = "gallery-" + heading.attrs["id"]
        e = html.escape
        slides = []
        for k, (start, title) in enumerate(examples):
            finish = examples[k + 1][0] if k + 1 < len(examples) else end
            slides.append(
                f'<section class="example-gallery-item" '
                f'data-example-title="{e(title, quote=True)}" '
                f'id="{e(gallery_id, quote=True)}-item-{k + 1}">\n'
                + body[start:finish]
                + "</section>\n")
        replacement = (
            f'<section class="example-gallery" id="{e(gallery_id, quote=True)}" '
            f'aria-label="Examples" data-example-gallery>\n'
            '<div class="example-gallery-items">\n'
            + "".join(slides) + "</div>\n</section>\n")
        replacements.append((examples[0][0], end, replacement))
    # Configurations naming nested sections must not produce overlapping edits.
    accepted = []
    for change in sorted(replacements):
        if not accepted or change[0] >= accepted[-1][1]:
            accepted.append(change)
    for start, end, replacement in reversed(accepted):
        body = body[:start] + replacement + body[end:]
    return body, bool(accepted)


def enhance_page(page: str) -> str:
    """Self-contained assets work in ArithFlow, exported HTML, and course sites."""
    page = page.replace("</head>", "<style>" + CSS + "</style>\n</head>", 1)
    return page.replace("</body>", "<script>" + JS + "</script>\n</body>", 1)


CSS = r"""
/* Example gallery: use the surrounding notes' typography and theme tokens. */
.example-gallery { min-width: 0; }
.example-gallery.is-ready {
  margin: 1.6rem 0 2rem;
  border: 1px solid var(--border);
  border-radius: 0;
  background: var(--bg);
  scroll-margin-top: 5rem;
}
.example-gallery-toolbar {
  padding: .45rem 1.1rem .55rem;
  border-bottom: 1px solid var(--border);
  border-radius: 0;
  background: var(--card-bg);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
}
/* The toolbar stays in view while the reader scrolls through a long example,
   just below the page's slide-in bar when that is showing, and leaves with
   the gallery once its last lines scroll past. */
.example-gallery.is-ready > .example-gallery-toolbar {
  position: sticky; top: var(--example-gallery-top, 0px); z-index: 20;
  transition: top .18s ease;
}
.example-gallery-bar {
  display: grid; grid-template-columns: auto minmax(0, 1fr);
  align-items: center; gap: .8rem; position: relative;
}
.example-gallery-label {
  color: var(--muted); white-space: nowrap;
  font-size: .72rem; line-height: 1.4; font-weight: 650;
  letter-spacing: .09em; text-transform: uppercase;
}
.example-gallery-progress { display: flex; align-items: center; justify-content: center; gap: 5px; margin-top: .15rem; }
.example-gallery-progress span { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); opacity: .35; }
.example-gallery-progress span.is-current { background: var(--accent); opacity: 1; }
.example-gallery-navigation {
  display: grid; grid-template-columns: 44px minmax(0, 1fr) 44px; gap: .55rem;
  align-items: stretch; min-width: 0;
}
.example-gallery button {
  font: inherit; color: var(--fg); border: 0;
  background: transparent; border-radius: 0; min-height: 44px;
  cursor: pointer;
}
.example-gallery-navigation > button {
  width: 44px; padding: 0; display: grid; place-items: center;
  color: var(--accent);
}
.example-gallery-navigation > button svg { width: 20px; height: 20px; }
.example-gallery-navigation > button[aria-disabled="true"] { opacity: .35; cursor: default; }
.example-gallery-navigation > button:not([aria-disabled="true"]):hover,
.example-gallery-trigger:hover { background: var(--hover-bg); }
.example-gallery-picker { min-width: 0; display: flex; }
.example-gallery .example-gallery-trigger {
  width: 100%; min-width: 0; padding: .5rem .35rem;
  display: grid; grid-template-columns: minmax(0, 1fr) 16px;
  align-items: center; gap: .6rem; text-align: center;
  font-size: .94rem; line-height: 1.4; font-weight: 550;
}
.example-gallery-trigger > svg {
  width: 16px; height: 16px; pointer-events: none; color: var(--muted);
}
.example-gallery-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.example-gallery-trigger[aria-expanded="true"] > svg { transform: rotate(180deg); }
.example-gallery-menu {
  position: absolute; z-index: 30; top: calc(100% + .9rem); left: 0; right: 0;
  padding: .35rem 0; margin: 0; border: 1px solid var(--border);
  border-top: 2px solid var(--accent); border-radius: 0;
  background: var(--bg); box-shadow: 0 8px 20px rgb(0 0 0 / 12%);
  max-height: min(26rem, 60vh); overflow-y: auto; overscroll-behavior: contain;
}
.example-gallery-menu[hidden] { display: none; }
.example-gallery-menu.opens-up { top: auto; bottom: calc(100% + .65rem); }
.example-gallery .example-gallery-option {
  width: 100%; display: grid; grid-template-columns: 1.6rem minmax(0, 1fr) 16px;
  align-items: center; gap: .55rem; padding: .65rem .9rem;
  text-align: left; font-size: .9rem; line-height: 1.4; font-weight: 450;
}
.example-gallery-option-number { color: var(--muted); font-size: .75rem; font-variant-numeric: tabular-nums; }
.example-gallery-option > svg { width: 16px; height: 16px; visibility: hidden; }
.example-gallery-option[aria-checked="true"] { color: var(--accent); font-weight: 600; }
.example-gallery-option[aria-checked="true"] > svg { visibility: visible; }
.example-gallery-option:hover, .example-gallery-option:focus { background: var(--hover-bg); }
.example-gallery button:focus-visible {
  outline: 2px solid var(--accent); outline-offset: -2px;
}
.example-gallery.is-ready .example-gallery-item { padding: 1.3rem 1.4rem 1.2rem; min-width: 0; }
.example-gallery.is-ready .example-gallery-item[hidden] { display: none; }
.example-gallery.is-ready .example-gallery-item > .thmblock:first-of-type {
  padding: 0; margin: 0; background: transparent;
}
.example-gallery.is-ready .example-gallery-item > :last-child { margin-bottom: 0; }
.example-gallery.is-ready .example-gallery-item > .thmblock:first-of-type > .thm-head {
  margin-bottom: 1rem;
}
.example-gallery.is-ready .example-gallery-item .katex-display { max-width: 100%; overflow-x: auto; overflow-y: hidden; padding: .12rem 0; }
.example-gallery.is-ready .example-gallery-item .thmblock { border-radius: 0; }
.example-gallery-sr {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0;
}
@media (max-width: 480px) {
  .example-gallery-toolbar { padding: .35rem .7rem .45rem; }
  .example-gallery-bar { gap: .35rem; }
  .example-gallery-navigation { gap: .15rem; }
  .example-gallery .example-gallery-trigger { font-size: 16px; }
  .example-gallery .example-gallery-option { font-size: 16px; padding: .65rem .7rem; }
  .example-gallery.is-ready .example-gallery-item { padding: 1rem .9rem; }
}
@media print {
  .example-gallery.is-ready { border: 0; box-shadow: none; margin: 0; }
  .example-gallery-toolbar, .example-gallery-sr { display: none !important; }
  .example-gallery.is-ready .example-gallery-item[hidden],
  .example-gallery.is-ready .example-gallery-item { display: block !important; padding: 0; border: 0; }
  .example-gallery.is-ready .example-gallery-item > .thmblock:first-of-type { padding: 1.05rem 1.25rem; margin: 1.5rem 0; }
}
"""


JS = r"""
(function () {
  "use strict";
  if (window.hwgenieExampleGalleries) return;
  const saved = new Map();
  const controllers = new Map();
  const arrow = (direction) => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + (direction === 'left' ? 'M14 6l-6 6 6 6' : 'M10 6l6 6-6 6') + '"/></svg>';

  function memory(gallery) {
    if (saved.has(gallery.id)) return saved.get(gallery.id);
    try { return JSON.parse(sessionStorage.getItem('example-gallery:' + location.pathname + ':' + gallery.id) || 'null'); }
    catch (_) { return null; }
  }

  function fitMath(slide) {
    // Finish layout before ArithFlow restores its reading-position anchor.
    if (typeof window.fitFolds === 'function') window.fitFolds(slide);
    slide.querySelectorAll('.katex-display:not(.foldeq .katex-display)').forEach(function (el) {
      el.style.fontSize = '';
    });
  }

  function initialize(gallery) {
    if (gallery.dataset.galleryReady === 'true') return;
    const items = gallery.querySelector('.example-gallery-items');
    const slides = Array.from(items.children).filter(el => el.classList.contains('example-gallery-item'));
    if (slides.length < 2) return;
    gallery.querySelectorAll(':scope > .example-gallery-toolbar, :scope > .example-gallery-sr').forEach(el => el.remove());
    const titles = slides.map((slide, i) => slide.dataset.exampleTitle || 'Example ' + (i + 1));
    const remembered = memory(gallery);
    let index = remembered ? titles.indexOf(remembered.title) : 0;
    if (index < 0) index = Math.min(Math.max(remembered.index || 0, 0), slides.length - 1);

    const toolbar = document.createElement('div');
    toolbar.className = 'example-gallery-toolbar';
    toolbar.innerHTML = '<div class="example-gallery-bar"><span class="example-gallery-label">Examples</span><div class="example-gallery-navigation"><button type="button" class="example-gallery-prev" aria-label="Previous example" title="Previous example">' + arrow('left') + '</button><div class="example-gallery-picker"><button type="button" class="example-gallery-trigger" aria-haspopup="menu" aria-expanded="false"><span class="example-gallery-title"></span><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m5 7 5 5 5-5"/></svg></button><div class="example-gallery-menu" role="menu" aria-label="Choose an example" hidden></div></div><button type="button" class="example-gallery-next" aria-label="Next example" title="Next example">' + arrow('right') + '</button></div></div><div class="example-gallery-progress" aria-hidden="true"></div>';
    const picker = toolbar.querySelector('.example-gallery-picker');
    const trigger = picker.querySelector('.example-gallery-trigger');
    const titleText = trigger.querySelector('.example-gallery-title');
    const menu = picker.querySelector('.example-gallery-menu');
    menu.id = gallery.id + '-menu';
    trigger.setAttribute('aria-controls', menu.id);
    titles.forEach((title, i) => {
      const option = document.createElement('button');
      option.type = 'button'; option.className = 'example-gallery-option';
      option.setAttribute('role', 'menuitemradio'); option.tabIndex = -1;
      option.innerHTML = '<span class="example-gallery-option-number" aria-hidden="true"></span><span class="example-gallery-option-title"></span><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m4 10 4 4 8-8"/></svg>';
      option.querySelector('.example-gallery-option-number').textContent = String(i + 1).padStart(2, '0');
      option.querySelector('.example-gallery-option-title').textContent = title;
      option.addEventListener('click', () => { choose(i, true); closePicker(true); });
      menu.append(option);
    });
    const options = Array.from(menu.children);
    let menuIndex = index;
    let search = '', searchTime = 0;
    function focusOption(value) {
      menuIndex = (value + options.length) % options.length;
      options[menuIndex].focus({preventScroll: true});
      // Scroll only the option list, never the reader's place in the notes.
      const item = options[menuIndex].getBoundingClientRect();
      const box = menu.getBoundingClientRect();
      if (item.top < box.top) menu.scrollTop -= box.top - item.top;
      else if (item.bottom > box.bottom) menu.scrollTop += item.bottom - box.bottom;
    }
    function openPicker() {
      menu.hidden = false; trigger.setAttribute('aria-expanded', 'true');
      menu.classList.remove('opens-up');
      const below = window.innerHeight - menu.getBoundingClientRect().top - 12;
      const above = toolbar.querySelector('.example-gallery-navigation').getBoundingClientRect().top - 12;
      const upwards = below < 180 && above > below;
      menu.classList.toggle('opens-up', upwards);
      menu.style.maxHeight = Math.max(100, Math.min(416, window.innerHeight * .6, upwards ? above : below)) + 'px';
      search = ''; focusOption(index);
    }
    function closePicker(restoreFocus) {
      menu.hidden = true; trigger.setAttribute('aria-expanded', 'false');
      if (restoreFocus) trigger.focus({preventScroll: true});
    }
    trigger.addEventListener('click', () => { if (menu.hidden) openPicker(); else closePicker(false); });
    trigger.addEventListener('keydown', event => {
      if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
      event.preventDefault(); event.stopPropagation(); openPicker();
    });
    menu.addEventListener('keydown', event => {
      event.stopPropagation();
      const steps = {ArrowDown: menuIndex + 1, ArrowUp: menuIndex - 1, Home: 0, End: options.length - 1};
      if (event.key in steps) { event.preventDefault(); focusOption(steps[event.key]); }
      else if (event.key === 'Escape') { event.preventDefault(); closePicker(true); }
      else if (event.key === 'Tab') {
        // Return to the trigger before the browser advances focus out of the menu.
        closePicker(true);
      } else if (event.key.length === 1 && event.key !== ' ' && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        const now = Date.now();
        search = now - searchTime > 700 ? event.key.toLowerCase() : search + event.key.toLowerCase();
        searchTime = now;
        for (let offset = 1; offset <= titles.length; offset++) {
          const candidate = (menuIndex + offset) % titles.length;
          if (titles[candidate].toLowerCase().startsWith(search)) { focusOption(candidate); break; }
        }
      }
    });
    picker.addEventListener('focusout', event => {
      if (!picker.contains(event.relatedTarget)) closePicker(false);
    });
    const previous = toolbar.querySelector('.example-gallery-prev');
    const next = toolbar.querySelector('.example-gallery-next');
    items.id = gallery.id + '-items';
    [previous, next].forEach(el => el.setAttribute('aria-controls', items.id));
    const progress = toolbar.querySelector('.example-gallery-progress');
    slides.forEach(() => progress.append(document.createElement('span')));
    const live = document.createElement('div');
    live.className = 'example-gallery-sr'; live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite'); live.setAttribute('aria-atomic', 'true');
    gallery.prepend(toolbar); gallery.append(live);
    gallery.setAttribute('role', 'region'); gallery.setAttribute('aria-roledescription', 'carousel');
    slides.forEach((slide, i) => {
      slide.setAttribute('role', 'group'); slide.setAttribute('aria-roledescription', 'slide');
      slide.setAttribute('aria-label', (i + 1) + ' of ' + slides.length + ': ' + titles[i]);
    });

    function remember() {
      const state = {title: titles[index], index: index};
      saved.set(gallery.id, state);
      try { sessionStorage.setItem('example-gallery:' + location.pathname + ':' + gallery.id, JSON.stringify(state)); }
      catch (_) {}
    }

    function show(announce) {
      slides.forEach((slide, i) => { slide.hidden = i !== index; });
      titleText.textContent = titles[index];
      trigger.setAttribute('aria-label', 'Choose an example: ' + titles[index]);
      options.forEach((option, i) => option.setAttribute('aria-checked', String(i === index)));
      previous.setAttribute('aria-disabled', String(index === 0));
      next.setAttribute('aria-disabled', String(index === slides.length - 1));
      Array.from(progress.children).forEach((el, i) => el.classList.toggle('is-current', i === index));
      if (announce) live.textContent = 'Example ' + (index + 1) + ' of ' + slides.length + ': ' + titles[index];
      remember();
      fitMath(slides[index]);
    }

    function choose(value, announce) {
      index = Math.max(0, Math.min(value, slides.length - 1));
      show(announce);
      // A reader who switched examples from the stuck toolbar, partway down
      // a long example, starts the new one at its beginning.
      if (announce) {
        const top = gallery.getBoundingClientRect().top - stickyTop();
        if (top < 0) window.scrollBy(0, top);
      }
    }
    previous.addEventListener('click', () => { if (index > 0) choose(index - 1, true); });
    next.addEventListener('click', () => { if (index < slides.length - 1) choose(index + 1, true); });
    // Navigation buttons offer Left/Right and Home/End without capturing
    // keys in the example picker or text editor.
    toolbar.addEventListener('keydown', event => {
      if (event.target !== previous && event.target !== next) return;
      const steps = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: slides.length - 1};
      if (!(event.key in steps)) return;
      event.preventDefault(); choose(steps[event.key], true);
    });
    gallery.dataset.galleryReady = 'true'; gallery.classList.add('is-ready');
    controllers.set(gallery.id, {gallery, picker, closePicker, reveal: target => {
      const i = slides.findIndex(slide => slide === target || slide.contains(target));
      if (i !== -1 && i !== index) choose(i, false);
      return i !== -1;
    }});
    show(false);
  }

  // Sit flush below the notes' mobile navigation, or at the viewport top.
  // ArithFlow's compact tools menu lives in the margin and needs no gap.
  function stickyTop() {
    const bar = document.querySelector('.scrollbar.visible');
    return bar && getComputedStyle(bar).display !== 'none' ? bar.offsetHeight : 0;
  }
  function placeToolbars() {
    document.documentElement.style.setProperty('--example-gallery-top', stickyTop() + 'px');
  }
  function watchScrollbar() {
    placeToolbars();
    const bar = document.querySelector('.scrollbar');
    if (!bar || bar.dataset.galleryWatched) return;
    bar.dataset.galleryWatched = 'true';
    new MutationObserver(placeToolbars).observe(bar, {attributes: true, attributeFilter: ['class']});
  }

  function revealHash() {
    if (!location.hash) return;
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (_) { return; }
    const target = document.getElementById(id);
    if (!target) return;
    controllers.forEach(controller => {
      if (controller.reveal(target)) requestAnimationFrame(() => target.scrollIntoView({block: 'start'}));
    });
  }

  function boot() {
    controllers.forEach((controller, id) => { if (!controller.gallery.isConnected) controllers.delete(id); });
    document.querySelectorAll('[data-example-gallery]').forEach(initialize);
    watchScrollbar();
  }
  // ArithFlow measures its scroll anchors before adopting a fresh block.
  // Prepare the detached copy with the same visible slide and control sizes;
  // listeners are attached only after it becomes the live element.
  function prepare(event) {
    const root = event.detail && event.detail.root;
    if (!root) return;
    root.querySelectorAll('[data-example-gallery]').forEach(gallery => {
      const current = document.getElementById(gallery.id);
      if (!current || current.dataset.galleryReady !== 'true') return;
      const state = memory(current);
      if (!state) return;
      const slides = Array.from(gallery.querySelector('.example-gallery-items').children);
      let index = slides.findIndex(slide => slide.dataset.exampleTitle === state.title);
      if (index < 0) index = Math.min(Math.max(state.index || 0, 0), slides.length - 1);
      slides.forEach((slide, i) => { slide.hidden = i !== index; });
      gallery.classList.add('is-ready');
      const toolbar = current.querySelector(':scope > .example-gallery-toolbar');
      if (toolbar) gallery.prepend(toolbar.cloneNode(true));
    });
  }
  window.hwgenieExampleGalleries = {refresh: boot};
  function start() {
    boot();
    // Follow a deep link on initial navigation, not after every source edit.
    // ArithFlow restores its own reading position on a full-page reload.
    const navigation = performance.getEntriesByType('navigation')[0];
    if (!window.ARITHFLOW || !navigation || navigation.type !== 'reload') revealHash();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
  document.addEventListener('arithflow:patched', boot);
  document.addEventListener('arithflow:beforepatch', prepare);
  document.addEventListener('pointerdown', event => {
    controllers.forEach(controller => {
      if (!controller.picker.contains(event.target)) controller.closePicker(false);
    });
  });
  window.addEventListener('resize', () => {
    controllers.forEach(controller => controller.closePicker(false));
    placeToolbars();
  });
  window.addEventListener('hashchange', revealHash);
})();
"""
