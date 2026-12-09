"""Scrollable grid surface with extra space revealed as the user scrolls."""
import tkinter as tk
from tkinter import ttk

from pad_theme import PANEL


class ScrollGrid(tk.Frame):
    def __init__(self, parent, redraw):
        super().__init__(parent, bg=PANEL)
        self.redraw = redraw
        self.queued = False
        self.width, self.height = 1, 1
        self.canvas = tk.Canvas(self, bg=PANEL, highlightthickness=0,
                                xscrollincrement=12, yscrollincrement=12)
        self.xbar = ttk.Scrollbar(self, orient='horizontal', command=lambda *args: self.scroll('x', *args))
        self.ybar = ttk.Scrollbar(self, orient='vertical', command=lambda *args: self.scroll('y', *args))
        self.canvas.configure(xscrollcommand=lambda a, b: self._scrolled(self.xbar, a, b),
                              yscrollcommand=lambda a, b: self._scrolled(self.ybar, a, b))
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.xbar.grid(row=1, column=0, sticky='ew')
        self.ybar.grid(row=0, column=1, sticky='ns')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.bind('<Configure>', self._resize)
        self.canvas.bind('<MouseWheel>', lambda event: self._wheel(event, 'y'))
        self.canvas.bind('<Shift-MouseWheel>', lambda event: self._wheel(event, 'x'))
        self.canvas.bind('<Button-4>', lambda _event: self.scroll('y', 'scroll', -3, 'units'))
        self.canvas.bind('<Button-5>', lambda _event: self.scroll('y', 'scroll', 3, 'units'))

    def request(self):
        if not self.queued:
            self.queued = True
            self.after_idle(self._draw)

    def _draw(self):
        self.queued = False
        self.redraw()

    def _resize(self, event):
        self.ensure_extent(event.width * 2, event.height * 2)
        self.request()

    def _scrolled(self, bar, first, end):
        bar.set(first, end)
        self.request()

    def ensure_extent(self, width, height):
        extent = max(self.width, width), max(self.height, height)
        if extent != (self.width, self.height):
            self.width, self.height = extent
            self.canvas.configure(scrollregion=(0, 0, *extent))

    def scroll(self, axis, *args):
        view = self.canvas.xview if axis == 'x' else self.canvas.yview
        view(*args)
        forward = (args[0] == 'moveto' or (args[0] == 'scroll' and int(args[1]) > 0))
        if forward and view()[1] >= .95:
            if axis == 'x':
                self.ensure_extent(self.width + max(400, self.canvas.winfo_width()), self.height)
            else:
                self.ensure_extent(self.width, self.height + max(120, self.canvas.winfo_height()))
        self.request()

    def _wheel(self, event, axis):
        steps = max(1, abs(event.delta) // 120)
        self.scroll(axis, 'scroll', steps * (-3 if event.delta > 0 else 3), 'units')
        return 'break'

    def view(self):
        canvas = self.canvas
        return (canvas.canvasx(0), canvas.canvasy(0),
                canvas.canvasx(canvas.winfo_width()), canvas.canvasy(canvas.winfo_height()))

    def position(self, event):
        return self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
