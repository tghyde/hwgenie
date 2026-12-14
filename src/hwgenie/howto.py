"""The instructor how-to page: the Moodle round trip, extra credit,
and the external grading server, served at /grading/howto (local app
only — the page documents instructor-only features, so grader-only
servers 404 it)."""

from __future__ import annotations

from .webstyle import BASE_CSS, KEEPALIVE_JS, nav_header


def render_howto() -> str:
    from .appicon import LAMP_SVG
    return (HOWTO_PAGE.replace("__NAV__", nav_header("grading"))
                      .replace("__KEEPALIVE__", KEEPALIVE_JS)
                      .replace("__LAMP__", LAMP_SVG))


HOWTO_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>hwGenie — grading how-to</title>
<link rel="icon" href="/icon-192.png">
<meta name="theme-color" content="#24589f">
<style>
__BASE__
  html, body { height: auto; min-height: 100%; }
  body { overflow: auto; display: block; }
  main { max-width: 680px; margin: 0 auto; padding: 1.75rem 1.25rem 5rem; }
  h1 { font-size: 1.35rem; margin: 0 0 .3rem; }
  .sub { color: var(--muted); margin: 0 0 1.4rem; }
  h2 { font-size: 1.02rem; letter-spacing: .05em; margin: 2.4rem 0 .7rem;
       padding-top: 1.3rem; border-top: 1px solid var(--border); }
  h3 { font-size: .92rem; margin: 1.3rem 0 .4rem; }
  p, li { line-height: 1.55; font-size: .92rem; }
  ol, ul { padding-left: 1.4rem; }
  li { margin: .35rem 0; }
  code { background: var(--code-bg); padding: .08rem .3rem;
         font-size: .85em; }
  .toc { background: var(--card-bg); padding: .8rem 1rem; }
  .toc a { color: var(--accent); text-decoration: none; }
  .toc a:hover { background: var(--hover-bg); }
  .toc li { margin: .2rem 0; }
  .note { background: var(--card-bg); border-left: 3px solid var(--accent);
          padding: .6rem .9rem; margin: .8rem 0; font-size: .88rem; }
  .warn { border-left-color: var(--alert); }
  b.ui { font-weight: 600; }
  [id] { scroll-margin-top: 4rem; }
