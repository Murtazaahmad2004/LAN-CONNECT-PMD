"""Shared UI building blocks for the group windows.

Used by groupchat.py (General Group) and custom_groups.py (custom groups)
so both look and behave exactly the same: headers, inputs with
placeholders, member lists with avatars, composer and button bars.
"""
import tkinter as tk

import style

MUTED = getattr(style, "MUTED", getattr(style, "TEXT_MUTED", style.WHITE))
HINT = "Enter to send  •  Shift+Enter for a new line"

MARGIN = 20           # ONE side margin used by every header, body, footer
BTN_PADY = 7          # height of every dialog / footer button
HEADER_BTN_PADY = 5   # height of the small buttons in window headers

ROW_SELECTED = "#e8f0fe"   # selected row in member lists
ROW_HOVER = "#f4f7fb"      # hovered row
BADGE_BG = "#e0ebff"       # "Creator" / "You" pill
CHECK_OFF = "#b8c2d3"      # empty checkbox ring

# soft avatar colours: (background, letter colour)
_AVATARS = [("#dbeafe", "#1d4ed8"), ("#dcfce7", "#15803d"),
            ("#fef3c7", "#b45309"), ("#fce7f3", "#be185d"),
            ("#ede9fe", "#6d28d9"), ("#cffafe", "#0e7490")]


# ------------------------------------------------------------------ labels
def field_label(parent, text):
    return tk.Label(parent, text=text, font=style.ui_font(10, True),
                    bg=style.BG, fg=style.WHITE, padx=0)


def set_status(label, text="", error=False):
    """Shows `text` (red when error) or falls back to the usual hint."""
    try:
        if text:
            label.config(text=text, fg=style.RED if error else MUTED)
        else:
            label.config(text=HINT, fg=MUTED)
    except tk.TclError:
        pass


# ----------------------------------------------------------------- headers
def dialog_header(parent, title, subtitle=""):
    """Card-style dialog header: title, optional subtitle, divider."""
    header = tk.Frame(parent, bg=style.CARD)
    header.pack(fill="x")
    tk.Label(header, text=title, font=style.ui_font(14, True),
             bg=style.CARD, fg=style.WHITE, padx=0).pack(
        anchor="w", padx=MARGIN, pady=(14, 0 if subtitle else 14))
    if subtitle:
        tk.Label(header, text=subtitle, font=style.SMALL_FONT,
                 bg=style.CARD, fg=MUTED, padx=0).pack(
            anchor="w", padx=MARGIN, pady=(0, 12))
    tk.Frame(parent, bg=style.BORDER, height=1).pack(fill="x")
    return header


def window_header(top, title, subtitle=""):
    """Header of a chat window: icon, title, subtitle, action area.
    Returns (subtitle_label, actions_frame)."""
    header = tk.Frame(top, bg=style.CARD)
    header.pack(fill="x")
    tk.Frame(top, bg=style.BORDER, height=1).pack(fill="x")

    icon_slot = tk.Label(header, text="", bg=style.CARD, fg=style.ACCENT)
    icon_slot._group_icon_slot = True      # home.py yahan picker ka icon lagata ha
    icon_slot.pack(side="left", padx=(MARGIN, 12), pady=12)

    titles = tk.Frame(header, bg=style.CARD)
    titles.pack(side="left", pady=10)
    tk.Label(titles, text=title, font=style.ui_font(14, True),
             bg=style.CARD, fg=style.WHITE, anchor="w", padx=0).pack(
        anchor="w")
    sub = tk.Label(titles, text=subtitle, font=style.SMALL_FONT,
                   bg=style.CARD, fg=MUTED, anchor="w", padx=0)
    sub.pack(anchor="w")

    actions = tk.Frame(header, bg=style.CARD)
    actions.pack(side="right", padx=(0, MARGIN))
    return sub, actions


def header_button(actions, text, command, kind="secondary"):
    """Small button for the window header; all have the same size."""
    btn = style.make_button(actions, text, command, kind=kind, width=10,
                            pady=HEADER_BTN_PADY, font=style.SMALL_FONT)
    btn.pack(side="right", padx=(6, 0))
    return btn


# ------------------------------------------------------------------ footer
def footer(parent):
    """Divider + button area pinned to the bottom of a dialog.
    Pack it BEFORE the dialog body so it never gets pushed out of view."""
    bar = tk.Frame(parent, bg=style.BG)
    bar.pack(side="bottom", fill="x")
    tk.Frame(bar, bg=style.BORDER, height=1).pack(fill="x")
    inner = tk.Frame(bar, bg=style.BG)
    inner.pack(fill="x", padx=MARGIN, pady=14)
    return inner


