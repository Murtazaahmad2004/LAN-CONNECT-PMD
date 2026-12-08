# NEXO LAN Messenger — User Manual

NEXO LAN Messenger is a chat and file-sharing program for computers on the **same local network (LAN)**,
for example all the computers in one office. It needs **no internet and no server**: install it on each
computer, and everyone running it can find each other automatically.

This manual explains how to start the program, create an account, chat, send files, share files with
everyone, read old messages and change settings.

> Developers: see `DEVELOPER_MANUAL.md` for the technical documentation.

---

## 1. What you can do

- Chat one-to-one with any colleague who is online
- Chat with a group ("General Group")
- Send files directly to a colleague (with progress bar, accept / decline)
- Share files with everyone in the office through **Shared Files**
- Read, search, print, export and import your old chats (**Message History**)
- See who is Online, Busy, Away or Offline
- Choose a colour theme, notification sound and many other options

---

## 2. Before you start

- Every person who wants to chat must run the program on **their own computer**, and all computers must be
  on the **same network** (same office LAN or same Wi-Fi router).
- A person must be **online** (program running and logged in) to receive messages and files.
  Messages cannot be left for someone who is offline.
- Windows is the supported system.
- The first time you start the program, Windows may show a **Firewall** question. Choose **Allow access**
  (tick **Private networks**). If you refuse, other computers will not be able to see you.
  If this is blocked, ask your IT administrator to allow the program through the firewall.

---

## 3. Installing and starting the program

### If you received `NEXO LAN Messenger.exe`

1. Copy the file into **its own folder** on your computer (for example `C:\NEXO` or a folder in Documents).
   Use a normal folder where you are allowed to save files — **not** `Program Files`.
2. Double-click `NEXO LAN Messenger.exe`.

The program keeps your account, messages and settings in files **next to the exe file**, so keep it in the
same folder and do not delete the other files that appear beside it.

### If you downloaded the project from GitHub (source code)

1. Install Python 3 from python.org (tick "Add Python to PATH" during installation).
2. Open a Command Prompt in the project folder and run:

   ```
   pip install pillow pystray psutil pyspellchecker
   python login.py
   ```

   (`psutil` and `pyspellchecker` are optional: they improve network detection and enable spell check.)

---

## 4. Create your account (first time only)

Accounts are stored **on your own computer**. Creating an account on one computer does not create it on another.

1. On the login screen click **Create one** (below the Sign In button).
2. Fill in **First name, Last name, Department, Job title, Email address** and a **Password**
   (at least **8 characters**).
3. Click **Register**. You will see "Registration Successful" and the form closes. Now sign in on the login screen.

Your **name in the program is "First name Last name"**. This is how colleagues see you and how messages
find you, so use your real name and spell it the same way every time.

> You must create an account before you can log in. If you try to log in first you will see a "Database Error".

## 5. Logging in

1. Type your **email** and **password**. Click the eye icon 👁 to show or hide the password.
2. Press **Enter** or click **Sign In**.

If you see "Incorrect email or password", check them and try again.

---

## 6. The main window

```
┌──────────────────────────────────────────────────────────────┐
│ ⚙ │ 📥 │ 💬 │ 📁 │ ❓ │ ⓘ │ ⇥                        🌓       │  ← toolbar
├───────────────┬──────────────────────────────────────────────┤
│ LAN Users     │                                              │
│ 👥 General    │      Conversation area                       │
│    Group      │      (messages appear here)                  │
│ ● Ali Khan    │                                              │
│ ● Sara Ahmed  │──────────────────────────────────────────────│
│ ● Bilal Raza  │  [ message box ]      ⚡Quick  📎Attach  Send │
└───────────────┴──────────────────────────────────────────────┘
```

Toolbar buttons (hover the mouse over a button to see its name):

