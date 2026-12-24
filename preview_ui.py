"""股市基咪斗独立 UI 预览。启动时一次性读取本机看板，随后仅从内存提供数据。"""
import csv
import io
import json
import time
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

WEB = Path(__file__).resolve().parent / "web"
ADDRESS = ("127.0.0.1", 8789)
IDLE_SECONDS = 3600


def capture():
    data = {}
    client = build_opener(ProxyHandler({}))

    def get(path):
        with client.open("http://127.0.0.1:8788" + path, timeout=15) as response:
            body = response.read()
            data[path] = (response.headers["Content-Type"], body)
            return body

    o = json.loads(get("/api/overview"))
    stamp = o["system"]["now"]
    data["/api/status"] = data["/api/overview"]
    agents = [a["id"] for a in o["agents"]]
    for agent in agents:
        for tab in ("overview", "rules", "selection", "records"):
            detail = json.loads(get(f"/api/agent/{quote(agent, safe='')}?tab={tab}"))
            if detail["id"] != agent or detail["tab"] != tab:
                raise ValueError("个体快照不匹配")
    # 成交流水一次读取，在内存按个体拆分。预览窗口不会触发正式版核对或导出。
    all_csv = get("/api/export.csv").decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(all_csv)))
    col = rows[0].index("agent_id")
    for agent in agents:
        buf = io.StringIO(newline="")
        csv.writer(buf).writerows([rows[0], *(r for r in rows[1:] if r[col] == agent)])
        data["/api/export.csv?agent=" + quote(agent, safe="")] = (
            "text/csv; charset=utf-8", buf.getvalue().encode("utf-8-sig"))
    for row in json.loads(get("/api/replays")):
        for flag, ext in (("video", "mp4"), ("table", "csv")):
            if row[flag]:
                get(f"/api/replays/{row['day']}.{ext}")
    data["/preview-info"] = ("application/json", json.dumps({
        "preview": True, "captured": stamp, "agents": len(agents),
        "version": o["system"]["version"]}).encode())
    return data, stamp


def add_ui(data, stamp):
    def source(file):
        return (WEB / file).read_text(encoding="utf-8")

    local = datetime.fromtimestamp(stamp, timezone(timedelta(hours=8)))
    html = source("index.html").replace("<title>股市基咪斗 · ARENA CONTROL",
        "<title>股市基咪斗 · 只读预览").replace("<b>股市基咪斗</b>",
        '<b>股市基咪斗 <span class="preview-label">只读预览</span></b>')
    html = html.replace('>LIVE <b', '>快照 <b').replace('id="btnVerify" class="btn">账本核对',
        'id="btnVerify" class="btn" disabled>预览不执行账本核对')
    # 冻结的预览不请求正式版独立分时库。
    html = html.replace("点击任一笔，查看该个体成交当日的分时与买卖点", "跨个体聚合 · 快照").replace('<script src="/trade-points.js" defer></script>', '').replace(
        '<link rel="stylesheet" href="/trade-points.css">', '')
    html = html.replace('<main class="dash">', f'''<main class="dash">
      <div id="preview-guide">
        <span>快照时间　{local:%Y-%m-%d %H:%M:%S}　·　北京时间</span>
        <button type="button" data-panel="replays">资金曲线存档</button>
        <button type="button" data-panel="panel-rank">竞赛排名</button>
        <a href="#/agent/low/overview">低位挖掘持仓 ↗</a>
      </div>''')
    css = source("app.css") + """
      .preview-label{color:#7ce8dd;font-size:12px;margin-left:6px;letter-spacing:1px}
      .refresh-ring,#btnRefresh{display:none}
      .live i,.phase-pill i{animation:none}
      #btnVerify{opacity:.55;cursor:default}
      #preview-guide{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 15px;
        font-size:12px;color:#97afc9}
      #preview-guide span{margin-right:auto}
      #preview-guide button,#preview-guide a{font:inherit;color:#a3ecfb;background:#102032;
        border:1px solid #25445c;border-radius:8px;padding:6px 12px;cursor:pointer;text-decoration:none}
      #preview-guide button:hover,#preview-guide a:hover{border-color:#22d3ee;color:white}
      .dash:has(#viewAgent:not([hidden])) #preview-guide{display:none}
      #panel-rank,#replays{scroll-margin-top:156px}
    """
    # 仅固定数据展示的时间，保留浏览器计时器用于路由、悬停和绘制。
    js = source("app.js").split("  // 倒计时环与本地时钟")[0]
    js = js.replace("Date.now() / 1000 -", f"{stamp} -")
    js = js.replace("(Date.now() - S.clockBase.at)", "0")
    js = js.replace("S.detailAt = Date.now()", f"S.detailAt = {stamp * 1000}")
    js = js.replace("'运行中' : '连接中断'", "'快照' : '连接中断'")
    js = js.replace("数据已刷新", "已重新读取预览快照")
    js += """
      applyRoute();
      refresh();
      document.querySelector('#preview-guide').addEventListener('click', e => {
        const el = document.getElementById(e.target.dataset.panel || '');
        if (!el) return;
        if (el.id === 'replays') el.open = true;
        el.scrollIntoView({block:'start',behavior:'smooth'});
      });
      setInterval(() => fetch('/preview-info').catch(() => {}), 60000);
    })();
    """
    for url, mime, text in [("/", "text/html", html), ("/app.css", "text/css", css),
                            ("/app.js", "text/javascript", js),
                            ("/replays.js", "text/javascript", source("replays.js"))]:
        data[url] = (mime + "; charset=utf-8", text.encode())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") not in ("127.0.0.1:8789", "localhost:8789"):
            return self.send_error(400)
        if self.path not in self.server.pages:
            return self.send_error(404)
        self.server.last_visit = time.monotonic()
        mime, body = self.server.pages[self.path]
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        if mime.split(";")[0] in ("text/csv", "video/mp4"):
            self.send_header("Content-Disposition", "attachment")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.send_error(405)


if __name__ == "__main__":
    with ThreadingHTTPServer(ADDRESS, Handler) as server:
        server.pages, stamp = capture()
        add_ui(server.pages, stamp)
        server.last_visit = time.monotonic()
        server.timeout = 15
        while time.monotonic() - server.last_visit < IDLE_SECONDS:
            server.handle_request()
