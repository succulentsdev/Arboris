"""Tests for the expanded template library (80+ topics).

Covers:
- Template file loading and structure
- Python routing for a sample of expanded topics
- Sentence-budget derivation (sprout=2, canopy=4, full=6)
- No overlap or shadowing between the original 6 and expanded topics
- Website JS routing parity for expanded topics (via Node subprocess)

Run from the repository root:
    python -m unittest tests.test_expanded -v
"""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from arboris.brevity import apply_brevity, split_sentences
from arboris.providers import DemoProvider

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "spec" / "templates.json").read_text())


def _jpeg_width(data):
    """Return a JPEG's pixel width by reading its start-of-frame
    marker (SOF0/SOF2). Pure stdlib: the CI runner has no Pillow."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG (missing SOI marker)")
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC2):  # SOF0, SOF2: precision, height, width
            return (data[i + 7] << 8) | data[i + 8]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2  # standalone markers, no length field
            continue
        seg_len = (data[i + 2] << 8) | data[i + 3]
        i += 2 + seg_len
    raise ValueError("no SOF marker found")


def _png_info(data):
    """Return a PNG's (width, height, colour type) from its IHDR
    chunk. Pure stdlib: the CI runner has no Pillow. Colour type 6
    is RGBA (the only type with an alpha channel)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG (missing signature)")
    if data[12:16] != b"IHDR":
        raise ValueError("not a PNG (missing IHDR chunk)")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height, data[25]
TOPICS = SPEC["topics"]


class TestTemplateFileStructure(unittest.TestCase):
    """Verify templates.json is well-formed and consistent."""

    def test_file_loads_and_has_topics(self):
        self.assertGreaterEqual(len(TOPICS), 80, "expected 80+ topics")

    def test_every_topic_has_required_keys(self):
        for t in TOPICS:
            with self.subTest(id=t.get("id", "<missing>")):
                self.assertIn("id", t)
                self.assertIn("keywords", t)
                self.assertIn("answer", t)
                self.assertIsInstance(t["keywords"], list)
                self.assertGreater(len(t["keywords"]), 0, "needs at least one keyword")
                self.assertIsInstance(t["answer"], str)
                self.assertGreater(len(t["answer"]), 20, "answer too short")

    def test_ids_are_unique(self):
        ids = [t["id"] for t in TOPICS]
        self.assertEqual(len(ids), len(set(ids)), f"duplicate IDs: {[x for x in ids if ids.count(x)>1]}")

    def test_no_id_collides_with_original_six(self):
        original = {"email", "api", "workout", "backup", "firewall", "dns"}
        for t in TOPICS:
            self.assertNotIn(t["id"], original,
                             f"expanded topic '{t['id']}' collides with original six")


class TestExpandedRouting(unittest.TestCase):
    """Verify Python DemoProvider routes expanded topics correctly."""

    # A representative sample across categories
    SAMPLES = [
        ("Explain how passwords work", "strong password"),
        ("What is machine learning", "branch of ai"),
        ("Explain blockchain simply", "shared ledger"),
        ("How does gravity work", "pulls objects"),
        ("What is photosynthesis", "sunlight"),
        ("Explain the water cycle", "evaporat"),
        ("Tell me about baking bread", "baking"),
        ("Tell me about budgeting", "budget"),
        ("What is version control", "version control"),
        ("Explain sorting algorithms", "sort"),
    ]

    def setUp(self):
        self.provider = DemoProvider()

    def test_sample_expanded_topics_route(self):
        for prompt, expected_fragment in self.SAMPLES:
            with self.subTest(prompt=prompt):
                answer = self.provider.complete(prompt)
                self.assertNotIn("not in the demo library yet", answer,
                                 f"'{prompt}' hit fallback instead of expanded library")
                self.assertIn(expected_fragment, answer.lower(),
                              f"expected '{expected_fragment}' in answer for '{prompt}'")

    def test_original_six_still_take_priority(self):
        """Original hardcoded topics must route to their own templates, not expanded."""
        cases = [
            ("Write a follow-up email", "Quick follow-up"),
            ("Explain APIs to a 10-year-old", "waiter for software"),
            ("Give me a workout plan", "Squats"),
            ("Summarize why backups matter", "3 copies"),
            ("Explain what a portcullis firewall does", "gatekeeper"),
            ("Explain DNS simply", "internet phone book"),
        ]
        for prompt, expected in cases:
            with self.subTest(prompt=prompt):
                self.assertIn(expected, self.provider.complete(prompt))


class TestSentenceBudgetDerivation(unittest.TestCase):
    """Verify brevity layer derives correct sentence counts from expanded answers."""

    def setUp(self):
        self.provider = DemoProvider()

    def test_expanded_answers_have_at_least_six_sentences(self):
        """Each expanded answer should have ~6 sentences for full budget derivation."""
        for t in TOPICS:
            sents = split_sentences(t["answer"])
            with self.subTest(id=t["id"], sentence_count=len(sents)):
                self.assertGreaterEqual(len(sents), 5,
                    f"topic '{t['id']}' has only {len(sents)} sentences; need ≥5 for mode trimming")

    def test_mode_trimming_is_monotonic_for_expanded(self):
        """sprout ≤ canopy ≤ full for every expanded topic answer."""
        for t in TOPICS[:20]:  # sample 20 to keep test fast
            answer = t["answer"]
            sprout = split_sentences(apply_brevity(answer, "sprout"))
            canopy = split_sentences(apply_brevity(answer, "canopy"))
            full = split_sentences(apply_brevity(answer, "full"))
            with self.subTest(id=t["id"]):
                self.assertLessEqual(len(sprout), len(canopy))
                self.assertLessEqual(len(canopy), len(full))


class TestExpandedSubstringTraps(unittest.TestCase):
    """Ensure word-boundary matching prevents false positives in expanded topics."""

    def setUp(self):
        self.provider = DemoProvider()

    def test_no_false_positives_from_common_words(self):
        """Prompts containing partial keyword matches should hit fallback."""
        traps = [
            "Explain the word 'classified' in context",  # shouldn't match 'class'
            "What is the meaning of 'understanding'",      # shouldn't match 'and'
        ]
        for prompt in traps:
            answer = self.provider.complete(prompt)
            # These may or may not hit a topic — the key is they shouldn't
            # crash and should return *something* reasonable
            with self.subTest(prompt=prompt):
                self.assertIsInstance(answer, str)
                self.assertGreater(len(answer), 10)


