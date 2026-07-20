# -*- coding: utf-8 -*-
"""
ETF 份额(规模)监控系统 - 后端服务
数据源：上海证券交易所官网「基金数据 -> 基金规模 -> ETF规模」
       + 沪深300指数(sh000300, 新浪财经K线)
功能：自动抓取 8 只沪深300ETF 每日基金规模，持久化历史，提供 JSON API 与仪表盘。
"""
import json
import os
import ssl
import urllib.request
import urllib.error
import datetime
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "data", "history.json")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
STATIC_DIR = os.path.join(BASE_DIR, "static")
INDEX_FILE = os.path.join(STATIC_DIR, "index.html")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# SSE 接口（仅需 Referer，无需登录）
SSE_QUERY = "https://query.sse.com.cn/commonQuery.do"
PRODUCT_DETAIL_SQL = "COMMON_JJZWZ_SCSJ_CJGK_JJCPMXB_L"      # 基金产品明细表(最新)
FUND_HISTORY_SQL = "COMMON_JJZWZ_JJLB_JJXQ_JJGM_CKLSGM_L"    # 单只基金历史规模

_lock = threading.Lock()

_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def load_config():
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def load_history():
    if not os.path.exists(DATA_FILE):
        return {"updated_at": None, "source": "sse", "records": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"updated_at": None, "source": "sse", "records": {}}


def save_history(data):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def build_boot_payload():
    """构造仪表盘首屏所需的内联数据（避免预览沙箱 fetch 失败）。"""
    cfg = load_config()
    hist = load_history()
    names = resolve_names(cfg["etf_codes"])
    return {
        "updated_at": hist.get("updated_at"),
        "last_trade_date": hist.get("last_trade_date"),
        "source": hist.get("source"),
        "codes": [{"code": c, "name": names.get(c, c)} for c in cfg["etf_codes"]],
        "records": hist.get("records", {}),
    }


def render_index():
    """读取模板 HTML，将当前数据内联为 window.__BOOT__，返回 bytes。"""
    try:
        with open(INDEX_FILE, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception:
        return b"<h1>index.html not found</h1>"
    boot = json.dumps(build_boot_payload(), ensure_ascii=False)
    # 注入到首个无 src 的 <script> 之前
    marker = "<script>\nconst $"
    inject = "<script>\nwindow.__BOOT__ = " + boot + ";\nconst $"
    if marker in html:
        html = html.replace(marker, inject, 1)
    return html.encode("utf-8")


def http_get(url, referer, timeout=25):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    req.add_header("Referer", referer)
    req.add_header("Accept", "*/*")
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="replace")


def _to_float(v):
    try:
        return float(v)
    except Exception:
        return None


def normalize_date(s):
    """'20260720' -> '2026-07-20' ; '2026-07-20' -> '2026-07-20'"""
    s = str(s).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return s


def fetch_product_detail():
    """返回 (trade_date_str, {code: {name, expand, scale, day_chg, month_chg, year_chg}})"""
    url = f"{SSE_QUERY}?sqlId={PRODUCT_DETAIL_SQL}&isPagination=false"
    ref = "https://etf.sse.com.cn/marketdata/"
    txt = http_get(url, ref)
    obj = json.loads(txt)
    res = obj.get("result") or []
    trade_date = None
    out = {}
    for r in res:
        code = str(r.get("FUND_CODE", "")).strip()
        if not code:
            continue
        td = normalize_date(r.get("TRADE_DATE"))
        if trade_date is None:
            trade_date = td
        out[code] = {
            "name": r.get("FUND_EXPAND_ABBR") or r.get("FUND_ABBR") or code,
            "abbr": r.get("FUND_ABBR") or "",
            "scale": _to_float(r.get("SCALE")),
            "day_chg": _to_float(r.get("DAY_SCALE_CHANGE")),
            "month_chg": _to_float(r.get("MONTH_SCALE_CHANGE")),
            "year_chg": _to_float(r.get("YEAR_SCALE_CHANGE")),
        }
    return trade_date, out


