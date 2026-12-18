"""TF1-6: verify lossless chapter order, M4B metadata, and fail-closed export."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import wave

CLI = Path(__file__).resolve().parents[1] / "tf.sh"


class AudioPackage(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.files = []
        for i in (1, 2):
            path = self.root / f"chapter {i}.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(bytes([i, 0]) * 8000)
            self.files.append(path)

    def cmd(self, target, first="章 #1;=", rights=True):
        argv = [str(CLI), "package-audio", "--output", str(target), "--title", "作品 #1",
                "--chapter", first, str(self.files[0]), "--chapter", "章 2", str(self.files[1])]
        if rights:
            argv.append("--rights-confirmed")
        return subprocess.run(argv, capture_output=True, check=False, timeout=20)

    def test_wav_order_and_atomic_no_overwrite(self):
        target = self.root / "out.wav"
        self.assertEqual(self.cmd(target).returncode, 0)
        with wave.open(str(target), "rb") as wav:
            self.assertEqual(wav.readframes(16000), b"\1\0" * 8000 + b"\2\0" * 8000)
        before = target.read_bytes()
        self.assertNotEqual(self.cmd(target).returncode, 0)
        self.assertEqual(target.read_bytes(), before)

    def test_m4b_decodable_and_chapters(self):
        target = self.root / "out.m4b"
        result = self.cmd(target)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_chapters", "-of", "json", str(target)]))
        self.assertEqual(report["format"]["tags"]["title"], "作品 #1")
        for chapter, (start, end, label) in zip(report["chapters"], [(0, .5, "章 #1;="), (.5, 1, "章 2")], strict=True):
            # AAC is encoded per chapter: lengths are the measured AAC lengths (a frame is ~21 ms)
            self.assertAlmostEqual(float(chapter["start_time"]), start, delta=.08)
            self.assertAlmostEqual(float(chapter["end_time"]), end, delta=.08)
            self.assertEqual(chapter["tags"]["title"], label)
        self.assertAlmostEqual(float(report["format"]["duration"]), 1, delta=.1)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(target), "-f", "null", "-"], check=True, timeout=10)

    def test_rights_invalid_metadata_and_symlinks_leave_no_output(self):
        target = self.root / "out.m4b"
        self.assertNotEqual(self.cmd(target, rights=False).returncode, 0)
        self.assertNotEqual(self.cmd(target, first="bad\n[CHAPTER]").returncode, 0)
        link = self.root / "link.wav"
        link.symlink_to(self.files[0])
        self.files[0] = link
        self.assertNotEqual(self.cmd(target).returncode, 0)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob(".tf-audio-*")))
