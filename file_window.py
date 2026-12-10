"""Окно пакетной конвертации субтитров."""

from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

from batch import Result, files_in_folder, process_file
from subtitles import FORMATS, INPUT_SUFFIXES


TARGETS = {"Авто": None} | {name: key for key, name in FORMATS.items()}
ENCODINGS = {"Авто": "auto", "UTF-8": "utf-8-sig", "Windows-1251": "cp1251", "UTF-16 с BOM": "utf-16"}


class Window:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.paths: dict[str, Path] = {}
        self.results: dict[str, Result] = {}
        self.events: Queue[tuple[str, Result] | None] = Queue()
        self.counts: Counter[str] = Counter()
        self.cancel = Event()
        self.running = False
        self.work_count = 0
        root.title("SubtitleBridge · Конвертер субтитров")
        root.geometry("845x550")
        root.minsize(635, 400)
        root.protocol("WM_DELETE_WINDOW", self.close)

        main = ttk.Frame(root, padding=15)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        main.rowconfigure(3, weight=1)

        toolbar = ttk.Frame(main)
        toolbar.grid(row=0, column=0, sticky="ew")
        self.choose_button = ttk.Button(toolbar, text="Добавить файлы…", command=self.choose)
        self.choose_button.pack(side="left")
        self.folder_button = ttk.Button(toolbar, text="Добавить папку…", command=self.choose_folder)
        self.folder_button.pack(side="left", padx=5)
        self.remove_button = ttk.Button(toolbar, text="Убрать", command=self.remove)
        self.remove_button.pack(side="left", padx=(0, 5))
        self.preview_button = ttk.Button(toolbar, text="Предпросмотр", command=self.preview)
        self.preview_button.pack(side="left")
        self.run_button = ttk.Button(toolbar, text="Сохранить копии…", command=self.start)
        self.run_button.pack(side="right")

        options = ttk.Frame(main)
        options.grid(row=1, column=0, sticky="ew", pady=(12, 8))
        ttk.Label(options, text="Формат результата").pack(side="left")
        self.target = ttk.Combobox(options, values=tuple(TARGETS), state="readonly", width=12)
        self.target.pack(side="left", padx=(6, 18))
        self.target.set("Авто")
        ttk.Label(options, text="Кодировка исходника").pack(side="left")
        self.encoding = ttk.Combobox(options, values=tuple(ENCODINGS), state="readonly", width=17)
        self.encoding.pack(side="left", padx=6)
        self.encoding.set("Авто")
        for field in (self.target, self.encoding):
            field.bind("<<ComboboxSelected>>", self.options_changed)

        panel = ttk.Frame(main)
        panel.grid(row=2, column=0, sticky="nsew")
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(0, weight=1)
        self.table = ttk.Treeview(panel, columns=("file", "format", "status"), show="headings", height=6)
        for column, heading, width in (
            ("file", "Файл", 390), ("format", "Формат", 90), ("status", "Результат", 135),
        ):
            self.table.heading(column, text=heading, anchor="w")
            self.table.column(column, width=width, minwidth=width, stretch=column == "file")
        self.table.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.table.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.table.configure(yscrollcommand=scroll.set)
        self.table.bind("<<TreeviewSelect>>", self.select)

        self.output = ScrolledText(main, height=7, wrap="word", state="disabled", padx=8, pady=8)
        self.output.grid(row=3, column=0, sticky="nsew", pady=(9, 0))
        self.status = tk.StringVar()
        ttk.Label(main, textvariable=self.status, wraplength=595).grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.options_changed()

    def choose(self) -> None:
        patterns = " ".join(f"*{suffix}" for suffix in INPUT_SUFFIXES)
        names = filedialog.askopenfilenames(
            parent=self.root, filetypes=[("Субтитры", patterns), ("Все файлы", "*")],
        )
        self.add_paths(Path(name) for name in names)

    def choose_folder(self) -> None:
        name = filedialog.askdirectory(parent=self.root, title="Папка с субтитрами", mustexist=True)
        if not name:
            return
        try:
            files = files_in_folder(Path(name))
        except OSError as error:
            self.status.set(f"Не удалось прочитать папку. {error}")
            return
        if files:
            self.add_paths(files)
        else:
            self.status.set("В папке нет субтитров поддерживаемых форматов.")

    def add_paths(self, files: Iterable[Path]) -> None:
        existing = set(self.paths.values())
        added = []
        for file in files:
            path = file.absolute()
            if path not in existing:
                kind = INPUT_SUFFIXES.get(path.suffix.casefold())
                row = self.table.insert("", "end", values=(path.name, FORMATS.get(kind, "—"), "В очереди"))
                self.paths[row] = path
                existing.add(path)
                added.append(row)
        if added:
            self.table.selection_set(added[0])
            self.table.see(added[0])
            self.status.set(f"Файлов в списке · {len(self.paths)}")
            self.select()

    def remove(self) -> None:
        for row in self.table.selection():
            self.paths.pop(row)
            self.results.pop(row, None)
            self.table.delete(row)
        self.status.set(f"Файлов в списке · {len(self.paths)}")
        self.select()

    def options_changed(self, _event=None) -> None:
        self.results.clear()
        for row in self.paths:
            self.table.set(row, "status", "В очереди")
        self.status.set(f"Файлов в списке · {len(self.paths)}" if self.paths else "Добавь один или несколько файлов.")
        self.select()

    def select(self, _event=None) -> None:
        selection = self.table.selection()
        self.choose_button.configure(state="disabled" if self.running else "normal")
        self.folder_button.configure(state="disabled" if self.running else "normal")
        self.remove_button.configure(state="normal" if selection and not self.running else "disabled")
        self.preview_button.configure(state="normal" if len(selection) == 1 and not self.running else "disabled")
        self.run_button.configure(state="normal" if self.paths and not self.running else "disabled")
        row = selection[0] if len(selection) == 1 else None
        detail = str(self.paths[row]) if row is not None else ""
        if row in self.results:
            detail += "\n\n" + self.results[row].detail
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", detail)
        self.output.configure(state="disabled")

    def preview(self) -> None:
        selected = self.table.selection()
        if len(selected) == 1 and not self.running:
            self.run(selected, None)

    def start(self) -> None:
        if self.running or not self.paths:
            return
        directory = filedialog.askdirectory(
            parent=self.root, title="Папка для готовых субтитров",
            initialdir=str(next(iter(self.paths.values())).parent), mustexist=True,
        )
        if directory:
            self.run(tuple(self.paths), Path(directory))

    def run(self, rows: tuple[str, ...], directory: Path | None) -> None:
        selected = [(row, self.paths[row]) for row in rows]
        for row in rows:
            self.results.pop(row, None)
            self.table.set(row, "status", "В очереди")
        target, encoding = TARGETS[self.target.get()], ENCODINGS[self.encoding.get()]
        self.running = True
        self.counts.clear()
        self.work_count = len(rows)
        self.cancel.clear()
        self.target.configure(state="disabled")
        self.encoding.configure(state="disabled")
        self.status.set(f"Обработка · 0 из {self.work_count}")
        self.select()
        Thread(target=self.worker, args=(selected, target, encoding, directory)).start()
        self.root.after(45, self.poll)

    def worker(self, rows, target, encoding, directory) -> None:
        try:
            for row, path in rows:
                if self.cancel.is_set():
                    break
                try:
                    result = process_file(path, target, encoding, directory, self.cancel)
                except Exception as error:
                    result = Result("Ошибка", str(error) or type(error).__name__)
                self.events.put((row, result))
        finally:
            self.events.put(None)

    def poll(self) -> None:
        for _ in range(80):
            try:
                item = self.events.get_nowait()
            except Empty:
                break
            if item is None:
                self.running = False
                self.target.configure(state="readonly")
                self.encoding.configure(state="readonly")
                if self.counts["Предпросмотр"]:
                    self.status.set("Предпросмотр готов.")
                else:
                    self.status.set(
                        f"Сохранено {self.counts['Сохранён']} · Ошибок {self.counts['Ошибка']} · "
                        f"Пропущено {self.counts['Пропущен']}"
                    )
                self.select()
                return
            row, result = item
            self.results[row] = result
            self.table.set(row, "status", result.status)
            self.counts[result.status] += 1
        self.status.set(f"Обработка · {sum(self.counts.values())} из {self.work_count}")
        self.select()
        self.root.after(65, self.poll)

    def close(self) -> None:
        self.cancel.set()
        self.root.destroy()
