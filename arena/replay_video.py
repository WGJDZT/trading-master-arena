"""将存档分钟权益绘成 9:16 或 16:9 无声竞速视频。只由独立归档进程加载。"""
from __future__ import annotations

import math
import os
import subprocess
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

W, H = 1080, 1920
LEFT, RIGHT, TOP, BOTTOM = 162, 994, 360, 809
MINT, TEXT, SOFT = "#70f1cb", "#f2f6ff", "#a2b2cd"
UP, DOWN = "#ff8391", "#59dfb2"
COLORS = ("#ff747e", "#5be4b6", "#fbad52", "#b28dff", "#35cbd8", "#ff8fd7",
          "#839dff", "#b9e472", "#59baff", "#ed906e", "#f8db62", "#e1e8f6")


@lru_cache(maxsize=32)
def font(size, style):
    name = {"cn": "msyh.ttc", "bold": "msyhbd.ttc", "num": "consola.ttf",
            "heavy": "consolab.ttf", "title": "arialbd.ttf"}[style]
    return ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / name), size)


def label(draw, x, y, text, size, color=TEXT, style="cn", anchor="lm"):
    draw.text((x, y), str(text), font=font(size, style), fill=color, anchor=anchor)


def hm(m):
    return f"{m//60:02}:{m%60:02}"


def cash(v):
    return f"{v/100:+,.2f}" if v else "0.00"


def x_at(m):
    return round(LEFT + (m-540) * (RIGHT-LEFT) / 360)


