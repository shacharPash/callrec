"""Tests for the engine's transcript logic: the parts that need no microphone, models or macOS.

Run from the repo root (no dependencies beyond Python 3.11):

    python3 -m unittest discover tests
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_engine():
    loader = importlib.machinery.SourceFileLoader("callrec_engine", str(ROOT / "callrec"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cr = load_engine()


def srt(*blocks: tuple[str, str, str]) -> str:
    return "\n\n".join(f"{n}\n{a} --> {b}\n{t}" for n, (a, b, t) in enumerate(blocks, 1)) + "\n"


class TimeFormatting(unittest.TestCase):
    def test_fmt_dur(self):
        self.assertEqual(cr.fmt_dur(0), "0:00")
        self.assertEqual(cr.fmt_dur(59.9), "0:59")
        self.assertEqual(cr.fmt_dur(61), "1:01")
        self.assertEqual(cr.fmt_dur(3725), "1:02:05")

    def test_srt_time_round_trips_through_span(self):
        self.assertEqual(cr.srt_time(3725.5), "01:02:05,500")
        m = cr.SPAN_RE.search(f"{cr.srt_time(1.25)} --> {cr.srt_time(3600.001)}")
        self.assertEqual(cr.span_seconds(m), (1.25, 3600.001))

    def test_slug(self):
        self.assertEqual(cr.slug("Weekly sync / Q3!"), "Weekly-sync-Q3")
        self.assertEqual(cr.slug("שיחה עם דני"), "שיחה-עם-דני")
        self.assertEqual(len(cr.slug("x" * 100)), 40)


class SrtParsing(unittest.TestCase):
    def test_srt_lines_skips_empty_blocks(self):
        text = srt(("00:00:01,000", "00:00:02,500", "hello there"),
                   ("00:00:03,000", "00:00:04,000", "  "),
                   ("00:01:00,000", "00:01:01,000", "two\nrows"))
        self.assertEqual(cr.srt_lines(text), [(1.0, 2.5, "hello there"), (60.0, 61.0, "two rows")])

    def test_shift_srt_moves_both_ends_and_drops_index(self):
        blocks = cr.shift_srt(srt(("00:00:01,000", "00:00:02,000", "hi")), 90.5)
        self.assertEqual(blocks, ["00:01:31,500 --> 00:01:32,500\nhi"])


class EchoFilter(unittest.TestCase):
    theirs = [(10.0, 13.0, "we will ship the release on Monday morning")]

    def test_their_words_on_your_side_are_echo(self):
        self.assertTrue(cr.is_echo((10.5, 13.5, "ship the release on Monday"), self.theirs))

    def test_short_replies_are_kept(self):
        self.assertFalse(cr.is_echo((11.0, 11.5, "on Monday"), self.theirs))

    def test_same_words_far_away_are_kept(self):
        self.assertFalse(cr.is_echo((40.0, 43.0, "ship the release on Monday"), self.theirs))

    def test_your_own_words_are_kept(self):
        self.assertFalse(cr.is_echo((10.5, 13.5, "sounds good to me thanks"), self.theirs))


class Markdown(unittest.TestCase):
    def test_stereo_sides_and_merging(self):
        text = srt(("00:00:01,000", "00:00:02,000", "(speaker 0) Hi"),
                   ("00:00:02,000", "00:00:03,000", "(speaker 0) how are you"),
                   ("00:00:04,000", "00:00:05,000", "(speaker 1) Fine"))
        self.assertEqual(cr.srt_to_markdown(text, stereo=True, lang="en"),
                         "**Me** (00:00:01): Hi how are you\n\n**Them** (00:00:04): Fine\n")

    def test_hebrew_labels(self):
        text = srt(("00:00:01,000", "00:00:02,000", "(speaker 1) שלום"))
        self.assertEqual(cr.srt_to_markdown(text, stereo=True, lang="he"), "**הצד השני** (00:00:01): שלום\n")

    def test_overlap_goes_to_the_louder_side(self):
        text = srt(("00:00:00,000", "00:00:01,000", "(speaker ?) both talking"))
        levels = ([0.1] * 10, [0.9] * 10)
        self.assertEqual(cr.srt_to_markdown(text, stereo=True, lang="en", levels=levels),
                         "**Them** (00:00:00): both talking\n")

    def test_mono_has_no_speakers_and_drops_hallucinations(self):
        text = srt(("00:00:01,000", "00:00:02,000", "Real words"),
                   ("00:00:03,000", "00:00:04,000", "Thanks for watching!"))
        self.assertEqual(cr.srt_to_markdown(text, stereo=False, lang="en"), "Real words (00:00:01)\n")


class MuteRanges(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.log = self.folder / "mute-log"
        self.saved = cr.MUTE_LOG
        cr.MUTE_LOG = self.log
        cr.write_meta(self.folder, started_at=1000.0)

    def tearDown(self):
        cr.MUTE_LOG = self.saved
        self.tmp.cleanup()

    def test_pairs_and_still_muted_at_the_end(self):
        self.log.write_text("on 1010\noff 1020\nbroken line\non 1030\n")
        self.assertEqual(cr.mute_ranges(self.folder), [(10.0, 20.0), (30.0, 1e7)])
        self.assertEqual(cr.mute_filter([(10.0, 20.0)]), "volume=0:enable='between(t,10.00,20.00)',")

    def test_mute_before_the_recording_counts_from_its_start(self):
        self.log.write_text("on 990\noff 1005\n")
        self.assertEqual(cr.mute_ranges(self.folder), [(0.0, 5.0)])

    def test_no_log_no_ranges(self):
        self.assertEqual(cr.mute_ranges(self.folder), [])
        self.assertEqual(cr.mute_filter([]), "")


class Listing(unittest.TestCase):
    def test_preview_skips_the_header_even_when_the_title_has_dashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "2026-11-30_1000_Zoom"
            folder.mkdir()
            (folder / "meta.json").write_text(json.dumps({"duration": 65, "language": "en"}))
            meta = {"title": "Roadmap --- Q3", "started": "2026-11-30T10:00:00"}
            body = cr.srt_to_markdown(srt(("00:00:01,000", "00:00:02,000", "(speaker 0) Hello")), True, "en")
            (folder / "call.transcript.md").write_text(
                cr.header(folder, Path("call.m4a"), 65, "en", meta) + body, encoding="utf-8")
            saved = cr.REC_DIR
            cr.REC_DIR = Path(tmp)
            try:
                out = StringIO()
                with redirect_stdout(out):
                    cr.list_recordings()
            finally:
                cr.REC_DIR = saved
        row = out.getvalue().splitlines()[0]
        self.assertTrue(row.startswith("✔ 2026-11-30_1000_Zoom"), row)
        self.assertTrue(row.rstrip().endswith("Me: Hello"), row)


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
