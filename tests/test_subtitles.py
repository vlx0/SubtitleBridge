from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from subtitles import Cue, FORMATS, convert, parse, parse_ass, parse_ttml


class SubtitleBridgeTest(unittest.TestCase):
    def test_round_trip_preserves_unicode_text_and_timestamps(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "talk.srt"
            source.write_bytes("1\r\n00:00:12,345 --> 00:00:15,601\r\nПервая\r\nстрока\r\n".encode("cp1251"))
            data, suffix, count, omitted = convert(source, "cp1251")
            self.assertEqual((suffix, count, omitted), (".vtt", 1, 0))
            self.assertIn("00:00:12.345 --> 00:00:15.601", data.decode())
            vtt = root / "talk.vtt"
            vtt.write_bytes(data)
            data, suffix, count, omitted = convert(vtt, "utf-8-sig")
        self.assertEqual((suffix, count, omitted), (".srt", 1, 0))
        self.assertIn("00:00:12,345 --> 00:00:15,601\nПервая\nстрока\n", data.decode())

    def test_records_omitted_vtt_settings_and_supports_short_clock(self):
        cues, omitted = parse("WEBVTT\n\nNOTE комментарий\n\n00:10.000 --> 00:13.000 align:left\nПривет", True)
        self.assertEqual((cues[0].start, cues[0].end, omitted), (10_000, 13_000, 2))

    def test_webvtt_output_escapes_literal_characters(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "text.srt"
            source.write_text("1\n00:00:01,000 --> 00:00:02,000\n<i>А & Б</i> < 5 --> 6\n", encoding="utf-8")
            data, _, _, _ = convert(source, target="vtt")
        self.assertIn("<i>А &amp; Б</i> &lt; 5 --&gt; 6", data.decode("utf-8"))

    def test_invalid_interval_is_not_exported(self):
        with self.assertRaisesRegex(ValueError, "конец"):
            parse("1\n00:00:02,000 --> 00:00:01,000\nТекст", False)

    def test_all_twenty_directions_preserve_text_and_representable_times(self):
        cue = Cue(12_340, 15_600, "Здравствуйте, мир!\nСледующая строка.")
        text = f"1\n00:00:12,340 --> 00:00:15,600\n{cue.text}\n"
        readers = {
            "srt": lambda body: parse(body, False), "vtt": lambda body: parse(body, True),
            "ass": parse_ass, "ssa": parse_ass, "ttml": parse_ttml,
        }
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            srt = folder / "original.srt"
            srt.write_text(text, encoding="utf-8")
            fixtures = {"srt": srt}
            for source in FORMATS.keys() - {"srt"}:
                content, suffix, _, _ = convert(srt, target=source)
                fixture = folder / f"source{suffix}"
                fixture.write_bytes(content)
                fixtures[source] = fixture
            for original, path in fixtures.items():
                for target in FORMATS.keys() - {original}:
                    with self.subTest(original=original, target=target):
                        data, suffix, count, _ = convert(path, target=target)
                        self.assertEqual((suffix, count), (f".{target}", 1))
                        self.assertEqual(readers[target](data.decode("utf-8"))[0], [cue])

    def test_ass_rounds_outwards_and_preserves_literal_text(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "talk.srt"
            line = r"Фигурные {скобки}, C:\Notes"
            source.write_text(f"1\n00:00:00,124 --> 00:00:00,126\n{line}\n", encoding="utf-8")
            data, _, _, _ = convert(source, target="ass")
        cues, _ = parse_ass(data.decode())
        self.assertEqual(cues, [Cue(120, 130, line)])

    def test_ass_reads_dialogue_with_commas_and_ignores_drawings(self):
        data = (
            "[Script Info]\nWrapStyle: 2\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Comment: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,hidden\n"
            "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,"
            r"{\i1}Привет, мир{\i0}\nвторая строка" "\n"
            "Dialogue: 0,0:00:02.00,0:00:03.00,Default,,0,0,0,,"
            r"{\p1}m 0 0 l 20 20{\p0}" "\n"
        )
        cues, omitted = parse_ass(data)
        self.assertEqual(cues, [Cue(1000, 2000, "Привет, мир\nвторая строка")])
        self.assertEqual(omitted, 3)

    def test_ttml_dfxp_reads_inherited_begin_and_duration(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<tt xmlns="http://www.w3.org/ns/ttml"><body><div begin="1.5s" dur="5s">'
            '<p begin="250ms" dur="2s">Первая <span>строка</span><br/>вторая &amp; третья</p>'
            '<p begin="4s" dur="2s">До границы контейнера</p></div></body></tt>'
        )
        with TemporaryDirectory() as directory:
            source = Path(directory) / "show.dfxp"
            source.write_bytes(xml.encode("utf-16"))
            data, suffix, count, _ = convert(source, target="srt")
        self.assertEqual((suffix, count), (".srt", 2))
        self.assertEqual(parse(data.decode(), False)[0], [
            Cue(1750, 3750, "Первая строка\nвторая & третья"),
            Cue(5500, 6500, "До границы контейнера"),
        ])

    def test_ttml_reports_an_unsupported_timing_profile(self):
        with self.assertRaisesRegex(ValueError, "Последовательный контейнер"):
            parse_ttml('<tt><body><div timeContainer="seq"><p dur="2s">Текст</p></div></body></tt>')

    def test_ttml_output_handles_markup_and_xml_escaping(self):
        text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<i>А &amp; Б &lt; В</i>\n"
        with TemporaryDirectory() as directory:
            source = Path(directory) / "text.vtt"
            source.write_text(text, encoding="utf-8")
            data, _, _, omitted = convert(source, target="ttml")
        self.assertIn(b"&amp;", data)
        self.assertEqual(parse_ttml(data.decode())[0], [Cue(1000, 2000, "А & Б < В")])
        self.assertEqual(omitted, 1)


if __name__ == "__main__":
    unittest.main()
