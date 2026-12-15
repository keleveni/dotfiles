#!/usr/bin/env python3
"""Claude Code の session を neo-tree 風に一覧する WezTerm のサイドバー。

一覧は `claude agents --json --all` から取る。選んだ session を開く・新しい session を
作るといった WezTerm 側の操作は、OSC 1337 SetUserVar（claude_sidebar_action）で
WezTerm に依頼し、workspace.lua の user-var-changed ハンドラが実行する。

既定では引数で受け取った workspace（owner/repo）の session だけを表示し、t で全体表示と
切り替える。workspace がリポジトリに対応しない（default など）ときは常に全体を表示する。

キー: j/k 移動  Enter/l 開く・展開  h 折り畳み  a 新規 session  t 全体/絞込  r 更新  q 閉じる
"""

import base64
import json
import os
import re
import select
import subprocess
import sys
import termios
import threading
import time
import tty
import unicodedata

PROJECTS_ROOT = os.path.join(os.environ.get("HOME", ""), "ghq")
REFRESH_SEC = 5

# 色
YELLOW = "\x1b[33m"
DIM = "\x1b[2m"
BOLD = "\x1b[1m"
REVERSE = "\x1b[7m"
RESET = "\x1b[0m"


def place(cwd):
    """cwd から (グループ名=workspace 名, 表示名, 開くときのディレクトリ) を返す。"""
    base = re.sub(r"/\.claude/worktrees/.*$", "", cwd)
    prefix = PROJECTS_ROOT + "/"
    if base.startswith(prefix):
        parts = base[len(prefix):].split("/")
        if len(parts) >= 3:
            root = prefix + "/".join(parts[:3])
            return parts[1] + "/" + parts[2], parts[2], root
    tail = "/".join(base.rstrip("/").split("/")[-2:])
    return tail, os.path.basename(base.rstrip("/")) or base, base


def workspace_scope(workspace):
    """workspace 名（owner/repo）が ghq のリポジトリなら (グループ名, 表示名, ルート) を返す。"""
    if not workspace or workspace.count("/") != 1:
        return None
    try:
        hosts = os.listdir(PROJECTS_ROOT)
    except OSError:
        return None
    for host in hosts:
        root = os.path.join(PROJECTS_ROOT, host, workspace)
        if os.path.isdir(root):
            return workspace, workspace.split("/")[1], root
    return None


def needs_input(s):
    if s.get("kind") == "interactive":
        return s.get("status") == "waiting"
    return s.get("state") == "blocked"


def priority(s):
    if needs_input(s):
        return 0
    if s.get("status") == "busy" or s.get("state") == "working":
        return 1
    return 2


def char_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def fit(text, width):
    """表示幅 width に収まるよう切り詰め、足りない分は空白で埋める。"""
    out, used = [], 0
    for ch in text:
        w = char_width(ch)
        if used + w > width:
            if out and used + 1 > width:
                out.pop()
            out.append("…")
            used = sum(char_width(c) for c in out)
            break
        out.append(ch)
        used += w
    return "".join(out) + " " * max(0, width - used)


def send_action(payload):
    payload["nonce"] = time.time()  # 同じ値でも変更イベントが発火するように
    value = base64.b64encode(json.dumps(payload).encode()).decode()
    sys.stdout.write(f"\x1b]1337;SetUserVar=claude_sidebar_action={value}\x07")
    sys.stdout.flush()


