import socket
import tkinter as tk

import style

CHECK_HOSTS = (("1.1.1.1", 443), ("8.8.8.8", 53))
TIMEOUT = 3          # seconds
INTERVAL_MS = 5000   # har 5 second baad dobara check

COLORS = {
    "Online": style.STATUS_ONLINE,
    "Inactive": style.STATUS_INACTIVE,
    "Offline": style.STATUS_OFFLINE,
}


def check_status():
    """Online / Inactive / Offline."""
    timed_out = False
    for host, port in CHECK_HOSTS:
        try:
            with socket.create_connection((host, port), timeout=TIMEOUT):
                return "Online"
        except (ConnectionRefusedError, ConnectionResetError):
            return "Online"      # server ne jawab diya, yani internet hai
        except socket.timeout:
            timed_out = True     # network hai lekin jawab nahi aaya
        except OSError:
            pass                 # network unreachable / no adapter
    return "Inactive" if timed_out else "Offline"


def attach(win, base_title, parent=None):
    """Title mein status likhta hai. parent diya ho to badge us frame mein
    right side par aata hai, warna window ke top-right corner mein."""
    import threading

    holder = parent or win
    badge = tk.Label(
        holder, text="● Checking...", bg=holder.cget("bg"), fg=style.MUTED,
        font=(style.FONT, 10, "bold"),
    )
    if parent is not None:
        badge.pack(side="right", padx=10)
    else:
        badge.place(relx=1.0, x=-14, y=8, anchor="ne")

    def apply(status):
        try:
            if not win.winfo_exists():
                return
            win.title(f"{base_title}  -  {status}")
            badge.config(
                text=f"● {status}", fg=COLORS[status], bg=holder.cget("bg")
            )
            win.after(INTERVAL_MS, tick)
        except tk.TclError:
            pass

    def worker():
        status = check_status()
        try:
            win.after(0, lambda: apply(status))
        except (tk.TclError, RuntimeError):
            pass

    def tick():
        try:
            if win.winfo_exists():
                threading.Thread(target=worker, daemon=True).start()
        except tk.TclError:
            pass

    tick()

    def apply(status):
        try:
            if not win.winfo_exists():
                return
            win.title(f"{base_title}  -  {status}")
            badge.config(text=f"● {status}", fg=COLORS[status])
            win.after(INTERVAL_MS, tick)     # agla check isi ke baad
        except tk.TclError:
            pass

    def worker():
        status = check_status()
        try:
            win.after(0, lambda: apply(status))
        except (tk.TclError, RuntimeError):
            pass

    def tick():
        try:
            if win.winfo_exists():
                threading.Thread(target=worker, daemon=True).start()
        except tk.TclError:
            pass

    tick()