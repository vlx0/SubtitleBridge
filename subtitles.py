"""Чтение и запись SRT, WebVTT, ASS, SSA и TTML."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from html import escape, unescape
from pathlib import Path
import re
from xml.etree import ElementTree as ET


MAX_BYTES = 5 * 1024 * 1024
FORMATS = {"srt": "SRT", "vtt": "WebVTT", "ass": "ASS", "ssa": "SSA", "ttml": "TTML"}
INPUT_SUFFIXES = {f".{key}": key for key in FORMATS} | {".dfxp": "ttml"}
SRT_TIME = re.compile(r"(\d{2,7}):(\d{2}):(\d{2}),(\d{3})", re.ASCII)
VTT_TIME = re.compile(r"(?:(\d{2,7}):)?(\d{2}):(\d{2})\.(\d{3})", re.ASCII)
ASS_TIME = re.compile(r"(\d{1,7}):(\d{2}):(\d{2})\.(\d{2})", re.ASCII)
TTML_CLOCK = re.compile(r"(\d{2,7}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?", re.ASCII)
TTML_OFFSET = re.compile(r"(\d{1,12}(?:\.\d{1,9})?)(ms|s|m|h)", re.ASCII)
TIMING = re.compile(r"(\S+)[ \t]+-->[ \t]+(\S+)(?:[ \t]+(.*))?")
TEXT_TAGS = re.compile(
    r"</?(?:b|i|u|s|font|c|v|lang|ruby|rt)(?:\.[^\s<>]+|[ \t][^<>]*)?>|"
    r"<\d{2,7}:\d{2}(?::\d{2})?\.\d{3}>",
    re.IGNORECASE,
)
LITERAL_ENTITY = re.compile(r"&(?:amp|lt|gt|nbsp|lrm|rlm|#\d{1,7}|#x[0-9a-f]{1,6});", re.IGNORECASE)
VTT_INLINE = re.compile(r"(</?[biu]>|" + LITERAL_ENTITY.pattern + ")", re.IGNORECASE)
ASS_OVERRIDES = re.compile(r"(\\[{}]|\{[^{}]*\})")
ASS_DRAWING = re.compile(r"\\p(-?\d+)", re.IGNORECASE)
ASS_ESCAPES = {"N": "\n", "n": " ", "h": "\u00a0", "\u2060": "\\"}
XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
TTML = "http://www.w3.org/ns/ttml"
TTML_LEGACY = "http://www.w3.org/2006/10/ttaf1"
TTML_TIME_BASE = "{http://www.w3.org/ns/ttml#parameter}timeBase"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
ASS_STYLE = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
    "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
    "Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: Default,Arial,24,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,"
    "100,100,0,0,1,2,0,2,15,15,15,1\n"
)
SSA_STYLE = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, TertiaryColour, BackColour, "
    "Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, AlphaLevel, Encoding\n"
    "Style: Default,Arial,24,16777215,255,0,0,0,0,1,2,0,2,15,15,15,0,1\n"
)


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str


def milliseconds(value: str, web: bool) -> int:
    match = (VTT_TIME if web else SRT_TIME).fullmatch(value)
    if not match:
        raise ValueError(f"Неверная временная метка {value!r}.")
    hours, minutes, seconds, fraction = (int(part or "0") for part in match.groups())
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"Неверная временная метка {value!r}.")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + fraction


def timestamp(value: int, web: bool) -> str:
    value, fraction = divmod(value, 1000)
    value, seconds = divmod(value, 60)
    hours, minutes = divmod(value, 60)
    separator = "." if web else ","
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{fraction:03}"


def parse(text: str, web: bool) -> tuple[list[Cue], int]:
    blocks = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip("\n"))
    omitted = 0
    if web:
        header = blocks.pop(0).splitlines()
        if not header or not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0]):
            raise ValueError("В начале файла не найден заголовок WEBVTT.")
        if any("-->" in line for line in header):
            raise ValueError("После заголовка WEBVTT нужна пустая строка.")
        omitted += len(header) > 1
    cues = []
    for block in blocks:
        lines = block.split("\n")
        if not block.strip():
            continue
        if web and (lines[0] in {"STYLE", "REGION", "NOTE"} or lines[0].startswith(("NOTE ", "NOTE\t"))):
            omitted += 1
            continue
        if len(lines) > 1 and "-->" not in lines[0]:
            if not web and not lines[0].strip().isdigit():
                raise ValueError(f"У блока {len(cues) + 1} неверный номер.")
            lines = lines[1:]
        timing = TIMING.fullmatch(lines[0].strip())
        if not timing or len(lines) < 2:
            raise ValueError(f"У блока {len(cues) + 1} отсутствует время или текст.")
        start, end = (milliseconds(timing[i], web) for i in (1, 2))
        if end <= start:
            raise ValueError(f"У блока {len(cues) + 1} конец должен быть позже начала.")
        omitted += bool(timing[3])
        cues.append(Cue(start, end, "\n".join(lines[1:])))
    if not cues:
        raise ValueError("В файле нет реплик.")
    return cues, omitted


def ass_milliseconds(value: str) -> int:
    match = ASS_TIME.fullmatch(value)
    if not match:
        raise ValueError(f"Неверная временная метка ASS/SSA {value!r}.")
    hours, minutes, seconds, centiseconds = map(int, match.groups())
    if minutes >= 60 or seconds >= 60:
        raise ValueError(f"Неверная временная метка ASS/SSA {value!r}.")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + centiseconds * 10


def ass_text(value: str, wrap_style: str) -> tuple[str, bool]:
    output = []
    drawing = False
    has_overrides = False
    for index, part in enumerate(ASS_OVERRIDES.split(value)):
        if index % 2 and part.startswith("{"):
            has_overrides |= part != "{}"
            modes = ASS_DRAWING.findall(part)
            if modes:
                drawing = int(modes[-1]) > 0
        elif not drawing:
            output.append(part[1:] if index % 2 else part)
    escapes = ASS_ESCAPES | ({"n": "\n"} if wrap_style == "2" else {})
    return re.sub(r"\\([Nnh\u2060])", lambda match: escapes[match[1]], "".join(output)), has_overrides


def parse_ass(text: str) -> tuple[list[Cue], int]:
    section = ""
    wrap_style = "0"
    columns = None
    cues = []
    omitted = 0
    for line_number, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        trimmed = line.strip()
        if trimmed.startswith("[") and trimmed.endswith("]"):
            section = trimmed[1:-1].casefold()
            continue
        key, separator, value = line.partition(":")
        if not separator:
            continue
        key = key.strip().casefold()
        if section == "script info" and key == "wrapstyle":
            wrap_style = value.strip()
        if section in {"v4 styles", "v4+ styles", "v4++ styles"} and key == "style":
            omitted += 1
        if section != "events":
            continue
        if key == "format":
            fields = [name.strip().casefold() for name in value.split(",")]
            if not {"start", "end", "text"}.issubset(fields) or fields[-1] != "text":
                raise ValueError("Ожидается формат Events с полями Start, End и завершающим Text.")
            columns = len(fields), fields.index("start"), fields.index("end")
        elif key == "comment":
            omitted += 1
        elif key == "dialogue":
            # The published V4 and V4+ layouts put the two times in columns 2 and 3.
            width, first, last = columns or (10, 1, 2)
            values = value.lstrip(" \t").split(",", width - 1)
            if len(values) != width:
                raise ValueError(f"Неверное число полей Dialogue в строке {line_number}.")
            start, end = (ass_milliseconds(values[index].strip()) for index in (first, last))
            if end <= start:
                raise ValueError(f"В строке {line_number} конец должен быть позже начала.")
            content, styled = ass_text(values[-1], wrap_style)
            omitted += styled or not content.strip()
            if content.strip():
                cues.append(Cue(start, end, content))
    return cues, omitted


def ttml_milliseconds(value: str) -> int:
    if match := TTML_CLOCK.fullmatch(value):
        hours, minutes, seconds = map(int, match.groups()[:3])
        if max(minutes, seconds) < 60:
            fraction = Decimal(f"0.{match[4] or '0'}")
            result = ((hours * 60 + minutes) * 60 + seconds + fraction) * 1000
            return int(result.to_integral_value(rounding=ROUND_HALF_UP))
    if match := TTML_OFFSET.fullmatch(value):
        unit_ms = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000}
        result = Decimal(match[1]) * unit_ms[match[2]]
        return int(result.to_integral_value(rounding=ROUND_HALF_UP))
    raise ValueError(f"Неподдерживаемая временная метка TTML {value!r}.")


def local_name(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def ttml_text(node: ET.Element, depth: int = 0) -> str:
    if depth > 64:
        raise ValueError("Слишком много уровней вложенности в TTML.")
    output = [node.text or ""]
    for child in node:
        if any(key in child.attrib for key in ("begin", "end", "dur", "timeContainer")):
            raise ValueError("Временные метки внутри строки TTML пока не поддерживаются.")
        if local_name(child) == "br":
            output.append("\0")
        else:
            output.append(ttml_text(child, depth + 1))
        output.append(child.tail or "")
    return "".join(output)


def parse_ttml(text: str) -> tuple[list[Cue], int]:
    if "<!DOCTYPE" in text.upper():
        raise ValueError("Объявление DTD в TTML не поддерживается.")
    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
    except (ET.ParseError, UnicodeError) as error:
        raise ValueError(f"Ошибка XML в TTML. {error}") from error
    if root.tag not in {f"{{{TTML}}}tt", f"{{{TTML_LEGACY}}}tt", "tt"}:
        raise ValueError("В файле нет корневого элемента TTML.")
    time_base = root.get(TTML_TIME_BASE, root.get("{http://www.w3.org/2006/10/ttaf1#parameter}timeBase", "media"))
    if time_base != "media":
        raise ValueError("Для TTML поддерживается временная база media.")

    omitted = sum(local_name(element) in {"style", "region"} for element in root.iter())
    cues: list[Cue] = []
    pending = [(root, 0, None, False, 0)]
    while pending:
        node, origin, parent_end, preserve, depth = pending.pop()
        if depth > 64:
            raise ValueError("Слишком много уровней вложенности в TTML.")
        if node.get("timeContainer", "par") != "par":
            raise ValueError("Последовательный контейнер времени TTML пока не поддерживается.")
        start = origin + ttml_milliseconds(node.get("begin", "0s").strip())
        ends = [] if parent_end is None else [parent_end]
        if "end" in node.attrib:
            ends.append(origin + ttml_milliseconds(node.attrib["end"].strip()))
        if "dur" in node.attrib:
            ends.append(start + ttml_milliseconds(node.attrib["dur"].strip()))
        end = min(ends) if ends else None
        preserve = node.get(XML_SPACE, "preserve" if preserve else "default") == "preserve"
        if local_name(node) != "p":
            pending.extend((child, start, end, preserve, depth + 1) for child in reversed(node)
                           if local_name(child) in {"body", "div", "p"})
            continue
        if end is None or end <= start:
            raise ValueError("У реплики TTML нет конечной метки позже начала.")
        content = ttml_text(node)
        if not preserve:
            content = "\0".join(re.sub(r"[ \r\n\t]+", " ", line).strip(" ") for line in content.split("\0"))
        content = content.replace("\0", "\n")
        if content.strip():
            cues.append(Cue(start, end, content))
    return cues, omitted


def ass_timestamp(value: int) -> str:
    value, fraction = divmod(value, 100)
    value, seconds = divmod(value, 60)
    hours, minutes = divmod(value, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction:02}"


def render_ass(cues: list[Cue], ssa: bool) -> str:
    script = "v4.00" if ssa else "v4.00+"
    style_section = "[V4 Styles]" if ssa else "[V4+ Styles]"
    style = SSA_STYLE if ssa else ASS_STYLE
    layer_field, layer = ("Marked", "Marked=0") if ssa else ("Layer", "0")
    header = (
        f"[Script Info]\nScriptType: {script}\nWrapStyle: 0\nPlayResX: 640\nPlayResY: 360\n"
        f"\n{style_section}\n{style}\n[Events]\n"
        f"Format: {layer_field}, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    rows = []
    for cue in cues:
        start = ass_timestamp(cue.start // 10)
        end = ass_timestamp((cue.end + 9) // 10)
        # A word joiner keeps literal backslashes from turning into ASS commands.
        content = cue.text.replace("\\", "\\\u2060").replace("{", r"\{{}").replace("\n", r"\N")
        rows.append(f"Dialogue: {layer},{start},{end},Default,,0,0,0,,{content}")
    return header + "\n".join(rows) + "\n"


def render_ttml(cues: list[Cue]) -> str:
    root = ET.Element("tt", {"xmlns": TTML, "xml:lang": "und", "xml:space": "preserve"})
    body = ET.SubElement(root, "body")
    group = ET.SubElement(body, "div")
    for cue in cues:
        if XML_INVALID.search(cue.text):
            raise ValueError("В реплике есть символ, который нельзя записать в XML.")
        paragraph = ET.SubElement(group, "p", begin=timestamp(cue.start, True), end=timestamp(cue.end, True))
        first, *rest = cue.text.split("\n")
        paragraph.text = first
        for line in rest:
            ET.SubElement(paragraph, "br").tail = line
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def render_blocks(cues: list[Cue], web: bool, source: str) -> str:
    if web:
        cues = sorted(cues, key=lambda cue: cue.start)
    blocks = []
    for index, cue in enumerate(cues, 1):
        content = cue.text
        if web and source != "vtt":
            if source == "srt":
                parts = VTT_INLINE.split(content)
                content = "".join(
                    part.lower() if index % 2 and part.startswith("<")
                    else escape(unescape(part) if index % 2 else part, quote=False)
                    for index, part in enumerate(parts)
                )
            else:
                content = escape(content, quote=False)
        content = "\n".join(line if line.strip(" \t") else "\u00a0" for line in content.split("\n"))
        interval = f"{timestamp(cue.start, web)} --> {timestamp(cue.end, web)}"
        blocks.append(f"{interval}\n{content}" if web else f"{index}\n{interval}\n{content}")
    return ("WEBVTT\n\n" if web else "") + "\n\n".join(blocks) + "\n"


def format_for(path: Path) -> str:
    kind = INPUT_SUFFIXES.get(path.suffix.casefold())
    if kind is None:
        raise ValueError("Поддерживаются SRT, WebVTT, ASS, SSA и TTML.")
    return kind


def target_for(source: str, target: str | None) -> str:
    if target is None:
        return "vtt" if source == "srt" else "srt"
    if target not in FORMATS:
        raise ValueError("Выбери поддерживаемый выходной формат.")
    return target


def decode_content(data: bytes, encoding: str) -> str:
    try:
        if encoding != "auto":
            return data.decode(encoding)
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            if data.startswith(b"\xef\xbb\xbf"):
                raise
            return data.decode("cp1251")
    except UnicodeDecodeError as error:
        raise ValueError("Не удалось прочитать текст в выбранной кодировке.") from error


def convert(path: Path, encoding: str = "auto", target: str | None = None) -> tuple[bytes, str, int, int]:
    source = format_for(path)
    target = target_for(source, target)
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Файл субтитров больше 5 МиБ.")
    text = decode_content(data, encoding)
    if "\0" in text:
        raise ValueError("В тексте есть нулевые символы. Проверь кодировку файла.")
    if source in {"ass", "ssa"}:
        cues, omitted = parse_ass(text)
    elif source == "ttml":
        cues, omitted = parse_ttml(text)
    else:
        cues, omitted = parse(text, source == "vtt")
    if not cues:
        raise ValueError("В файле нет реплик.")
    if source in {"srt", "vtt"} and target in {"ass", "ssa", "ttml"}:
        plain = []
        for cue in cues:
            stripped, count = TEXT_TAGS.subn("", cue.text)
            omitted += bool(count)
            plain.append(Cue(cue.start, cue.end, LITERAL_ENTITY.sub(lambda m: unescape(m[0]), stripped)))
        cues = plain
    if target in {"ass", "ssa"}:
        text = render_ass(cues, target == "ssa")
    elif target == "ttml":
        text = render_ttml(cues)
    else:
        text = render_blocks(cues, target == "vtt", source)
    return text.encode("utf-8"), f".{target}", len(cues), omitted
