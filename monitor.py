# -*- coding: utf-8 -*-
"""新余学院·第二课堂 新活动监控（v5.1 可嵌入版）
- CLI：python monitor.py   （行为与 v5 完全一致）
- 嵌入：m = ActivityMonitor(); m.start(); m.snapshot(); m.apply_config(interval=30); m.stop()
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import signal
import string
import sys
import threading
import time
from collections import deque
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import escape
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import quote

import requests
from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad, unpad

# ================= 兜底配置（优先级最低） =================
TOKEN = "111"
PUSHPLUS_TOKEN = ("111")
# 环境变量：XYXY_TOKEN / XYXY_PUSHPLUS_TOKEN（中）
# config.json（最高，逐字段合并）：token / pushplus_token / interval / page_size /
#   max_pages / full_scan / push_enabled / filter_categories / min_attend_time
#   filter_categories 用真实类别名，如 ["思想道德素质","人文素质","2025版思政引领"]
# =======================================================


class Config:
    """配置管理：默认值 < 环境变量 < config.json（逐字段合并）"""

    def __init__(self):
        self.school_id = 11508
        self.interval = 60
        self.page_size = 20
        self.max_pages = 10
        self.max_seen = 5000
        self.full_scan = True
        self.push_enabled = True
        self.activity_cooldown = 15
        self.activity_max_per_hour = 60
        self.filter_categories: List[str] = []
        self.min_attend_time = 0.0
        self.base_url = "https://gqhw.jxmediacenter.com/prod-api"
        self.detail_url = ("https://gqhw.jxmediacenter.com/#/pages/home/"
                           "recommendation/eventDetails?activityId=")
        self.pubkey = (
            "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCmPffUpxZgfuSjYy3McBNyKmY9aRTY99hzRhiWqAU5Lj/"
            "bYYGnflwODnw7wkde4ypbq/2bXw2/BafmT4cMKvKyoMhezKVd5friYRQVv1d+JIBos649uuKiZEeu+RVfQw"
            "V9i7HfzJngMv2fE9TlvfvvNBpQzxyqZmMgGT0Zl319ZwIDAQAB"
        )
        if getattr(sys, "frozen", False):  # 打包后：数据文件放 exe 同目录
            self.base_dir = Path(sys.executable).parent
        else:
            self.base_dir = Path(__file__).parent
        self.seen_file = self.base_dir / "seen.json"
        self.token_file = self.base_dir / "token.txt"
        self.pushplus_file = self.base_dir / "pushplus.txt"
        self.config_file = self.base_dir / "config.json"
        self.log_file = self.base_dir / "monitor.log"
        self._load()

    @staticmethod
    def _num(cfg: Dict[str, Any], key: str, default, lo, hi, cast=int):
        try:
            return max(lo, min(hi, cast(cfg.get(key, default))))
        except (TypeError, ValueError):
            return default

    def _load(self):
        cfg: Dict[str, Any] = {}
        if self.config_file.exists():
            try:
                cfg = json.loads(self.config_file.read_text(encoding="utf-8"))
            except Exception as e:
                logging.warning(f"读取 config.json 失败: {e}")
        self.token = str(cfg.get("token") or os.getenv("XYXY_TOKEN") or TOKEN).strip()
        self.pushplus_token = str(
            cfg.get("pushplus_token") or os.getenv("XYXY_PUSHPLUS_TOKEN") or PUSHPLUS_TOKEN
        ).strip()
        self.interval = self._num(cfg, "interval", self.interval, 10, 3600)
        self.page_size = self._num(cfg, "page_size", self.page_size, 1, 100)
        self.max_pages = self._num(cfg, "max_pages", self.max_pages, 1, 50)
        self.full_scan = bool(cfg.get("full_scan", self.full_scan))
        self.push_enabled = bool(cfg.get("push_enabled", self.push_enabled))
        self.min_attend_time = self._num(cfg, "min_attend_time", 0.0, 0.0, 100.0, float)
        cats = cfg.get("filter_categories", self.filter_categories)
        self.filter_categories = [str(c) for c in cats] if isinstance(cats, list) else []


class RingHandler(logging.Handler):
    """把日志记录进环形缓冲，供 GUI 读取"""

    def __init__(self, buf: deque):
        super().__init__(logging.INFO)
        self.buf = buf

    def emit(self, record):
        try:
            self.buf.append({"t": int(record.created * 1000),
                             "level": record.levelname,
                             "msg": record.getMessage()})
        except Exception:
            pass


class Logger:
    """控制台 + 轮转文件 + 环形缓冲"""

    def __init__(self, log_file: Path):
        self.ring: deque = deque(maxlen=500)
        self.logger = logging.getLogger("ActivityMonitor")
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers.clear()
        if sys.stdout is not None:  # 无控制台模式下跳过屏幕输出
            ch = logging.StreamHandler(sys.stdout)
            ch.setLevel(logging.INFO)
            ch.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)-7s %(message)s",
                                              datefmt="%m-%d %H:%M:%S"))
            self.logger.addHandler(ch)
        fh = RotatingFileHandler(log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
        self.logger.addHandler(fh)
        self.logger.addHandler(RingHandler(self.ring))

    def get(self) -> logging.Logger:
        return self.logger


class CryptoManager:
    """复刻前端加密协议（与 v3/v5 逐字节等价）"""

    SAFE = "!'()*-._~"

    def __init__(self, pubkey_b64: str):
        self.rsa = PKCS1_v1_5.new(RSA.import_key(base64.b64decode(pubkey_b64)))

    def rsa_encrypt(self, text: str) -> str:
        return base64.b64encode(self.rsa.encrypt(text.encode())).decode()

    def generate_aes_key(self) -> bytes:
        return "".join(secrets.choice(string.ascii_letters + string.digits)
                       for _ in range(32)).encode()

    def encrypt_params(self, params: str, key: bytes) -> str:
        return base64.b64encode(
            AES.new(key, AES.MODE_ECB).encrypt(pad(params.encode(), 16))).decode()

    def decrypt_response(self, data: str, key: bytes) -> str:
        return unpad(AES.new(key, AES.MODE_ECB).decrypt(base64.b64decode(data)), 16).decode()

    def create_signature(self, params: str, timestamp: int) -> str:
        encoded = quote(params, safe=self.SAFE)
        md5 = hashlib.md5(encoded.encode()).hexdigest()
        return self.rsa_encrypt(f"{md5}|{timestamp}")


class StateManager:
    """已见活动：原子写 / 损坏备份 / 一致截断"""

    def __init__(self, seen_file: Path, max_seen: int):
        self.seen_file = seen_file
        self.max_seen = max_seen
        self.seen: Dict[str, None] = {}
        self.corrupted = False

    def load(self) -> bool:
        if not self.seen_file.exists():
            return True
        try:
            data = json.loads(self.seen_file.read_text(encoding="utf-8"))
            self.seen = dict.fromkeys(str(x) for x in data)
            return False
        except Exception as e:
            logging.error(f"状态文件损坏: {e}")
            try:
                os.replace(self.seen_file, self.seen_file.with_suffix(".bak"))
            except OSError:
                pass
            self.seen = {}
            self.corrupted = True
            return True

    def save(self):
        tmp = self.seen_file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(list(self.seen)), encoding="utf-8")
            os.replace(tmp, self.seen_file)
        except Exception as e:
            logging.error(f"保存状态失败: {e}")

    def is_seen(self, activity_id) -> bool:
        return str(activity_id) in self.seen

    def mark_seen(self, activity_ids: List[str]):
        for aid in activity_ids:
            self.seen[str(aid)] = None
        if len(self.seen) > self.max_seen:
            for key in list(self.seen)[:-self.max_seen]:
                del self.seen[key]

    def count(self) -> int:
        return len(self.seen)


class ActivityFilter:
    """删除过滤 + 类别过滤 + 学时过滤（float 安全）"""

    def __init__(self, config: Config):
        self.config = config

    def should_push(self, a: Dict[str, Any]) -> bool:
        if a.get("deleteStatus", 0) not in (0, "0"):
            return False
        if self.config.filter_categories:
            if a.get("activityClassifyName", "") not in self.config.filter_categories:
                return False
        if self.config.min_attend_time > 0:
            try:
                attend = float(a.get("attendTime") or 0)
            except (TypeError, ValueError):
                attend = 0.0
            if attend < self.config.min_attend_time:
                return False
        return True


class PushManager:
    """双通道推送。返回 'ok' / 'limited' / 'disabled' / 'fail'；限流与关闭不算通道故障。"""

    def __init__(self, token_getter: Callable[[], str], max_per_hour: int, cooldown: int):
        self._token = token_getter
        self.max_per_hour = max_per_hour
        self.cooldown = cooldown
        self.enabled = True
        self.push_times: List[float] = []
        self.last_push_time = 0.0
        self.history: deque = deque(maxlen=100)

    def _record(self, title: str, status: str, control: bool):
        self.history.append({"t": int(time.time() * 1000), "title": title,
                             "status": status, "control": control})

    def _can_push_activity(self) -> bool:
        now = time.time()
        if now - self.last_push_time < self.cooldown:
            return False
        self.push_times = [t for t in self.push_times if now - t < 3600]
        return len(self.push_times) < self.max_per_hour

    def push(self, title: str, content: str, control: bool = False) -> str:
        if not self.enabled:
            self._record(title, "disabled", control)
            return "disabled"
        if not control and not self._can_push_activity():
            self._record(title, "limited", control)
            return "limited"
        token = self._token()
        if not token:
            logging.error("未配置 PushPlus token，无法推送")
            self._record(title, "fail", control)
            return "fail"
        try:
            r = requests.post("https://www.pushplus.plus/send", timeout=15,
                              json={"token": token, "title": title,
                                    "content": content, "template": "html"})
            j = r.json()
            if j.get("code") == 200:
                if not control:
                    self.push_times.append(time.time())
                    self.last_push_time = time.time()
                self._record(title, "ok", control)
                return "ok"
            logging.error(f"推送失败: {j.get('msg')}")
            self._record(title, "fail", control)
            return "fail"
        except Exception as e:
            logging.error(f"推送异常: {e}")
            self._record(title, "fail", control)
            return "fail"


class ActivityMonitor:
    """主监控器：CLI 用 run()（阻塞），GUI 用 start()/stop()（后台线程）"""

    def __init__(self):
        self.config = Config()
        self.logger_manager = Logger(self.config.log_file)
        self.log = self.logger_manager.get()
        self.crypto = CryptoManager(self.config.pubkey)
        self.state = StateManager(self.config.seen_file, self.config.max_seen)
        self.filter = ActivityFilter(self.config)
        self.pusher = PushManager(self._current_pushplus_token,
                                  self.config.activity_max_per_hour,
                                  self.config.activity_cooldown)
        self.pusher.enabled = self.config.push_enabled
        self.session = requests.Session()
        self.session.headers["User-Agent"] = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36")
        self.clock_offset = 0
        self.running = False
        self._first_run = True
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._activities: List[Dict[str, Any]] = []
        self.started_at: Optional[float] = None
        self.consecutive_failures = 0
        self.consecutive_push_failures = 0
        self.last_401_time = 0.0

    # ---------- 生命周期 ----------
    def run(self):
        """阻塞运行（CLI）"""
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, self._signal_handler)
            except (ValueError, OSError):
                pass
        self._loop()

    def start(self) -> bool:
        """后台线程启动（GUI/嵌入）"""
        if self._thread and self._thread.is_alive():
            return False
        self._thread = threading.Thread(target=self._loop, daemon=True, name="monitor")
        self._thread.start()
        return True

    def stop(self, timeout: float = 8.0) -> bool:
        self.running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        return not (self._thread and self._thread.is_alive())

    def _signal_handler(self, signum, frame):
        self.log.info(f"收到信号 {signum}，准备退出…")
        self.running = False

    def _sleep(self, seconds: float):
        end = time.time() + seconds
        while self.running:
            remaining = end - time.time()
            if remaining <= 0:
                break
            time.sleep(min(1.0, remaining))

    def _loop(self):
        self.running = True
        self.started_at = time.time()
        mode = "全量扫描" if self.config.full_scan else "智能翻页"
        self.log.info(f"监控启动：新余学院({self.config.school_id})，"
                      f"每{self.config.interval}秒检查，{mode}，最多{self.config.max_pages}页")
        self._first_run = self.state.load()
        if self.state.corrupted:
            self.log.warning("状态文件损坏，已备份 .bak 并重建基线")
            self.pusher.push("⚠️ 监控记录损坏",
                             "seen.json 损坏，已备份为 .bak 并重建基线。<br>"
                             "停机期间新增的活动不会补推，请自行留意平台。", control=True)
        try:
            while self.running:
                try:
                    self._cycle()
                except Exception as e:
                    self.consecutive_failures += 1
                    self.log.error(f"出错(连续{self.consecutive_failures}次): {e}")
                    if (self.consecutive_failures == 5 or
                            (self.consecutive_failures > 5
                             and (self.consecutive_failures - 5) % 60 == 0)):
                        self.pusher.push("⚠️ 监控连续出错",
                                         f"已连续失败{self.consecutive_failures}次：{escape(str(e))}<br>"
                                         "请检查网络，或查看 monitor.log 排查。", control=True)
                self._sleep(self.config.interval)
        finally:
            self.state.save()
            self.running = False
            self.log.info("监控已停止，状态已保存")

    # ---------- token 热更新 ----------
    def _current_token(self) -> str:
        try:
            if self.config.token_file.exists():
                t = self.config.token_file.read_text(encoding="utf-8").strip()
                if t:
                    return t
        except OSError as e:
            self.log.warning(f"读取 token.txt 失败: {e}")
        return self.config.token

    def _current_pushplus_token(self) -> str:
        try:
            if self.config.pushplus_file.exists():
                t = self.config.pushplus_file.read_text(encoding="utf-8").strip()
                if t:
                    return t
        except OSError:
            pass
        return self.config.pushplus_token

    # ---------- 展示 ----------
    @staticmethod
    def _parse_dt(s: Optional[str]) -> Optional[datetime]:
        try:
            return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return None

    def _phase(self, a: Dict[str, Any]) -> str:
        now = datetime.now()
        rs = self._parse_dt(a.get("registerStartTime"))
        re_ = self._parse_dt(a.get("registerEndTime"))
        ast = self._parse_dt(a.get("activityStartTime"))
        aend = self._parse_dt(a.get("activityEndTime"))
        if rs and now < rs:
            return "⏳ 报名未开始"
        if rs and re_ and rs <= now <= re_:
            return "🔥 报名中"
        if ast and now < ast:
            return "报名已结束"
        if ast and aend and ast <= now <= aend:
            return "活动进行中"
        if aend and now > aend:
            return "活动已结束"
        return f"status={a.get('status')}"

    def _activity_html(self, a: Dict[str, Any]) -> str:
        def g(k: str, d: Any = "") -> str:
            v = a.get(k)
            return escape(str(d if v is None else v))
        link = f"{self.config.detail_url}{a.get('activityId')}"
        return (f"<b>{g('activityName')}</b> {escape(self._phase(a))}<br>"
                f"学时：{g('attendTime', '0')}　类别：{g('activityClassifyName')}<br>"
                f"报名：{g('registerStartTime')} ~ {g('registerEndTime')}<br>"
                f"活动：{g('activityStartTime')} ~ {g('activityEndTime')}<br>"
                f"地点：{g('activityLocation')}　已报名：{g('memberNum', '0')}人<br>"
                f"发布：{g('createTime')}<br>"
                f'<a href="{link}">👉 点这里打开活动详情报名</a>')

    def _normalize(self, a: Dict[str, Any]) -> Dict[str, Any]:
        def ms(k: str) -> Optional[int]:
            v = self._parse_dt(a.get(k))
            return int(v.timestamp() * 1000) if v else None
        try:
            hours = float(a.get("attendTime") or 0)
        except (TypeError, ValueError):
            hours = 0.0
        return {"id": str(a.get("activityId")), "name": a.get("activityName") or "",
                "cat": a.get("activityClassifyName") or "", "hours": hours,
                "loc": a.get("activityLocation") or "",
                "regStart": ms("registerStartTime"), "regEnd": ms("registerEndTime"),
                "start": ms("activityStartTime"), "end": ms("activityEndTime"),
                "mem": a.get("memberNum") or 0, "created": ms("createTime"),
                "phase": self._phase(a),
                "deleted": a.get("deleteStatus", 0) not in (0, "0")}

    # ---------- 抓取 ----------
    def _fetch_page(self, page: int) -> Dict[str, Any]:
        key = self.crypto.generate_aes_key()
        qs = (f"schoolId={self.config.school_id}"
              f"&pageSize={self.config.page_size}&pageNum={page}")
        ct = self.crypto.encrypt_params(qs, key)
        ts = int(time.time() * 1000) - self.clock_offset
        sig = self.crypto.create_signature(f"params={ct}", ts)
        headers = {
            "Referer": "https://gqhw.jxmediacenter.com/",
            "Content-Type": "application/json;charset=utf-8",
            "X-Client-Type": "app",
            "Authorization": f"Bearer {self._current_token()}",
            "encrypt-flag": self.crypto.rsa_encrypt(base64.b64encode(key).decode()),
            "Signature": sig,
        }
        url = (f"{self.config.base_url}/activity/activityInfo/listForMobile?params="
               + quote(ct, safe=CryptoManager.SAFE))
        try:
            r = self.session.get(url, headers=headers, timeout=20)
        except requests.RequestException as e:
            raise RuntimeError(f"请求失败: {e}")
        if r.headers.get("Date"):
            try:
                server = parsedate_to_datetime(r.headers["Date"])
                self.clock_offset = int(time.time() * 1000 - server.timestamp() * 1000)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        r.raise_for_status()
        body = r.text
        if r.headers.get("encrypt-response", "").lower() == "true":
            body = self.crypto.decrypt_response(body, key)
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            raise RuntimeError(f"响应非JSON(HTTP {r.status_code}): {body[:120]!r}")

    def _collect(self) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        first_data = self._fetch_page(1)
        if first_data.get("code") != 200:
            return first_data, []
        page_rows = first_data.get("rows") or []
        all_rows = list(page_rows)
        page = 1
        while len(page_rows) == self.config.page_size and page < self.config.max_pages:
            if (not self._first_run and not self.config.full_scan
                    and any(self.state.is_seen(a.get("activityId")) for a in page_rows)):
                break
            page += 1
            try:
                d = self._fetch_page(page)
            except Exception as e:
                self.log.error(f"第{page}页请求异常: {e}，本轮先用前{page-1}页")
                break
            if d.get("code") != 200:
                self.log.warning(f"第{page}页拉取失败(code={d.get('code')})，本轮先用前{page-1}页")
                break
            page_rows = d.get("rows") or []
            all_rows.extend(page_rows)
        uniq: List[Dict[str, Any]] = []
        ids: Set[str] = set()
        for a in all_rows:
            aid = str(a.get("activityId"))
            if aid not in ids:
                ids.add(aid)
                uniq.append(a)
        return first_data, uniq

    # ---------- 单轮 ----------
    def _cycle(self):
        data, activities = self._collect()
        code = data.get("code")
        if code == 401:
            if time.time() - self.last_401_time > 3600:
                self.pusher.push("⚠️ 监控暂停：登录已失效",
                                 "token 过期了。重新登录网页版取新的 App-Token：<br>"
                                 "写进脚本同目录 token.txt 即可自动生效（无需重启）。",
                                 control=True)
                self.last_401_time = time.time()
            self.log.warning("token失效(401)，5分钟后重试")
            self._sleep(300)
            return
        if code != 200:
            raise RuntimeError(f"接口异常 code={code} msg={data.get('msg')}")
        if self.consecutive_failures >= 5:
            self.pusher.push("✅ 监控已恢复",
                             f"连续失败{self.consecutive_failures}次后已恢复正常。", control=True)
        self.consecutive_failures = 0
        with self._lock:
            self._activities = [self._normalize(a) for a in activities]

        if self._first_run:
            self.state.mark_seen([str(a.get("activityId")) for a in activities])
            self.state.save()
            self._first_run = False
            self.pusher.push("✅ 第二课堂监控已启动",
                             f"已记录当前{self.state.count()}个活动作为基线。<br>"
                             "之后一有新活动，马上微信通知你。<br>学校：新余学院", control=True)
            self.log.info(f"首次运行：记录{self.state.count()}个已有活动作为基线")
            return

        new = [a for a in activities
               if not self.state.is_seen(a.get("activityId")) and self.filter.should_push(a)]
        if not new:
            self.log.info(f"暂无新活动（本轮抓取{len(activities)}条，已知共{self.state.count()}条）")
            return

        status = self.pusher.push(f"🎯 {len(new)}个新活动",
                                  "<hr>".join(self._activity_html(a) for a in new))
        if status == "ok":
            self.consecutive_push_failures = 0
            self.state.mark_seen([str(a.get("activityId")) for a in new])
            self.state.save()
            self.log.info(f"发现{len(new)}个新活动，已合并为1条推送")
        elif status in ("limited", "disabled"):
            self.log.debug(f"推送跳过({status})，{len(new)}个新活动未标记，下轮重试")
        else:
            self.consecutive_push_failures += 1
            self.log.warning(f"推送失败(连续{self.consecutive_push_failures}次)，"
                             f"未标记已见，{self.config.interval}秒后自动重试")
            if self.consecutive_push_failures == 5:
                self.log.error("推送通道持续不可用，请检查 pushplus token / 网络 / 额度")

    # ---------- GUI 接口 ----------
    def apply_config(self, **kw) -> Dict[str, Any]:
        c = self.config
        with self._lock:
            if "interval" in kw:
                c.interval = max(10, min(3600, int(kw["interval"])))
            if "page_size" in kw:
                c.page_size = max(1, min(100, int(kw["page_size"])))
            if "max_pages" in kw:
                c.max_pages = max(1, min(50, int(kw["max_pages"])))
            if "full_scan" in kw:
                c.full_scan = bool(kw["full_scan"])
            if "push_enabled" in kw:
                c.push_enabled = bool(kw["push_enabled"])
                self.pusher.enabled = c.push_enabled
            if "filter_categories" in kw:
                c.filter_categories = [str(x) for x in kw["filter_categories"]]
            if "min_attend_time" in kw:
                c.min_attend_time = max(0.0, float(kw["min_attend_time"]))
        self.log.info(f"配置已更新: {kw}")
        return self.snapshot()["cfg"]

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            acts = list(self._activities)
        return {
            "running": self.running,
            "started_at": self.started_at,
            "uptime": int(time.time() - self.started_at) if self.started_at else 0,
            "mode": "full" if self.config.full_scan else "smart",
            "cfg": {
                "interval": self.config.interval,
                "page_size": self.config.page_size,
                "max_pages": self.config.max_pages,
                "full_scan": self.config.full_scan,
                "push_enabled": self.config.push_enabled,
                "filter_categories": self.config.filter_categories,
                "min_attend_time": self.config.min_attend_time,
            },
            "seen_count": self.state.count(),
            "activities": acts,
            "pushes": list(self.pusher.history),
            "logs": list(self.logger_manager.ring),
            "failures": self.consecutive_failures,
            "push_failures": self.consecutive_push_failures,
        }


def main():
    try:
        ActivityMonitor().run()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logging.error(f"程序异常退出: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()