def button_bar(inner, buttons):
    """buttons: [(text, command, kind), ...] shown left to right.
    The buttons share the whole row equally, so the first one lines up with
    the left margin and the last one with the right margin."""
    for i, (text, cmd, kind) in enumerate(buttons):
        inner.columnconfigure(i, weight=1, uniform="btn")
        style.make_button(inner, text, cmd, kind=kind, pady=BTN_PADY).grid(
            row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))


# ------------------------------------------------------------------ inputs
def make_input(parent, textvariable=None, placeholder=""):
    """Single-line input with the app look and an optional placeholder.
    The placeholder is only a label on top of the field, so the real value
    (textvariable / .get()) is never polluted by it."""
    var = textvariable if textvariable is not None else tk.StringVar()
    entry = tk.Entry(parent, textvariable=var, font=style.INPUT_FONT,
                     bg=style.INPUT_BG, fg=style.TEXT_INPUT,
                     insertbackground=style.TEXT_INPUT, relief="flat", bd=7,
                     highlightthickness=1,
                     highlightbackground=style.BORDER,
                     highlightcolor=style.ACCENT)
    entry.var = var
    if placeholder:
        hint = tk.Label(entry, text=placeholder, font=style.INPUT_FONT,
                        bg=style.INPUT_BG, fg=MUTED, bd=0, padx=0, pady=0,
                        cursor="xterm")
        hint.bind("<Button-1>", lambda e: entry.focus_set())

        def sync(*_):
            try:
                if var.get():
                    hint.place_forget()
                else:
                    hint.place(x=1, rely=0.5, anchor="w")
            except tk.TclError:
                pass

        var.trace_add("write", sync)
        sync()
    return entry


class InputBox(tk.Text):
    """Multi-line message box with a placeholder that grows with the text."""

    def __init__(self, parent, font, placeholder="", min_lines=2,
                 max_lines=5):
        super().__init__(parent, font=font, width=1, height=min_lines,
                         wrap="word", bg=style.INPUT_BG, fg=style.BLACK,
                         insertbackground=style.BLACK, relief="flat", bd=0,
                         padx=12, pady=10, highlightthickness=1,
                         highlightbackground=style.BORDER,
                         highlightcolor=style.ACCENT, undo=True)
        self._min, self._max = min_lines, max_lines
        self._hint = tk.Label(self, text=placeholder, font=font,
                              bg=style.INPUT_BG, fg=MUTED, bd=0, padx=0,
                              pady=0, cursor="xterm")
        self._hint.bind("<Button-1>", lambda e: self.focus_set())
        self.bind("<KeyRelease>", self.sync)
        self.bind("<<Paste>>", lambda e: self.after_idle(self.sync))
        self.bind("<<Cut>>", lambda e: self.after_idle(self.sync))
        self.sync()

    def sync(self, _event=None):
        try:
            if self.get("1.0", "end-1c"):
                self._hint.place_forget()
            else:
                # children of a Text are placed inside its padx/pady area
                self._hint.place(x=0, y=0)
            lines = self._min
            try:
                res = self.count("1.0", "end-1c", "displaylines")
                if res:
                    lines = max(self._min, min(self._max, int(res[0])))
            except (tk.TclError, TypeError, ValueError):
                pass
            if int(self.cget("height")) != lines:
                self.config(height=lines)
        except tk.TclError:
            pass

    def value(self):
        return self.get("1.0", "end-1c").strip()

    def clear(self):
        self.delete("1.0", "end")
        self.sync()


def build_composer(top, font_size, placeholder, send_command):
    """Message input + Send button pinned to the bottom of `top`, with a
    hint/status line above it.  Call BEFORE packing the chat view.
    Returns (input_box, status_label)."""
    bottom = tk.Frame(top, bg=style.CARD)
    bottom.pack(side="bottom", fill="x")
    tk.Frame(bottom, bg=style.BORDER, height=1).pack(fill="x")
    row = tk.Frame(bottom, bg=style.CARD)
    row.pack(fill="x", padx=MARGIN, pady=12)

    status = tk.Label(top, text=HINT, font=style.SMALL_FONT, bg=style.BG,
                      fg=MUTED, anchor="w", padx=0)
    status.pack(side="bottom", fill="x", padx=MARGIN, pady=(6, 6))

    box = InputBox(row, (style.FONT, font_size), placeholder)
    box.pack(side="left", fill="both", expand=True)
    style.make_button(row, "Send", send_command, kind="primary",
                  width=5).pack(side="right", padx=(12, 0), anchor="center")

    def on_enter(event):
        if event.state & 0x1:            # Shift+Enter = new line
            return None
        send_command()
        return "break"

    box.bind("<Return>", on_enter)
    return box, status