def fetch_fund_history(code, months=6):
    """返回 {date: scale} 最近约 months 个月的每日规模"""
    end = datetime.date.today()
    start = end - datetime.timedelta(days=int(months * 31) + 10)
    url = (
        f"{SSE_QUERY}?isPagination=true"
        f"&sqlId={FUND_HISTORY_SQL}"
        f"&FUND_CODE={code}"
        f"&beginDate={start.strftime('%Y%m%d')}"
        f"&endDate={end.strftime('%Y%m%d')}"
        f"&pageHelp.pageSize=400&pageHelp.pageNo=1"
        f"&pageHelp.beginPage=1&pageHelp.cacheSize=1"
    )
    ref = "https://etf.sse.com.cn/marketdata/"
    txt = http_get(url, ref)
    obj = json.loads(txt)
    data = (obj.get("pageHelp") or {}).get("data") or []
    out = {}
    for d in data:
        dt = normalize_date(d.get("TRADE_DATE"))
        sc = _to_float(d.get("SCALE"))
        if dt and sc is not None:
            out[dt] = sc
    return out


def fetch_csi300(datalen=160):
    """返回 {date: close} 沪深300指数日线（新浪）"""
    sym = load_config().get("csi300_symbol", "sh000300")
    url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php"
        "/CN_MarketData.getKLineData"
        f"?symbol={sym}&scale=240&ma=1&datalen={datalen}"
    )
    ref = "https://finance.sina.com.cn"
    txt = http_get(url, ref)
    arr = json.loads(txt)
    out = {}
    for k in arr:
        dt = normalize_date(k.get("day"))
        cl = _to_float(k.get("close"))
        if dt and cl is not None:
            out[dt] = cl
    return out


def resolve_names(codes):
    """从最新产品明细表解析基金名称"""
    try:
        _, detail = fetch_product_detail()
    except Exception:
        detail = {}
    names = {}
    for c in codes:
        names[c] = detail.get(c, {}).get("name") or f"沪深300ETF({c})"
    return names