class Replay:
    def __init__(self, data, wide=False):
        self.series = data["series"]
        self.wide = wide
        self.prior = data.get("prior", {})
        self.end = data["end"]
        self.day = data["day"]
        self.colors = [COLORS[i % len(COLORS)] for i in range(len(self.series))]
        values = [v for s in self.series for v in s["points"].values() if v is not None]
        # 以万元显示，轴范围向外取整且始终包含初始 30 万参考线。
        low, high = min(min(values), 30000000), max(max(values), 30000000)
        step = max(50000, math.ceil((high-low)/4/50000)*50000)
        self.lo = (low // step) * step
        if self.lo == low:
            self.lo -= step
        self.hi = self.lo + step*5
        if self.hi <= high:
            self.hi += step
        self.step = step
        self.missing = any(any(s["points"].get(m) is None for m in range(540, self.end+1))
                           for s in self.series)
        self.bg = self._background()
        self.chart = self._chart()
        self.scale = max(1, max(abs(v - s["base"]) for s in self.series
                                for v in s["points"].values() if v is not None))

    def y_at(self, v):
        return round(BOTTOM - (v-self.lo)/(self.hi-self.lo)*(BOTTOM-TOP))

    def _background(self):
        img = Image.new("RGB", (W,H), "#080f1d")
        d = ImageDraw.Draw(img)
        for y in range(358):
            t = 1 - y/358
            d.line((0,y,W,y), fill=(8+int(5*t),15+int(22*t),29+int(25*t)))
        for i, h in enumerate((16, 29, 44)):
            d.rounded_rectangle((60+i*15,108-h,69+i*15,108), 4, fill=MINT)
        label(d, 122, 85, "股市基咪斗", 34, TEXT, "bold")
        label(d, 330, 87, "策略竞技场", 27, SOFT)
        label(d, 1008, 87, self.day.replace("-", " / "), 33, TEXT, "heavy", "rm")
        label(d, 57, 181, "资金竞速", 66, TEXT, "bold")
        final = self.end == 900
        label(d, 365, 193, "收盘回放" if final else "盘中回放", 29, MINT, "bold")
        label(d, 60, 259, f"{len(self.series)} 个模拟账户   /   账户权益（万元）", 27, SOFT)
        label(d, 1005, 259, "北京时间", 25, SOFT, anchor="rm")
        d.rounded_rectangle((41,308,1039,906),radius=30,fill="#101c30",outline="#253750",width=2)
        for a,b in [(540,570),(690,780)]:
            d.rectangle((x_at(a),TOP,x_at(b),BOTTOM), fill="#1b2a40")
        label(d,x_at(735),331,"午休",21,SOFT,anchor="mm")
        for v in range(self.lo, self.hi+1, self.step):
            y = self.y_at(v)
            d.line((LEFT,y,RIGHT,y), fill="#30445f",width=1)
            label(d, 146, y, f"{v/1000000:.2f}", 25, SOFT, "num","rm")
        for m in range(540,901,60):
            x = x_at(m)
            d.line((x,TOP,x,BOTTOM),fill="#243750")
            label(d,x,852,hm(m),24,SOFT,"num","mm")
        for x in range(LEFT, RIGHT-4, 17):
            d.line((x,self.y_at(30000000),x+7,self.y_at(30000000)),fill="#728098",width=2)
        label(d,59,974,"当日盈亏排名",36,TEXT,"bold")
        label(d,362,1038,"较昨" if self.prior else "较前分",23,SOFT,anchor="mm")
        label(d,818,975,"单位  元",24,SOFT,anchor="lm")
        for x,txt,anc in [(63,"排名","lm"),(170,"策略","lm"),(647,"账户权益","rm"),(972,"当日盈亏","rm")]:
            label(d,x,1038,txt,25,SOFT,anchor=anc)
        d.line((57,1069,1000,1069),fill="#2b3f56",width=2)
        for i in range(len(self.series)):
            y = self.row_y(i)
            d.line((60,y+28,1000,y+28), fill="#17283c")
        note = "缺失分钟留空" if self.missing else "每分钟一个采样点"
        label(d,60,1810,"09:00 – " + hm(self.end) + "   /   " + note,25,SOFT)
        label(d,60,1857,"模拟交易记录，仅供策略研究，不构成投资建议。",24,"#8093af")
        return img

    def row_y(self, i):
        return 1101 + int(i*637 / max(11,len(self.series)-1))

    def _chart(self):
        # 一次绘制所有真实线段。断点不插值；按时间裁切显示。
        rect = (LEFT-6, TOP-6, RIGHT+7, BOTTOM+7)
        img = self.bg.crop(rect)
        size = img.size
        img = img.resize((size[0]*2, size[1]*2))
        draw = ImageDraw.Draw(img)
        for i,s in enumerate(self.series):
            segment = []
            for m in range(540,self.end+2):
                v = s["points"].get(m)
                if v is not None and m <= self.end:
                    segment.append(((x_at(m)-rect[0])*2,(self.y_at(v)-rect[1])*2))
                else:
                    if len(segment) > 1:
                        draw.line(segment, width=7, fill=self.colors[i], joint="curve")
                    segment = []
        return img.resize(size,Image.Resampling.LANCZOS)

    def frame(self, m):
        img = self.bg.copy()
        x = x_at(m)
        img.paste(self.chart.crop((0,0,x-LEFT+7,self.chart.height)),(LEFT-6,TOP-6))
        d = ImageDraw.Draw(img)
        label(d,1009,184,hm(m),76,MINT,"heavy","rm")
        d.line((x,TOP-8,x,BOTTOM+8), fill="#8aa5ba",width=2)
        rows = []
        for i,s in enumerate(self.series):
            v = s["points"].get(m)
            delta = v - s["base"] if v is not None else None
            rows.append((i, v, delta))
            if v is not None:
                y = self.y_at(v)
                d.ellipse((x-6,y-6,x+6,y+6),fill=self.colors[i],outline="#101c30",width=1)
        rows.sort(key=lambda t: (t[2] is not None,t[2] or 0),reverse=True)
        previous = self.prior
        if not previous:
            from .replay_race import rank as ranks
            previous = {r["id"]: r["rank"] for r in ranks({"series": self.series}, m - 1)}
        rank = 0
        full = all(row[1] is not None for row in rows)
        for j,(i,v,delta) in enumerate(rows):
            if not j or rows[j-1][2] != delta:
                rank = j+1
            y = self.row_y(j)
            leading = full and rank == 1 and (len(rows) == 1 or rows[1][2] != delta)
            if leading:
                d.rounded_rectangle((49,y-27,1014,y+27),12,fill="#10332f")
            label(d,89,y,f"{rank:02}" if v is not None else "—",28,MINT if leading else SOFT,"heavy","mm")
            d.rounded_rectangle((141,y-14,150,y+14),4,fill=self.colors[i])
            label(d,170,y,self.series[i]["name"],30,TEXT,"bold")
            before = previous.get(self.series[i]["id"])
            shift = before - rank if before and full and len(previous) == len(rows) else None
            move = f"{shift:+d}" if shift else ("0" if shift == 0 else "—")
            label(d,362,y,move,26,SOFT if not shift else (UP if shift > 0 else DOWN),"heavy","mm")
            label(d,647,y,f"{v/100:,.2f}" if v is not None else "—",33,TEXT,"num","rm")
            color = SOFT if not delta else (UP if delta>0 else DOWN)
            label(d,972,y,cash(delta) if delta is not None else "—",34,color,"heavy","rm")
            if delta:
                width = max(2, round(abs(delta) / self.scale * 265))
                d.rounded_rectangle((972-width,y+22,972,y+25),2,fill=color)
        if self.wide:
            return self._landscape(img, rows, full, m)
        return img

    def _landscape(self, portrait, rows, full, m):
        img = Image.new("RGB", (1920,1080), "#080f1d")
        img.paste(portrait.crop((0,0,1080,922)), (0,0))
        # 分区重排，保留左侧曲线的原始清晰度。榜单在右侧独立缩放。
        board = portrait.crop((35,926,1035,1786))
        img.paste(board.resize((800,688),Image.Resampling.LANCZOS), (1080,170))
        d = ImageDraw.Draw(img)
        label(d,1092,83,"按日盈亏排序",27,SOFT)
        label(d,1850,83,"人民币  /  元",25,SOFT,anchor="rm")
        d.line((1070,55,1070,923), fill="#27394e",width=2)
        winner = "本分钟采样不全" if not full else "并列领先"
        if full and (len(rows) == 1 or rows[0][2] != rows[1][2]):
            first = rows[0]
            title = "今日冠军" if m == 900 else "当前领先"
            winner = f"{title}   {self.series[first[0]]['name']}   {cash(first[2])} 元"
        label(d,1094,903,winner,31,MINT,"bold")
        d.line((60,950,1850,950), fill="#27394e",width=2)
        note = "缺失分钟留空" if self.missing else "每分钟实测"
        label(d,60,1003,f"09:00 – {hm(self.end)}   /   {note}",26,SOFT)
        label(d,1850,1003,"模拟交易记录，仅供策略研究，不构成投资建议。",25,SOFT,anchor="rm")
        return img


def encode(data, path, wide=False):
    video = Replay(data, wide)
    rate = max(5, round((data["end"]-540) / 30))
    args = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-loglevel","error","-y",
            "-f","rawvideo","-pix_fmt","rgb24","-s","1920x1080" if wide else "1080x1920","-r",str(rate),
            "-i","pipe:0","-an","-filter_threads","1","-vf",
            "fps=24,tpad=start_mode=clone:start_duration=1:stop_mode=clone:stop_duration=4,format=yuv420p",
            "-vcodec","libx264","-crf","18","-preset","veryfast","-threads","1",
            "-movflags","+faststart",str(path)]
    flags = getattr(subprocess,"CREATE_NO_WINDOW",0) | getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)
    with subprocess.Popen(args, stdin=subprocess.PIPE, creationflags=flags) as proc:
        with proc.stdin:
            for m in range(540, data["end"]+1):
                proc.stdin.write(video.frame(m).tobytes())
        if proc.wait(timeout=180):
            raise RuntimeError("曲线视频编码失败")