# ------------------------------------------------------------ member lists
def _initials(name):
    parts = [p for p in str(name).replace("_", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _avatar(parent, name, bg, size=38):
    c = tk.Canvas(parent, width=size, height=size, bg=bg,
                  highlightthickness=0, bd=0)
    fill, ink = _AVATARS[sum(map(ord, str(name))) % len(_AVATARS)]
    c.create_oval(1, 1, size - 1, size - 1, fill=fill, outline=fill)
    c.create_text(size // 2, size // 2, text=_initials(name), fill=ink,
                  font=(style.FONT, 9, "bold"))
    return c


def _draw_check(c, on):
    c.delete("all")
    if on:
        c.create_oval(1, 1, 21, 21, fill=style.ACCENT, outline=style.ACCENT)
        c.create_line(6, 11, 10, 15, 16, 7, fill="white", width=2)
    else:
        c.create_oval(2, 2, 20, 20, outline=CHECK_OFF, width=2)


class MemberList(tk.Frame):
    """Scrollable list of people: avatar, name, small sub text and either a
    round checkbox or a badge ("Creator", "You").  Click a row to select it.

    rows: [{"key", "name", "sub"="", "badge"="", "locked"=False}, ...]
    The scrollbar only appears when the list is longer than the box.
    """

    def __init__(self, parent, selectable=True, empty_text="No results"):
        super().__init__(parent, bg=style.CARD, highlightthickness=1,
                         highlightbackground=style.BORDER)
        self.selectable = selectable
        self.empty_text = empty_text
        self.selected = set()
        self.on_change = None
        self.keys = []
        self._rows = []

        self.canvas = tk.Canvas(self, bg=style.CARD, highlightthickness=0,
                                bd=0)
        self.bar = tk.Scrollbar(self, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=style.CARD)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._win, width=e.width))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(seq, self._wheel, add="+")

    # ---- scrolling
    def _on_scroll(self, lo, hi):
        try:
            self.bar.set(lo, hi)
            if float(lo) <= 0.0 and float(hi) >= 1.0:
                self.bar.pack_forget()
            elif not self.bar.winfo_ismapped():
                self.bar.pack(side="right", fill="y", before=self.canvas)
        except tk.TclError:
            pass

    def _wheel(self, event):
        try:
            under = self.winfo_containing(event.x_root, event.y_root)
            while under is not None and under is not self:
                under = under.master
            if under is None:
                return
            if self.inner.winfo_height() <= self.canvas.winfo_height():
                return
            if getattr(event, "num", None) == 4:
                step = -1
            elif getattr(event, "num", None) == 5:
                step = 1
            else:
                step = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(step * 2, "units")
        except (tk.TclError, KeyError):
            pass

    # ---- content
    def set_rows(self, rows):
        for child in self.inner.winfo_children():
            child.destroy()
        self._rows = []
        self.keys = [r["key"] for r in rows]
        if not rows:
            tk.Label(self.inner, text=self.empty_text, font=style.SMALL_FONT,
                     bg=style.CARD, fg=MUTED, pady=28).pack(fill="x")
        for row in rows:
            self._add_row(row)
        self.canvas.yview_moveto(0)

    def _add_row(self, row):
        key, name = row["key"], row["name"]
        sub, badge = row.get("sub", ""), row.get("badge", "")
        clickable = self.selectable and not row.get("locked") and not badge

        wrap = tk.Frame(self.inner, bg=style.CARD)
        wrap.pack(fill="x")
        body = tk.Frame(wrap, bg=style.CARD)
        body.pack(fill="x")
        paint = [body]

        av = _avatar(body, name, style.CARD)
        av.pack(side="left", padx=(14, 12), pady=9)
        paint.append(av)

        txt = tk.Frame(body, bg=style.CARD)
        txt.pack(side="left", fill="x", expand=True)
        paint.append(txt)
        shown = " ".join(w[:1].upper() + w[1:] for w in str(name).split())
        name_lbl = tk.Label(txt, text=shown, font=(style.FONT, 10, "bold"),
                            bg=style.CARD, fg=style.WHITE, anchor="w", padx=0)
        name_lbl.pack(fill="x")
        paint.append(name_lbl)
        widgets = [body, av, txt, name_lbl]
        if sub:
            sub_lbl = tk.Label(txt, text=sub, font=style.SMALL_FONT,
                               bg=style.CARD, fg=MUTED, anchor="w", padx=0)
            sub_lbl.pack(fill="x")
            paint.append(sub_lbl)
            widgets.append(sub_lbl)

        check = None
        if badge:
            pill = tk.Label(body, text=badge, font=(style.FONT, 8, "bold"),
                            bg=BADGE_BG, fg=style.ACCENT, padx=9, pady=2)
            pill.pack(side="right", padx=14)
            widgets.append(pill)
        elif clickable:
            check = tk.Canvas(body, width=22, height=22, bg=style.CARD,
                              highlightthickness=0, bd=0)
            check.pack(side="right", padx=14)
            paint.append(check)
            widgets.append(check)

        tk.Frame(wrap, bg=style.BORDER, height=1).pack(fill="x", padx=14)

        state = {"hover": False}

        def refresh():
            on = key in self.selected
            color = (ROW_SELECTED if on
                     else ROW_HOVER if state["hover"] and clickable
                     else style.CARD)
            for w in paint:
                try:
                    w.configure(bg=color)
                except tk.TclError:
                    pass
            if check is not None:
                _draw_check(check, on)

        def toggle(_e=None):
            if not clickable:
                return
            if key in self.selected:
                self.selected.discard(key)
            else:
                self.selected.add(key)
            refresh()
            if self.on_change:
                self.on_change()

        def hover(value):
            def handler(_e=None):
                state["hover"] = value
                refresh()
            return handler

        for w in widgets:
            w.bind("<Button-1>", toggle)
            w.bind("<Enter>", hover(True))
            w.bind("<Leave>", hover(False))
            if clickable:
                w.configure(cursor="hand2")
        refresh()
        self._rows.append(wrap)

    def chosen_keys(self):
        return [k for k in self.keys if k in self.selected]