| Button | Name | What it does |
|---|---|---|
| ⚙ | Settings | Open the settings window |
| 📥 | Received Files | Open the folder where received files are saved |
| 💬 | Message History | Open all your old chats |
| 📁 | Shared Files | Files shared with everyone |
| ❓ | Help | (Help page — not available yet) |
| ⓘ | About | Program version and support contact |
| ⇥ | Logout | Log out and return to the login screen |
| 🌓 | Theme (right side) | Change the colour theme |

### The user list (left side)

- **General Group** is always at the top.
- Below it are all colleagues the program knows about. The coloured dot shows their status:

| Dot | Status | Meaning |
|---|---|---|
| 🟢 Green | Online | Available |
| 🔴 Red | Busy | Chose "Busy" — do not disturb |
| 🟠 Orange | Away (Inactive) | Not using the computer for a while |
| ⚪ Grey | Offline | Not running the program |

- The list is sorted: Online first, then Busy, Away, Offline; names in alphabetical order.
- A number in brackets next to a name, for example **Sara Ahmed (2)**, means you have **2 unread messages**
  from her. The name is highlighted until you open the chat.
- People you have not seen yet but who have accounts on other computers also appear here as **Offline**.

---

## 7. Chatting with one person

1. **Click a name** in the user list. The conversation opens on the right and your previous messages with that
   person appear.
2. Type in the message box at the bottom.
3. Press **Enter** (or click **Send**) to send.
   - **Shift + Enter** starts a new line.
   - If you turn off "Press Enter to send messages" in Settings, then **Enter** makes a new line and
     **Ctrl + Enter** sends.
4. Your messages appear on the right, theirs on the left, with the time. Day separators show the date.

Notes:

- You can only send to someone who is **online**. If the message cannot be delivered you will see
  "Message Not Sent". Check that the other computer is running the program and is on the same network.
- **Spell check:** misspelled English words are underlined in red while you type (if enabled in Settings and
  the optional spell-check package is installed).
- **Copy:** right-click a message bubble to copy its text.
- **Quick messages:** click **⚡ Quick** and pick a ready-made reply such as "OK" or "Thanks". It is sent at once.
  You can edit this list in Settings → Messaging → *Quick Messages Settings...*.
- When someone sends you a message while the program is minimised or in the tray, a sound plays and the window
  can come to the front (you decide this in Settings → Messaging).

---

## 8. General Group

1. Click **General Group** at the top of the user list.
2. The first time, the group only contains you. Click **➕ Add new members**, select one or more people who
   are online, and click **Add selected**.
3. Everyone in the group sees the same member list ("Members (n): …").
4. Type a message and press **Enter** to send it to all members. The line under the message box tells you
   "Delivered to n member(s)" or names the people who could not be reached.

Important: a member who is **offline** when you send a message **does not receive it later**.
Messages are stored on each computer, and only delivered to people who are online at that moment.

---

## 9. Sending files to a colleague

1. Open the chat with the person.
2. Click **📎 Attach** and select one or more files.
3. A progress window shows the transfer. Click **Cancel** to stop.
4. The chat shows a line like `📎 report.pdf (1.2 MB)` with the folder it was sent from.

Rules:

- The other person must be **online**.
- Maximum file size is **20 GB**.
- The other person may be asked to **Accept** or **Decline**. If they do not answer in **2 minutes**, the file
  is declined automatically. You will be told if the file was declined, or skipped because they already have
  a file with that name (their choice in their settings).

### Receiving files

- Depending on your settings, files are either **received automatically**, or a window asks
  "**Name** wants to send you a file" with **Accept** and **Decline**.
- When it is finished the chat shows `📎 filename` with two links: **Open file** and **Show folder**.
- Pictures can show a **preview window** (can be turned off in Settings → File Transfer).
- Click **📥 Received Files** on the toolbar to open the folder where received files are stored.
  By default this is **Documents\NEXO LAN Messenger**, and each transfer goes into its own subfolder named
  after the sender and the date and time. You can change this in Settings → File Transfer.

---

## 10. Shared Files (files for everyone)

