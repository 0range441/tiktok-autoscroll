# -*- coding: utf-8 -*-
"""
tiktok_bot.py — автолистание ленты TikTok в Firefox.

Что делает:
  * листает "Рекомендации" вниз с паузой 2.4-3.2 с (каждый раз случайной);
  * раз в 4-6 видео досматривает ролик до конца и только потом листает;
  * раз в 5-7 видео ставит лайк и проверяет, что он реально встал;
  * ищет видео, где в описании есть "грею / греть / прогрев / для прогрева",
    и складывает их в logs/comments_queue.csv (время, совпадение, описание).

Запуск:  run.cmd   (или python tiktok_bot.py)
Стоп:    Ctrl+C в консоли либо создать файл STOP рядом со скриптом.

Зависимости: Python 3.9+ и установленный Firefox. Больше ничего ставить не нужно.
"""

import argparse
import csv
import json
import os
import random
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from bidi import BiDi, BiDiError  # noqa: E402

PROFILE_DIR = os.path.join(HERE, "profile")
LOGS_DIR = os.path.join(HERE, "logs")
PID_FILE = os.path.join(HERE, "firefox.pid")
STOP_FILE = os.path.join(HERE, "STOP")
BIDI_PORT = 9222

KEYWORDS = ["грею", "греть", "прогрев", "для прогрева"]

FIREFOX_PATHS = [
    r"C:\Program Files\Mozilla Firefox\firefox.exe",
    r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Mozilla Firefox", "firefox.exe"),
]


def ts():
    return datetime.now().strftime("%H:%M:%S")


class Log:
    def __init__(self, path):
        self.fh = open(path, "a", encoding="utf-8")

    def __call__(self, msg):
        line = "[%s] %s" % (ts(), msg)
        print(line, flush=True)
        self.fh.write(line + "\n")
        self.fh.flush()


def find_firefox():
    for p in FIREFOX_PATHS:
        if p and os.path.exists(p):
            return p
    raise SystemExit("Не найден firefox.exe — установи Firefox и запусти снова.")


