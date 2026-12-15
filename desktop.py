# -*- coding: utf-8 -*-
"""第二课堂监控台 · 第4步：原生窗口启动器
运行：pip install pywebview  &&  python desktop.py
无 pywebview 或原生窗口失败时自动退回浏览器模式。
"""
import sys
import threading
import time
import urllib.request

import server


def serve():
    server.app.run(host=server.HOST, port=server.PORT,
                   debug=False, use_reloader=False, threaded=True)


def wait_ready(url: str, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def browser_fallback(url: str):
    import webbrowser
    webbrowser.open(url)
    server.monitor.log.info("浏览器模式运行中，Ctrl+C 退出")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


def main():
    server.monitor.start()
    threading.Thread(target=serve, daemon=True, name="flask").start()
    url = f"http://{server.HOST}:{server.PORT}"
    if not wait_ready(url):
        print("服务启动超时，请检查端口占用")
        return
    try:
        import webview
    except ImportError:
        server.monitor.log.info("未安装 pywebview，使用浏览器模式")
        browser_fallback(url)
        return
    try:
        webview.create_window("第二课堂 · 监控台", url,
                              width=1280, height=820, min_size=(960, 640))
        webview.start()          # 阻塞，直到关闭窗口
    except Exception as e:
        server.monitor.log.warning(f"原生窗口启动失败，退回浏览器: {e}")
        browser_fallback(url)
        return
    finally:
        server.monitor.stop()


if __name__ == "__main__":
    main()