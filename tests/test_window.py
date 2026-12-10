from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch


class WindowTest(unittest.TestCase):
    def wait_for_conversion(self, root, window):
        deadline = time.monotonic() + 5
        while window.running and time.monotonic() < deadline:
            root.update()
            time.sleep(0.01)
        self.assertFalse(window.running)

    def test_select_preview_and_save_two_files(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        build = run_path(str(Path(__file__).resolve().parents[1] / "SubtitleBridge.pyw"))["build"]
        window = build(root)
        with TemporaryDirectory() as directory:
            parent = Path(directory)
            a = parent / "a.srt"
            b = parent / "b.vtt"
            a.write_bytes("1\n00:00:00,250 --> 00:00:04,000\nТекст\n".encode("utf-8"))
            b.write_bytes("WEBVTT\n\n00:00:00.500 --> 00:00:02.750\nДругой текст\n".encode("utf-8"))
            with patch("file_window.filedialog.askopenfilenames", return_value=(str(a), str(a))):
                window.choose_button.invoke()
            with patch("file_window.filedialog.askdirectory", return_value=str(parent)):
                window.folder_button.invoke()
            self.assertEqual(len(window.paths), 2)
            window.target.set("ASS")
            window.preview_button.invoke()
            self.wait_for_conversion(root, window)
            self.assertIn("Реплик 1 · ASS", window.output.get("1.0", "end"))
            self.assertFalse((parent / "a.ass").exists())
            with patch("file_window.filedialog.askdirectory", return_value=str(parent)):
                window.run_button.invoke()
            self.wait_for_conversion(root, window)
            self.assertIn("Сохранено 2", window.status.get())
            self.assertIn("Текст", (parent / "a.ass").read_text(encoding="utf-8"))
            self.assertIn("Другой текст", (parent / "b.ass").read_text(encoding="utf-8"))