</style>
</head>
<body>
__NAV__
<main>
  <h1>Grading how-to</h1>
  <p class="sub">The full round trip: Moodle &rarr; hwGenie &rarr; the
  graders &rarr; back to Moodle.</p>

  <div class="toc"><ul>
    <li><a href="#collect">1. Getting homework out of Moodle</a></li>
    <li><a href="#rubric">2. Setting up the rubric (and extra
      credit)</a></li>
    <li><a href="#server">3. Grading on the external server</a></li>
    <li><a href="#export">4. Exporting</a></li>
    <li><a href="#moodle">5. Returning everything to Moodle</a></li>
    <li><a href="#ec">6. Extra credit in the Moodle gradebook</a></li>
    <li><a href="#late">7. Late work and the course gradebook</a></li>
    <li><a href="#recon">8. Students who didn&rsquo;t use the
      template</a></li>
    <li><a href="#trouble">Troubleshooting</a></li>
  </ul></div>

  <h2 id="collect">1. Getting homework out of Moodle</h2>
  <ol>
    <li>In the Moodle assignment, open <b class="ui">View all
      submissions</b>.</li>
    <li>From the <b class="ui">Grading action</b> dropdown, choose
      <b class="ui">Download all submissions</b> &mdash; you get one big
      zip.</li>
    <li>Same dropdown, also choose <b class="ui">Download grading
      worksheet</b> &mdash; a <code>Grades-&hellip;.csv</code> file.
      (If you don&rsquo;t see the worksheet options, enable
      <b class="ui">Offline grading worksheet</b> and <b class="ui">
      Feedback files</b> under the assignment&rsquo;s Feedback types
      settings.)</li>
    <li>Make a folder for the assignment, e.g.
      <code>grading-lab/math221/ps01/</code> &mdash; easiest via
      <b class="ui">New assignment</b> under <b class="ui">Collect from
      Moodle</b> on the Grading tab: pick or name the course folder and
      name the problem set. The panel then fetches the assignment&rsquo;s
      <em>source</em> .tex itself &mdash; from the course clone next to the
      grading lab whose name starts with the course folder&rsquo;s
      (<code>math221</code> &rarr; <code>math221-fall2026/source/
      problem-sets/ps04/ps04.tex</code>) &mdash; into <code>build/</code>,
      and fills the <b class="ui">due</b> field from the source&rsquo;s
      <code>\hwdue</code> line (the year comes from the course&rsquo;s
      semester; edit the field if the source is wrong or says
      &ldquo;never&rdquo;). <b class="ui">Add files&hellip;</b> picks the
      zip and worksheet straight from Downloads and files them in
      <code>moodle-raw/</code>; it also takes a .tex if the fetch failed
      or you would rather graders saw the blank submission template than
      your solutions in the problem pane. Solutions never reach the
      student feedback either way.</li>
    <li>Collect, in Terminal from the <code>hwgenie</code> folder:
      <code>.venv/bin/hwgenie collect "&lt;zip&gt;" --dest
      "&lt;assignment&gt;/grading" --template "&lt;template.tex&gt;"</code>.
      The template enables the problem-statement pane and the
      solution-box count check; the report flags students who submitted
      no tex, didn&rsquo;t use the template, or uploaded several PDFs
      (pick the right one by copying it to
      <code>submissions/&lt;slug&gt;/submission.pdf</code>). The
      &ldquo;no tex&rdquo; and &ldquo;0 solution boxes&rdquo; flags are
      fixable &mdash; see <a href="#recon">section 8</a>.
      The due date is read from the source&rsquo;s <code>\hwdue</code>
      line when the template is the source; add <code>--due "2026-09-04
      23:59"</code> (course time) to say otherwise &mdash; see
      <a href="#late">Late work</a>.
      <em>Or skip Terminal:</em> paste the zip&rsquo;s path (and the due
      date) into <b class="ui">Collect from Moodle</b> on the Grading
      tab &mdash; with the layout above it finds the worksheet and the
      template itself.</li>
    <li><em>Late work arriving afterwards:</em> download the zip (and
      worksheet) from Moodle again and re-run the same
      <code>collect</code> command. Existing students are left exactly as
      they were; new ones are added and tagged &ldquo;added by a later
      collect&rdquo;; a student who re-uploaded after grading began is
      flagged but not replaced. The &#x21bb; button on the
      assignment&rsquo;s row on the Grading tab does the same re-collect
      with one click. Then push again (section 3) &mdash; a re-push
      never touches the graders&rsquo; work.</li>
    <li>Drop the <code>Grades-&hellip;.csv</code> worksheet into the
      grading folder (next to <code>manifest.json</code>). It carries the
      students&rsquo; email addresses and is what fills grades back into
      Moodle later.</li>
    <li>Write <code>rubric.yml</code> in the grading folder (next
      section) &mdash; without one every part is &ldquo;Part k&rdquo; out
      of 5.</li>
  </ol>

  <h2 id="rubric">2. Setting up the rubric (and extra credit)</h2>
  <p>The grading folder gets a <code>rubric.yml</code> with one line per
  solution box, labeled from the template&rsquo;s problems
  (<code>2.3</code> = problem 2, third box) and worth 5 points each.
  Parts the source marks <code>(Challenge)</code> &mdash; on the part&rsquo;s
  <code>\item</code>, or on the whole problem via
  <code>\begin{problem}[(Challenge)]</code> or its opening sentence, which
  marks every part &mdash; start out as extra credit; <b class="ui">From
  template</b> in the panel re-applies those marks and labels at any time.
  The easiest way to edit it is in the app: <b class="ui">Grading &rarr;
  Collect from Moodle &rarr; Rubric &amp; deadline</b> &mdash; pick the
  assignment, set the deadline, labels, points and extra credit, and
  <b class="ui">Save rubric</b>. The grader and the AI review pick the
  change up at once (reload an open grader tab; re-push an assignment the
  graders&rsquo; server already has). The file itself reads:</p>
  <ul>
    <li><code>- 2.3: 4</code> &mdash; part 2.3, out of 4 points.</li>
    <li><code>- 2.5: 3 ec</code> &mdash; an <b>extra credit</b> part: a
      trailing <code>ec</code> keeps its points out of the assignment
      total (Moodle refuses grades above an assignment&rsquo;s maximum),
      and exports them separately &mdash; see
      <a href="#ec">section 6</a>. EC parts show an
      <b class="ui">EC</b> badge while grading.</li>
    <li><code>- 2.1: 5 -&gt; 3</code> &mdash; <b>rescaled</b>: graders
      score part 2.1 out of 5, and the export counts it out of 3 (a 4
      becomes 2.4). Use it to reweight a set after grading has started:
      the feedback, the worksheet, extra credit, the late penalty and the
      course gradebook all use the rescaled points. In the panel this is
      the <b class="ui">Counts as</b> column (blank = the max).</li>
  </ul>
  <div class="note">The Moodle assignment&rsquo;s
  <b class="ui">Maximum grade</b> must equal the rubric&rsquo;s total
  <em>excluding</em> EC parts (with rescaled parts at their
  <b class="ui">Counts as</b> points). Moodle sets it to 100 on a new assignment
  and never changes it from an upload, so set it in the assignment&rsquo;s
  <b class="ui">Settings &rarr; Grade</b>. If grades are already
  uploaded, choose <b class="ui">Rescale existing grades: No</b>. The
  Rubric &amp; deadline panel compares the two against the worksheet
  under its total, and collect and the export warn you when they
  differ.</div>

  <h2 id="server">3. Grading on the external server</h2>
  <ol>
    <li>In <b class="ui">External Grading</b> on the Grading tab, pick
      the assignment and click <b class="ui">Push to server</b>.</li>
    <li>The graders (and you) grade it at the grading site &mdash; the
      <b class="ui">Open grading site &#8599;</b> link. Progress shows
      live in the assignment&rsquo;s row here; everything anyone enters
      is labeled with their name.</li>
    <li><b>Anonymous grading</b> (on by default; the
      <b class="ui">Anonymous</b> checkbox beside
      <b class="ui">Push to server</b>, or <code>"anonymous": false</code>
      in <code>~/.hwgenie/remote.json</code>): graders see
      <em>Student-01, Student-02, &hellip;</em> in an order shuffled
      afresh for every assignment. The push rewrites the server copy only
      &mdash; names, <code>\yourname</code> and collaborators come out of
      the tex, each PDF is rebuilt from that tex (so the title reads
      &ldquo;Student 13&rdquo;), and the Moodle worksheet and a
      reconstructed student&rsquo;s original tex stay home. The push log
      lists anything left to check by eye (a name typed into an answer, a
      PDF-only submission that can&rsquo;t be anonymized). The key never
      leaves your Mac: the row&rsquo;s <b class="ui">Key</b> button shows
      number &harr; student, your own hwGrader shows &ldquo;13 &middot;
      Ahn-Chloe&rdquo; with a <b class="ui">Go to #</b> box, and a pull
      maps the numbers back automatically. Each assignment keeps the
      setting of its first push; one already on the server under real
      names stays named.</li>
    <li>A blue <b class="ui">N new</b> badge in a row (and &ldquo;New
      grades to pull&rdquo; on the Grading page) means the graders have
      changed N students&rsquo; grades since your last pull;
      <b class="ui">&#10003; pulled</b> means there is nothing new.</li>
    <li>When grading is done, click <b class="ui">Pull grades</b> to
      merge their work into your local folder, part by part. The server
      only fills in parts that are empty locally &mdash; it never
      overrides a grade you have, however recently a grader edited it.
      Where your grade and the server&rsquo;s differ, yours is kept and
      a red <b class="ui">Review N</b> button appears in the row: it
      lists both versions side by side, with
      <b class="ui">Keep local</b> / <b class="ui">Use server</b> per
      part (<b class="ui">Use server</b> saves your old file to
      <code>grades/.pre-pull/</code> first). Each choice is saved with
      both grades, so later pulls don&rsquo;t ask again unless one of
      them changes. The review lives only in your local app &mdash;
      graders never see it.</li>
    <li><b class="ui">Overview</b> (next to Pull, and in the
      grader&rsquo;s header) shows how the assignment went: average per
      part with the feedback pages&rsquo; score pies, the distribution of
      totals, who did particularly well or struggled, and whether the
      totals have been recorded in the course gradebook yet.</li>
  </ol>
  <div class="note warn">While an assignment is on the server, grade it
  there rather than locally where you can; local fixes survive a pull,
  and any part whose grades differ is flagged for your review rather
  than overwritten. <b>Pull before you re-push</b> (a push mirrors your local
  copy over the server&rsquo;s &mdash; late submissions are fine to add
  this way, just pull first).</div>
  <p>Grading entirely on your own Mac works too, of course &mdash; skip
  the push/pull and grade under <b class="ui">Local Grading</b>.</p>

  <h2 id="export">4. Exporting</h2>
  <p>Open the assignment under <b class="ui">Local Grading</b> (after
  pulling) and click <b class="ui">Export</b> in the header &mdash; or run
  <code>hwgenie return &lt;folder&gt;</code>. Everything lands in the
  course repo, one folder per assignment &mdash; e.g.
  <code>math221-fall2026/returns/ps09/</code> &mdash; and the
  <b class="ui">Return files</b> button beside Export (or the
  <b class="ui">Return files folder</b> link on the course gradebook)
  opens it in Finder. The <code>returns/</code> folder carries its own
  <code>.gitignore</code>, so none of it is ever committed, pushed to
  GitHub or synced to Overleaf. (With no course clone next to the
  grading lab, the files go in the grading folder&rsquo;s
  <code>return/</code> instead.)</p>
  <ul>
    <li><code>moodle-feedback.zip</code> &mdash; per-student feedback
      pages for Moodle.</li>
    <li><code>grading-worksheet-upload.csv</code> &mdash; your worksheet
      with the Grade column filled in (base points only, never above the
      assignment max, after any late penalty; students held for a
      late-work discussion are left blank).</li>
    <li><code>extra-credit-upload.csv</code> &mdash; only when the rubric
      has EC parts: each student&rsquo;s EC points, matched by email.</li>
    <li><code>gradebook.csv</code> &mdash; per-part scores for your own
      records.</li>
  </ul>

  <h2 id="moodle">5. Returning everything to Moodle</h2>
  <p>Back on <b class="ui">View all submissions</b>, from the
  <b class="ui">Grading action</b> dropdown:</p>
  <ol>
    <li><b class="ui">Upload multiple feedback files in a zip</b> &rarr;
      <code>moodle-feedback.zip</code>. Each student gets their feedback
      page; this does <em>not</em> set grades.</li>
    <li><b class="ui">Upload grading worksheet</b> &rarr;
      <code>grading-worksheet-upload.csv</code>. This is what enters the
      grades.</li>
  </ol>

  <h2 id="ec">6. Extra credit in the Moodle gradebook</h2>
  <p>Moodle&rsquo;s own mechanism for points above an assignment&rsquo;s
  maximum is a separate gradebook item flagged as extra credit. One-time
  setup per assignment that has EC:</p>
  <ol>
    <li><b class="ui">Gradebook setup</b> &rarr; <b class="ui">Add grade
      item</b>: name it e.g. &ldquo;PS3 extra credit&rdquo;, maximum =
      the EC points available, same category as the homework.</li>
    <li>Edit the item&rsquo;s settings in its category and tick
      <b class="ui">Extra credit</b> (available under Natural
      aggregation). Earned points then add to students&rsquo; totals
      without raising the denominator.</li>
  </ol>
  <p>Then each week: <b class="ui">Grades &rarr; Import &rarr; CSV
  file</b>, upload <code>extra-credit-upload.csv</code>, and on the
  mapping page that follows set:</p>
  <ul>
    <li><b class="ui">Identify user by</b> &rarr; <b class="ui">Map
      from</b>: <b class="ui">Email address</b>; <b class="ui">Map
      to</b>: <b class="ui">Email address</b>. (Not <b class="ui">User
      ID</b> &mdash; that is Moodle&rsquo;s internal numeric id, which the
      CSV does not contain. &ldquo;Map to&rdquo; names the Moodle user
      field the CSV column is compared against, so it must match.)</li>
    <li><b class="ui">Grade item mappings</b> &rarr;
      <b class="ui">Email address</b>: <b class="ui">Ignore</b>;
      <b class="ui">Full name</b>: <b class="ui">Ignore</b>;
      <b class="ui">Extra credit</b>: the grade item you created above
      (e.g. &ldquo;PS3 extra credit&rdquo;).</li>
  </ul>
  <p>Click <b class="ui">Upload grades</b>. Moodle reports how many
  grades were imported; that count should equal the number of students
  in the CSV (the <b class="ui">Return</b> panel shows it).</p>

  <h2 id="late">7. Late work and the course gradebook</h2>
  <p>Moodle stamps every submission (&ldquo;Last modified
  (submission)&rdquo; in the worksheet, and the zip&rsquo;s file dates);
  <code>collect</code> records it per student. Give the assignment a
  deadline &mdash; the <b class="ui">Due</b> field in <b class="ui">Rubric
  &amp; deadline</b> (<a href="#rubric">section 2</a>),
  <code>collect --due "2026-09-04 23:59"</code>, or a
  <code>due: 2026-09-04 23:59</code> line in <code>rubric.yml</code>
  (the <b class="ui">Time zone</b> is <code>America/New_York</code> unless
  you change it) &mdash; and hwGrader shows a red <b class="ui">late</b>
  badge with the delay on every late student, in the sidebar and in both
  views. Graders see the badge; the decision is yours.</p>
  <p><b>The policy</b> (edit <code>policy</code> in the course
  <code>gradebook.json</code> to change it): each student&rsquo;s first
  late assignment within 72 h is free. After that, up to 24 h late costs
  5% of the possible points, 24&ndash;72 h costs 10%, and anything later
  is <em>held</em> &mdash; the worksheet grade is left blank until you
  decide. Part scores are never touched: graders grade the work as
  submitted and the penalty is applied to the total at export, where the
  feedback page tells the student what happened
  (&ldquo;Submitted 2 h after the deadline. This used your free late
  assignment&hellip;&rdquo;).</p>
  <p><b>Intervening.</b> On your own (local) hwGrader, the late line
  under a student&rsquo;s name has a dropdown: <b class="ui">Follow the
  policy</b>, <b class="ui">Use the free late</b>, <b class="ui">Apply
  the penalty</b>, <b class="ui">Waive</b> (a two-minutes-late grace),
  <b class="ui">Extension to&hellip;</b> (tiers then count from the new
  deadline), <b class="ui">Custom penalty&hellip;</b> (type the percent of
  the possible points to deduct &mdash; the way to grade held work after
  the conversation, e.g. 20% for a submission six days late), or
  <b class="ui">Hold</b>. Add a note if you like (it stays on your side;
  the student&rsquo;s feedback sheet states the penalty itself) and click
  <b class="ui">Save</b>. Decisions live in <code>late.json</code> in the
  grading folder &mdash; never pushed or pulled &mdash; so pulling grades
  cannot undo them.</p>
  <p><b>The gradebook.</b> Every export records each student&rsquo;s
  totals (after the policy), lateness and the action taken in
  <code>gradebook.json</code> one level above the assignment folders
  (e.g. <code>grading-lab/math221/</code>), with a <code>gradebook.csv</code>
  twin for spreadsheets, one entry per student (filed under the
  submission name, <code>Lastname-Firstname</code>, since Moodle&rsquo;s
  participant numbers change from one assignment to the next). It also
  remembers which assignment consumed the free late, which is how the
  next export knows the student no longer has one. The <b class="ui">Gradebook</b> button in the header
  shows it as a table. Exporting again after changing a decision
  updates the record (and releases the free late if you switched a
  student off it).</p>

  <h2 id="recon">8. Students who didn&rsquo;t use the template</h2>
  <p>hwGrader splits each student&rsquo;s tex into gradable parts by the
  template&rsquo;s solution boxes, so a student who skipped the template
  has no parts. The <code>collect</code> report flags the two cases:
  <b>no tex submitted</b> (they uploaded only a PDF) and <b>tex has 0
  solution boxes; template has N</b> (they wrote their own file). The fix
  is the same for both: get their answers into a <em>box file</em>,
  splice that into the blank template, install the result. The two
  helper scripts live in <code>.claude/skills/reconstruct-tex/</code>
  inside the HWGenie folder; run everything below from that folder.</p>
  <ol>
    <li><b>Get the blank submission template</b> &mdash; the
      &ldquo;submission&rdquo; .tex link on the problem set&rsquo;s page of
      the course site (e.g.
      <code>PS2-submission-Math301-Fall2026.tex</code>) &mdash; into the
      assignment&rsquo;s <code>build/</code> folder. It has to be the file
      the students got, with <code>%Write your solution here</code> in
      every box; your source file with the solutions in it won&rsquo;t
      work here.</li>
    <li><b>Make the box file</b>,
      <code>&lt;assignment&gt;/reconstructed/&lt;slug&gt;/boxes.tex</code>,
      one block per solution box in template order:
      <pre>%%% BOX 1