class Sidebar:
    def __init__(self):
        self.sessions = []
        self.error = None
        self.version = 0
        self.lock = threading.Lock()
        self.refresh_now = threading.Event()
        self.collapsed = set()
        self.cursor_key = None
        self.cursor = 0
        self.pending = []
        self.home_group = place(os.getcwd())
        self.scope = workspace_scope(sys.argv[1] if len(sys.argv) > 1 else None)
        self.show_all = False
        self.other_alerts = 0  # 絞り込み中に、他のリポジトリで入力待ちの session 数

    # ----- データ -----
    def fetch_loop(self):
        while True:
            try:
                out = subprocess.run(
                    ["claude", "agents", "--json", "--all"],
                    capture_output=True, text=True, timeout=15,
                )
                data = json.loads(out.stdout) if out.returncode == 0 else None
                error = None if isinstance(data, list) else "取得に失敗しました"
            except Exception:  # noqa: BLE001 - 失敗はフッターに出すだけ
                data, error = None, "取得に失敗しました"
            with self.lock:
                if data is not None:
                    self.sessions = data
                self.error = error
                self.version += 1
            self.refresh_now.wait(REFRESH_SEC)
            self.refresh_now.clear()

    def rows(self):
        """表示する行のリスト。各行は dict(type, key, ...)。"""
        groups = {}
        for s in self.sessions:
            name, label, root = place(s.get("cwd") or "")
            g = groups.setdefault(name, {"label": label, "root": root, "items": []})
            g["items"].append(s)
        home_name, home_label, home_root = self.scope or self.home_group
        groups.setdefault(home_name, {"label": home_label, "root": home_root, "items": []})

        if self.scope and not self.show_all:
            order = [home_name]
            self.other_alerts = sum(
                needs_input(s) for n, g in groups.items() if n != home_name for s in g["items"]
            )
        else:
            # 今いるプロジェクトを先頭に、残りは名前順
            order = sorted(groups, key=lambda n: (n != home_name, groups[n]["label"].lower()))
            self.other_alerts = 0
        rows = []
        for name in order:
            g = groups[name]
            items = sorted(g["items"], key=lambda s: (priority(s), -(s.get("startedAt") or 0)))
            rows.append({
                "type": "group", "key": ("g", name), "group": name, "label": g["label"],
                "root": g["root"], "alert": any(needs_input(s) for s in items),
            })
            if name in self.collapsed:
                continue
            for s in items:
                rows.append({
                    "type": "session", "key": ("s", s.get("sessionId") or s.get("pid")),
                    "group": name, "root": g["root"], "session": s,
                })
        return rows

    # ----- 描画 -----
    def draw(self, rows, prompt=None):
        cols, lines = os.get_terminal_size()
        body_h = max(1, lines - 2)

        # カーソルを前回と同じ項目に合わせる
        keys = [r["key"] for r in rows]
        if self.cursor_key in keys:
            self.cursor = keys.index(self.cursor_key)
        self.cursor = max(0, min(self.cursor, len(rows) - 1))
        if rows:
            self.cursor_key = rows[self.cursor]["key"]
        top = max(0, self.cursor - body_h + 1)

        title = " Claude sessions" + (" (全体)" if self.scope and self.show_all else "")
        out = ["\x1b[H", BOLD, fit(title, cols), RESET, "\r\n"]
        for i in range(top, top + body_h):
            line = ""
            if i < len(rows):
                r = rows[i]
                if r["type"] == "group":
                    arrow = "▸" if r["group"] in self.collapsed else "▾"
                    mark = "●" if r["alert"] and r["group"] in self.collapsed else " "
                    text = fit(f" {arrow} {r['label']}", cols - 2)
                    line = (BOLD + text + RESET + YELLOW + mark + RESET + " ")
                    plain = text + mark + " "
                else:
                    s = r["session"]
                    mark = "●" if needs_input(s) else " "
                    name = s.get("name") or s.get("sessionId") or "?"
                    text = fit(f" {name}", cols - 4)
                    line = "  " + YELLOW + mark + RESET + text
                    plain = "  " + mark + text
                if i == self.cursor:
                    line = REVERSE + plain + RESET
            else:
                line = " " * cols
            out.append(line + "\x1b[K\r\n")

        alert = ""
        if prompt is not None:
            footer = prompt
        elif self.error:
            footer = " " + self.error
        else:
            toggle = ("t絞込 " if self.show_all else "t全体 ") if self.scope else ""
            footer = " a新規 " + toggle + "r更新 q閉じる"
            if self.other_alerts:
                alert = f"他●{self.other_alerts} "
        alert_w = sum(char_width(c) for c in alert)
        out.append(DIM + fit(footer, cols - alert_w) + RESET + YELLOW + alert + RESET)
        sys.stdout.write("".join(out))
        sys.stdout.flush()

    # ----- 入力 -----
    SPECIAL_KEYS = {
        "\x1b[A": "up", "\x1bOA": "up",
        "\x1b[B": "down", "\x1bOB": "down",
        "\x1b[C": "right", "\x1bOC": "right",
        "\x1b[D": "left", "\x1bOD": "left",
        "\r": "enter", "\n": "enter", "\x1b": "esc", "\x7f": "bs",
        "\x03": "q",
    }

    def read_key(self, fd, timeout):
        # 貼り付けや速いタイプでは 1 回の read に複数キーが入るので、1 キーずつ取り出す
        if not self.pending:
            r, _, _ = select.select([fd], [], [], timeout)
            if not r:
                return None
            data = os.read(fd, 1024).decode(errors="ignore")
            self.pending = re.findall(r"\x1b[\[O][A-D]|\x1b|.", data, re.S)
        key = self.pending.pop(0)
        return self.SPECIAL_KEYS.get(key, key)

    def prompt_name(self, fd, rows, label):
        name = ""
        while True:
            self.draw(rows, prompt=f" 新規 ({label}) 名前: {name}_")
            key = self.read_key(fd, None)
            if key == "enter":
                return name
            if key == "esc":
                return None
            if key == "bs":
                name = name[:-1]
            elif isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9._-]", key):
                name += key

    def run(self):
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        # WezTerm がこの pane をサイドバーとして見分けるための印
        sys.stdout.write("\x1b]1337;SetUserVar=claude_sidebar=" + base64.b64encode(b"1").decode() + "\x07")
        sys.stdout.write("\x1b[?1049h\x1b[?25l")
        threading.Thread(target=self.fetch_loop, daemon=True).start()
        try:
            tty.setraw(fd)
            drawn_version, drawn_size = -1, None
            while True:
                with self.lock:
                    version = self.version
                    rows = self.rows()
                size = os.get_terminal_size()
                if version != drawn_version or size != drawn_size:
                    self.draw(rows)
                    drawn_version, drawn_size = version, size
                key = self.read_key(fd, 0.3)
                if key is None:
                    continue
                if key in ("q",):
                    return
                if not self.handle(key, fd, rows):
                    continue
                drawn_version = -1  # 再描画
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
            sys.stdout.write("\x1b[?25h\x1b[?1049l")
            sys.stdout.flush()

    def handle(self, key, fd, rows):
        if not rows:
            if key == "r":
                self.refresh_now.set()
            return True
        r = rows[self.cursor]
        if key in ("j", "down"):
            self.cursor = min(self.cursor + 1, len(rows) - 1)
        elif key in ("k", "up"):
            self.cursor = max(self.cursor - 1, 0)
        elif key == "g":
            self.cursor = 0
        elif key == "G":
            self.cursor = len(rows) - 1
        elif key in ("h", "left"):
            if r["type"] == "group":
                self.collapsed.add(r["group"])
            else:  # 親のグループへ戻る
                self.cursor_key = ("g", r["group"])
                return True
        elif key in ("enter", "l", "right", "o", " "):
            if r["type"] == "group":
                if r["group"] in self.collapsed:
                    self.collapsed.discard(r["group"])
                elif key in ("enter", "o", " "):
                    self.collapsed.add(r["group"])
            elif key != " ":
                s = r["session"]
                send_action({
                    "op": "open", "kind": s.get("kind"), "pid": s.get("pid"),
                    "sessionId": s.get("sessionId"), "group": r["group"], "dir": r["root"],
                })
                self.refresh_now.set()
        elif key == "a":
            label = r["label"] if r["type"] == "group" else os.path.basename(r["root"])
            name = self.prompt_name(fd, rows, label)
            if name is not None:
                send_action({"op": "new", "group": r["group"], "dir": r["root"], "name": name})
                self.refresh_now.set()
        elif key == "t" and self.scope:
            self.show_all = not self.show_all
        elif key == "r":
            self.refresh_now.set()
        else:
            return False
        self.cursor_key = rows[self.cursor]["key"]
        return True


if __name__ == "__main__":
    Sidebar().run()
