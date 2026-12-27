"""Vertical scroll bar for screens whose content does not fit the window.
The bar is shown only when it is needed."""
import tkinter as tk
from tkinter import ttk


def area(parent, bg):
    """Fills `parent` with a scrollable frame and returns that frame.
    Pack the widgets of the screen into it instead of into `parent`."""
    outer = tk.Frame(parent, bg=bg)
    outer.pack(side="top", fill="both", expand=True)
    canvas = tk.Canvas(outer, bg=bg, highlightthickness=0, bd=0,
                       width=1, height=1, yscrollincrement=20)
    bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=bar.set)
    canvas.pack(side="left", fill="both", expand=True)
    inner = tk.Frame(canvas, bg=bg)
    item = canvas.create_window(0, 0, window=inner, anchor="nw")
    inner.outer = outer
    state = {"size": None}

    def fit():
        width, height = canvas.winfo_width(), canvas.winfo_height()
        need = inner.winfo_reqheight()
        if (width, height, need) == state["size"]:
            return
        state["size"] = (width, height, need)
        full = max(need, height)
        canvas.itemconfigure(item, width=width, height=full)
        canvas.configure(scrollregion=(0, 0, width, full))
        if need > height > 1:
            bar.pack(side="right", fill="y", before=canvas)
        else:
            bar.pack_forget()
            canvas.yview_moveto(0)

    def watch():
        if canvas.winfo_exists():
            fit()
            canvas.after(200, watch)

    def wheel(event):
        widget = event.widget
        if not bar.winfo_ismapped() or not str(widget).startswith(str(outer)):
            return
        if widget.winfo_class() in ("Listbox", "Text"):
            return                      # they scroll their own content
        up = event.num == 4 or event.delta > 0
        canvas.yview_scroll(-2 if up else 2, "units")

    top = parent.winfo_toplevel()
    for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        top.bind(event, wheel, add="+")
    canvas.bind("<Configure>", lambda e: fit())
    watch()
    return inner