**Shared Files** is a common file area. A file you upload is **copied automatically to every computer that is
online**, so it stays available even when you switch your computer off.

Click **📁 Shared Files**. The toolbar of this window has:

| Icon | Name | What it does |
|---|---|---|
| ⬆ | Upload files | Choose files to share with everyone |
| ⬇ | Download selected | Save the selected file to a place of your choice |
| ↻ | Refresh / Sync now | Check for new files right now |
| 🗑 | Remove selected file | Stop sharing a file **you** uploaded |
| 🔎 | Search box (right) | Filter by file name or by who shared it |

The table shows **File name, Size, Shared by, Date, Status**. The status can be:

| Status | Meaning |
|---|---|
| Ready | The file is already stored on your computer |
| Copying... | Your computer is receiving it right now |
| Available | Another online person has it; it will be copied to you |
| Unavailable | Nobody who has it is online at the moment |

How to use it:

- **Upload:** click ⬆, select files. Other users get them within a few seconds.
- **Download:** click a file, then ⬇ (or double-click the file), choose where to save it. You can open it afterwards.
- **Remove:** click a file **you uploaded**, then 🗑. It is deleted from everyone's computers.
  You cannot remove files uploaded by other people.
- Very large files (over **500 MB**) are not copied to every computer automatically; they stay with the owner
  and are downloaded only when someone clicks Download (the owner must be online).
- Press **Esc** to close the window.

---

## 11. Message History

Click **💬 Message History**. All your one-to-one chats are listed on the left; click a name to read it on the right.

Toolbar:

| Icon | What it does | Shortcut |
|---|---|---|
| 🖨 | Print the current chat | Ctrl+P |
| ▾ | More print options: print current chat, **print all chats**, print preview | |
| 📂 | Import history from a JSON or CSV file | Ctrl+O |
| 💾 | Save / export the current chat as **TXT, CSV or JSON** | Ctrl+S |
| 📋 | Copy the selected text (or the whole chat) | |
| 🗑 | Delete the history of the selected person (cannot be undone) | Delete key |
| 🔎 | Search box on the right | Ctrl+F |

- Search highlights matches; press **Enter** or **F3** for the next match and **Shift+Enter** / **Shift+F3** for the previous.
- Right-click a name in the list for **Export chat...** and **Delete history**.
- Messages are **never deleted automatically**. They are only removed if you delete a history yourself.
- If you open Message History while a chat is open, that chat is selected for you.

---

## 12. Settings

Click **⚙ Settings**. Change what you want and click **OK** to save (or **Cancel** to close without saving).
Most changes work immediately.

### General
- **Set status to Inactive when the application is minimized**, and after how many minutes.
- **Hide offline users** — removes grey (offline) people from the user list.
- **Theme** — Auto (follows Windows), Light, Dark, Ocean Blue, Mint Green, Teal Breeze, Lavender, Slate Pro,
  Midnight Blue, Emerald Night. You can also change it with the 🌓 button in the main window.
- Language: English.

### Messaging
- **Single message mode:** every incoming message opens in its own small window with **Reply** and **Close**.
  **Conversation mode:** messages appear in the normal chat panel (you can also choose to display recent
  messages and to hide the date in time stamps).
- **Minimize incoming messages to taskbar** or **Set incoming messages foreground** (bring the window to the front);
  **Keep keyboard focus in message window**.
- **Enable spell checking**, **Press Enter to send messages**.
- **Quick Messages Settings...** — add, update or delete your quick replies.
- **Font size** — Normal, Large, Extra large (with a preview).

### Sound Events
- **Play sounds on** — the master switch for all sounds.
- Choose sounds for: incoming message, user is online, incoming file.
- Choose to play sounds **any time** a message comes in, or **only when the conversation window is in the background**.
- **Repeat sound every N seconds** until you open the chat.
- **Message tune** — pick one of six sounds (Classic Bell, Double Chime, Ding Dong, Marimba, Soft Notify,
  Digital Alert) and click **▶ Play** to listen.

