"""Точка запуска SubtitleBridge."""

import tkinter as tk

from file_window import Window


def build(root):
    return Window(root)


if __name__ == "__main__":
    root = tk.Tk()
    build(root)
    root.mainloop()
