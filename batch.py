"""Пакетная конвертация и сохранение копий с уникальными именами."""

from dataclasses import dataclass
from itertools import count
from pathlib import Path
from threading import Event

from subtitles import FORMATS, INPUT_SUFFIXES, convert, format_for, target_for


@dataclass(frozen=True)
class Result:
    status: str
    detail: str
    destination: Path | None = None


def files_in_folder(directory: Path) -> list[Path]:
    return sorted(
        (path for path in directory.iterdir() if path.suffix.casefold() in INPUT_SUFFIXES and path.is_file()),
        key=lambda path: path.name.casefold(),
    )


def save_copy(source: Path, directory: Path, suffix: str, data: bytes) -> Path:
    for number in count(1):
        stem = source.stem if number == 1 else f"{source.stem} ({number})"
        destination = directory / f"{stem}{suffix}"
        try:
            output = destination.open("xb")
        except FileExistsError:
            continue
        try:
            with output:
                output.write(data)
        except OSError:
            destination.unlink(missing_ok=True)
            raise
        return destination


def process_file(
    source: Path, target: str | None, encoding: str,
    directory: Path | None = None, cancel: Event | None = None,
) -> Result:
    try:
        original = format_for(source)
        output = target_for(original, target)
        if original == output:
            return Result("Пропущен", f"Файл уже в формате {FORMATS[output]}.")
        data, suffix, cues, omitted = convert(source, encoding, output)
        if cancel is not None and cancel.is_set():
            return Result("Пропущен", "Конвертация остановлена.")
        destination = save_copy(source, directory, suffix, data) if directory is not None else None
    except (OSError, ValueError) as error:
        return Result("Ошибка", str(error))
    detail = f"Реплик {cues} · {FORMATS[output]} · UTF-8"
    if omitted:
        detail += f"\nПропущено служебных блоков или элементов оформления · {omitted}"
    if destination is not None:
        detail += f"\nСохранён файл {destination}"
    preview = data[:8000].decode("utf-8", errors="ignore")[:2000]
    return Result(
        "Сохранён" if destination is not None else "Предпросмотр",
        f"{detail}\n\n{preview.rstrip()}", destination,
    )
