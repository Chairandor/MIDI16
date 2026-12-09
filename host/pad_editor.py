"""Arrangement editor with an on-demand, resizable recording detail pane."""
import queue
import threading
import tkinter as tk
from dataclasses import dataclass, replace
from math import ceil, floor
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from pad_arrange import (Batch, Project, change_repeats, clip_hits, edit_strikes, replace_clip,
                         replace_track, trim_clip, update_clips)
from pad_loop import BEATS_PER_BAR
from pad_project_io import export_wav, load_project, save_project
from pad_theme import ACCENT, BG, MONO, MUTED, PANEL, RED, TEXT, TILE, UI_FONT
from pad_timeline import ScrollGrid


BAR_WIDTH = 76
BEAT_WIDTH = 24
RULER = 28
LABEL_WIDTH = 132
ROW_HEIGHT = 46
DETAIL_ROW = 26
GRID = '#2b3542'
DIVIDER = '#465464'
ACTIVE = '#294742'
CLIP = '#2e514f'
CLIP_ACTIVE = '#365e57'
LOOP = '#465373'


@dataclass(frozen=True)
class DetailRow:
    kind: str
    name: str
    y: int
    group: int
    part: int = -1
    refs: tuple = ()


def intersects(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def enclosing(boxes):
    boxes = tuple(boxes)
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def rectangle(x, y, other_x, other_y):
    return min(x, other_x), min(y, other_y), max(x, other_x), max(y, other_y)


class ProjectEditor(tk.Frame):
    def __init__(self, parent, desktop):
        super().__init__(parent, bg=BG)
        self.desktop, self.performance = desktop, desktop.performance
        self.project = None
        self.saved = Project()
        self.path = None
        self.active = False
        self.track = self.clip = None
        self.clips = set()
        self.hits = set()
        self.clipboard_clips = ()
        self.clipboard_hits = None
        self.details_open = False
        self.sash = None
        self.arr_drag = self.note_drag_state = None
        self.arr_ghost = self.note_ghost = None
        self.rows = ()
        self.note_cells = {}
        self.menu = None
        self.task = None
        self.results = queue.Queue()
        self._build()

    def _build(self):
        label, button = self.desktop.label, self.desktop.button
        bar = tk.Frame(self, bg=PANEL, padx=7, pady=5)
        bar.pack(fill='x', pady=(0, 6))
        self.play_button = button(bar, '播放', self.play, ACCENT, BG, width=5)
        self.play_button.pack(side='left', padx=(0, 4))
        button(bar, '从头', lambda: self.play(restart=True, all_bars=True)).pack(side='left', padx=(0, 5))
        self.cycle = tk.BooleanVar(value=False)
        tk.Checkbutton(bar, text='循环选区', variable=self.cycle, bg=PANEL, fg=TEXT,
                       selectcolor=TILE, activebackground=PANEL, activeforeground=ACCENT,
                       command=self._draw_later,
                       font=(UI_FONT, 10), bd=0).pack(side='left', padx=(1, 7))
        self.first_bar = tk.StringVar(value='1')
        self.last_bar = tk.StringVar(value='')
        label(bar, 'BPM', color=MUTED, bg=PANEL, family=MONO).pack(side='left', padx=(0, 4))
        self.bpm = ttk.Spinbox(bar, from_=40, to=200, width=5, command=self.change_bpm)
        self.bpm.pack(side='left')
        self.bpm.set(100)
        self.bpm.bind('<Return>', self.change_bpm)
        self.bpm.bind('<FocusOut>', self.change_bpm)
        for title, command in (('导出 WAV', self.export_file), ('保存', self.save_file), ('打开', self.open_file)):
            button(bar, title, command).pack(side='right', padx=(4, 0))
        self.redo_button = button(bar, '重做', lambda: self.history(True))
        self.redo_button.pack(side='right', padx=(4, 0))
        self.undo_button = button(bar, '撤回', self.history)
        self.undo_button.pack(side='right', padx=(4, 0))

        self.panes = tk.PanedWindow(self, orient='vertical', bg=DIVIDER, bd=0,
                                   sashwidth=7, sashrelief='flat', opaqueresize=True)
        self.panes.pack(fill='both', expand=True)
        self.arrangement = ScrollGrid(self.panes, self._draw_arrangement)
        self.timeline = self.arrangement.canvas
        self.panes.add(self.arrangement, minsize=90, stretch='always')
        self.timeline.bind('<ButtonPress-1>', self.arrangement_press)
        self.timeline.bind('<B1-Motion>', self.arrangement_drag)
        self.timeline.bind('<ButtonRelease-1>', self.arrangement_release)
        self.timeline.bind('<Button-3>', self.arrangement_menu)

        self.detail = tk.Frame(self.panes, bg=PANEL)
        detail_bar = tk.Frame(self.detail, bg=PANEL, padx=7, pady=3)
        detail_bar.pack(fill='x')
        self.detail_title = label(detail_bar, color=TEXT, bg=PANEL)
        self.detail_title.pack(side='left')
        button(detail_bar, '收起', self.hide_detail).pack(side='right')
        self.detail_grid = ScrollGrid(self.detail, self._draw_notes)
        self.detail_grid.pack(fill='both', expand=True)
        self.notes = self.detail_grid.canvas
        self.notes.bind('<ButtonPress-1>', self.note_press)
        self.notes.bind('<B1-Motion>', self.note_drag)
        self.notes.bind('<ButtonRelease-1>', self.note_release)
        self.notes.bind('<Button-3>', self.note_menu)
        self.status = label(self, size=10, color=MUTED)
        self.cursor = None

    def _draw_later(self):
        self.arrangement.request()

    def _status(self, text, error=False):
        self.status.configure(text=text, fg=RED if error else MUTED)
        if text:
            if not self.status.winfo_manager():
                self.status.pack(fill='x', pady=(4, 0))
        else:
            self.status.pack_forget()

    def show_detail(self):
        if self.details_open:
            return
        self.details_open = True
        self.panes.add(self.detail, minsize=115, stretch='always')

        def place():
            if self.details_open:
                height = self.panes.winfo_height()
                prior = self.sash if self.sash is not None else round(.52 * height)
                self.panes.sash_place(0, 0, max(90, min(height - 122, prior)))
                self.detail_grid.request()

        self.after_idle(place)

    def hide_detail(self):
        if self.details_open:
            self.sash = self.panes.sash_coord(0)[1]
            self.panes.forget(self.detail)
            self.details_open = False
            self.hits.clear()
            self.note_drag_state = None
            self.note_ghost = None

    def _selection(self):
        if self.project is None or self.track is None or not 0 <= self.track < len(self.project.tracks):
            return None, None
        track = self.project.tracks[self.track]
        clip = track.clips[self.clip] if self.clip is not None and 0 <= self.clip < len(track.clips) else None
        return track, clip

    def select(self, track, clip=None):
        self._focus_detail(track, clip)
        self.clips = {(track, clip)} if clip is not None else set()
        self.hits.clear()
        if track is not None:
            self.show_detail()
        self.arrangement.request()
        self.detail_grid.request()

    def _focus_detail(self, track, clip):
        if (track, clip) != (self.track, self.clip):
            self.notes.xview_moveto(0)
            self.notes.yview_moveto(0)
        self.track, self.clip = track, clip

    def reveal_import(self, track):
        self.hide_detail()
        self.select(None)
        project = self.project
        clip = project.tracks[track].clips[0]
        grid = self.arrangement

        def reveal():
            if not self.active or self.project is not project:
                return
            if grid.canvas.winfo_width() <= LABEL_WIDTH or grid.canvas.winfo_height() <= RULER:
                self.after(25, reveal)
                return
            grid.ensure_extent(LABEL_WIDTH + (project.end_bar + 4) * BAR_WIDTH,
                               RULER + (len(project.tracks) + 4) * ROW_HEIGHT)
            left, top, right, bottom = grid.view()
            x, y, _, _ = self._clip_rect(track, clip)
            if not left + LABEL_WIDTH <= x <= right - 48:
                grid.canvas.xview_moveto(max(0, x - LABEL_WIDTH - 12) / grid.width)
            if not top + RULER <= y <= bottom - ROW_HEIGHT:
                grid.canvas.yview_moveto(max(0, y - RULER - 12) / grid.height)
            grid.request()

        self.after_idle(reveal)

    def _clip(self, ref):
        ti, ci = ref
        return self.project.tracks[ti].clips[ci]

    def _clip_rect(self, ti, clip):
        y = RULER + ti * ROW_HEIGHT
        return (LABEL_WIDTH + clip.start * BAR_WIDTH + 2, y + 5,
                LABEL_WIDTH + clip.end * BAR_WIDTH - 2, y + ROW_HEIGHT - 5)

    @staticmethod
    def _tag_at(canvas, position, prefix):
        x, y = position
        for tag in reversed(canvas.find_overlapping(x - 1, y - 1, x + 1, y + 1)):
            for name in canvas.gettags(tag):
                if name.startswith(prefix + ':'):
                    return tuple(int(part) for part in name.split(':')[1:])
        return ()

    @staticmethod
    def _grid(canvas, view, unit, subdivisions, row_height):
        left, top, right, bottom = view
        first = max(0, floor((left - LABEL_WIDTH) / unit))
        last = max(first, ceil((right - LABEL_WIDTH) / unit))
        for column in range(first, last + 1):
            x = LABEL_WIDTH + column * unit
            color = DIVIDER if column % subdivisions == 0 else GRID
            canvas.create_line(x, top, x, bottom, fill=color, tags='base')
        row = max(0, floor((top - RULER) / row_height))
        last_row = max(row, ceil((bottom - RULER) / row_height))
        for index in range(row, last_row + 1):
            y = RULER + index * row_height
            canvas.create_line(left, y, right, y, fill=GRID, tags='base')

    @staticmethod
    def _ruler(canvas, view, bar_width, start=0):
        left, top, right, _ = view
        canvas.create_rectangle(left, top, right, top + RULER, fill=TILE, outline='', tags='ruler')
        first = max(0, floor(left / bar_width))
        last = max(first, ceil((right - LABEL_WIDTH) / bar_width))
        for bar in range(first, last + 1):
            x = LABEL_WIDTH + bar * bar_width
            canvas.create_line(x, top, x, top + RULER, fill=DIVIDER, tags='ruler')
            canvas.create_text(x + 6, top + RULER / 2, anchor='w', text=str(start + bar + 1),
                               fill=TEXT, font=(MONO, 10), tags='ruler')
        canvas.create_rectangle(left, top, left + LABEL_WIDTH, top + RULER, fill=TILE,
                                outline='', tags='ruler')

    def _draw_arrangement(self):
        if self.project is None or not self.active:
            return
        canvas = self.timeline
        project = self.project
        canvas.delete('all')
        self.arrangement.ensure_extent(LABEL_WIDTH + (project.end_bar + 4) * BAR_WIDTH,
                                       RULER + (len(project.tracks) + 4) * ROW_HEIGHT)
        left, top, right, bottom = view = self.arrangement.view()
        self._grid(canvas, view, BAR_WIDTH / BEATS_PER_BAR, BEATS_PER_BAR, ROW_HEIGHT)
        first_track = max(0, floor((top - RULER) / ROW_HEIGHT))
        last_track = min(len(project.tracks), ceil((bottom - RULER) / ROW_HEIGHT))
        for ti in range(first_track, last_track):
            for ci, clip in enumerate(project.tracks[ti].clips):
                rect = self._clip_rect(ti, clip)
                if not intersects(rect, view):
                    continue
                x0, y0, x1, y1 = rect
                tags = (f'clip:{ti}:{ci}',)
                selected = (ti, ci) in self.clips
                canvas.create_rectangle(*rect, fill=CLIP_ACTIVE if selected else CLIP,
                                        outline=ACCENT if selected else '', width=1, tags=tags)
                front, back = max(x0 + 4, left + LABEL_WIDTH + 4), min(x1, right)
                if back - front >= 46:
                    canvas.create_text(front, y0 + 8, text=f'{clip.bars} 小节', anchor='w', fill=TEXT,
                                       font=(UI_FONT, 9), tags=tags)
                base = LABEL_WIDTH + clip.start * BAR_WIDTH
                first_beat, end_beat = ((left - base) / BAR_WIDTH * BEATS_PER_BAR,
                                        (right - base) / BAR_WIDTH * BEATS_PER_BAR)
                for hit in clip_hits(clip, first_beat, end_beat):
                    x = base + hit.beat * BAR_WIDTH / BEATS_PER_BAR + 3
                    canvas.create_line(x, y1 - 5, x, y1 - 13, fill=ACCENT, tags=tags)

        canvas.create_rectangle(left, top, left + LABEL_WIDTH, bottom, fill=PANEL, outline='')
        for ti in range(first_track, max(first_track, ceil((bottom - RULER) / ROW_HEIGHT))):
            y = RULER + ti * ROW_HEIGHT
            canvas.create_line(left, y, left + LABEL_WIDTH, y, fill=GRID)
            if ti < len(project.tracks):
                color = ACCENT if ti == self.track else TEXT
                canvas.create_text(left + 10, y + ROW_HEIGHT / 2, text=project.tracks[ti].name[:15],
                                   anchor='w', fill=color, font=(UI_FONT, 11), tags=(f'track:{ti}',))
        canvas.create_line(left + LABEL_WIDTH, top, left + LABEL_WIDTH, bottom, fill=DIVIDER)
        self._ruler(canvas, view, BAR_WIDTH)
        if self.cycle.get() and self.last_bar.get():
            start, end = int(self.first_bar.get()) - 1, int(self.last_bar.get())
            x0 = max(left + LABEL_WIDTH, LABEL_WIDTH + start * BAR_WIDTH)
            x1 = min(right, LABEL_WIDTH + end * BAR_WIDTH)
            if x1 > x0:
                canvas.create_rectangle(x0 + 1, top + 2, x1 - 1, top + RULER - 2, outline=ACCENT)
        self.cursor = canvas.create_line(0, 0, 0, 0, fill='#f8d297', width=2, state='hidden')
        if self.arr_ghost:
            canvas.create_rectangle(*self.arr_ghost, outline=ACCENT, dash=(3, 1), tags='selection')

    def _arr_bar(self, x):
        return max(0, floor((x - LABEL_WIDTH) / BAR_WIDTH))

    def _active_clip(self, ref):
        self._focus_detail(*ref)
        self.hits.clear()
        self.show_detail()
        self.arrangement.request()
        self.detail_grid.request()

    def arrangement_press(self, event):
        point = self.arrangement.position(event)
        left, top, _, _ = self.arrangement.view()
        x, y = point
        if y < top + RULER:
            if x >= left + LABEL_WIDTH:
                start = self._arr_bar(x)
                self.arr_drag = ('range', x, y, start)
                self._choose_range(start, start)
            return
        ti = floor((y - RULER) / ROW_HEIGHT)
        if x < left + LABEL_WIDTH:
            if 0 <= ti < len(self.project.tracks):
                track = self.project.tracks[ti]
                self.select(ti, 0 if track.clips else None)
            return
        ref = self._tag_at(self.timeline, point, 'clip')
        if ref and ref in self._valid_refs():
            if ref not in self.clips:
                self.clips = {ref}
            self._active_clip(ref)
            self.arr_drag = ('move', x, y, ref)
        else:
            self.arr_drag = ('box', x, y, None)
            self.clips.clear()
            self.arrangement.request()

    def _choose_range(self, anchor, cursor):
        first, last = sorted((anchor + 1, cursor + 1))
        self.first_bar.set(first)
        self.last_bar.set(last)
        self.cycle.set(True)
        self.arrangement.request()

    def arrangement_drag(self, event):
        if self.arr_drag is None:
            return
        kind, x0, y0, extra = self.arr_drag
        x, y = self.arrangement.position(event)
        if kind == 'range':
            self._choose_range(extra, self._arr_bar(x))
        elif kind == 'box':
            self.arr_ghost = rectangle(x0, y0, x, y)
        elif kind == 'move':
            delta = self._clip_delta(x - x0)
            x1, y1, x2, y2 = enclosing(self._clip_rect(ref[0], self._clip(ref)) for ref in self.clips)
            self.arr_ghost = (x1 + delta * BAR_WIDTH, y1, x2 + delta * BAR_WIDTH, y2)
        self.arrangement.request()

    def arrangement_release(self, event):
        if self.arr_drag is None:
            return
        kind, x0, y0, extra = self.arr_drag
        self.arr_drag, self.arr_ghost = None, None
        x, y = self.arrangement.position(event)
        if kind == 'range':
            self._choose_range(extra, self._arr_bar(x))
        elif kind == 'box':
            region = rectangle(x0, y0, x, y)
            if max(abs(x - x0), abs(y - y0)) >= 4:
                self.clips = {ref for ref in self._valid_refs() if intersects(region, self._clip_rect(ref[0], self._clip(ref)))}
                if self.clips:
                    self._active_clip(min(self.clips))
            else:
                track = floor((y0 - RULER) / ROW_HEIGHT)
                if 0 <= track < len(self.project.tracks):
                    self.select(track, 0 if self.project.tracks[track].clips else None)
        elif kind == 'move':
            delta = self._clip_delta(x - x0)
            if delta:
                changes = {ref: replace(self._clip(ref), start=self._clip(ref).start + delta) for ref in self.clips}
                self._edit(lambda project: update_clips(project, changes), picked=changes.values())
        self.arrangement.request()

    def _clip_delta(self, dx):
        if not self.clips:
            return 0
        return max(-min(self._clip(ref).start for ref in self.clips), round(dx / BAR_WIDTH))

    def _valid_refs(self):
        return {(ti, ci) for ti, track in enumerate(self.project.tracks) for ci in range(len(track.clips))}

    def _context_menu(self, canvas):
        if self.menu is not None:
            self.menu.destroy()
        self.menu = tk.Menu(canvas, tearoff=False, bg=PANEL, fg=TEXT, activebackground=ACCENT,
                            activeforeground=BG, disabledforeground=MUTED, font=(UI_FONT, 10))
        return self.menu

    def _show_menu(self, menu, event):
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return 'break'

    def arrangement_menu(self, event):
        point = self.arrangement.position(event)
        x, y = point
        left, top, _, _ = self.arrangement.view()
        if y < top + RULER:
            return
        ti = floor((y - RULER) / ROW_HEIGHT)
        ref = self._tag_at(self.timeline, point, 'clip') if x >= left + LABEL_WIDTH else ()
        menu = self._context_menu(self.timeline)
        if ref and ref in self._valid_refs() and ref not in self.clips:
            self.clips = {ref}
        within_selection = (x >= left + LABEL_WIDTH and self.clips and
                            intersects((x, y, x, y),
                                       enclosing(self._clip_rect(item[0], self._clip(item)) for item in self.clips)))
        if within_selection:
            self._active_clip(ref if ref in self.clips else min(self.clips))
            menu.add_command(label='复制片段', command=self.copy_clips)
            menu.add_command(label='裁剪片段…', command=self.trim_selected,
                             state='normal' if len(self.clips) == 1 else 'disabled')
            menu.add_command(label='删除片段', command=self.delete_clips)
        elif 0 <= ti < len(self.project.tracks) and x < left + LABEL_WIDTH:
            self.select(ti, 0 if self.project.tracks[ti].clips else None)
            menu.add_command(label='重命名轨道…', command=self.rename_track)
            menu.add_command(label='删除轨道', command=self.delete_track)
        if self.clipboard_clips and x >= left + LABEL_WIDTH:
            menu.add_command(label='粘贴片段', command=lambda: self.paste_clips(self._arr_bar(x), ti))
        if menu.index('end') is not None:
            return self._show_menu(menu, event)

    def copy_clips(self):
        if self.clips:
            self.clipboard_clips = tuple((ti, self._clip((ti, ci))) for ti, ci in sorted(self.clips))

    def paste_clips(self, bar, target_track):
        if not self.clipboard_clips:
            return
        first = min(clip.start for _, clip in self.clipboard_clips)
        source = min(ti for ti, _ in self.clipboard_clips)
        lanes = {ti for ti, _ in self.clipboard_clips}
        shift = target_track - source if len(lanes) == 1 and 0 <= target_track < len(self.project.tracks) else 0
        additions = tuple((ti + shift, replace(clip, start=bar + clip.start - first))
                          for ti, clip in self.clipboard_clips)
        if any(ti >= len(self.project.tracks) for ti, _ in additions):
            self._status('源轨道已删除，请重新选择片段', error=True)
            return
        self._edit(lambda project: update_clips(project, {}, additions),
                   picked=(clip for _, clip in additions))

    def delete_clips(self):
        if self.clips:
            self._edit(lambda project: update_clips(project, dict.fromkeys(self.clips)), clear=True)

    def rename_track(self):
        track, _ = self._selection()
        if track:
            name = simpledialog.askstring('重命名轨道', '轨道名称', parent=self, initialvalue=track.name)
            if name and name.strip():
                self._edit(lambda project: replace_track(project, self.track, replace(track, name=name.strip())))

    def delete_track(self):
        if self.track is not None:
            self._edit(lambda project: replace_track(project, self.track, None), clear=True)

    def trim_selected(self):
        _, clip = self._selection()
        if clip and len(self.clips) == 1:
            first = simpledialog.askinteger('裁剪片段', '保留的第一小节（片段内）', minvalue=1,
                                           maxvalue=clip.bars, initialvalue=1, parent=self)
            if first is None:
                return
            last = simpledialog.askinteger('裁剪片段', '保留的最后一小节（片段内）', minvalue=first,
                                          maxvalue=clip.bars, initialvalue=clip.bars, parent=self)
            if last is not None:
                changed = trim_clip(clip, first - 1, last)
                self._edit(lambda project: replace_clip(project, self.track, self.clip, changed), picked=(changed,))

    def _notes_for(self, clip, part):
        return clip.hits if part == -1 else clip.loops[part].hits

    @staticmethod
    def _source_beat(clip, part):
        if part == -1:
            return 0
        loop = clip.loops[part]
        start = loop.start
        if start < 0 and loop.repeats > 1:
            start += loop.bars
        return start * BEATS_PER_BAR

    def _make_rows(self, clip):
        rows = []

        def add(kind, name, group, part=-1, refs=()):
            rows.append(DetailRow(kind, name, RULER + len(rows) * DETAIL_ROW, group, part, refs))

        def voice_rows(part, group):
            voices = {}
            for i, hit in enumerate(self._notes_for(clip, part)):
                voices.setdefault((hit.label, hit.voices), []).append((part, i))
            for (label, _), refs in voices.items():
                add('voice', label, group, part, tuple(refs))
            if not voices:
                add('voice', '', group, part)

        add('section', '单次录制', 0)
        voice_rows(-1, 0)
        add('section', '循环录制', 1)
        for index, loop in enumerate(clip.loops):
            add('loop', f'第 {loop.number} 轮', 1, index)
            voice_rows(index, 1)
        return tuple(rows)

    def _draw_notes(self):
        if not self.details_open or not self.active:
            return
        track, clip = self._selection()
        canvas = self.notes
        canvas.delete('all')
        self.rows, self.note_cells = (), {}
        self.detail_title.configure(text=track.name if track else '')
        if not clip:
            return
        self.rows = self._make_rows(clip)
        self.detail_grid.ensure_extent(LABEL_WIDTH + (clip.bars + 2) * BEATS_PER_BAR * BEAT_WIDTH,
                                       RULER + (len(self.rows) + 2) * DETAIL_ROW)
        left, top, right, bottom = view = self.detail_grid.view()
        self._grid(canvas, view, BEAT_WIDTH, BEATS_PER_BAR, DETAIL_ROW)
        for row in self.rows:
            if row.kind == 'section':
                if top - DETAIL_ROW <= row.y < bottom:
                    canvas.create_rectangle(left, row.y, right, row.y + DETAIL_ROW, fill=TILE, outline='')
                    canvas.create_line(left, row.y, right, row.y, fill=DIVIDER)
                continue
            if row.kind == 'loop':
                if top - DETAIL_ROW <= row.y < bottom:
                    loop = clip.loops[row.part]
                    x1 = LABEL_WIDTH + max(0, loop.start) * BEATS_PER_BAR * BEAT_WIDTH
                    x2 = LABEL_WIDTH + loop.end * BEATS_PER_BAR * BEAT_WIDTH
                    clipped = max(x1 + 6, left + LABEL_WIDTH + 6)
                    canvas.create_rectangle(x1 + 2, row.y + 3, x2 - 2, row.y + DETAIL_ROW - 3,
                                            fill=LOOP, outline='', tags=(f'loop:{row.part}',))
                    if clipped < min(right, x2) - 23:
                        canvas.create_text(clipped, row.y + DETAIL_ROW / 2, anchor='w',
                                           text=f'×{loop.repeats}', fill=TEXT, font=(MONO, 10),
                                           tags=(f'loop:{row.part}',))
                continue
            base = self._source_beat(clip, row.part)
            for ref in row.refs:
                hit = self._notes_for(clip, row.part)[ref[1]]
                x = LABEL_WIDTH + (base + hit.beat) * BEAT_WIDTH + 6
                y = row.y + DETAIL_ROW / 2
                if x < LABEL_WIDTH:
                    continue
                region = (x - 5, y - 5, x + 5, y + 5)
                self.note_cells[ref] = region
                if intersects(region, view):
                    selected = ref in self.hits
                    tag = f'hit:{ref[0]}:{ref[1]}'
                    canvas.create_oval(*region, fill=ACCENT if row.group == 0 else '#a9b2f3',
                                       outline=TEXT if selected else '', width=2, tags=(tag,))
        canvas.create_rectangle(left, top, left + LABEL_WIDTH, bottom, fill=PANEL, outline='')
        for row in self.rows:
            if not top - DETAIL_ROW <= row.y < bottom:
                continue
            if row.kind == 'section':
                canvas.create_rectangle(left, row.y, left + LABEL_WIDTH, row.y + DETAIL_ROW, fill=TILE, outline='')
            canvas.create_line(left, row.y, left + LABEL_WIDTH, row.y, fill=GRID)
            tag = (f'loop:{row.part}',) if row.kind == 'loop' else ()
            inset = 10 if row.kind != 'voice' else 19
            canvas.create_text(left + inset, row.y + DETAIL_ROW / 2, anchor='w', text=row.name[:15],
                               fill=TEXT if row.kind != 'loop' else '#c9d0fa', font=(UI_FONT, 10), tags=tag)
        canvas.create_line(left + LABEL_WIDTH, top, left + LABEL_WIDTH, bottom, fill=DIVIDER)
        self._ruler(canvas, view, BEATS_PER_BAR * BEAT_WIDTH, start=clip.start)
        if self.note_ghost:
            canvas.create_rectangle(*self.note_ghost, outline=ACCENT, dash=(3, 1))

    def _detail_row(self, point):
        _, y = point
        index = floor((y - RULER) / DETAIL_ROW)
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def _detail_beat(self, x):
        return round(max(0, (x - LABEL_WIDTH - 6) / BEAT_WIDTH) * 4) / 4

    def note_press(self, event):
        _, clip = self._selection()
        if not clip:
            return
        left, top, _, _ = self.detail_grid.view()
        point = self.detail_grid.position(event)
        x, y = point
        if y < top + RULER or x < left + LABEL_WIDTH:
            return
        row = self._detail_row(point)
        if not row:
            return
        ref = self._tag_at(self.notes, point, 'hit')
        if ref and ref in self.note_cells:
            if ref not in self.hits:
                self.hits = {ref}
            self.note_drag_state = ('move', x, y, row.group)
            hit = self._notes_for(clip, ref[0])[ref[1]]
            beat = self._source_beat(clip, ref[0]) + hit.beat + clip.start * BEATS_PER_BAR
            self._status(f'{hit.label}  ·  第 {hit.batch} 轮  ·  第 {beat + 1:g} 拍  ·  力度 {hit.velocity}')
        else:
            self.hits.clear()
            self.note_drag_state = ('box', x, y, row.group)
            self._status('')
        self.detail_grid.request()

    def note_drag(self, event):
        if not self.note_drag_state:
            return
        kind, first_x, first_y, group = self.note_drag_state
        x, y = self.detail_grid.position(event)
        if kind == 'box':
            self.note_ghost = self._note_box(first_x, first_y, x, y, group)
        else:
            boxes = [self.note_cells[ref] for ref in self.hits if ref in self.note_cells]
            if boxes:
                delta = round((x - first_x) / BEAT_WIDTH * 4) / 4 * BEAT_WIDTH
                x0, y0, x1, y1 = enclosing(boxes)
                self.note_ghost = (x0 + delta, y0, x1 + delta, y1)
        self.detail_grid.request()

    def _note_box(self, first_x, first_y, x, y, group):
        x0, y0, x1, y1 = rectangle(first_x, first_y, x, y)
        rows = [row for row in self.rows if row.group == group]
        return x0, max(y0, rows[0].y), x1, min(y1, rows[-1].y + DETAIL_ROW)

    def note_release(self, event):
        if not self.note_drag_state:
            return
        kind, first_x, first_y, group = self.note_drag_state
        x, y = self.detail_grid.position(event)
        self.note_drag_state, self.note_ghost = None, None
        if kind == 'box' and max(abs(x - first_x), abs(y - first_y)) >= 4:
            area = self._note_box(first_x, first_y, x, y, group)
            self.hits = {ref for ref, rect in self.note_cells.items() if (ref[0] >= 0) == bool(group)
                         and intersects(area, rect)}
        elif kind == 'move' and abs(x - first_x) >= 3:
            _, clip = self._selection()
            delta = round((x - first_x) / BEAT_WIDTH * 4) / 4
            if delta:
                changes = {}
                for ref in self.hits:
                    note = self._notes_for(clip, ref[0])[ref[1]]
                    changes[ref] = replace(note, beat=note.beat + delta)
                self._edit_notes(changes, picked=changes.values())
        self.detail_grid.request()

    def note_menu(self, event):
        _, clip = self._selection()
        if not clip:
            return
        point = self.detail_grid.position(event)
        left, top, _, _ = self.detail_grid.view()
        if point[1] < top + RULER:
            return
        row = self._detail_row(point)
        if not row:
            return
        ref = self._tag_at(self.notes, point, 'hit')
        menu = self._context_menu(self.notes)
        if row.kind == 'loop':
            part = row.part
            menu.add_command(label='修改重复次数…', command=lambda: self.change_loop_repeats(part))
        elif row.kind == 'voice':
            if ref and ref in self.note_cells and ref not in self.hits:
                self.hits = {ref}
                self.detail_grid.request()
            boxes = [self.note_cells[note] for note in self.hits
                     if note in self.note_cells and (note[0] >= 0) == bool(row.group)]
            if ref in self.hits or (boxes and intersects((*point, *point), enclosing(boxes))):
                menu.add_command(label='复制敲击', command=self.copy_notes)
                menu.add_command(label='改力度…', command=self.change_velocity)
                menu.add_command(label='删除敲击', command=self.delete_notes)
            if point[0] >= left + LABEL_WIDTH and self.clipboard_hits and self.clipboard_hits[0] == row.group:
                menu.add_command(label='粘贴敲击', command=lambda: self.paste_notes(row.part, self._detail_beat(point[0])))
        if menu.index('end') is not None:
            return self._show_menu(menu, event)

    def change_loop_repeats(self, part):
        _, clip = self._selection()
        if not clip:
            return
        loop = clip.loops[part]
        count = simpledialog.askinteger('修改重复次数', '重复次数', minvalue=1,
                                         initialvalue=loop.repeats, parent=self)
        if count is None:
            return
        try:
            changed = change_repeats(clip, part, count)
        except ValueError as exc:
            self._status(str(exc), error=True)
            return
        self._edit(lambda project: replace_clip(project, self.track, self.clip, changed), picked=(changed,))

    def copy_notes(self):
        _, clip = self._selection()
        if not clip or not self.hits:
            return
        group = next(iter(self.hits))[0] >= 0
        notes = []
        for part, index in sorted(self.hits):
            hit = self._notes_for(clip, part)[index]
            notes.append((self._source_beat(clip, part) + hit.beat, hit))
        first = min(beat for beat, _ in notes)
        self.clipboard_hits = (group, tuple((beat - first, hit) for beat, hit in notes), clip.batches)

    def paste_notes(self, part, beat):
        _, clip = self._selection()
        if clip is None or self.clipboard_hits is None:
            return
        group, notes, metadata = self.clipboard_hits
        if group != (part >= 0):
            return
        additions = []
        batches = list(clip.batches)
        assigned = {}
        original_batches = {batch.number: batch for batch in metadata}
        if part == -1:
            for _, hit in notes:
                if hit.batch not in assigned:
                    source = original_batches[hit.batch]
                    if source in batches:
                        assigned[hit.batch] = source.number
                    else:
                        number = max((item.number for item in batches), default=0) + 1
                        assigned[hit.batch] = number
                        batches.append(replace(source, number=number))
        for offset, hit in notes:
            number = clip.loops[part].number if part >= 0 else assigned[hit.batch]
            position = beat + offset - self._source_beat(clip, part)
            additions.append((part, replace(hit, beat=position, batch=number)))
        self._edit_notes({}, additions, batches=tuple(batches), picked=(hit for _, hit in additions))

    def _edit_notes(self, edits, additions=(), batches=None, picked=()):
        _, clip = self._selection()
        if clip is None:
            return

        def edit(project):
            result = edit_strikes(clip, edits, additions)
            if batches is not None:
                result = replace(result, batches=batches)
            return replace_clip(project, self.track, self.clip, result)

        keep = tuple(picked)
        if self._edit(edit):
            _, updated = self._selection()
            keep_ids = {id(note) for note in keep}
            if updated:
                self.hits = {(part, index) for part in range(-1, len(updated.loops))
                             for index, hit in enumerate(self._notes_for(updated, part)) if id(hit) in keep_ids}
                self.detail_grid.request()

    def delete_notes(self):
        if self.hits:
            self._edit_notes(dict.fromkeys(self.hits))

    def change_velocity(self):
        _, clip = self._selection()
        if not self.hits or not clip:
            return
        part, index = next(iter(self.hits))
        velocity = simpledialog.askinteger('修改力度', '力度（1–127）', minvalue=1, maxvalue=127,
                                          initialvalue=self._notes_for(clip, part)[index].velocity, parent=self)
        if velocity is not None:
            changes = {ref: replace(self._notes_for(clip, ref[0])[ref[1]], velocity=velocity) for ref in self.hits}
            self._edit_notes(changes, picked=changes.values())

    def _edit(self, operation, picked=(), clear=False):
        try:
            self.performance.edit_project(operation)
        except ValueError as exc:
            self._status(str(exc), error=True)
            return False
        keep = {id(clip) for clip in picked}
        self.hits.clear()
        self._status('')
        if clear:
            self.clips.clear()
            self.track = self.clip = None
            self.hide_detail()
        self.poll()
        if keep:
            self.clips = {ref for ref in self._valid_refs() if id(self._clip(ref)) in keep}
            if self.clips:
                self._active_clip(min(self.clips))
        return True

    def history(self, redo=False):
        self.hits.clear()
        self.performance.edit_project_history(redo)
        self._status('')
        self.poll()

    def change_bpm(self, _event=None):
        if self.project is None or not self.active:
            return
        try:
            bpm = int(self.bpm.get())
            if not 40 <= bpm <= 200:
                raise ValueError
        except ValueError:
            self.bpm.set(self.project.bpm)
            self._status('BPM 须在 40–200 之间', error=True)
            return
        if bpm != self.project.bpm:
            self._edit(lambda project: replace(project, bpm=bpm))

    def play(self, restart=False, all_bars=False):
        if self.project is None:
            return
        repeat = self.cycle.get() and not all_bars
        if repeat and self.last_bar.get():
            first, end = int(self.first_bar.get()) - 1, int(self.last_bar.get())
        else:
            first, end = 0, self.project.end_bar
        self.performance.play_project(first, end, repeat, restart)

    def _submit(self, description, work, done):
        if self.task is not None:
            self._status('请等待当前文件操作完成', error=True)
            return
        self._status(description)

        def run():
            try:
                self.results.put((done, work(), None))
            except Exception as exc:
                self.results.put((done, None, exc))

        self.task = threading.Thread(target=run, name='project-files', daemon=True)
        self.task.start()

    def open_file(self):
        if self.project != self.saved and not messagebox.askyesno(
                '打开工程', '当前作品有未保存的修改。继续打开其他工程？', parent=self, default='no'):
            return
        path = filedialog.askopenfilename(parent=self, filetypes=[('MIDI16 工程', '*.midi16')])
        if not path:
            return

        before = self.project

        def done(result):
            if self.performance.project_snapshot()[0] is not before:
                raise ValueError('载入期间作品已有改动，请保存后再打开')
            project, samples = result
            self.performance.load_project(project, samples)
            self.path, self.saved = path, project
            self.hide_detail()
            self.select(None)
            self.arrangement.canvas.xview_moveto(0)
            self.arrangement.canvas.yview_moveto(0)
            self.first_bar.set('1')
            self.last_bar.set('')
            self.cycle.set(False)
            self._status(f'已打开 {Path(path).name}')

        self._submit('正在打开工程…', lambda: load_project(path), done)

    def save_file(self):
        path = self.path or filedialog.asksaveasfilename(parent=self, defaultextension='.midi16',
                                                        filetypes=[('MIDI16 工程', '*.midi16')])
        if not path:
            return
        project = self.project

        def work():
            save_project(path, project, self.performance.project_audio(project))

        def done(_):
            self.path, self.saved = path, project
            self._status(f'已保存 {Path(path).name}')

        self._submit('正在保存工程…', work, done)

    def export_file(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension='.wav',
                                            filetypes=[('WAV 音频', '*.wav')])
        if not path:
            return
        project = self.project

        def work():
            export_wav(path, project, self.performance.project_audio(project))

        self._submit('正在导出 WAV…', work, lambda _: self._status(f'已导出 {Path(path).name}'))


    def poll(self):
        self._poll_tasks()
        if not self.active:
            return
        project, undo, redo, playing, beat = self.performance.project_snapshot()
        if self.project is not project:
            if self.project is None or project.bpm != self.project.bpm:
                self.bpm.set(project.bpm)
            self.project = project
            self.clips.intersection_update(self._valid_refs())
            track, clip = self._selection()
            if not track:
                self.track = None
                self.hide_detail()
            if not clip:
                self.clip = None
            self.hits.clear()
            self.arrangement.request()
            self.detail_grid.request()
        self.undo_button.configure(state='normal' if undo else 'disabled')
        self.redo_button.configure(state='normal' if redo else 'disabled')
        self.play_button.configure(text='暂停' if playing else '播放')
        if self.cursor is not None:
            left, top, right, bottom = self.arrangement.view()
            x = LABEL_WIDTH + beat * BAR_WIDTH / BEATS_PER_BAR
            self.timeline.coords(self.cursor, x, top + 1, x, bottom)
            show = (playing or beat) and left + LABEL_WIDTH <= x <= right
            self.timeline.itemconfigure(self.cursor, state='normal' if show else 'hidden')

    def _poll_tasks(self):
        try:
            done, result, error = self.results.get_nowait()
        except queue.Empty:
            return
        self.task = None
        try:
            if error:
                raise error
            done(result)
        except Exception as exc:
            self._status(str(exc), error=True)