def user_profile_dir():
    """Основной профиль Firefox: оттуда берём куки, чтобы не логиниться руками."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    ini = os.path.join(appdata, "Mozilla", "Firefox", "profiles.ini")
    candidates = []
    if os.path.exists(ini):
        section = ""
        for raw in open(ini, encoding="utf-8", errors="replace"):
            line = raw.strip()
            if line.startswith("["):
                section = line
            elif line.startswith("Path="):
                p = line[5:].strip()
                full = p if os.path.isabs(p) else os.path.join(appdata, "Mozilla", "Firefox", p)
                if "Install" in section:
                    candidates.insert(0, full)
                else:
                    candidates.append(full)
        for c in candidates:
            if os.path.exists(os.path.join(c, "cookies.sqlite")):
                return c
    root = os.path.join(appdata, "Mozilla", "Firefox", "Profiles")
    if os.path.isdir(root):
        best, best_size = None, -1
        for name in os.listdir(root):
            ck = os.path.join(root, name, "cookies.sqlite")
            if os.path.exists(ck) and os.path.getsize(ck) > best_size:
                best, best_size = os.path.join(root, name), os.path.getsize(ck)
        return best
    return None


def read_tiktok_cookies(profile):
    if not profile:
        return []
    src = os.path.join(profile, "cookies.sqlite")
    if not os.path.exists(src):
        return []
    tmp = os.path.join(LOGS_DIR, "_cookies.tmp")
    try:
        import shutil
        shutil.copy2(src, tmp)
        con = sqlite3.connect(tmp)
        rows = con.execute(
            "select name,value,host,path,expiry,isSecure,isHttpOnly,sameSite "
            "from moz_cookies where host like '%tiktok%'").fetchall()
        con.close()
    except Exception:
        return []
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    same = {0: "none", 1: "lax", 2: "strict"}
    out = []
    for name, value, host, path, expiry, secure, http_only, same_site in rows:
        if not value:
            continue
        cookie = {
            "name": name,
            "value": {"type": "string", "value": value},
            "domain": host,
            "path": path or "/",
            "httpOnly": bool(http_only),
            "secure": bool(secure),
            "sameSite": same.get(same_site, "lax"),
        }
        if expiry and expiry > 0:
            cookie["expiry"] = int(expiry)
        out.append(cookie)
    return out


def kill_old_browser(log):
    if not os.path.exists(PID_FILE):
        return
    try:
        pid = int(open(PID_FILE).read().strip())
    except Exception:
        return
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                             capture_output=True, text=True, timeout=15).stdout
        if str(pid) in out:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15)
            log("закрыл предыдущий экземпляр Firefox (pid %d)" % pid)
    except Exception:
        pass


JS_PRELUDE = r"""
const items = () => Array.from(document.querySelectorAll('[data-e2e="recommend-list-item-container"]'));
const visibleItem = () => {
  let best = null, ba = 0;
  for (const el of items()) {
    const r = el.getBoundingClientRect();
    const a = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
    if (a > ba) { ba = a; best = el; }
  }
  return best;
};
const scroller = () => {
  let el = visibleItem();
  while (el && el !== document.body) {
    const s = getComputedStyle(el);
    if ((s.overflowY === 'auto' || s.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 10) return el;
    el = el.parentElement;
  }
  return null;
};
const scrollTop = () => { const s = scroller(); return s ? Math.round(s.scrollTop) : -1; };
const bestVideo = () => {
  let best = null, bestScore = 1e9;
  for (const v of Array.from(document.querySelectorAll('video'))) {
    const r = v.getBoundingClientRect();
    const area = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
    if (area < 120) continue;
    const score = Math.abs(r.top);
    if (score < bestScore) { bestScore = score; best = v; }
  }
  return best;
};
const descText = () => {
  const d = document.querySelector('[data-e2e="video-desc"]');
  if (d && d.innerText.trim()) return d.innerText.replace(/\s+/g, ' ').trim();
  return '';
};
const likeIcon = () => document.querySelector('[data-e2e="like-icon"]');
const likeRect = () => {
  const i = likeIcon();
  if (!i) return null;
  const r = i.getBoundingClientRect();
  if (r.width < 4 || r.height < 4) return null;
  return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
};
const liked = () => { const i = likeIcon(); return i ? i.getAttribute('aria-pressed') === 'true' : false; };
const snapshot = () => {
  const v = bestVideo();
  return JSON.stringify({
    top: scrollTop(),
    src: v ? (v.currentSrc || v.src || '') : '',
    dur: v ? Math.round((v.duration || 0) * 10) / 10 : 0,
    ct: v ? Math.round((v.currentTime || 0) * 10) / 10 : 0,
    paused: v ? !!v.paused : true,
    desc: descText(),
    liked: liked(),
    like: likeRect()
  });
};
"""


class Page:
    def __init__(self, bidi, log):
        self.b = bidi
        self.log = log

    def js(self, body, timeout=None, retries=2):
        last = None
        for attempt in range(retries + 1):
            try:
                out = self.b.evaluate("(() => {" + JS_PRELUDE + body + "})()", timeout=timeout)
                if out is not None:
                    return out
                last = BiDiError("пустой ответ страницы")
            except BiDiError as e:
                last = e
            time.sleep(0.4)
        raise last

    def snapshot(self):
        raw = self.js("return snapshot();")
        return json.loads(raw) if raw else {}

    def move_mouse(self, x, y):
        self.b.cmd("input.performActions", {"context": self.b.context, "actions": [{
            "type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"},
            "actions": [{"type": "pointerMove", "x": int(x), "y": int(y),
                         "origin": "viewport", "duration": 120}]}]})
        self.b.cmd("input.releaseActions", {"context": self.b.context})

    def click(self, x, y):
        self.b.cmd("input.performActions", {"context": self.b.context, "actions": [{
            "type": "pointer", "id": "mouse", "parameters": {"pointerType": "mouse"},
            "actions": [
                {"type": "pointerMove", "x": int(x), "y": int(y), "origin": "viewport", "duration": 110},
                {"type": "pointerDown", "button": 0},
                {"type": "pointerUp", "button": 0},
            ]}]})
        self.b.cmd("input.releaseActions", {"context": self.b.context})

    def press_down(self):
        self.b.cmd("input.performActions", {"context": self.b.context, "actions": [{
            "type": "key", "id": "kb",
            "actions": [{"type": "keyDown", "value": "\ue015"},
                        {"type": "keyUp", "value": "\ue015"}]}]})
        self.b.cmd("input.releaseActions", {"context": self.b.context})

    def viewport(self):
        return json.loads(self.js("return JSON.stringify({w: innerWidth, h: innerHeight});"))

    def settle(self, timeout=6.0):
        """Дождаться, пока лента встанет: одинаковые scrollTop и видео в двух замерах подряд."""
        t0 = time.time()
        prev = None
        while time.time() - t0 < timeout:
            cur = self.snapshot() or {}
            if prev and cur.get("top") == prev.get("top") and cur.get("src") == prev.get("src") and cur.get("src"):
                return cur
            prev = cur
            time.sleep(0.35)
        return self.snapshot() or {}

    def ensure_overlay(self, timeout=25.0):
        """Кнопки управления появляются не сразу (иногда только после движения мыши)."""
        t0 = time.time()
        vp = self.viewport()
        cx, cy = vp["w"] // 2, int(vp["h"] * 0.45)
        while time.time() - t0 < timeout:
            snap = self.snapshot()
            if snap.get("like"):
                return snap
            try:
                self.move_mouse(cx + random.randint(-50, 50), cy + random.randint(-50, 50))
            except BiDiError:
                pass
            time.sleep(1.0)
        return self.snapshot()

    def advance(self, current_top):
        """Пролистнуть на следующее видео; вернуть новый scrollTop или None."""
        tries = [
            r"""const n = document.querySelector('[data-e2e="feed-navigation-next"]'); if (n) { n.click(); return 1; } return 0;""",
            r"""const s = scroller(); if (s) { s.scrollBy({top: s.clientHeight, behavior: 'smooth'}); return 1; } return 0;""",
        ]
        for body in tries:
            try:
                self.js(body)
            except BiDiError:
                continue
            time.sleep(0.9)
            top = self.snapshot().get("top")
            if top is not None and top > current_top + 50:
                return top
        try:
            self.press_down()
            time.sleep(0.9)
            top = self.snapshot().get("top")
            if top is not None and top > current_top + 50:
                return top
        except BiDiError:
            pass
        return None

    def like(self):
        snap = self.snapshot() or {}
        if snap.get("liked"):
            return False, "уже был лайк (не трогаю)"
        rect = snap.get("like")
        if not rect:
            return False, "не нашёл кнопку лайка"
        self.click(rect["x"], rect["y"])
        for _ in range(10):
            time.sleep(0.4)
            try:
                if self.snapshot().get("liked"):
                    return True, "лайк поставлен"
            except BiDiError:
                pass
        return False, "лайк не подтвердился"

    def watch_to_end(self, snap, log, stop_check):
        """Досмотреть текущий ролик до конца (TikTok зацикливает видео — ловим и повтор)."""
        dur = snap.get("dur") or 0
        limit = (dur if dur > 0 else 45) + 12
        t0 = time.time()
        prev_ct = snap.get("ct") or 0
        stalled = 0
        while time.time() - t0 < limit:
            if stop_check():
                return
            time.sleep(0.6)
            try:
                s = self.snapshot()
            except BiDiError:
                continue
            ct, d = s.get("ct") or 0, s.get("dur") or 0
            if d > 0 and ct >= d - 0.4:
                log("   досмотрел (%.1f из %.1f с)" % (ct, d))
                return
            if ct < prev_ct - 1.5 and prev_ct > 2:
                log("   ролик пошёл по кругу — считаю досмотренным (%.1f с)" % prev_ct)
                return
            if s.get("paused"):
                stalled += 1
                if stalled >= 3:
                    try:
                        self.js("const v = bestVideo(); if (v) v.play(); return 1;")
                        stalled = 0
                    except BiDiError:
                        pass
            prev_ct = ct
        log("   за %.0f с ролик не кончился — листаю дальше" % limit)


def open_browser(log, headless=False):
    ff = find_firefox()
    os.makedirs(PROFILE_DIR, exist_ok=True)
    kill_old_browser(log)
    for name in ("parent.lock", "lock", "MarionetteActivePort"):
        try:
            os.remove(os.path.join(PROFILE_DIR, name))
        except OSError:
            pass

    prefs = {
        "browser.shell.checkDefaultBrowser": False,
        "browser.startup.page": 0,
        "browser.startup.homepage_override.mstone": "ignore",
        "datareporting.policy.dataSubmissionEnabled": False,
        "toolkit.telemetry.enabled": False,
        "browser.sessionstore.resume_from_crash": False,
        "dom.webdriver.enabled": False,
        "media.autoplay.default": 0,
        "media.autoplay.blocking_policy": 0,
    }
    with open(os.path.join(PROFILE_DIR, "user.js"), "w", encoding="utf-8") as fh:
        for k, v in prefs.items():
            fh.write('user_pref("%s", %s);\n' % (k, json.dumps(v)))

    args = [ff, "-no-remote", "-profile", PROFILE_DIR,
            "--remote-debugging-port", str(BIDI_PORT), "-width", "1280", "-height", "900"]
    if headless:
        args.insert(1, "-headless")
    log_fh = open(os.path.join(LOGS_DIR, "firefox.log"), "ab")
    proc = subprocess.Popen(args, stdout=log_fh, stderr=log_fh, stdin=subprocess.DEVNULL,
                            creationflags=0x08000000)
    try:
        open(PID_FILE, "w").write(str(proc.pid))
    except OSError:
        pass

    t0 = time.time()
    while time.time() - t0 < 60:
        if proc.poll() is not None:
            raise SystemExit("Firefox закрылся при старте (код %s), смотри logs/firefox.log"
                             % proc.returncode)
        try:
            socket.create_connection(("127.0.0.1", BIDI_PORT), timeout=1).close()
            return proc
        except OSError:
            time.sleep(0.4)
    raise SystemExit("Firefox не поднял отладочный порт %d" % BIDI_PORT)


def main():
    ap = argparse.ArgumentParser(description="Автолистание TikTok в Firefox")
    ap.add_argument("--minutes", type=float, default=0, help="сколько минут работать (0 = без ограничения)")
    ap.add_argument("--videos", type=int, default=0, help="сколько видео посмотреть и выйти (0 = без ограничения)")
    ap.add_argument("--scroll-min", type=float, default=2.4, help="минимальная пауза перед листанием, сек")
    ap.add_argument("--scroll-max", type=float, default=3.2, help="максимальная пауза перед листанием, сек")
    ap.add_argument("--like-min", type=int, default=5, help="лайк не чаще, чем раз в N видео")
    ap.add_argument("--like-max", type=int, default=7, help="лайк не реже, чем раз в N видео")
    ap.add_argument("--watch-min", type=int, default=4, help="досмотр раз в N видео (минимум)")
    ap.add_argument("--watch-max", type=int, default=6, help="досмотр раз в N видео (максимум)")
    ap.add_argument("--headless", action="store_true", help="без видимого окна")
    ap.add_argument("--no-cookies", action="store_true", help="не переносить куки из основного профиля")
    ap.add_argument("--probe", action="store_true", help="показать состояние страницы и выйти")
    args = ap.parse_args()

    os.makedirs(LOGS_DIR, exist_ok=True)
    log = Log(os.path.join(LOGS_DIR, "session-%s.log" % datetime.now().strftime("%Y%m%d-%H%M%S")))

    actions_path = os.path.join(LOGS_DIR, "actions.csv")
    fresh = not os.path.exists(actions_path)
    actions = open(actions_path, "a", newline="", encoding="utf-8")
    actions_csv = csv.writer(actions, delimiter=";")
    if fresh:
        actions_csv.writerow(["время", "видео", "действие", "описание", "заметка"])

    queue_path = os.path.join(LOGS_DIR, "comments_queue.csv")
    fresh_q = not os.path.exists(queue_path)
    queue = open(queue_path, "a", newline="", encoding="utf-8")
    queue_csv = csv.writer(queue, delimiter=";")
    if fresh_q:
        queue_csv.writerow(["время", "видео", "совпало", "описание"])

    def act(idx, action, desc, note=""):
        actions_csv.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), idx, action,
                              (desc or "")[:180], note])
        actions.flush()

    def stopping():
        return os.path.exists(STOP_FILE)

    if stopping():
        os.remove(STOP_FILE)

    log("=== старт ===")
    log("пауза между видео 2.4-3.2 с (случайно), лайк раз в %d-%d, досмотр раз в %d-%d"
        % (args.like_min, args.like_max, args.watch_min, args.watch_max))

    proc = open_browser(log, headless=args.headless)
    b = None
    try:
        b = BiDi(port=BIDI_PORT, timeout=120)
        b.connect()
        b.new_session()
        page = Page(b, log)

        b.navigate("https://www.tiktok.com/", timeout=90)
        time.sleep(2)
        if not args.no_cookies:
            cookies = read_tiktok_cookies(user_profile_dir())
            if cookies:
                ok = 0
                for c in cookies:
                    try:
                        b.cmd("storage.setCookie", {"cookie": c})
                        ok += 1
                    except BiDiError:
                        pass
                log("куки: перенёс %d из %d" % (ok, len(cookies)))
            else:
                log("куки не нашёл — возможно, придётся залогиниться в открытом окне")

        b.navigate("https://www.tiktok.com/foryou", timeout=120)
        log("лента открыта, жду элементы управления…")
        snap = page.ensure_overlay(30)
        if not snap.get("like"):
            log("ВНИМАНИЕ: кнопки лайка не видно — проверь окно браузера")
        else:
            log("готово: «%s…» (%.0f с)" % ((snap.get("desc") or "")[:50], snap.get("dur") or 0))

        if args.probe:
            log("состояние: " + json.dumps(snap, ensure_ascii=False))
            return

        deadline = time.time() + args.minutes * 60 if args.minutes else None
        log("журнал: logs/actions.csv · очередь комментов: logs/comments_queue.csv")

        seen = 0
        likes = 0
        matches = 0
        like_at = random.randint(args.like_min, args.like_max)
        watch_at = random.randint(args.watch_min, args.watch_max)
        log("первый лайк — на видео №%d, первый досмотр — №%d" % (like_at, watch_at))

        top = snap.get("top") if snap.get("top") is not None else 0
        last_desc = snap.get("desc") or ""
        landed_at = None

        while True:
            seen += 1
            if landed_at is None:
                landed_at = time.time()
            if stopping():
                log("файл STOP — останавливаюсь")
                break
            if deadline and time.time() > deadline:
                log("время вышло")
                break
            if args.videos and seen > args.videos:
                break

            snap = page.snapshot()
            if snap.get("desc"):
                last_desc = snap["desc"]
            desc = last_desc

            hit = [k for k in KEYWORDS if k in desc.lower()]
            if hit:
                matches += 1
                queue_csv.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), seen,
                                    ", ".join(hit), desc[:300]])
                queue.flush()
                log("видео #%d: «%s» в описании -> в очередь на коммент" % (seen, ", ".join(hit)))
                act(seen, "match", desc, ", ".join(hit))

            log("видео #%d (%.0f с) «%s…»" % (seen, snap.get("dur") or 0, desc[:70]))

            if seen == like_at:
                ok, note = page.like()
                likes += 1 if ok else 0
                log("   лайк: %s" % note)
                act(seen, "like" if ok else "like_skip", desc, note)
                like_at = seen + random.randint(args.like_min, args.like_max)
                log("   следующий лайк — видео №%d" % like_at)

            if seen == watch_at:
                log("   досматриваю до конца…")
                page.watch_to_end(snap, log, stopping)
                act(seen, "watch_end", desc)
                watch_at = seen + random.randint(args.watch_min, args.watch_max)
                log("   следующий досмотр — видео №%d" % watch_at)
            else:
                pause = random.uniform(args.scroll_min, args.scroll_max)
                spent = time.time() - landed_at
                if spent < pause:
                    time.sleep(pause - spent)

            t_adv = time.time()
            new_top = page.advance(top)
            if new_top is None:
                log("   не пролистнулось, пробую ещё раз")
                time.sleep(1.5)
                new_top = page.advance(top)
            if new_top is None:
                log("   лента стоит — возможно, вылезло окно/капча, проверь браузер")
                time.sleep(5)
            else:
                top = new_top
                page.settle(6)
                landed_at = t_adv

        log("итог: видео %d, лайков %d, совпадений %d" % (max(seen - 1, 0), likes, matches))
    except KeyboardInterrupt:
        log("остановлено вручную")
    except BiDiError as e:
        log("ошибка браузера: %s" % e)
    except Exception as e:
        import traceback
        log("непредвиденная ошибка: %r" % (e,))
        log(traceback.format_exc()[-1500:])
    finally:
        actions.close()
        queue.close()
        try:
            if b:
                b.cmd("session.end", {})
        except Exception:
            pass
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=20)
        except Exception:
            pass
        log("=== конец ===")


if __name__ == "__main__":
    main()