### Network
Normally you do **not** need to change anything here. These options are mainly for your IT administrator.
- **Broadcasts** — addresses the program uses to find other computers. **Add...**, **Delete**, **Export...**.
  Keep **Include system-calculated broadcasts** ticked unless told otherwise.
- **Network tagging** — enter a short tag (for example your department name). Only computers using the **same tag**
  see each other. If you cannot see anybody, check that your tag is the same as theirs, or **Disabled**.
- **Load network settings from file** — use a settings file given by your administrator.

### File Transfer
- **Start downloading automatically** or **Ask for permission first**.
- **Show previews of incoming images.**
- **Incoming Files Location:** system location (Documents\NEXO LAN Messenger) or a custom folder.
  Choose a **new subfolder for each transfer** or **one folder for everything**, optionally one subfolder per sender.
  **If file already exists:** rename, overwrite or skip. An example line at the bottom of the tab shows exactly where
  a file would be saved. Click the ⓘ icon for help.

Some options on the settings screen (for example the screen-saver option, taskbar button option, broadcast-message
and audio/video-call sounds, and "Listening port") are saved but do not do anything yet in this version.

---

## 13. Status, the tray icon and closing the program

- **Closing the window with the X button does not quit the program.** It hides to the **system tray**
  (near the clock) so you keep receiving messages.
- **Right-click the tray icon** for:
  - **Restore** — show the window
  - **Start Conversation** — pick a person who is online
  - **Available / Busy / Away** — set your status. *Available* is automatic; *Busy* and *Away* stay until you change them
  - **Exit** — really close the program
- Your status becomes **Away** automatically if you do not use the computer for **10 minutes**, or if the window stays
  minimised for the number of minutes set in Settings. It returns to Online when you use the computer again.
- When you close the program, colleagues see you as **Offline** within a few seconds.
- **Logout** (⇥) closes your session and shows the login screen so another person can log in.

---

## 14. Troubleshooting

| Problem | What to try |
|---|---|
| I cannot see my colleagues | Is the program running on their computer? Are both on the same network? Allow the program in the Windows Firewall (private networks). Check Settings → Network: the **Network tag** must be the same (or disabled) on both. Wait about 10 seconds |
| A colleague is listed but my message is not sent | They may have just gone offline or are blocked by a firewall. Try again; ask them to check the firewall |
| "Database Error" when logging in | You have not created an account on this computer yet. Click **Create one** |
| I forgot my password | There is no reset option. Ask your IT administrator for help |
| Someone sent me a message while I was away, but I did not see it | Open the chat — saved messages are always shown. Unread counts appear next to the name |
| A group message did not reach someone | They were offline when it was sent. Group messages are not delivered later |
| A file was not received | The sender and receiver must both be online. Check whether the receiver clicked **Decline**, or has the *Skip* rule for existing files |
| Shared file shows "Unavailable" | Nobody who has the file is online. It will become available when one of them comes back |
| Cannot find a received file | Click **📥 Received Files**, or click **Show folder** under the file message in the chat |
| No sound | Settings → Sound Events → make sure **Play sounds on** is ticked |
| Window disappeared | It is in the system tray (near the clock, you may need to click the ^ arrow); right-click the icon → **Restore** |
| Two people have the same name | Messages are delivered by name, so two people with exactly the same first and last name will be confused. Use a different spelling or middle initial when registering |

---

## 15. Good to know

- **Privacy:** messages and files travel directly between computers on your network. They are **not encrypted**.
  Use the program only on a network you trust. Do not use it for passwords or highly confidential material.
- **Your data stays on your computer.** Your chat history, account and settings are saved in files next to the program.
  If you delete those files, you lose them. To move to a new computer, copy the whole program folder.
- Several accounts can be created on one computer; each person has their own settings but the chat database is in the same file.

## 16. Support

Technical support: **rndpakmet@gmail.com** (also shown in the **ⓘ About** window).