&lt;their answer to the first box&gt;
%%% BOX 2
&lt;their answer to the second box&gt;
...</pre>
      Boxes are numbered straight through the template (Problem 1a is
      box 1, 1b is box 2, Problem 2 is box 3, &hellip;), so match on the
      problem numbers, not on the order the student wrote things in. A
      part they skipped is a block holding only
      <code>% [no solution present]</code>. Three ways to fill it, by
      what the student gave you:
      <ul>
        <li><em>Their own .tex, organised as
          <code>\section{Problem 2}</code> with one <code>\item</code> per
          part</em> &mdash; the splitter does the whole job, this step and
          the next: <code>hwgenie/.venv/bin/python
          .claude/skills/reconstruct-tex/split_tex.py --student
          "&lt;their .tex&gt;" --template "&lt;template&gt;" --name "First
          Last" --source-pdf "&lt;their pdf&rsquo;s filename&gt;" --out
          "&lt;assignment&gt;/reconstructed/&lt;slug&gt;/submission.tex"</code>.
          If its item counts don&rsquo;t match the template&rsquo;s boxes
          it says so and writes nothing &mdash; use the next option.</li>
        <li><em>Their own .tex organised as unnumbered
          <code>\section{}</code> per problem with one
          <code>\subsection{}</code> per part</em> (the Overleaf
          blank-project habit) &mdash; same as above with
          <code>split_sections.py</code> in place of
          <code>split_tex.py</code>; it takes the same arguments.</li>
        <li><em>Their own .tex in any other shape</em> (problems as
          <code>\textbf{Problem 2.1}</code>, blockquotes, whatever) &mdash;
          open it beside the template and copy each answer into its
          block. Copy exactly: their wording, typos and mistakes stay, and
          only their headers and restated problem statements are left
          out. If they used a macro the template doesn&rsquo;t define, the
          compile in the next step tells you; write out what it expands
          to.</li>
        <li><em>PDF only</em> &mdash; in Claude Code, in the HWGenie
          folder, ask for the <code>reconstruct-tex</code> skill on the
          student&rsquo;s Moodle folder and the template. It transcribes
          the PDF into a box file, marking anything it can&rsquo;t read
          <code>\red{[not transcribed&hellip;]}</code>, and runs the next
          step. Transcribing by hand works too.</li>
      </ul></li>
    <li><b>Splice and compile:</b> <code>hwgenie/.venv/bin/python
      .claude/skills/reconstruct-tex/splice.py --template
      "&lt;template&gt;" --solutions
      "&lt;assignment&gt;/reconstructed/&lt;slug&gt;/boxes.tex" --name
      "First Last" --source-pdf "&lt;their pdf&rsquo;s filename&gt;" --out
      "&lt;assignment&gt;/reconstructed/&lt;slug&gt;/submission.tex"</code>
      (add <code>--collaborators "&hellip;"</code> if they listed any).
      It fills the template, stamps a RECONSTRUCTED header and their
      name, and compiles. On errors fix the LaTeX in the box file &mdash;
      never the maths &mdash; and run it again; then skim the PDF next to
      theirs.</li>
    <li><b>Install it:</b> <code>hwgenie/.venv/bin/hwgenie install-tex
      "&lt;assignment&gt;/grading" &lt;slug&gt;
      "&lt;assignment&gt;/reconstructed/&lt;slug&gt;/submission.tex"</code>.
      That drops it in as <code>submission.tex</code> (a file of their own
      is kept beside it as <code>original.tex</code>), tags the student
      <b class="ui">reconstructed tex</b> in hwGrader, recounts the boxes
      and clears the flag. If the assignment is already on the server,
      pull, then push again (section 3).</li>
  </ol>
  <div class="note">A reconstruction is a transcription, not the
  student&rsquo;s source &mdash; graders see the badge, and the PDF the
  student uploaded is still what they submitted. When a PDF-only
  student&rsquo;s reconstruction exists <em>before</em> you first
  collect, <code>collect --tex-fallback
  "&lt;assignment&gt;/reconstructed"</code> installs it in the same
  step.</div>

  <h2 id="trouble">Troubleshooting</h2>
  <ul>
    <li><b>External Grading says the server is unreachable</b> &mdash;
      check Tailscale is connected (menu-bar icon) on your Mac; then
      that the server is up (DigitalOcean dashboard).</li>
    <li><b>A grader can&rsquo;t load the site</b> &mdash; their Tailscale
      is off, or their share invite was never accepted.</li>
    <li><b>extra-credit-upload.csv has blank emails</b> &mdash; the
      grading worksheet wasn&rsquo;t in the grading folder at export;
      add it and export again.</li>
    <li><b>Worksheet rows skipped as locked</b> &mdash; those grades are
      locked in Moodle (already overridden there); unlock them in the
      gradebook or leave them.</li>
    <li><b>AI draft suggestions</b> &mdash; run the
      <code>/grade-review</code> skill in Claude Code on the grading
      folder <em>before</em> pushing to the server, and the graders see
      the drafts alongside each part.</li>
  </ul>
</main>
__KEEPALIVE__
</body>
</html>
""".replace("__BASE__", BASE_CSS)
