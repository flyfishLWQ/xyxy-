# -*- coding: utf-8 -*-
"""第二课堂监控台 · 第2步：Web 后端
把 monitor.py（或 dierketan.py）的嵌入接口暴露为 REST API，并托管控制台页面。
运行：pip install flask  &&  python server.py
访问：http://127.0.0.1:8765
注意：不要与 dierketan.py（CLI 监控）同时运行，避免双实例轮询/重复推送。
"""
import sys
import os
from pathlib import Path

from flask import Flask, jsonify, request, send_file

try:
    import monitor as core          # 标准命名
except ModuleNotFoundError:
    import dierketan as core        # 你的实际文件名

HOST = "127.0.0.1"                  # 仅本机访问，安全
PORT = int(os.getenv("PORT", "8765"))
HERE = Path(__file__).parent
if getattr(sys, "frozen", False):                  # 打包后：页面从临时解包目录读
    INDEX = Path(sys._MEIPASS) / "index.html"
else:
    INDEX = HERE / "index.html"

app = Flask(__name__)
monitor = core.ActivityMonitor()

CFG_KEYS = ("interval", "page_size", "max_pages", "full_scan",
            "push_enabled", "filter_categories", "min_attend_time")


@app.get("/")
def index():
    if INDEX.exists():
        return send_file(INDEX, max_age=0)   # 开发期不缓存，改页面即时生效
    return ("<h2>后端已运行 ✅</h2>"
            "<p>未检测到 index.html（第 3 步交付）。</p>"
            "<p>先试试：<code>/api/state</code> · <code>/api/health</code> · <code>/api/tokens</code></p>")


@app.get("/api/health")
def health():
    return jsonify(ok=True, module=core.__name__, running=monitor.running)


@app.get("/api/state")
def state():
    """GUI 的唯一数据源：运行状态/配置/活动/推送/日志"""
    return jsonify(monitor.snapshot())


@app.post("/api/start")
def start():
    started = monitor.start()
    return jsonify(ok=True, started=started, running=monitor.running)


@app.post("/api/stop")
def stop():
    ok = monitor.stop()
    return jsonify(ok=ok, running=monitor.running)


@app.post("/api/config")
def config():
    body = request.get_json(silent=True) or {}
    kw = {k: body[k] for k in CFG_KEYS if k in body}
    if not kw:
        return jsonify(ok=False, msg="没有有效的配置项"), 400
    try:
        cfg = monitor.apply_config(**kw)
    except (TypeError, ValueError) as e:
        return jsonify(ok=False, msg=f"配置值非法: {e}"), 400
    return jsonify(ok=True, cfg=cfg)


@app.get("/api/tokens")
def tokens_status():
    """只返回'是否已设置'和来源，绝不返回明文"""
    def status(txt_file: Path, cfg_value: str):
        try:
            if txt_file.exists() and txt_file.read_text(encoding="utf-8").strip():
                return {"set": True, "source": txt_file.name}
        except OSError:
            pass
        return {"set": bool(cfg_value), "source": "config" if cfg_value else None}
    return jsonify(
        app_token=status(monitor.config.token_file, monitor.config.token),
        pushplus_token=status(monitor.config.pushplus_file, monitor.config.pushplus_token),
    )


@app.post("/api/tokens")
def tokens_set():
    """GUI 提交 token → 写入 txt 热更新文件（不落明文进 config.json）"""
    body = request.get_json(silent=True) or {}
    written = []
    tok = (body.get("app_token") or "").strip()
    if tok:
        monitor.config.token_file.write_text(tok, encoding="utf-8")
        written.append("token.txt")
    pp = (body.get("pushplus_token") or "").strip()
    if pp:
        monitor.config.pushplus_file.write_text(pp, encoding="utf-8")
        written.append("pushplus.txt")
    if not written:
        return jsonify(ok=False, msg="未提供有效 token"), 400
    monitor.log.info(f"控制台更新 token: {', '.join(written)}")
    return jsonify(ok=True, written=written)


@app.post("/api/seen/clear")
def seen_clear():
    n = monitor.state.count()
    monitor.state.seen.clear()
    monitor.state.save()
    monitor.log.warning(f"控制台清空已见记录（原 {n} 条），下一轮将重建基线")
    return jsonify(ok=True, cleared=n)


@app.post("/api/push/test")
def push_test():
    status = monitor.pusher.push(
        "🔧 测试推送",
        "这是一条来自监控控制台的测试消息。<br>看到它说明推送通道正常。",
        control=True)
    return jsonify(ok=status == "ok", status=status)


def main():
    auto = os.getenv("MONITOR_NO_AUTOSTART", "") not in ("1", "true")
    if auto:
        monitor.start()
    monitor.log.info(f"控制台后端就绪: http://{HOST}:{PORT}"
                     f"（监控{'已自启' if auto else '未自启，可在界面启动'}）")
    try:
        app.run(host=HOST, port=PORT, debug=False, use_reloader=False, threaded=True)
    except KeyboardInterrupt:
        pass
    finally:
        monitor.stop()


if __name__ == "__main__":
    main()