class Picker:
    """Searchable multi-select people list with a live 'N selected' counter.

    items : list of names
    sub   : function name -> small grey text under the name (optional)
    quick : [(button text, function(picker))] shown under the search box
    Pack `picker.frame`; read the result with `picker.chosen()`.
    """

    def __init__(self, parent, items, title="Members", sub=None,
                 placeholder="Search...", quick=()):
        self.items = list(items)
        self.sub = sub or (lambda n: "")
        self.visible = []

        self.frame = tk.Frame(parent, bg=style.BG)
        head = tk.Frame(self.frame, bg=style.BG)
        head.pack(fill="x")
        field_label(head, title).pack(side="left")
        self.count_lbl = tk.Label(head, text="", font=style.SMALL_FONT,
                                  bg=style.BG, fg=MUTED, padx=0)
        self.count_lbl.pack(side="right")

        self.search_var = tk.StringVar()
        make_input(self.frame, self.search_var, placeholder).pack(
            fill="x", pady=(6, 8))

        if quick:
            row = tk.Frame(self.frame, bg=style.BG)
            row.pack(fill="x", pady=(0, 8))
            for i, (text, fn) in enumerate(quick):
                row.columnconfigure(i, weight=1, uniform="quick")
                style.make_button(row, text, lambda f=fn: f(self),
                                  kind="secondary", pady=4,
                                  font=style.SMALL_FONT).grid(
                    row=0, column=i, sticky="ew",
                    padx=(0 if i == 0 else 6, 0))

        self.list = MemberList(self.frame, selectable=True,
                               empty_text="No matching users")
        self.list.pack(fill="both", expand=True)
        self.list.on_change = self._update_count
        self.search_var.trace_add("write", lambda *_: self.refresh())
        self.refresh()

    @property
    def selected(self):
        return self.list.selected

    def refresh(self):
        q = self.search_var.get().strip().lower()
        self.visible = [n for n in self.items
                        if not q or q in n.lower()
                        or q in self.sub(n).lower()]
        self.list.set_rows([{"key": n, "name": n, "sub": self.sub(n)}
                            for n in self.visible])
        self._update_count()

    def _update_count(self):
        self.count_lbl.config(text=f"{len(self.list.selected)} selected")

    def set_selected(self, names):
        self.list.selected = set(names) & set(self.items)
        self.refresh()

    def select_all(self):
        self.list.selected.update(self.visible)
        self.refresh()

    def clear(self):
        self.list.selected.clear()
        self.refresh()

    def chosen(self):
        return [n for n in self.items if n in self.list.selected]