import os
import sqlite3
import hashlib
import secrets
import tkinter as tk

from tkinter import messagebox
from PIL import Image, ImageTk

import style
import brand

import threading
import time
import email_verify

DB_NAME = style.data_path("lan_connect_project.db")

LOGO_PATH = style.resource_path("pmd_logo.png")
PLACEHOLDER_COLOR = "#8A94A6"
PANEL_WIDTH = 440


def load_logo(max_height=220):
    try:
        img = Image.open(LOGO_PATH).convert("RGBA")
        ratio = max_height / img.height
        img = img.resize((int(img.width * ratio), max_height), Image.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:
        return None


def create_database():
    conn = sqlite3.connect(DB_NAME)

    try:
        c = conn.cursor()

        c.execute("""
            CREATE TABLE IF NOT EXISTS register (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                firstname TEXT NOT NULL,
                lastname TEXT NOT NULL,
                department TEXT NOT NULL,
                jobtitle TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password TEXT NOT NULL
            )
        """)

        conn.commit()
    finally:
        conn.close()


def hash_password(password):
    salt = secrets.token_bytes(16)

    password_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, 200000
    )

    return salt.hex() + ":" + password_hash.hex()


def open_register():
    try:
        create_database()
    except sqlite3.Error as e:
        messagebox.showerror("Database Error", f"Could not initialize database:\n{e}")
        return

    win = tk.Toplevel()
    win.title("NEXO LAN Messenger - Register")
    style.center_window(win)
    win.minsize(760, 640)
    win.configure(bg=style.BG)

    password_visible = {"value": False}
    placeholder_state = {}

    brand.build_brand_panel(win, PANEL_WIDTH)

    right_panel = tk.Frame(
        win,
        bg=style.CARD,
        highlightbackground=style.BORDER,
        highlightthickness=1,
    )
    right_panel.place(relx=1.0, rely=0, anchor="ne", relheight=1.0, width=PANEL_WIDTH)

    card = tk.Frame(right_panel, bg=style.CARD)
    card.place(relx=0.5, rely=0.5, anchor="center", width=380)

    tk.Frame(card, bg=style.ACCENT, height=4, width=48).pack(
        anchor="w", pady=(0, 14)
    )

    tk.Label(
        card,
        text="Create Account",
        font=(style.FONT, 22, "bold"),
        bg=style.CARD,
        fg=style.WHITE,
    ).pack(anchor="w")

    tk.Label(
        card,
        text="Fill in your details to get started",
        font=(style.FONT, 10),
        bg=style.CARD,
        fg=style.MUTED,
    ).pack(anchor="w", pady=(2, 18))

    def add_placeholder(entry, placeholder, secret=False):
        placeholder_state[entry] = True

        def current_mask():
            if secret and not password_visible["value"]:
                return "•"
            return ""

        def show_placeholder():
            entry.delete(0, tk.END)
            entry.insert(0, placeholder)
            entry.config(fg=PLACEHOLDER_COLOR, show="")
            placeholder_state[entry] = True

        def on_focus_in(event):
            if placeholder_state[entry]:
                entry.delete(0, tk.END)
                entry.config(fg=style.BLACK, show=current_mask())
                placeholder_state[entry] = False

        def on_focus_out(event):
            if not entry.get():
                show_placeholder()

        entry.bind("<FocusIn>", on_focus_in)
        entry.bind("<FocusOut>", on_focus_out)
        entry.reset_placeholder = show_placeholder
        show_placeholder()

    def get_text(entry):
        if placeholder_state.get(entry):
            return ""
        return entry.get()

    def make_field(parent, label_text, placeholder, secret=False):
        tk.Label(
            parent,
            text=label_text,
            font=(style.FONT, 9, "bold"),
            bg=style.CARD,
            fg=style.WHITE,
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        wrap = tk.Frame(
            parent,
            bg=style.INPUT_BG,
            highlightbackground=style.BORDER,
            highlightcolor=style.ACCENT,
            highlightthickness=1,
        )
        wrap.pack(fill="x", pady=(0, 12))

        entry = tk.Entry(
            wrap,
            font=(style.FONT, 11),
            bg=style.INPUT_BG,
            fg=style.BLACK,
            insertbackground=style.BLACK,
            relief="flat",
            bd=0,
            show="•" if secret else "",
        )
        entry.pack(side="left", fill="x", expand=True, padx=(10, 4), ipady=8)
        style.focus_border(entry, wrap)

        add_placeholder(entry, placeholder, secret=secret)
        return entry, wrap

    def make_row():
        row = tk.Frame(card, bg=style.CARD)
        row.pack(fill="x")

        left = tk.Frame(row, bg=style.CARD)
        left.pack(side="left", fill="x", expand=True, padx=(0, 6))

        right = tk.Frame(row, bg=style.CARD)
        right.pack(side="left", fill="x", expand=True, padx=(6, 0))

        return left, right

    name_left, name_right = make_row()
    first_name, _ = make_field(name_left, "First Name", "First name")
    last_name, _ = make_field(name_right, "Last Name", "Last name")

    job_left, job_right = make_row()
    department, _ = make_field(job_left, "Department", "Department")
    job_title, _ = make_field(job_right, "Job Title", "Job title")

    email, _ = make_field(card, "Email", "Enter your email")
    password, password_wrap = make_field(
        card, "Password", "At least 8 characters", secret=True
    )

    eye = tk.Label(
        password_wrap,
        text="👁",
        font=("Segoe UI Emoji", 11),
        bg=style.INPUT_BG,
        fg=style.MUTED,
        cursor="hand2",
    )
    eye.pack(side="right", padx=(0, 10))

    def toggle_password(event=None):
        password_visible["value"] = not password_visible["value"]
        eye.config(fg=style.ACCENT if password_visible["value"] else style.MUTED)

        if not placeholder_state.get(password):
            password.config(show="" if password_visible["value"] else "•")

    eye.bind("<Button-1>", toggle_password)

    error_label = tk.Label(
        card,
        text="",
        font=(style.FONT, 9),
        bg=style.CARD,
        fg=style.RED,
        anchor="w",
        wraplength=380,
        justify="left",
    )
    error_label.pack(fill="x", pady=(0, 6))

    def show_error(message):
        error_label.config(text=message)

    def email_exists(mail):
        conn = sqlite3.connect(DB_NAME)
        try:
            row = conn.execute(
                "SELECT 1 FROM register WHERE email = ?", (mail,)
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def save_account(first, last, dept, job, mail, user_pass):
        """Saves the account after the email is verified."""
        conn = None
        success = False
        try:
            conn = sqlite3.connect(DB_NAME)
            conn.execute(
                """
                INSERT INTO register
                (firstname, lastname, department, jobtitle, email, password)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (first, last, dept, job, mail, hash_password(user_pass)),
            )
            conn.commit()
            success = True
        except sqlite3.IntegrityError:
            show_error("An account with this email already exists.")
        except sqlite3.Error as e:
            messagebox.showerror(
                "Database Error", f"Could not save your account:\n{e}",
                parent=win)
        finally:
            if conn is not None:
                conn.close()

        if success:
            messagebox.showinfo(
                "Registration Successful",
                "Your email is verified and your account has been "
                "created successfully!",
                parent=win)
            win.destroy()

    def open_verify_dialog(mail, on_success):
        """Sends a 6-digit code to `mail` and asks the user to enter it."""
        MAX_TRIES = 5
        COOLDOWN = 30
        st = {"code": None, "expires": 0, "tries": 0}

        dlg = tk.Toplevel(win)
        dlg.title("Verify your email")
        dlg.configure(bg=style.BG)
        dlg.transient(win)
        dlg.resizable(False, False)
        style.center_window(dlg, 420, 330)

        tk.Label(dlg, text="Verify your email",
                 font=(style.FONT, 16, "bold"), bg=style.BG,
                 fg=style.WHITE).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(dlg, text=f"We sent a 6-digit code to:\n{mail}",
                 justify="left", bg=style.BG, fg=style.MUTED,
                 font=(style.FONT, 10)).pack(anchor="w", padx=22)

        code_var = tk.StringVar()
        code_entry = style.make_entry(dlg, textvariable=code_var,
                                      justify="center")
        code_entry.config(font=(style.FONT, 16, "bold"))
        code_entry.pack(fill="x", padx=22, pady=(14, 0), ipady=6)

        status = tk.Label(dlg, text="Sending code...", bg=style.BG,
                          fg=style.MUTED, wraplength=370, justify="left",
                          font=(style.FONT, 9))
        status.pack(anchor="w", padx=22, pady=(8, 0))

        btns = tk.Frame(dlg, bg=style.BG)
        btns.pack(side="bottom", fill="x", padx=22, pady=16)

        def set_status(text, color):
            try:
                status.config(text=text, fg=color)
            except tk.TclError:
                pass

        def cooldown(left):
            try:
                if not dlg.winfo_exists():
                    return
                if left > 0:
                    resend_btn.config(state="disabled",
                                      text=f"Resend ({left})")
                    dlg.after(1000, lambda: cooldown(left - 1))
                else:
                    resend_btn.config(state="normal", text="Resend code")
            except tk.TclError:
                pass

        def send_new_code():
            code = email_verify.generate_code()
            set_status("Sending code...", style.MUTED)
            resend_btn.config(state="disabled")

            def worker():
                error = None
                try:
                    email_verify.send_code(mail, code)
                except Exception as e:
                    error = str(e)

                def done():
                    try:
                        if not dlg.winfo_exists():
                            return
                    except tk.TclError:
                        return
                    if error:
                        set_status(error, style.RED)
                        resend_btn.config(state="normal")
                        return
                    st.update(code=code, tries=0,
                              expires=time.time() + email_verify.CODE_LIFETIME)
                    set_status("Code sent. Check your inbox (and spam).",
                               style.MUTED)
                    cooldown(COOLDOWN)

                try:
                    dlg.after(0, done)
                except (tk.TclError, RuntimeError):
                    pass

            threading.Thread(target=worker, daemon=True).start()

        def verify(event=None):
            entered = code_var.get().strip()

            if st["code"] is None:
                set_status("Wait for the code to be sent first.", style.RED)
                return
            if time.time() > st["expires"]:
                set_status("This code has expired. Click Resend code.",
                           style.RED)
                return
            if st["tries"] >= MAX_TRIES:
                set_status("Too many wrong attempts. Click Resend code.",
                           style.RED)
                return

            if secrets.compare_digest(entered, st["code"]):
                dlg.destroy()
                on_success()
                return

            st["tries"] += 1
            left = MAX_TRIES - st["tries"]
            set_status(f"Wrong code. {left} attempt(s) left.", style.RED)

        verify_btn = style.make_button(btns, "Verify", verify,
                                       kind="primary", width=12)
        verify_btn.pack(side="right", padx=(6, 0))
        resend_btn = style.make_button(btns, "Resend code", send_new_code,
                                       kind="secondary", width=14)
        resend_btn.pack(side="right")

        code_entry.bind("<Return>", verify)
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        try:
            dlg.grab_set()
        except tk.TclError:
            pass
        code_entry.focus_set()
        send_new_code()

    def register_user(event=None):
        first = get_text(first_name).strip()
        last = get_text(last_name).strip()
        dept = get_text(department).strip()
        job = get_text(job_title).strip()
        mail = get_text(email).strip().lower()
        user_pass = get_text(password)

        if not all([first, last, dept, job, mail, user_pass]):
            show_error("Please fill in all fields.")
            return

        if (
            mail.count("@") != 1
            or mail.startswith("@")
            or "." not in mail.split("@")[1]
            or mail.endswith(".")
        ):
            show_error("Please enter a valid email address.")
            return

        if len(user_pass) < 8:
            show_error("Password must be at least 8 characters long.")
            return

        try:
            if email_exists(mail):
                show_error("An account with this email already exists.")
                return
        except sqlite3.Error as e:
            messagebox.showerror("Database Error", str(e), parent=win)
            return

        # Account is saved ONLY after the code is verified
        open_verify_dialog(
            mail,
            lambda: save_account(first, last, dept, job, mail, user_pass)
        )

    style.make_button(card, "Register", register_user, kind="primary", pady=10).pack(
        fill="x", pady=(6, 0)
    )

    footer = tk.Frame(card, bg=style.CARD)
    footer.pack(pady=(18, 0))

    tk.Label(
        footer,
        text="Already have an account?",
        font=(style.FONT, 10),
        bg=style.CARD,
        fg=style.MUTED,
    ).pack(side="left")

    login_link = tk.Label(
        footer,
        text=" Login",
        font=(style.FONT, 10, "bold"),
        bg=style.CARD,
        fg=style.ACCENT,
        cursor="hand2",
    )
    login_link.pack(side="left")
    login_link.bind("<Button-1>", lambda e: win.destroy())
    login_link.bind("<Enter>", lambda e: login_link.config(font=(style.FONT, 10, "bold underline")))
    login_link.bind("<Leave>", lambda e: login_link.config(font=(style.FONT, 10, "bold")))

    fields = [first_name, last_name, department, job_title, email, password]

    for index, entry in enumerate(fields):
        entry.bind("<Key>", lambda e: show_error(""), add="+")

        if index < len(fields) - 1:
            next_entry = fields[index + 1]
            entry.bind("<Return>", lambda e, nxt=next_entry: nxt.focus_set())
        else:
            entry.bind("<Return>", register_user)

    win.focus_set()