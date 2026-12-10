from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest

from batch import files_in_folder, process_file
from file_window import Window


TEXT = "1\n00:00:00,250 --> 00:00:04,000\nСубтитры\n"


class BatchTest(unittest.TestCase):
    def test_folder_selection_includes_supported_files_at_top_level(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            nested = root / "nested"
            nested.mkdir()
            (nested / "more.srt").write_text(TEXT, encoding="utf-8")
            (root / "Episode.TTML").touch()
            (root / "part.DFXP").touch()
            (root / "notes.txt").touch()
            (root / "directory.srt").mkdir()
            self.assertEqual([file.name for file in files_in_folder(root)], ["Episode.TTML", "part.DFXP"])

    def test_continues_after_bad_file_and_accepts_mixed_encodings(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            a = root / "a.srt"
            b = root / "b.srt"
            bad = root / "bad.srt"
            a.write_text(TEXT, encoding="utf-8")
            bad.write_bytes(b"invalid")
            b.write_bytes(TEXT.encode("cp1251"))
            worker = SimpleNamespace(cancel=Event(), events=Queue())
            Window.worker(worker, [("a", a), ("bad", bad), ("b", b)], "ttml", "auto", root)
            first, failed, last = (worker.events.get_nowait() for _ in range(3))
            self.assertEqual([(row, result.status) for row, result in (first, failed, last)],
                             [("a", "Сохранён"), ("bad", "Ошибка"), ("b", "Сохранён")])
            self.assertIsNone(worker.events.get_nowait())
            self.assertIn("Субтитры", (root / "b.ttml").read_text(encoding="utf-8"))
            self.assertFalse((root / "bad.ttml").exists())

    def test_same_output_name_and_concurrent_saves_keep_all_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "subtitle.srt"
            source.write_text(TEXT, encoding="utf-8")
            existing = root / "subtitle.ass"
            existing.write_bytes(b"already here")
            with ThreadPoolExecutor(max_workers=2) as executor:
                tasks = [executor.submit(process_file, source, "ass", "auto", root) for _ in range(2)]
                saved = {task.result().destination.name for task in tasks}
            self.assertEqual(saved, {"subtitle (2).ass", "subtitle (3).ass"})
            self.assertEqual(existing.read_bytes(), b"already here")
            self.assertEqual(source.read_text(encoding="utf-8"), TEXT)

    def test_same_format_is_skipped_and_preview_writes_nothing(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "subtitle.srt"
            source.write_text(TEXT, encoding="utf-8")
            self.assertEqual(process_file(source, "srt", "auto", root).status, "Пропущен")
            self.assertEqual(process_file(source, "ass", "auto").status, "Предпросмотр")
            self.assertEqual(list(root.iterdir()), [source])


if __name__ == "__main__":
    unittest.main()
