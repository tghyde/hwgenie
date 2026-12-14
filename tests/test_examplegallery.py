"""Content/source-map regressions for the opt-in HTML gallery."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hwgenie.examplegallery import group_examples, enhance_page
from hwgenie.build import BuildResult, build_html
from hwgenie.metadata import Metadata


def example(number, title, text):
    return (f'<div class="thmblock" id="thm-{number}">'
            f'<p class="thm-head">Example {number} '
            f'<span class="thm-note">({title})</span></p>'
            f'<p>{text}</p></div>')


class ExampleGalleryTests(unittest.TestCase):
    def setUp(self):
        self.first = example('1.1', 'Euclidean space', 'First original paragraph.')
        self.second = example('1.2', 'Tree &amp; paths', 'Second original paragraph.')
        self.tail = '<div class="thmblock"><p class="thm-head">Definition 1.3</p><p>Ultrametric.</p></div><p>Infinite paths.</p>'
        self.body = ('<h3 id="sec-gallery">A gallery</h3><p>Introduction.</p>'
                     + self.first + self.second + self.tail
                     + '<h3 id="sec-next">Continuity</h3><p>Following text.</p>')

    def test_opt_in_only(self):
        for selector in ['', 'sec-other']:
            self.assertEqual(group_examples(self.body, selector), (self.body, False))

    def test_preserves_content_and_groups_tree_discussion(self):
        body, changed = group_examples(self.body, 'sec-gallery')
        self.assertTrue(changed)
        self.assertEqual(body.count('class="example-gallery-item"'), 2)
        for original in [self.first, self.second, self.tail]:
            self.assertEqual(body.count(original), 1)
        self.assertIn('data-example-title="Tree &amp; paths"', body)
        self.assertLess(body.index('Introduction.'), body.index('data-example-gallery'))
        self.assertLess(body.index(self.tail), body.index('</section>\n</div>\n</section>'))
        self.assertLess(body.index('</section>\n</div>\n</section>'), body.index('id="sec-next"'))
        self.assertNotIn(' hidden', body)

    def test_source_markers_stay_with_their_blocks(self):
        marked = self.body.replace(self.first, '<p>\ue00010\ue001</p>' + self.first)
        marked = marked.replace(self.second, '<p>\ue00020\ue001</p>' + self.second)
        marked = marked.replace('<h3 id="sec-next">', '<p>\ue00030\ue001</p><h3 id="sec-next">')
        body, changed = group_examples(marked, 'sec-gallery')
        self.assertTrue(changed)
        self.assertIn('item-1">\n<p>\ue00010\ue001</p>' + self.first, body)
        self.assertIn('item-2">\n<p>\ue00020\ue001</p>' + self.second, body)
        self.assertIn('</div>\n</section>\n<p>\ue00030\ue001</p><h3 id="sec-next">', body)

    def test_single_example_stays_ordinary(self):
        body = self.body.replace(self.second, '')
        self.assertEqual(group_examples(body, 'sec-gallery'), (body, False))

    def test_other_statement_is_not_an_example(self):
        body, _ = group_examples(self.body, 'sec-gallery')
        self.assertEqual(body.count('data-example-title='), 2)

    def test_titles_cannot_inject_attributes(self):
        body = self.body.replace('Euclidean space', '&quot; onmouseover=&quot;bad')
        result, _ = group_examples(body, 'sec-gallery')
        self.assertIn('data-example-title="&quot; onmouseover=&quot;bad"', result)

    def test_build_html_enables_assets_from_course_config(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'course.yml').write_text('example_galleries: sec-gallery\n')
            text = (r'\newtheorem{example}{Example}[section]' '\n'
                    r'\begin{document}\subsection*{Gallery}' '\n'
                    r'\begin{example}[One]First.\end{example}' '\n'
                    r'\begin{example}[Two]Second.\end{example}' '\n'
                    r'\end{document}')
            meta = Metadata(doc_type='lesson',number='1',title='Test',course='Math',semester='Spring')
            result = BuildResult(meta=meta,out_dir=root)
            build_html(text, meta, False, root/'test.html', root, result)
            page = (root/'test.html').read_text()
            self.assertTrue(result.ok, result.errors)
            self.assertIn('data-example-gallery', page)
            self.assertIn('arithflow:patched', page)
            self.assertIn('@media print', page)
            self.assertIn('prefers', page)  # surrounding theme retains preference support


if __name__ == '__main__':
    unittest.main()
