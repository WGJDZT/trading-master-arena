"""Windows 桌面盯盘。策略信号只读本机，当前股票的行情在独立线程刷新。"""
from __future__ import annotations

from http.client import HTTPConnection
import json
import logging
import os
from queue import Queue, Empty
import threading
import time
import tkinter as tk
from tkinter.font import Font
from typing import NamedTuple
from urllib.parse import urlencode

from . import clock
from .watch_line import lines
from .watch_quote import FocusFeed
from .config import HOST, PORT, DATA, DEFAULT_AGENTS
from .watch_launch import LOCK_FILE, SETTINGS, WAKE, read_json, write_json

TEXT_FACE, CODE_FACE, PRICE_FACE = "Microsoft YaHei", "Segoe UI", "Segoe UI Semibold"
WIDTH, HEIGHT = 312, 60
OPACITIES = (0, 45, 60, 75, 90, 100)


class Palette(NamedTuple):
    bg: str
    ink: str
    sub: str
    muted: str
    accent: str
    up: str
    down: str
    notice: str
    divider: str


DARK = Palette("#09131f", "#ffffff", "#e0ecf9", "#b3c4db", "#75edff",
               "#ff8792", "#58f2b6", "#ffd080", "#65859b")
LIGHT = Palette("#f3f3f3", "#191919", "#252b33", "#454e5c", "#005e88",
                "#b7192c", "#00683d", "#864500", "#8996a4")


def light_taskbar():
    """任务栏跟随 Windows 系统主题，可能和应用主题不同。"""
    if os.name != "nt":
        return False
    import winreg
    try:
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


def clip_position(x, y, width, height, bounds):
    """只限制在显示器可见区域内，坐标可以为负。"""
    l, t, r, b = bounds
    return max(l, min(x, r-width)), max(t, min(y, b-height))


def monitor_areas(x, y, root):
    if os.name == "nt":
        import ctypes as ct
        from ctypes import wintypes as wt

        class MonitorInfo(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("screen", wt.RECT),
                        ("work", wt.RECT), ("flags", wt.DWORD)]

        api = ct.windll.user32
        api.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
        api.MonitorFromPoint.restype = wt.HANDLE
        api.GetMonitorInfoW.argtypes = [wt.HANDLE, ct.POINTER(MonitorInfo)]
        info = MonitorInfo()
        info.size = ct.sizeof(info)
        if api.GetMonitorInfoW(api.MonitorFromPoint(wt.POINT(x, y), 2), ct.byref(info)):
            return tuple((a.left, a.top, a.right, a.bottom) for a in (info.screen, info.work))
    screen = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    return screen, screen


def strip_layout(x, y, scale, screen, work, docked, drop_y=None):
    """屏幕和工作区均为物理像素。任务栏按鼠标松手位置识别，恢复时重新量高度。"""
    band = screen[3] - work[3]
    if drop_y is not None:
        docked = work[3] <= drop_y < screen[3]
    docked = docked and band >= 30
    if docked:
        scale = min(scale, band / 46)
        height = min(round(HEIGHT * scale), band)
        y = work[3] + (band-height)//2
    else:
        height = round(HEIGHT * scale)
    x, y = clip_position(x, y, round(WIDTH*scale), height, screen)
    return x, y, height, scale, docked


def price(ticks):
    if not ticks:
        return "—"
    return f"{ticks / 1000:.3f}" if ticks % 10 else f"{ticks / 1000:.2f}"


def eta(at, now):
    left = int(at - now)
    if left <= 0:
        return "等待复核"
    if left < 60:
        return f"约 {left} 秒后"
    return f"约 {(left + 59)//60} 分钟后"


def alerts(data, watched, threshold, now):
    """只在有可用行情时提醒。预算不足的候选没有交易倒计时。"""
    if data["mode"] not in ("live", "preview"):
        return {}
    items = {}
    if watched and watched["fresh"] and threshold and abs(watched["pct"]) >= threshold:
        sign = "涨" if watched["pct"] > 0 else "跌"
        items[("pct", watched["code"], sign, threshold)] = f"{watched['name']} {sign}幅达到 {threshold}%"
    entry = data.get("entry")
    if entry and entry["stage"] in ("买入预选", "买入待核", "仅候选"):
        q = entry["quote"]
        phase = entry["stage"]
        if phase == "买入预选" and 0 < entry["at"] - now <= 60:
            phase = "开仓窗口将至"
        items[("pick", q["code"], phase)] = f"{phase} · {q['name']} {q['pct']:+.2f}%"
    for row in data.get("exits", []):
        if row["priority"] == 100 or 0 < row["at"] - now <= 60:
            msg = "条件触发" if row["priority"] == 100 else "即将复核"
            items[("exit", row["code"], row["side"], msg)] = f"{row['quote']['name']} · {row['side']}{msg}"
    for row in data.get("fills", []):
        if 0 <= now - row["ts"] < 20:
            items[("fill", row["code"], row["side"], row["ts"])] = (
                f"已{row['side']} · {row['name'] or row['code']}  {price(row['price'])}")
    return items