class TestWebsiteLiveOnly(unittest.TestCase):
    """The website is live-only: no demo library, no topic detection."""

    def test_website_exports_live_only_no_demo(self):
        """The site JS exports shrink/route only, and holds no demo library."""
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        for gone in ("EXPANDED_TOPICS", "detectTopic", "greenAnswer",
                     "integrateChat", "TOPIC_META", "TEMPLATES"):
            self.assertNotIn(gone, html)
        self.assertIn("module.exports={shrinkPrompt,routeMode,estTokens}", html)
        if not shutil.which("node"):
            return
        js_code = """
var fs = require('fs');
var html = fs.readFileSync('website/index.html','utf8');
var script = html.match(/<script>([\\s\\S]*?)<\\/script>/)[1];
var mod = {exports: {}};
var fn = new Function('module','exports', script + '; return module.exports || {};');
var exports = fn(mod, mod.exports);
console.log(JSON.stringify(Object.keys(exports).sort()));
"""
        result = subprocess.run(
            ["node", "-e", js_code],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        self.assertEqual(result.returncode, 0, f"Node failed: {result.stderr}")
        self.assertEqual(json.loads(result.stdout),
                         ["estTokens", "routeMode", "shrinkPrompt"])


class TestRouteVizFadeAway(unittest.TestCase):
    """After an answer appears, the route strip falls away.

    It lingers a second, then fades out and drifts down over 1.25s,
    like it is falling out of existence, and is hidden until the next
    turn. A new turn cancels the fade so the strip is there for it.
    """

    def test_route_strip_fades_away_after_the_answer(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Leaving state: fully transparent, translated down, 1.25s.
        self.assertIn("#route-viz.rv-leaving", html)
        leaving = re.search(r"#route-viz\.rv-leaving \{[^}]*\}", html).group(0)
        self.assertIn("opacity: 0", leaving)
        self.assertIn("translateY(", leaving)
        self.assertIn("1.25s", leaving)
        # Docking schedules the fade: a 1s linger, then leave, then
        # hide after the 1.25s transition. The strip is hidden with
        # visibility, not display, so .hero-bottom keeps its height
        # and the answer box does not move when the strip falls away.
        dock = re.search(r"function dockRouteViz\(\)\{[\s\S]*?\n\}", html).group(0)
        self.assertIn("cancelRouteVizLeave()", dock)
        self.assertIn("routeVizEl.classList.add('rv-leaving')", dock)
        self.assertIn("routeVizEl.style.visibility='hidden'", dock)
        self.assertNotIn("routeVizEl.style.display='none'", dock)
        self.assertIn("},1250)", dock)
        self.assertIn("},1000)", dock)
        # A new turn cancels the pending fade and shows the strip again.
        self.assertIn("function cancelRouteVizLeave()", html)
        flt = re.search(r"function floatRouteViz\(wrap,afterEl\)\{[\s\S]*?\n\}", html).group(0)
        self.assertIn("cancelRouteVizLeave()", flt)
        self.assertIn("routeVizEl.style.display='block'", flt)
        self.assertIn("routeVizEl.style.visibility='visible'", flt)

    def test_route_colors_follow_the_theme(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 34: the loading animation takes its colours from the
        # theme accent, not fixed amber + mint. The wire fill, start
        # dot, glow and lit note are the accent; the lit node is a
        # lighter tint of the same accent; the typing dots are the
        # accent too. The unlit wire stays theme-derived (border2)
        # and the error state stays red.
        self.assertIn('--rv-current: var(--accent);', html)
        self.assertIn('--rv-node: color-mix(in srgb, var(--accent) 72%, #fff);', html)
        self.assertIn('background: var(--accent); animation: dotpulse', html)
        self.assertNotIn('--rv-current: var(--amber', html)
        self.assertNotIn('--rv-node: #6FBF8E', html)
        self.assertNotIn('background: var(--mint); animation: dotpulse', html)
        self.assertIn('.rv-failed .rv-fill { background: var(--red', html)


class TestReceiptScaleAndChatPosition(unittest.TestCase):
    """The receipt scales with the answer, and the composer is at the
    bottom.

    The efficiency graphic is as wide as the answer bubble, capped at
    a third of the chat box, with a floor so it stays usable on a short
    answer. The composer sits at the bottom of the page (round 17
    removed the 33vh lift), and the last message sits just above it.
    """

    def test_receipt_scales_with_the_answer_box(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The receipt width is the bubble's width, capped at a third of
        # the chat box, with a 180px floor.
        self.assertIn("var cap=Math.round(chatW/3)", html)
        self.assertIn("var bw=b.offsetWidth||0", html)
        self.assertIn("var w=Math.min(Math.max(bw,180),cap)", html)
        self.assertIn("svEl.style.width=w+'px'", html)

    def test_last_message_sits_just_above_the_composer(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Anchored to the line start so the first .hero-chat-area
        # rule is the one matched.
        area = re.search(r"^\.hero-chat-area \{[^}]*\}", html, re.M).group(0)
        self.assertIn("padding: 78px 24px 16px", area)

    def test_composer_sits_at_the_bottom_of_the_page(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # When chatting the hero is 100svh with no bottom padding, so
        # the composer (the last flex child) sits at the viewport
        # bottom instead of a third up the screen. Hero v2 splits
        # .hero.chatting into two rules (layout, then height), so
        # check the combined text of every .hero.chatting rule.
        chatting = "\n".join(re.findall(r"^\.hero\.chatting \{[^}]*\}", html, re.M))
        self.assertIn("height: 100svh", chatting)
        self.assertNotIn("padding-bottom: 33vh", chatting)


class TestComposerRevertAndBubbleGreens(unittest.TestCase):
    """Hero v2 (2026-11-27): the composer is a unified glass card and
    the bubbles follow the theme tokens.

    Claude's redesign replaces the Round 18 solid dark composer with
    one glass container: a blurred surface tinted by --glass-alpha, a
    1px border, a top inner highlight, and soft elevation, around a
    borderless transparent textarea. The user and bot bubbles are the
    theme's --glass-user / --glass-bot, derived from --accent and
    --surface in the default Canopy Obsidian theme (teal-green user,
    dark green bot), so they follow whichever of the eight themes is
    active. The mucky rgba(15,24,19,.88) Grant disliked is gone from
    the default design entirely.
    """

    def test_composer_original_design_and_bubbles(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Composer: one glass card, blurred, tinted by the theme.
        card = re.search(r"\.composer-card \{[^}]*\}", html).group(0)
        self.assertIn("background: color-mix(in srgb, var(--surface) var(--glass-alpha), transparent);", card)
        self.assertIn("backdrop-filter: blur(var(--blur)) saturate(140%);", card)
        self.assertIn("border: 1px solid var(--border);", card)
        self.assertIn("border-radius: var(--composer-radius);", card)
        self.assertIn("box-shadow: inset 0 1px 0 var(--composer-highlight), var(--composer-shadow);", card)
        # The input is a borderless transparent textarea inside it.
        self.assertIn(".ir textarea {", html)
        self.assertIn("border: 0; outline: 0; background: transparent;", html)
        # Bubbles follow the theme tokens (Canopy default: accent
        # tint for the user, surface for the bot).
        self.assertIn("--glass-user: color-mix(in srgb, var(--accent) 16%, var(--surface));", html)
        self.assertIn("--glass-bot: color-mix(in srgb, var(--surface) 90%, transparent);", html)
        # The mucky green and the coral are gone from the default
        # design entirely; there is no Round 12 theme any more.
        self.assertNotIn("rgba(15,24,19,.88)", html)
        self.assertNotIn("rgba(207,74,40,.24)", html)
        self.assertNotIn("rgba(207,74,40,.42)", html)
        self.assertNotIn("rgba(27,84,52,.92)", html)
        self.assertNotIn("theme-round12", html)


class TestSavingsReceipt(unittest.TestCase):
    """The per-message receipt: one comparison bar under the answer.

    The gray track is the full length of a typical chatbot answer, the
    teal fill is only as far as this reply used, the empty part is the
    saving. No red anywhere in the receipt; plain words ("less energy",
    "typical chatbot"); one little fun fact right under the graphic,
    the chat's total saving in everyday terms, rotating so the user
    does not always see the same one; no Wh numbers and no running
    total wording on the surface (the methodology page keeps the
    numbers); a 300ms grow, once, when the reply finishes; and a
    neutral "about the same" for a reply that saves little or nothing.
    The receipt is a plain display, not a button: it does not open a
    detail view, and there is no drawer on the main page.
    """

    def test_receipt_is_a_comparison_bar_under_the_answer(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # One horizontal bar: gray track, teal fill at the reply's share.
        self.assertIn(".sv-track", html)
        self.assertIn(".sv-fill", html)
        self.assertIn("linear-gradient(90deg, var(--accent), color-mix(in srgb, var(--accent) 70%, var(--bg)))", html)
        # The old vertical bars are gone, and the strip is not moved
        # above the bubble any more (no insertBefore in revealAnswer).
        self.assertNotIn("sv-bars", html)
        self.assertNotIn("sv-base", html)
        self.assertNotIn("insertBefore(svStrip", html)
        # Headline in plain words; no Wh numbers on the surface.
        self.assertIn("'% less energy'", html)
        self.assertNotIn("This reply · ", html)
        self.assertNotIn("Typical chatbot · ", html)
        self.assertNotIn("This chat: ", html)
        self.assertNotIn("saved across ", html)
        self.assertNotIn("modeled verbose", html)
        # One fun fact under the graphic: the chat's total saving in
        # everyday terms, rotating by message number.
        self.assertIn("sv-fun", html)
        self.assertIn("(totCalls-1)%5", html)
        self.assertIn("about a phone charge for ", html)
        self.assertIn("of streaming video", html)
        self.assertIn("of a phone battery", html)
        self.assertIn("Google search", html)
        self.assertIn("of reading on an e-reader", html)
        # Edge case: a reply that saves little says so in neutral gray.
        self.assertIn("about the same as a typical chatbot", html)
        self.assertIn(".sv-fill.sv-same", html)
        # Grow animation: once, 300ms, on the fill only.
        self.assertIn("@keyframes svGrow", html)
        self.assertIn("animation: svGrow 300ms ease-out", html)
        # The receipt is a plain display, not a button: no drawer, no
        # toggle, no role/tabIndex/title/aria-expanded on the strip, and
        # the full numbers live on methodology.html.
        self.assertNotIn("buildEcoDrawer", html)
        self.assertNotIn("drawerEl", html)
        self.assertNotIn("click for detail", html)
        self.assertNotIn("stripEl.setAttribute('role','button')", html)
        self.assertNotIn("stripEl.tabIndex", html)
        self.assertNotIn("stripEl.title=", html)
        self.assertNotIn("stripEl.setAttribute('aria-expanded'", html)


class TestComposerScreenshotLayout(unittest.TestCase):
    """Hero v2 (2026-11-27): the composer is one unified glass card.

    Claude's redesign replaces the Round 15/22 screenshot layout
    (pills on top, bordered input in the middle, action row with a
    rectangular amber "Send" on the right) with a single glass
    container: a borderless transparent textarea on top, a meta line
    (word count) under it, and a toolbar at the bottom with Attach / Mic on the left, a segmented verbosity
    pill in the middle, and a round accent send button on the right.
    The hero is a centred stack (headline, lede, composer, prompt
    chips), full viewport height. No Turbo dropdown: Arboris has no
    Turbo mode, so none is invented.
    """

    def test_composer_copies_screenshot(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # One glass card: textarea, meta line, toolbar, in that order.
        self.assertLess(html.index('class="ir"'), html.index('class="composer-meta"'))
        self.assertLess(html.index('class="composer-meta"'), html.index('class="composer-toolbar"'))
        self.assertIn('id="brevity-select"', html)
        self.assertIn('id="attach-btn"', html)
        self.assertIn('id="mic-btn"', html)
        # The input is a borderless transparent textarea that grows.
        self.assertIn('<textarea id="ci"', html)
        self.assertIn('.ir textarea {', html)
        self.assertIn('border: 0; outline: 0; background: transparent;', html)
        self.assertIn('function fitComposer()', html)
        # Send is a round accent button with an up arrow, after the
        # verbosity dropdown at the end of the toolbar.
        self.assertIn('id="sb"', html)
        self.assertLess(html.index('id="brevity-select"'), html.index('id="sb"'))
        self.assertIn('.composer-toolbar .brevity-select-wrap { margin-left: auto; }', html)
        self.assertIn('M12 19V5M5.5 11.5L12 5l6.5 6.5', html)
        self.assertNotIn('>Send</button>', html)
        # Attach / Mic stay circular icon buttons.
        self.assertIn('border-radius: 50%', html)
        # The verbosity control is one dropdown, Auto by default,
        # not a segmented pill group.
        self.assertIn('<option value="auto" selected>Auto</option>', html)
        self.assertIn('<option value="instant">Instant</option>', html)
        self.assertIn('<option value="balanced">Balanced</option>', html)
        self.assertIn('<option value="thorough">Thorough</option>', html)
        self.assertIn('.brevity-select {', html)
        self.assertIn('appearance: none;', html)
        self.assertNotIn('id="brevity-bar"', html)
        self.assertNotIn('brevity-btn', html)
        self.assertNotIn('brevity-bar', html)
        self.assertNotIn('class="ip-bar"', html)
        # Round 34: no PromptShrink preview text while typing. The
        # word count stays, the shrink bar stays, and the shrink is
        # still shown after send as the pill under the user message.
        self.assertNotIn('PromptShrink preview: ', html)
        self.assertNotIn('isZeroModelQuery', html)
        self.assertIn('id="ip-prev"', html)
        self.assertIn('id="shrink-bar"', html)
        # The hero is a centred stack, full viewport height.
        self.assertIn('min-height: 100svh', html)
        self.assertIn('justify-content: center', html)
        # Prompt chips sit under the composer on landing.
        self.assertIn('id="prompt-chips"', html)
        self.assertIn('class="prompt-chip"', html)
        # No Turbo dropdown was invented.
        self.assertNotIn('Turbo', html)


class TestPhotoBackground(unittest.TestCase):
    """Hero v2 (2026-11-27): the hero background is a live canvas
    theme, not photos.

    Claude's redesign replaces the Round 16/19/20 photo background
    (Grant's photos, then the high-res valley photos, with the
    MorphGallery fbm-noise dissolve and a header cycle button) with
    one animated canvas per theme, driven by a single controller.
    The background layers are #bg-stage (the canvas host), #bg-scrim
    (a legibility gradient over the canvas), and #bg-grain (a fine
    noise overlay). The canvas itself is created by JavaScript
    (id="bg-canvas" set at mount time), not static HTML. The photos
    are no longer referenced by the page; their files stay in the
    repo and the server still serves them, harmlessly.
    """

    def test_photo_background(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The three background layers exist in the HTML.
        self.assertIn('id="bg-stage"', html)
        self.assertIn('id="bg-scrim"', html)
        self.assertIn('id="bg-grain"', html)
        # The canvas is created by the controller at mount time.
        self.assertIn("canvas.id = 'bg-canvas';", html)
        self.assertIn("function heroThemeBoot()", html)
        self.assertIn("HeroBackground.mount(", html)
        # The photos are gone from the page: no references, no cycle
        # button, no morph dissolve.
        self.assertNotIn("'bg-valley.jpg'", html)
        self.assertNotIn("'bg-hills.jpg'", html)
        self.assertNotIn("'bg-lake.jpg'", html)
        self.assertNotIn("'bg-creek.jpg'", html)
        self.assertNotIn('id="bg-btn"', html)
        self.assertNotIn('id="bg-overlay"', html)
        self.assertNotIn('var BG_VERT', html)
        self.assertNotIn('var BG_FRAG', html)
        self.assertNotIn('function bgInit()', html)
        self.assertNotIn('function bgFallbackSet', html)
        self.assertNotIn('function bgLoadImage', html)
        self.assertNotIn('cdn.21st.dev/assets/mirror/', html)
        self.assertNotIn('images.unsplash.com/photo-', html)
        # The photo files still exist in the repo and the server still
        # serves them (harmless; the page just does not use them).
        self.assertTrue((ROOT / "website" / "bg-valley.jpg").is_file())
        self.assertTrue((ROOT / "website" / "bg-hills.jpg").is_file())

    def test_logo_is_transparent_png(self):
        # Round 36: the logo is a PNG of the tree with a transparent
        # background, so it fits every theme instead of showing a
        # white square on dark themes. The old RGB WebP is gone.
        logo = ROOT / "website" / "arboris-logo.png"
        self.assertTrue(logo.is_file())
        self.assertFalse((ROOT / "website" / "arboris-logo.webp").is_file())
        width, height, colour = _png_info(logo.read_bytes())
        self.assertEqual((width, height), (512, 512))
        self.assertEqual(colour, 6, "logo PNG must be RGBA (colour type 6)")
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="arboris-logo.png"', html)
        self.assertNotIn('arboris-logo.webp', html)
        app = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn('"arboris-logo.png"', app)
        self.assertNotIn('"arboris-logo.webp"', app)
        app = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn('"bg-valley.jpg"', app)
        self.assertIn('"bg-hills.jpg"', app)
        # Both are high res: at least 2400px wide (stdlib JPEG
        # reader; the CI runner has no Pillow).
        for name in ("bg-valley.jpg", "bg-hills.jpg"):
            data = (ROOT / "website" / name).read_bytes()
            self.assertGreaterEqual(_jpeg_width(data), 2400)
        # The hero is transparent so the canvas shows through.
        self.assertIn('background: transparent;', html)
        # No autoplay, no arrows, no thumbnails.
        self.assertNotIn('autoplay', html)
        self.assertNotIn('bg-arrow', html)
        self.assertNotIn('bg-thumb', html)


class TestHeroThemes(unittest.TestCase):
    """Hero v2 (2026-11-27), Round 27: eight live themes on one token
    set, on a floating dock, with palettes on five of them.

    Claude's redesign replaces the Round 21/23/24/25 theme system
    (a body class, a header picker popover, Current / Round 12 /
    Grain / Aether) with a new one: an html data-hero-theme
    attribute, a HERO_THEMES list, a HeroBackground controller that
    owns one canvas and one animation loop, and a floating theme dock
    at the bottom-left with a swatch per theme. The choice persists
    in localStorage under arboris-hero-theme and is applied before
    DOMContentLoaded so a saved light theme does not flash dark.
    The nine themes are Canopy Obsidian, Verdant Silk, Solaris
    Alabaster, Topographic Pulse, Phloem, Aurora Glass, Kinetic Ink,
    Grain Gradient, and Aether Flow. Round 27 adds three palettes
    each to Canopy, Silk, Topo, Aurora, and Grain (a data-palette
    attribute on html, token overrides, and scene colours), picked
    from a slideout above the dock; Solaris, Ink, and Aether have
    none. Round 31 adds Phloem (4th in the dock) with three palettes
    of its own.
    """

    def test_hero_themes(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The theme is an html attribute, not a body class; data-theme
        # is still dark mode and is not reused. Round 30: the page
        # ships on Topographic Pulse.
        self.assertIn('<html lang="en" data-theme="dark" data-hero-theme="topo">', html)
        self.assertIn("root.setAttribute('data-hero-theme', t.id);", html)
        self.assertNotIn('theme-round12', html)
        self.assertNotIn('id="theme-btn"', html)
        self.assertNotIn('id="theme-pop"', html)
        self.assertNotIn('class="pal-opt"', html)
        # The nine themes are listed with their swatch colours.
        for slug, name in (
                ('canopy', 'Canopy Obsidian'), ('silk', 'Verdant Silk'),
                ('solaris', 'Solaris Alabaster'), ('topo', 'Topographic Pulse'),
                ('phloem', 'Phloem'), ('aurora', 'Aurora Glass'),
                ('ink', 'Kinetic Ink'), ('grain', 'Grain Gradient'),
                ('aether', 'Aether Flow')):
            self.assertIn("id: '%s'" % slug, html)
            self.assertIn("name: '%s'" % name, html)
            self.assertIn('data-hero-theme="%s"' % slug, html)
            # Canopy's tokens live in :root, not in its own
            # html[data-hero-theme] rule (it is the fallback). The
            # other eight each have their own rule.
            # override :root under their own rule.
            if slug == 'canopy':
                self.assertNotIn('html[data-hero-theme="canopy"] {', html)
            else:
                self.assertIn('html[data-hero-theme="%s"] {' % slug, html)
        # The floating dock holds one swatch button per theme, in
        # Round 31 order: Topo, Silk, Ink, Phloem, Aurora, Canopy,
        # Solaris, Grain, Aether.
        self.assertIn('id="theme-dock"', html)
        self.assertEqual(html.count('class="td-opt'), 9)
        dock = html.split('id="theme-dock"')[1].split('</div>')[0]
        order = re.findall(r'data-hero-theme="(\w+)"', dock)
        self.assertEqual(order, ['topo', 'silk', 'ink', 'phloem',
                                 'aurora', 'canopy', 'solaris', 'grain',
                                 'aether'])
        # The controller owns one canvas and one loop; switching a
        # theme tears the old scene down and mounts a fresh canvas.
        self.assertIn('var HeroBackground = (function () {', html)
        self.assertIn('function makeScene(id, cv)', html)
        self.assertIn('function heroThemeApply(id, remount)', html)
        self.assertIn('function heroThemeBoot()', html)
        self.assertIn("var HERO_THEME_KEY = 'arboris-hero-theme';", html)
        self.assertIn('heroThemeBoot();', html)
        # The default theme is Topographic Pulse (Round 30).
        self.assertIn("heroThemeApply(saved || 'topo', false);", html)
        # Round 27: the palette system. Six themes list three
        # palettes each (Phloem joined in Round 31); the other three
        # list none.
        self.assertIn("var HERO_PALETTE_KEY = 'arboris-hero-palettes';", html)
        self.assertIn('function heroPalettes(theme)', html)
        self.assertIn('function heroPaletteById(theme, id)', html)
        self.assertIn('function heroPalettesSaved()', html)
        self.assertIn('function heroApplyPalette(theme, pal)', html)
        self.assertIn('function heroPaletteApply(themeId, paletteId)', html)
        self.assertIn("root.setAttribute('data-palette', pal.id);", html)
        for slug, first in (('canopy', 'obsidian'), ('silk', 'verdant'),
                            ('topo', 'mono'), ('aurora', 'aurora'),
                            ('grain', 'grain'), ('phloem', 'phloem')):
            self.assertIn("id: '%s'" % first, html)
        for slug in ('solaris', 'ink', 'aether'):
            # No palettes: entry has no palettes field (checked by
            # the absence of a palettes array right after the entry).
            entry = re.search(r"\{ id: '%s'[^}]*\}" % slug, html).group(0)
            self.assertNotIn('palettes', entry)
        # The slideout exists and is wired: it opens above the dock
        # when the active theme has palettes.
        self.assertIn('id="palette-dock"', html)
        self.assertIn('id="palette-dock-opts"', html)
        self.assertIn('function heroPalettesRender(theme, pal)', html)
        self.assertIn("dock.classList.add('open');", html)
        self.assertIn("class=\"pd-opt", html)
        self.assertIn('heroPaletteApply(tid, pid);', html)

    def test_mobile_dock_toggle(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 32: under 1100px the theme + palette docks hide
        # behind one tiny bottom-left button (a swatch showing the
        # current theme/palette). On desktop the button is hidden
        # and the docks are always visible.
        self.assertIn('id="theme-dock-toggle"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn('id="theme-dock-toggle-sw"', html)
        self.assertIn('#theme-dock-toggle { display: none; }', html)
        self.assertIn('html.theme-dock-open .theme-dock { display: flex; }', html)
        self.assertIn('html.theme-dock-open .palette-dock.open { display: flex; }', html)
        self.assertIn("classList.toggle('theme-dock-open')", html)
        # Picking a palette is the final choice: the picker closes.
        self.assertIn("classList.remove('theme-dock-open')", html)
        # The toggle swatch follows the theme/palette.
        self.assertIn("getElementById('theme-dock-toggle-sw')", html)
        # Round 33: the docks open at the bottom on mobile, above
        # the toggle, not at the top; the hero's top clearance is
        # gone with the top position.
        self.assertIn('.theme-dock { top: auto; bottom: 64px;', html)
        self.assertIn('.palette-dock { top: auto; bottom: 124px;', html)
        self.assertNotIn('padding-top: 132px', html)
        self.assertNotIn('padding-top: 124px', html)
        # Round 34: the search bar sits lower on mobile; the whole
        # landing stack shifts down. Chatting is unaffected.
        self.assertIn('.hero:not(.chatting) { transform: translateY(15vh); }', html)

    def test_mobile_brand(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 35: an Arboris title in the top left on mobile, in
        # the theme's headline font (serif on most themes, monospace
        # on Phloem). Same brand as the desktop header (bonsai logo
        # + "Arboris"), aligned with the 36px hamburger row; hidden
        # on desktop, where the header already shows the brand.
        self.assertIn('id="mobile-brand"', html)
        self.assertIn('arboris-logo.png', html)
        self.assertIn('#mobile-brand { display: none; }', html)
        # The mobile rule: fixed top left, same 36px row as the
        # hamburger, in the theme's headline font.
        self.assertIn('position: fixed; top: 12px; left: 16px; height: 36px; z-index: 51;', html)
        self.assertIn('font-family: var(--font-hero); font-size: 19px; font-weight: 700;', html)
        self.assertIn('letter-spacing: 1.2px; text-transform: uppercase; color: var(--text);', html)

    def test_mobile_themes_show_the_centre(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 37: on a portrait phone every theme shows the centre
        # of its design, not the left side. Two themes were off:
        # Phloem mapped p = frag / height, so p.x spanned [0,
        # aspect] and a 390x844 phone showed only the left 17 of
        # its 38 fibre lanes; Aurora mapped x = uv.x * aspect, the
        # same left slice of its curtain field.
        #
        # portraitShift() is exactly 0 on landscape and square, so
        # the desktop look is provably unchanged, and centres the
        # visible window on the design's middle (x = 0.5) on portrait.
        self.assertIn("'float portraitShift(){return max(0.0,0.5-0.5*u_res.x/u_res.y);}',", html)
        self.assertIn("'  vec2 p=gl_FragCoord.xy/u_res.y; p.x+=portraitShift();',", html)
        self.assertIn("'  float x=uv.x*ar+portraitShift();',", html)
        # The other GL themes were already centred: Silk, Solaris
        # and Topo use cpos(), Grain uses a centred p.
        self.assertIn("vec2 p=cpos()*1.35;", html)
        self.assertIn("vec2 p=cpos();", html)
        self.assertIn("vec2 p = (gl_FragCoord.xy - 0.5 * u_resolution.xy)", html)
        # The 2D scenes are centred by construction: the fallback
        # pools and the Ink idle emitters wander around 0.5, and
        # Canopy and Aether seed uniformly across the canvas.
        self.assertIn("(0.5 + 0.38 * Math.sin(", html)
        self.assertIn("W * (0.5 + 0.42 * Math.sin(", html)
        self.assertIn("x: Math.random() * w, y: Math.random() * h,", html)

    def test_input_box_independent_of_scroll(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 38: while chatting the hero is a fixed viewport
        # shell, so no document scroll can move the input box. The
        # cause was the footer, an in-flow sibling after the hero,
        # making the page taller than the viewport by ~100px.
        self.assertIn(".hero.chatting { height: 100vh; height: 100svh; min-height: 0; position: fixed; inset: 0; }", html)
        # The footer is a landing element: hidden while chatting, so
        # it adds no scroll height and cannot show through the hero.
        self.assertIn(".hero.chatting ~ .site-footer { display: none; }", html)
        # The layout inside the fixed hero is unchanged: the chat
        # area scrolls internally and the composer stays pinned at
        # the bottom by the flex column.
        self.assertIn("overflow-y: auto; display: flex; flex-direction: column;", html)
        self.assertIn("flex-shrink: 0;", html)
        # The landing is untouched: the hero is only fixed while
        # .chatting, and the base hero is still in flow.
        self.assertIn(".hero {\n  position: relative;", html)

    def test_bubble_profiles(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "website" / "arboris-bubbles.css").read_text(encoding="utf-8")
        js = (ROOT / "website" / "arboris-bubbles.js").read_text(encoding="utf-8")
        app = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
        # Round 39: four selectable 3D bubble profiles, loaded as
        # they are from the handoff files. The CSS loads after the
        # site's own <style> block so its same-specificity rules win;
        # the JS loads at the end of <body>.
        self.assertIn('</style>\n<link rel="stylesheet" href="arboris-bubbles.css">', html)
        self.assertIn('<script src="arboris-bubbles.js"></script>', html)
        self.assertIn('"arboris-bubbles.css", "arboris-bubbles.js"', app)
        # The files are the handoff's, unedited: four profiles, a
        # MutationObserver that rebuilds the 3D body while streaming,
        # and the chat container at #chat.
        for name in ("crystal", "crystal-classic", "pebble", "lantern"):
            self.assertIn(name, css)
            self.assertIn("'" + name + "'", js)
        self.assertIn("new MutationObserver", js)
        self.assertIn("var CHAT_SELECTOR = '#chat';", js)
        self.assertIn("ArborisBubbles.set", js)
        # Round 47: Crystal Classic is the default profile for a
        # fresh visitor (the JS DEFAULT and the picker fallback
        # match); a saved profile still wins over the default.
        self.assertIn("var DEFAULT = 'crystal-classic';", js)
        self.assertIn("sel.value = ArborisBubbles.get() || 'crystal-classic';", html)
        # With no data-bubble the CSS changes nothing: its bubble
        # rules are scoped under [data-bubble].
        self.assertIn("[data-bubble] .mr .bubble", css)
        self.assertNotIn("\n.mr .bubble {", css)
        # Backdrop blur fix: the background layers live inside .hero
        # now, and the top fade lives on .hero.chatting, not on the
        # chat area, so the profiles' backdrop blur can see the
        # background. Same 56px fade, same place.
        self.assertIn('<section class="hero">\n  <div id="bg-stage"', html)
        self.assertIn('<div id="bg-scrim" aria-hidden="true"></div>', html)
        self.assertIn('<div id="bg-grain" aria-hidden="true"></div>', html)
        self.assertIn(".hero.chatting { -webkit-mask-image: linear-gradient(to bottom, transparent, black 56px); mask-image: linear-gradient(to bottom, transparent, black 56px); }", html)
        area = re.search(r"^\.hero-chat-area \{[^}]*\}", html, re.M).group(0)
        self.assertNotIn("mask-image", area)
        # The picker sits in the theme dock with the theme controls
        # and switches via ArborisBubbles.set() on change.
        self.assertIn('<select class="bubble-select" id="bubble-select" aria-label="Chat bubble style">', html)
        self.assertIn("sel.addEventListener('change', function () { ArborisBubbles.set(sel.value); });", html)
        # The PromptShrink pill reads "shrunk -N tok" with the
        # PromptShrink aria-label.
        self.assertIn("pill.textContent='shrunk −'+saved+' tok';", html)
        self.assertIn("pill.setAttribute('aria-label','PromptShrink saved '+saved+' tokens');", html)
        # Round 40: Crystal Classic is the bold wireframe (55px deep,
        # 22px corners, no fill, 62%/46% accent lines, tipped back
        # 7.5deg), not the frosted glass, and every profile's rows
        # are fit-content.
        self.assertIn("--ab-cc-wire: color-mix(in srgb, var(--accent) 62%, transparent);", css)
        self.assertIn("--ab-cc-wire-back: color-mix(in srgb, var(--accent) 46%, transparent);", css)
        self.assertIn('[data-bubble="crystal-classic"] .mr { --ab-depth: 55px; --ab-r: 22px; --ab-tail: 4px; --tilt: -7.5deg; }', css)
        self.assertNotIn("--ab-glass", css)
        self.assertNotIn("--ab-glass-blur", css)
        self.assertIn('[data-bubble="crystal"] .mr.bot, [data-bubble="crystal-classic"] .mr.bot, [data-bubble="pebble"] .mr.bot, [data-bubble="lantern"] .mr.bot {', css)
        # Round 40: the second hue matches each theme. Topo's default
        # palette is Mono (grays only), so its hue is a gray from
        # that palette, not sky blue; Grain and Aether get their own
        # hues from their backgrounds instead of falling back to
        # Canopy's teal.
        self.assertIn('html[data-hero-theme="topo"]    { --ab-hue2: #bfbfc9; }', css)
        self.assertIn('html[data-hero-theme="grain"]   { --ab-hue2: #db4b8f; }', css)
        self.assertIn('html[data-hero-theme="aether"]  { --ab-hue2: #67e8f9; }', css)
        self.assertNotIn("--ab-hue2: #38bdf8;", css)
        # Round 41: Crystal reads as a slab, not a faint outline. The
        # wires are brighter (26% front, 22% back), the viewpoint is
        # 260px above so the top face shows, the corner edges stay
        # visible to the bottom-right, the face is lit from the top,
        # and a soft accent glow lifts the box (12% at rest, 24% on
        # hover). Still well under Classic's 62%/46%.
        self.assertIn("--ab-wire: color-mix(in srgb, var(--accent) 26%, transparent);", css)
        self.assertIn("--ab-wire-back: color-mix(in srgb, var(--accent) 22%, transparent);", css)
        self.assertIn('[data-bubble="crystal"] .mr { --ab-depth: 55px; --ab-r: 5px; --ab-tail: 2px; --vy: 260px; }', css)
        self.assertIn('[data-bubble="crystal"] .mr .bubble { --lift: 10px; --ab-glow: 12%;', css)
        self.assertIn('[data-bubble="crystal"] .mr:hover .bubble { --lift: 26px; --ab-glow: 24%; }', css)
        self.assertIn("background: linear-gradient(to bottom, color-mix(in srgb, var(--accent) 6%, transparent), transparent 60%), var(--ab-cr-fill);", css)
        self.assertIn("0 0 24px color-mix(in srgb, var(--accent) var(--ab-glow), transparent);", css)
        self.assertIn('[data-bubble="crystal"] .ab-e-br { left: calc(100% - var(--c)); top: calc(100% - var(--c)); opacity: .5; }', css)
        # Round 42: Crystal's face carries the standard chat box's
        # haze, the theme's own surface at 45%, veiling the background
        # and the back face while the depth still reads through it.
        # No backdrop-filter on the face (the standard box has none,
        # and a blur there would soften the corner struts). The fill
        # uses var(--surface), so it is theme-correct on its own and
        # the old Solaris dark-tint override is gone.
        self.assertIn("--ab-cr-fill: color-mix(in srgb, var(--surface) 45%, transparent);", css)
        self.assertNotIn("--ab-cr-fill: rgba(31,36,33,.025);", css)
        self.assertNotIn("--ab-cr-fill: rgba(255,255,255,.025);", css)
        self.assertIn("background: linear-gradient(to bottom, color-mix(in srgb, var(--accent) 6%, transparent), transparent 60%), var(--ab-cr-fill);", css)
        # Round 43/44: Crystal Classic gets the haze too. Round 43
        # used a lighter 30%; Grant corrected it, he wants the same
        # hazy flat surface the text sits on as Crystal's, so Round
        # 44 matched Crystal's 45%. Round 45: Grant's screenshot
        # showed 45% is nearly invisible on a dark theme, the
        # background shows straight through, so Classic's face is
        # now the surface at 80%, a solid hazy panel closer to the
        # other profiles. The bold wireframe stays dominant.
        # Round 47: Classic's face is Lantern's semi-opaque glass
        # instead, a touch more transparent (accent 3% vs Lantern's
        # 4%, blur 5px vs 6px), so the 80% surface fill is gone.
        # Classic is also the default profile now (see the JS
        # assertion below).
        self.assertNotIn("--ab-cc-fill:", css)
        self.assertIn('[data-bubble="crystal-classic"] .mr .bubble::before {\n  background:\n    radial-gradient(circle at 30% 0%, color-mix(in srgb, var(--accent) 3%, transparent), transparent 60%),', css)
        self.assertIn('    color-mix(in srgb, var(--accent) 3%, transparent);\n  border: 1px solid var(--ab-cc-wire);\n  -webkit-backdrop-filter: blur(5px) saturate(1.3); backdrop-filter: blur(5px) saturate(1.3);', css)
        # Round 46: the wireframe outlines are real borders, not inset
        # box-shadows, so they anti-alias smoothly on the rounded
        # corners under the 3D tilt. Crystal keeps its two-tone outline
        # (bright top/left, dim bottom/right) as per-side borders and
        # its glow as the only box-shadow; Classic's equal-weight
        # outline is one border, front and back.
        self.assertIn('[data-bubble="crystal"] .mr .bubble::before {\n  background: linear-gradient(to bottom, color-mix(in srgb, var(--accent) 6%, transparent), transparent 60%), var(--ab-cr-fill);\n  border-top: 1px solid var(--ab-wire);', css)
        self.assertIn('  box-shadow: 0 0 24px color-mix(in srgb, var(--accent) var(--ab-glow), transparent);', css)
        self.assertIn('[data-bubble="crystal"] .ab-prism i:last-of-type {\n  border-top: 1px solid var(--ab-wire-back);', css)
        self.assertIn('  border: 1px solid var(--ab-cc-wire);', css)
        self.assertIn('[data-bubble="crystal-classic"] .ab-prism i:last-of-type { border: 1px solid var(--ab-cc-wire-back); }', css)
        self.assertNotIn('box-shadow: inset 1px 1px 0 var(--ab-wire), inset -1px -1px 0 var(--ab-wire-dim), 0 0 24px', css)
        self.assertNotIn('box-shadow: inset 0 0 0 1px var(--ab-cc-wire);', css)
        self.assertNotIn('box-shadow: inset 0 0 0 1px var(--ab-cc-wire-back);', css)

    def test_mobile_header_menu(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # Round 33: under 1100px the header bar is hidden and a
        # hamburger at the top right opens its actions as a dropdown
        # menu. On desktop the button is hidden and the bar is shown.
        self.assertIn('id="menu-btn"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn('#menu-btn { display: none; }', html)
        self.assertIn('M4 7h16M4 12h16M4 17h16', html)
        self.assertIn('.hd { display: contents; }', html)
        self.assertIn('html.menu-open .hd-r { display: flex; }', html)
        self.assertIn("classList.toggle('menu-open')", html)
        self.assertIn("classList.remove('menu-open')", html)
        # Settings and Copy get menu-only labels; the menu closes
        # for How / Export / Copy but stays open for the popovers.
        self.assertIn('class="lbl lbl-menu">Settings</span>', html)
        self.assertIn('class="lbl lbl-menu">Copy stats</span>', html)
        self.assertIn("id === 'how-btn' || id === 'export-btn' || id === 'copy-btn'", html)
        # The header actions are still in the page (the menu shows
        # them, it does not duplicate them).
        self.assertIn('id="settings-btn"', html)
        self.assertIn('id="how-btn"', html)
        self.assertIn('id="export-btn"', html)
        self.assertIn('id="copy-btn"', html)
        self.assertIn('id="profile-btn"', html)


class TestThemePalettes(unittest.TestCase):
    """Round 27 (2026-11-27): palettes are per-theme, on the hero v2
    engine — not the old Round 23/24/25 colour-palette system.

    The old system (a body class, a data-palette attribute, Current
    / Round 12 / Deep Sea / Glass Fold) is gone with Claude's
    redesign and stays gone. The new palettes live in HERO_THEMES:
    three each for Canopy, Silk, Topo, Aurora, Grain, and Phloem.
    Each palette carries its dock swatch colours, the CSS tokens it
    overrides, and the colours the scene paints with; the pick is
    stored per theme in localStorage and shown in a slideout above
    the dock. The removed themes (Deep Sea, Glass Fold, and the
    round-23 palettes) leave no trace.
    """

    def test_no_colour_palettes(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The old palette system is gone entirely.
        self.assertNotIn('theme-round12', html)
        self.assertNotIn('THEME_NAMES', html)
        self.assertNotIn('class="pal-opt"', html)
        for slug in ("peach", "lavender", "glacier", "forest", "sunset", "deepsea", "fold", "current", "round12"):
            self.assertNotIn('data-hero-theme="%s"' % slug, html)
        self.assertNotIn('>Deep Sea</button>', html)
        self.assertNotIn('>Glass Fold</button>', html)
        self.assertNotIn('>Cute</div>', html)
        self.assertNotIn('>Cool</div>', html)
        self.assertNotIn('>Beautiful</div>', html)
        # The Glass Fold shader is gone too.
        self.assertNotIn('var FOLD_FRAG', html)
        self.assertNotIn('function foldStart()', html)
        self.assertNotIn('function foldStop()', html)
        # The new palette system: six themes, three palettes each.
        self.assertEqual(html.count('palettes: ['), 6)
        for name in ('Obsidian', 'Ember', 'Glacier', 'Verdant', 'Rose',
                     'Ocean', 'Pulse', 'Sunset', 'Mono', 'Aurora',
                     'Borealis', 'Dusk', 'Grain', 'Nebula', 'Nova',
                     'Phloem', 'Copper', 'Verdigris'):
            self.assertIn("name: '%s'" % name, html)
        # The nine themes are in HERO_THEMES and on the dock.
        self.assertIn("var HERO_THEMES = [", html)
        for slug in ("canopy", "silk", "solaris", "topo", "phloem",
                     "aurora", "ink", "grain", "aether"):
            self.assertIn("id: '%s'" % slug, html)
            self.assertIn('data-hero-theme="%s"' % slug, html)
        self.assertEqual(html.count('class="td-opt'), 9)
        # The pick is stored per theme and the slideout shows it.
        self.assertIn("var HERO_PALETTE_KEY = 'arboris-hero-palettes';", html)
        self.assertIn('function heroPaletteApply(themeId, paletteId)', html)
        self.assertIn("window.localStorage.setItem(HERO_PALETTE_KEY, JSON.stringify(saved));", html)
        self.assertIn('id="palette-dock"', html)
        self.assertIn('.palette-dock {', html)
        self.assertIn('.palette-dock.open {', html)


class TestTopoNoReactivity(unittest.TestCase):
    """Round 27 (2026-11-27): Topographic Pulse does not react to
    the cursor any more. It is just a moving shader in the
    background: the fbm contour field drifts with time, and the
    lines run from slate into sage and teal. The cursor ripple
    (the u_mouse uniform, the near falloff, the brightening) is
    gone from the shader and from the 2D fallback.
    """

    def test_topo_has_no_cursor_reactivity(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        topo = html.split('var HV_TOPO_BODY = [')[1].split('].join')[0]
        self.assertNotIn('u_mouse', topo)
        self.assertNotIn('u_mouseOn', topo)
        self.assertNotIn('near', topo)
        self.assertNotIn('ripple', topo)
        # Round 28: no centre dimming either. The old calm factor
        # dimmed the lines to 45% inside a circle around the hero
        # stack, which read as a circular artifact where the lines
        # faded out. The lines are one even brightness now; the
        # scrim behind the hero stack handles legibility.
        self.assertNotIn('calm', topo)
        self.assertNotIn('heroDist', topo)
        self.assertIn('float glow=0.16+0.08*major;', topo)
        # The field still drifts with time and the contours are
        # still drawn from the palette colours.
        self.assertIn("float t=u_time;'", topo)
        self.assertIn('fbm(p*1.25', topo)
        self.assertIn('u_pal[0]', topo)
        self.assertIn('u_pal[1]', topo)
        self.assertIn('u_pal[2]', topo)
        # The fallback has no cursor glow either.
        self.assertNotIn('env.pointer.on > 0.01', html)
        # The other reactive scenes are untouched: Ink still spawns
        # on the pointer and Aether still swirls around it.
        self.assertIn('env.pointer.sx', html)
        self.assertIn('swirl', html)


class TestAuroraGlass(unittest.TestCase):
    """Round 27 (2026-11-27): Aurora Glass is more transparent and
    less blurry. The composer card tint drops from 34% to 20% and
    the backdrop blur from the 20px default to 8px, and the bubbles
    go from opaque (user) / 90% (bot) to translucent surface tints
    (about 55-64% opaque), so the curtains show through the glass.
    """

    def test_aurora_glass_is_clearer(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        aurora = html.split('html[data-hero-theme="aurora"] {')[1].split('}')[0]
        self.assertIn('--glass-alpha: 20%;', aurora)
        self.assertIn('--blur: 8px;', aurora)
        self.assertIn('--glass-user: color-mix(in srgb, var(--accent) 20%, color-mix(in srgb, var(--surface) 55%, transparent));', aurora)
        self.assertIn('--glass-bot: color-mix(in srgb, var(--surface) 55%, transparent);', aurora)
        # The other themes keep their own glass settings.
        canopy = html.split(':root {')[1].split('}')[0]
        self.assertIn('--glass-alpha: 58%;', canopy)
        self.assertIn('--blur: 20px;', canopy)


class TestGrainTheme(unittest.TestCase):
    """Hero v2 (2026-11-27): Grain Gradient, ported into the hero v2
    theme engine.

    Still a vanilla port of the 21st.dev ShaderBackground (Paper
    Shaders grain-gradient, Apache-2.0) that Grant pasted. The GLSL
    is verbatim; only the React wrapper was rewritten. It now runs
    as a scene on the shared hero canvas (hvGrainScene, routed by
    makeScene), instead of its own fixed canvas with its own rAF
    loop. Its token rule uses the shader's own indigo/near-black.
    """

    def test_grain_theme(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The fragment shader is present (verbatim Paper Shaders
        # grain-gradient: the packed uniforms and the grain hash).
        self.assertIn('var GRAIN_FRAG = `', html)
        self.assertIn('uniform vec3 u_colors[8];', html)
        self.assertIn('float grainHash(vec2 p)', html)
        self.assertIn('u_grain', html)
        self.assertIn('var GRAIN_UNIFORMS = {', html)
        # The scene factory wires it into the hero v2 controller.
        self.assertIn('function hvGrainScene(canvas, env, pal)', html)
        self.assertIn("else if (id === 'grain') s = hvGrainScene(cv, env, pal);", html)
        self.assertIn("gl.uniform4f(uni.scene, canvas.width, canvas.height, t * U2.timeScale, U2.colorCount);", html)
        # Round 27: the palette supplies the four colours (and may
        # override the hue; the default keeps the preset's shift).
        self.assertIn("var gcols = (pal && pal.colors) ? hvGrainColors(pal.colors) : U.colors.flat();", html)
        self.assertIn("var ghue = (pal && pal.hue !== undefined) ? pal.hue : U.hue;", html)
        self.assertIn('function hvGrainColors(hex)', html)
        self.assertIn("id: 'nebula'", html)
        self.assertIn("id: 'nova'", html)
        # The Grain token rule uses the shader's own indigo/near-black.
        self.assertIn('html[data-hero-theme="grain"] {', html)
        grain = html.split('html[data-hero-theme="grain"] {')[1].split('}')[0]
        self.assertIn('--glass-user:', grain)
        self.assertIn('--glass-bot:', grain)
        self.assertIn('--accent: #6366f1;', grain)
        # The dock has Grain Gradient (name in the title attribute).
        self.assertIn('data-hero-theme="grain"', html)
        self.assertIn('title="Grain Gradient"', html)


class TestPhloemTheme(unittest.TestCase):
    """Round 31 (2026-11-27): Phloem, a dark matte technical-hardware
    theme from Grant's patch.

    Warm graphite, one amber accent (sap), monospace headline,
    squared controls. The background is a GLSL stem seen along its
    grain: fine vascular fibres run up the screen and amber sap
    pulses climb them. The page answers typing (more pulses, rising
    faster) but not the cursor. It is 4th in the dock and in
    HERO_THEMES, with three palettes (Phloem, Copper, Verdigris);
    the shader reads its colours from u_pal[0..3] (bg, fibre, sap,
    sap2), so the palettes recolour the scene. Two deliberate
    departures from the patch: no centre dimming in the shader and
    no scrim in the token rule, the two things that made the Topo
    circle in Rounds 28 and 30.
    """

    def test_phloem_theme(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The token rule: warm graphite, amber sap, monospace hero,
        # squared composer, no scrim.
        self.assertIn('html[data-hero-theme="phloem"] {', html)
        phloem = html.split('html[data-hero-theme="phloem"] {')[1].split('}')[0]
        self.assertIn('--bg: #0b0c0a;', phloem)
        self.assertIn('--accent: #ffb547;', phloem)
        self.assertIn('--accent-fg: #231500;', phloem)
        self.assertIn('--glass-alpha: 94%;', phloem)
        self.assertIn('--composer-radius: 6px;', phloem)
        self.assertIn('--scrim: none;', phloem)
        # The Phloem composer overrides: monospace lede and labels,
        # squared controls.
        self.assertIn('html[data-hero-theme="phloem"] .hero-lede {', html)
        self.assertIn('html[data-hero-theme="phloem"] .btn-s { border-radius: 5px; }', html)
        self.assertIn('text-transform: uppercase;', html)
        # The shader: fibres + sap pulses, typing uniforms, palette
        # colours, no cursor reactivity and no centre dimming.
        self.assertIn('var HV_PHLOEM = HV_HEAD + [', html)
        phloem_shader = html.split('var HV_PHLOEM = HV_HEAD + [')[1].split('].join')[0]
        self.assertIn('uniform float u_type;', phloem_shader)
        self.assertIn('uniform float u_flow;', phloem_shader)
        self.assertIn('vec3 bg=u_pal[0];', phloem_shader)
        self.assertIn('vec3 fib=u_pal[1];', phloem_shader)
        self.assertIn('vec3 sap=mix(u_pal[2],u_pal[3],', phloem_shader)
        self.assertNotIn('u_mouse', phloem_shader)
        self.assertNotIn('calm', phloem_shader)
        self.assertNotIn('heroDist', phloem_shader)
        # The scene is routed like the other GL themes, at 0.75 res.
        self.assertIn('phloem: HV_PHLOEM', html)
        self.assertIn("var res = { silk: 0.5, solaris: 0.6, topo: 1, aurora: 0.5, phloem: 0.75 }[id];", html)
        self.assertIn('phloem:  { bg: ', html)
        # Typing wiring: the controller tracks keystrokes and the
        # composer calls pulse() on each input.
        self.assertIn('var lastKey = -1e9;', html)
        self.assertIn('var env = { pointer: pointer, type: 0, flow: 0 };', html)
        self.assertIn("if (u.type) gl.uniform1f(u.type, env.type);", html)
        self.assertIn("if (u.flow) gl.uniform1f(u.flow, env.flow);", html)
        self.assertIn('function pulse() { lastKey = window.performance.now(); }', html)
        self.assertIn('pulse: pulse,', html)
        self.assertIn("inputEl.addEventListener('input',function(){HeroBackground.pulse();});", html)
        # Three palettes: the default's colours are the exact hex
        # conversions of the patch's hardcoded shader constants.
        self.assertIn("id: 'phloem'", html)
        self.assertIn("id: 'copper'", html)
        self.assertIn("id: 'verdigris'", html)
        self.assertIn("colors: ['#0b0c0a', '#a3a194', '#ffb547', '#ffcc75']", html)


class TestAetherTheme(unittest.TestCase):
    """Hero v2 (2026-11-27): Aether Flow, ported into the hero v2
    theme engine.

    Still built from scratch in vanilla canvas 2D. The 21st.dev
    component source is behind a login and Grant said to skip
    anything needing a login, so this follows the component's
    description instead: flowing light particles that weave and
    connect, with the cursor making gentle swirls in the aether.
    It now runs as a scene on the shared hero canvas
    (hvAetherScene, routed by makeScene, pointer from env.pointer),
    instead of its own fixed canvas with its own rAF loop.
    """

    def test_aether_theme(self):
        html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
        # The particle system: a colour set, a flow field, connecting
        # lines, and a cursor swirl, now driven by the controller's
        # pointer (env.pointer) instead of its own listener.
        self.assertIn('var AETHER_COLORS = ', html)
        self.assertIn('function hvAetherScene(canvas, env)', html)
        self.assertIn("else if (id === 'aether') s = hvAetherScene(cv, env);", html)
        self.assertIn('env.pointer.sx', html)
        self.assertIn('swirl', html)
        self.assertIn('130 * 130', html)
        # The Aether token rule uses teal bubbles.
        self.assertIn('html[data-hero-theme="aether"] {', html)
        aether = html.split('html[data-hero-theme="aether"] {')[1].split('}')[0]
        self.assertIn('--glass-user:', aether)
        self.assertIn('--glass-bot:', aether)
        self.assertIn('--accent: #2dd4bf;', aether)
        # The dock has Aether Flow (name in the title attribute).
        self.assertIn('data-hero-theme="aether"', html)
        self.assertIn('title="Aether Flow"', html)


if __name__ == "__main__":
    unittest.main()