def backfill(codes, months=6):
    """回填历史：逐只抓取历史规模 + 指数，合并写入 history.json"""
    with _lock:
        hist = load_history()
        records = hist.get("records", {})
        # 各 ETF 历史
        for code in codes:
            try:
                h = fetch_fund_history(code, months)
                for dt, sc in h.items():
                    rec = records.setdefault(dt, {})
                    rec[code] = sc
            except Exception as e:
                print(f"[backfill] {code} 历史抓取失败: {e}")
        # 指数历史
        try:
            idx = fetch_csi300(datalen=max(160, int(months * 31) + 20))
            for dt, cl in idx.items():
                rec = records.setdefault(dt, {})
                rec["index"] = cl
                rec["index_src"] = "sina"
        except Exception as e:
            print(f"[backfill] 指数抓取失败: {e}")
        hist["records"] = records
        hist["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        hist["source"] = "sse"
        save_history(hist)
    return load_history()


def refresh(codes):
    """刷新最新一日：更新最近交易日的 8 只规模 + 指数"""
    with _lock:
        hist = load_history()
        records = hist.get("records", {})
        trade_date, detail = fetch_product_detail()
        if not trade_date:
            raise RuntimeError("无法获取上证所最新产品明细表")
        rec = records.setdefault(trade_date, {})
        found = []
        for code in codes:
            d = detail.get(code)
            if d and d.get("scale") is not None:
                rec[code] = d["scale"]
                found.append(code)
        # 指数最新
        try:
            idx = fetch_csi300(datalen=8)
            if idx:
                # 取与最新交易日匹配或最近的一日
                latest_dt = max(idx.keys())
                rec["index"] = idx[latest_dt]
                rec["index_src"] = "sina"
        except Exception as e:
            print(f"[refresh] 指数刷新失败: {e}")
        hist["records"] = records
        hist["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        hist["last_trade_date"] = trade_date
        hist["last_found"] = found
        save_history(hist)
    return load_history()


def update_manual(date, scales, index):
    with _lock:
        hist = load_history()
        records = hist.get("records", {})
        rec = records.setdefault(date, {})
        for c, v in (scales or {}).items():
            if v is not None:
                rec[c] = v
        if index is not None:
            rec["index"] = index
            rec["index_src"] = "manual"
        hist["records"] = records
        hist["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        save_history(hist)
    return load_history()


# ---------------------- HTTP 服务 ----------------------
class Handler(BaseHTTPRequestHandler):
    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except Exception:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        p = urlparse(self.path)
        path = p.path
        qs = parse_qs(p.query)
        if path in ("/", "/index.html", "/dashboard"):
            body = render_index()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/static/"):
            fpath = os.path.join(STATIC_DIR, path[len("/static/"):])
            ext = os.path.splitext(fpath)[1].lower()
            ctype = {
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".html": "text/html; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".png": "image/png", ".ico": "image/x-icon",
            }.get(ext, "application/octet-stream")
            self._send_file(fpath, ctype)
            return
        if path == "/api/data":
            cfg = load_config()
            hist = load_history()
            names = resolve_names(cfg["etf_codes"])
            self._send_json({
                "updated_at": hist.get("updated_at"),
                "last_trade_date": hist.get("last_trade_date"),
                "source": hist.get("source"),
                "codes": [{"code": c, "name": names.get(c, c)} for c in cfg["etf_codes"]],
                "records": hist.get("records", {}),
            })
            return
        if path == "/api/refresh":
            try:
                cfg = load_config()
                hist = refresh(cfg["etf_codes"])
                names = resolve_names(cfg["etf_codes"])
                self._send_json({
                    "ok": True, "last_trade_date": hist.get("last_trade_date"),
                    "found": hist.get("last_found"),
                    "codes": [{"code": c, "name": names.get(c, c)} for c in cfg["etf_codes"]],
                    "records": hist.get("records", {}),
                })
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, code=500)
            return
        if path == "/api/backfill":
            try:
                cfg = load_config()
                months = int(qs.get("months", [cfg.get("months_backfill", 6)])[0])
                codes = qs.get("codes", [None])[0]
                if codes:
                    codes = [c.strip() for c in codes.split(",") if c.strip()]
                else:
                    codes = cfg["etf_codes"]
                hist = backfill(codes, months)
                names = resolve_names(codes)
                self._send_json({
                    "ok": True, "months": months, "dates": len(hist.get("records", {})),
                    "codes": [{"code": c, "name": names.get(c, c)} for c in codes],
                    "records": hist.get("records", {}),
                })
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, code=500)
            return
        if path == "/api/export":
            cfg = load_config()
            hist = load_history()
            records = hist.get("records", {})
            dates = sorted(records.keys())
            codes = cfg["etf_codes"]
            lines = ["date," + ",".join(codes) + ",csi300_index"]
            for d in dates:
                rec = records.get(d, {})
                row = [d]
                for c in codes:
                    row.append("" if rec.get(c) is None else f"{rec.get(c):.4f}")
                row.append("" if rec.get("index") is None else f"{rec.get('index'):.2f}")
                lines.append(",".join(row))
            body = ("\n".join(lines)).encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=etf_scale_history.csv")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self):
        from urllib.parse import urlparse
        p = urlparse(self.path)
        path = p.path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            payload = {}
        if path == "/api/manual":
            try:
                date = payload.get("date")
                scales = payload.get("scales", {})
                index = payload.get("index")
                if not date:
                    self._send_json({"ok": False, "error": "缺少 date"}, code=400)
                    return
                hist = update_manual(date, scales, index)
                self._send_json({"ok": True, "date": date, "records": hist.get("records", {})})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, code=500)
            return
        if path == "/api/config":
            try:
                codes = payload.get("codes")
                months = payload.get("months")
                cfg = load_config()
                if isinstance(codes, list) and codes:
                    cfg["etf_codes"] = [str(c).strip() for c in codes if str(c).strip()]
                if isinstance(months, int) and months > 0:
                    cfg["months_backfill"] = months
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                self._send_json({"ok": True, "codes": cfg["etf_codes"]})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, code=500)
            return
        if path == "/api/import":
            try:
                recs = payload.get("records", {})
                with _lock:
                    hist = load_history()
                    records = hist.get("records", {})
                    for d, rec in recs.items():
                        merged = records.setdefault(d, {})
                        for k, v in rec.items():
                            if v is not None:
                                merged[k] = v
                    hist["records"] = records
                    hist["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
                    save_history(hist)
                self._send_json({"ok": True, "dates": len(hist.get("records", {}))})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, code=500)
            return
        self.send_error(404)

    def log_message(self, fmt, *args):
        pass


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8731)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"ETF 监控系统已启动: http://{args.host}:{args.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