def load_board(key, pin):
    conn = HTTPConnection(HOST, PORT, timeout=4)
    try:
        conn.request("GET", "/api/watch?" + urlencode(dict(agent=key, pin=pin)))
        response = conn.getresponse()
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        data = json.loads(response.read(200000))
        if data.get("agent") != key or not data.get("agents"):
            raise ValueError("wrong agent")
        return data
    finally:
        conn.close()


class Window:
    def __init__(self, root, agent=""):
        self.root = root
        root.title("股市基咪斗 · 桌面盯盘")
        root.withdraw()
        root.overrideredirect(True)
        self.colors = DARK
        root.configure(bg=self.colors.bg)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.base_scale = self.scale = min(2.0, max(1.0, root.winfo_fpixels("1i") / 96))
        self.height = self.px(HEIGHT)
        self.cv = tk.Canvas(root, bd=0, bg=self.colors.bg, highlightthickness=0, cursor="fleur")
        self.cv.pack(fill="both", expand=True)
        self.fonts = {}
        self.agents = {s.id: s.name for s in DEFAULT_AGENTS if s.enabled}
        settings = read_json(SETTINGS)
        self.agent = agent or settings.get("agent")
        if not isinstance(self.agent, str) or self.agent not in self.agents:
            self.agent = next(iter(self.agents))
        self.top = settings.get("top", True) is not False
        self.docked = settings.get("docked") is True
        self.beep = settings.get("beep") is True
        self.opacity = settings.get("opacity")
        if type(self.opacity) is not int or self.opacity not in OPACITIES:
            self.opacity = 75
        self.threshold = settings.get("threshold", 0)
        if type(self.threshold) is not int or not 0 <= self.threshold <= 30:
            self.threshold = 0
        self.pin = ""
        self.drag = self.data = self.last_render = None
        self.notice, self.until, self.back_at = "", 0, 0
        self.sent, self.current, self.index = {}, set(), 0
        self.next_fetch = self.last_beep = 0
        self.pending = self.hovered = False
        self.status = "正在连接…"
        self.queue = Queue()
        self.feed = FocusFeed()
        self.issued = self.gen = 0
        self.wake = WAKE.stat().st_mtime_ns if WAKE.is_file() else 0
        default_x = root.winfo_screenwidth() - self.px(WIDTH) - 30
        self.x = settings.get("x", default_x)
        self.y = settings.get("y", 86)
        if type(self.x) is not int or type(self.y) is not int:
            self.x, self.y = default_x, 86
        self.position()
        root.attributes("-topmost", self.top)
        self.transparency()
        self.cv.bind("<ButtonPress-1>", self.click)
        self.cv.bind("<B1-Motion>", self.move)
        self.cv.bind("<ButtonRelease-1>", self.release)
        self.cv.bind("<Button-3>", self.menu)
        self.cv.bind("<MouseWheel>", self.wheel)
        self.cv.bind("<Enter>", lambda _: self.hover(True))
        self.cv.bind("<Leave>", lambda _: self.hover(False))
        root.bind("<Escape>", lambda _: self.home())
        root.bind("<Alt-F4>", lambda _: self.close())
        self.draw()
        root.deiconify()
        self.save()
        root.after(10, self.loop)

    def px(self, value):
        return round(value * self.scale)

    def position(self, snap=True, drop=None):
        if snap:
            cx, cy = drop or (self.x+self.px(WIDTH)//2, self.y+self.height//2)
            screen, work = monitor_areas(cx, cy, self.root)
            self.x, self.y, self.height, self.scale, self.docked = strip_layout(
                self.x, self.y, self.base_scale, screen, work, self.docked, cy if drop else None)
            self.sync_palette()
        w, h = self.px(WIDTH), self.height
        # Tk 的 +-N 从虚拟桌面原点向左/上偏移，-N 则从屏幕右/下贴边。
        self.root.geometry(f"{w}x{h}+{self.x}+{self.y}")

    def toggle_dock(self):
        _, work = monitor_areas(self.x+self.px(WIDTH)//2, self.y+self.height//2, self.root)
        self.docked = not self.docked
        if not self.docked:
            self.y = work[3] - round(HEIGHT*self.base_scale)
        self.position()
        self.draw()
        self.save()
        self.root.lift()

    def save(self):
        try:
            write_json(SETTINGS, dict(agent=self.agent, top=self.top, opacity=self.opacity, docked=self.docked,
                                      beep=self.beep, threshold=self.threshold, x=self.x, y=self.y))
        except OSError:
            self.notify("无法保存设置")

    def close(self):
        self.feed.close()
        self.save()
        self.root.destroy()

    def reset(self, key):
        self.gen += 1
        self.agent, self.pin, self.index = key, "", 0
        self.current, self.sent = set(), {}
        self.until = self.next_fetch = self.back_at = 0
        self.data, self.status = None, "正在更新…"
        self.follow()
        self.save()
        self.draw()

    def notify(self, message):
        self.notice, self.until = message, time.monotonic() + 6
        self.index = self.back_at = 0

    def sync_palette(self):
        # 透明色也随主题切换，避免抗锯齿的字边在浅色任务栏上留下黑圈。
        colors = LIGHT if self.docked and not self.opacity and light_taskbar() else DARK
        if colors != self.colors:
            self.colors = colors
            self.root.configure(bg=colors.bg)
            self.cv.configure(bg=colors.bg)
            self.transparency()

    def transparency(self):
        # 全透明时以色键抠掉背景。移到文字上临时显出底色，便于拖动。
        if os.name == "nt":
            self.root.attributes("-transparentcolor", self.colors.bg if not self.opacity and not self.hovered else "")
        self.root.attributes("-alpha", .95 if self.hovered else (self.opacity or 100)/100)

    def hover(self, active):
        if not self.drag:
            self.hovered = active
            self.transparency()
            self.draw()

    def change(self, attr, value):
        setattr(self, attr, value)
        if attr == "top":
            self.root.attributes("-topmost", self.top)
        if attr == "opacity":
            self.sync_palette()
            self.transparency()
        self.save()
        self.draw()

    def menu(self, e):
        self.drag = None
        opt = dict(tearoff=False, font=(TEXT_FACE, -self.px(14)),
                   background=self.colors.bg, foreground=self.colors.ink, activebackground="#174459",
                   activeforeground=DARK.ink, borderwidth=0)
        menu = tk.Menu(self.root, **opt)
        def choices(label, options, selected, select):
            sub = tk.Menu(menu, **opt)
            for value, title in options:
                sub.add_command(label=("✓  " if selected == value else "     ") + title,
                                command=lambda v=value: select(v))
            menu.add_cascade(label=label, menu=sub)

        choices("绑定个体", self.agents.items(), self.agent, self.reset)
        q = self.watched()
        menu.add_command(label="跟随首选" if self.pin else "锁定当前股票",
                         state="normal" if self.pin or q else "disabled", command=self.lock)
        menu.add_command(label="下一条信息", accelerator="滚轮", command=lambda: self.advance(1))
        menu.add_separator()
        screen, work = monitor_areas(self.x+self.px(WIDTH)//2, self.y+self.height//2, self.root)
        if self.docked or screen[3]-work[3] >= 30:
            menu.add_command(label="移回桌面" if self.docked else "贴到底部任务栏", command=self.toggle_dock)
        choices("背景与透明度", [(n, f"不透明度 {n}%" if n else "全透明背景") for n in OPACITIES],
                self.opacity, lambda v: self.change("opacity", v))
        for name, key in (("窗口置顶", "top"), ("声音提醒", "beep")):
            menu.add_command(label=("✓  " if getattr(self, key) else "     ")+name,
                             command=lambda k=key: self.change(k, not getattr(self, k)))
        choices("涨跌幅提醒", [(n, f"±{n}%" if n else "关闭") for n in range(31)],
                self.threshold, lambda v: self.change("threshold", v))
        menu.add_separator()
        menu.add_command(label="关闭浮窗", command=self.close)
        if hasattr(self, "_menu"):
            self._menu.destroy()
        self._menu = menu
        menu.tk_popup(e.x_root, e.y_root)

    def lock(self):
        q = self.watched()
        if self.pin or q:
            self.pin = "" if self.pin else q["code"]
            if self.data:
                self.data["pin"] = q if self.pin else None
            self.index = self.until = self.back_at = 0
            self.gen += 1
            self.next_fetch = 0
            self.follow()
            self.draw()

    def follow(self):
        if self.feed.follow(self.gen, self.data, self.watched(), self.pin) and self.notice:
            self.until = 0

    def display_quote(self, epoch):
        return self.feed.display(self.watched(), epoch)

    def watched(self):
        if not self.data:
            return None
        if self.pin:
            return self.data.get("pin")
        if self.data["entry"]:
            return self.data["entry"]["quote"]
        if self.data["exits"]:
            return self.data["exits"][0]["quote"]
        return None

    def click(self, e):
        if e.x >= self.px(WIDTH-26):
            self.menu(e)
        else:
            self.drag = e.x_root - self.x, e.y_root - self.y

    def move(self, e):
        if self.drag:
            self.x, self.y = e.x_root - self.drag[0], e.y_root - self.drag[1]
            self.position(False)

    def release(self, e):
        if self.drag:
            self.x, self.y = e.x_root-self.drag[0], e.y_root-self.drag[1]
            self.drag = None
            self.position(drop=(e.x_root, e.y_root))
            self.hover(self.x <= e.x_root < self.x+self.px(WIDTH) and self.y <= e.y_root < self.y+self.height)
            if self.docked and self.top:
                self.root.lift()
            self.save()

    def wheel(self, e):
        self.advance(1 if e.delta < 0 else -1)

    def home(self):
        self.index = self.back_at = self.until = 0
        self.draw()

    def advance(self, delta):
        epoch = int(time.time())
        n = len(lines(self.data, self.display_quote(epoch), epoch))
        self.index = (self.index+delta) % n
        self.until = 0
        self.back_at = time.monotonic()+8
        self.draw()

    def fetch(self, gen, key, pin):
        try:
            data = load_board(key, pin)
        except Exception:
            data = None
        self.queue.put((gen, data))

    def receive(self, data, now):
        if data and data["mode"] in ("live", "preview") and abs(time.time()-data["now"]) > 10:
            data = None
        self.data = data
        self.follow()
        self.issued += 1
        if data is None:
            self.until = 0
            self.status = "连接中断 · 自动重连中"
            self.next_fetch = now + 4
            return
        self.agents = {a["id"]: a["name"] for a in data["agents"]}
        active = data["mode"] in ("live", "preview")
        if data["mode"] == "standby":
            # 挂在任务栏也不轮询行情，距早盘不足一分钟时对齐到唤醒点。
            self.next_fetch = now + max(1, min(60, data["next_start"] - time.time()))
        else:
            self.next_fetch = now + (2 if active else 4 if data["mode"] != "history" else 12)
        if not active:
            self.until = 0
        self.check_alerts(now)

    def check_alerts(self, now):
        epoch = int(time.time())
        signals = alerts(self.data, self.display_quote(epoch), self.threshold, epoch)
        fresh = [k for k in signals if k not in self.current and now - self.sent.get(k, -999) > 60]
        self.current = set(signals)
        self.sent = {k: ts for k, ts in self.sent.items() if now - ts < 60}
        if fresh:
            self.sent.update({k: now for k in fresh})
            self.notify(signals[fresh[-1]] if fresh[-1][0] == "pct" else "")
            if self.beep and now - self.last_beep > 8:
                self.last_beep = now
                self.root.bell()

    def loop(self):
        now = time.monotonic()
        try:
            if self.data and self.data["mode"] in ("live", "preview") and abs(time.time()-self.data["now"]) > 10:
                self.receive(None, now)
                self.next_fetch = 0
            try:
                changed = WAKE.stat().st_mtime_ns
            except OSError:
                changed = 0
            if changed and changed != self.wake:
                self.wake = changed
                requested = read_json(WAKE).get("agent")
                if isinstance(requested, str) and requested in self.agents:
                    self.reset(requested)
                self.root.deiconify()
                self.root.lift()
                self.position()
                self.draw()
            try:
                token, payload = self.queue.get_nowait()
                self.pending = False
                if token == self.gen:
                    self.receive(payload, now)
                    self.sync_palette()
            except Empty:
                pass
            if not self.pending and now >= self.next_fetch:
                self.pending = True
                threading.Thread(target=self.fetch, args=(self.gen, self.agent, self.pin), daemon=True).start()
            if self.feed.key and self.feed.poll(now, clock.clock()):
                self.issued += 1
                self.check_alerts(now)
            tick = int(time.time()) if self.data and self.data["mode"] in ("preview", "live") else 0
            if self.back_at and now >= self.back_at:
                self.index = self.back_at = 0
                self.last_render = None
            render_key = (self.issued, tick, now < self.until)
            if self.last_render != render_key:
                self.last_render = render_key
                self.draw()
        except Exception:
            logging.exception("watch window refresh")
        sleeping = self.data and self.data["mode"] == "standby"
        self.root.after(3000 if sleeping and not self.pending else 450, self.loop)

    def font(self, size, family=TEXT_FACE):
        key = self.scale, size, family
        if key not in self.fonts:
            self.fonts[key] = Font(root=self.root, family=family, size=-self.px(size))
        return self.fonts[key]

    def text(self, x, y, value, size, color, width, family=TEXT_FACE, anchor="w"):
        font = self.font(size, family)
        s = str(value)
        limit = self.px(width)
        while font.measure(s) > limit and size > 12:
            size -= 1
            font = self.font(size, family)
        if font.measure(s) > limit:
            while s and font.measure(s+"…") > limit:
                s = s[:-1]
            s += "…"
        opts = dict(text=s, font=font, anchor=anchor)
        if not self.docked and not self.opacity and not self.hovered:
            self.cv.create_text(self.px(x), self.px(y)+1, fill="#121826", **opts)
        self.cv.create_text(self.px(x), self.px(y), fill=color, **opts)

    def draw(self):
        self.cv.delete("all")
        colors = self.colors
        height = self.height / self.scale
        first, second = (round(height*.27), round(height*.735)) if self.docked else (18, 43)
        d = self.data
        now = int(time.time())
        q = self.display_quote(now)
        latest = bool(d and d["mode"] in ("live", "preview") and q and q["fresh"])
        emphasis = time.monotonic() < self.until
        label = self.agents.get(self.agent, self.agent)
        if q:
            change = q["pct"]
            tint = colors.up if change > 0 else colors.down if change < 0 else colors.ink
            if not latest and d["mode"] != "history":
                tint = colors.muted
            name = q["name"] or q["code"]
            if len(name) <= 5:
                self.text(11, first, name, 16, colors.ink, 86)
                offset = min(100, 19 + self.font(16).measure(name)/self.scale)
                self.text(offset, first+1, q["code"], 13, colors.muted, 148-offset, CODE_FACE)
            else:
                self.text(11, first, name, 16, colors.ink, 137)
            self.text(211, first, price(q["last"]), 17 if self.docked else 18, tint, 61, PRICE_FACE, "e")
            self.text(284, first, f"{change:+.2f}%", 17, tint, 68, PRICE_FACE, "e")
        else:
            title = f"{self.pin}  等待报价" if self.pin else "暂无首选" if d else "桌面盯盘"
            if d and d["mode"] == "standby":
                title = "桌面盯盘"
            self.text(11, first, title, 16, colors.ink, 190)
            self.text(284, first, d["phase"] if d else "连接中", 13, colors.sub, 82, anchor="e")
        for cx in (293, 298, 303):
            self.cv.create_oval(self.px(cx-1.5), self.px(first-1), self.px(cx+1.5), self.px(first+2),
                                fill=colors.ink if self.hovered else colors.muted, outline="")
        if self.pin:
            label = "锁定"
        self.text(11, second, label, 14, colors.accent, 68)
        offset = min(85, 24 + self.font(14).measure(label)/self.scale)
        self.cv.create_line(self.px(offset-6), self.px(second-6), self.px(offset-6), self.px(second+6),
                            fill=colors.divider)
        notes = lines(d, q, now) if d else [self.status]
        if self.index >= len(notes):
            self.index = 0
        msg = self.notice if emphasis and self.notice else notes[self.index]
        self.text(offset, second, msg, 14, colors.notice if emphasis else colors.sub, WIDTH-offset-8)


def main(agent=""):
    import ctypes
    import msvcrt
    DATA.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            write_json(WAKE, dict(agent=agent, ts=time.time_ns()))
            return
        ctypes.windll.user32.SetProcessDPIAware()
        root = tk.Tk()
        Window(root, agent)
        root.mainloop()
