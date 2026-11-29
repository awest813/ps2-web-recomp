#!/usr/bin/env python3
"""Serves a web build and a disc image with HTTP range requests, or a multi-game Web Launcher Hub.

usage:
  serve.py <build dir> <disc image> [port] [--host address] [--game <games/name>] [--record <dir>]
  serve.py --launcher [port] [--host address]

With --game the page's findings are kept for the next port.sh run: VU1 programs
the build lacks go to <games/name>/vu1 and entry points its interpreter met to
<games/name>/entries.txt.

With --launcher (or with no positional arguments) it serves a Web Launcher Hub
at / listing every built web port in build/web-*, routing /play/<name>/ to each
game with COOP/COEP headers, range requests, and per-game VU1/entry recording.

It also relays the messages that connect a host page to the guests it invites
(/room), so a friend can play along from another browser.
"""

import html
import http.server
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAMES_DIR = os.path.join(ROOT, 'games')
BUILDS_DIR = os.path.join(ROOT, 'build')

LAUNCHER = False
if '--launcher' in sys.argv:
    sys.argv.remove('--launcher')
    LAUNCHER = True
RECORD = None
if '--record' in sys.argv:
    at = sys.argv.index('--record')
    RECORD = os.path.abspath(sys.argv[at + 1])
    del sys.argv[at:at + 2]
ENTRIES = None
if '--game' in sys.argv:
    at = sys.argv.index('--game')
    game = os.path.abspath(sys.argv[at + 1])
    del sys.argv[at:at + 2]
    RECORD = RECORD or os.path.join(game, 'vu1')
    ENTRIES = os.path.join(game, 'entries.txt')
ENTRY_LOCK = threading.Lock()
HOST = '127.0.0.1'
if '--host' in sys.argv:
    at = sys.argv.index('--host')
    HOST = sys.argv[at + 1]
    del sys.argv[at:at + 2]

if not LAUNCHER and len(sys.argv) <= 2:
    LAUNCHER = True

if LAUNCHER:
    BUILD = None
    DISC = None
    PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8620
else:
    BUILD = os.path.abspath(sys.argv[1])
    DISC = os.path.abspath(sys.argv[2])
    PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8620

ROOMS = {}
ROOMS_CHANGED = threading.Condition()
ROOM_PATH = re.compile(r'^/room(?:/([A-Z2-9]{6})/([a-z0-9]{1,16}))?$')
PLAY_PATH = re.compile(r'^/play/([A-Za-z0-9._-]+)(/.*)?$')
ROOM_LETTERS = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
ROOM_IDLE = 3600
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.wasm': 'application/wasm', '.data': 'application/octet-stream'}


def discover_web_games():
    games = []
    if not os.path.isdir(BUILDS_DIR):
        return games
    for entry in sorted(os.listdir(BUILDS_DIR)):
        if not entry.startswith('web-'):
            continue
        name = entry[4:]
        build_dir = os.path.join(BUILDS_DIR, entry)
        if not os.path.isfile(os.path.join(build_dir, 'ps2web.html')):
            continue
        game_dir = os.path.join(GAMES_DIR, name)
        disc_path = os.path.join(game_dir, 'disc.iso')
        disc_size = os.path.getsize(disc_path) if os.path.isfile(disc_path) else 0
        boot = ''
        cnf = os.path.join(game_dir, 'disc', 'SYSTEM.CNF')
        if os.path.isfile(cnf):
            try:
                for line in open(cnf, encoding='ascii', errors='replace'):
                    if line.strip().upper().startswith('BOOT2') and '=' in line:
                        boot = line.split('=', 1)[1].strip().split('\\')[-1].split(';')[0].strip()
                        break
            except OSError:
                pass
        patches = []
        if os.path.isdir(game_dir):
            for fn in sorted(os.listdir(game_dir)):
                if fn.lower().endswith('.pnach') or fn == 'patches.txt':
                    patches.append(fn)
        games.append({
            'name': name,
            'boot': boot or 'unknown',
            'build_dir': build_dir,
            'game_dir': game_dir,
            'disc_path': disc_path if disc_size else None,
            'disc_size': disc_size,
            'patches': patches,
        })
    return games


def render_hub_html():
    games = discover_web_games()
    cards = []
    for g in games:
        name_esc = html.escape(g['name'])
        boot_esc = html.escape(g['boot'])
        if g['disc_size']:
            disc_info = f"Server ISO: {g['disc_size'] / (1 << 30):.2f} GB"
        else:
            disc_info = "No server ISO (pick a local ISO on launch)"
        patch_info = ', '.join(g['patches']) if g['patches'] else 'none (attach optional .pnach on launch)'
        cards.append(f"""
        <div class="card" data-game="{name_esc}">
          <div class="card-head">
            <div>
              <h2>{name_esc}</h2>
              <div class="meta">{boot_esc} &middot; {html.escape(disc_info)}</div>
              <div class="meta">Patches: {html.escape(patch_info)}</div>
            </div>
            <button class="play-btn" type="button" onclick="launchGame('{name_esc}')">Play</button>
          </div>
          <div class="opts">
            <label>Scale
              <select class="opt-scale">
                <option value="1">1x (640&times;512)</option>
                <option value="2">2x (1280&times;1024)</option>
                <option value="3">3x (1920&times;1536)</option>
              </select>
            </label>
            <label>Aspect
              <select class="opt-aspect">
                <option value="4:3">4:3</option>
                <option value="16:9">16:9</option>
              </select>
            </label>
            <label class="chk"><input type="checkbox" class="opt-copy"> 2D canvas copy</label>
          </div>
        </div>""")
    body = '\n'.join(cards) if cards else '<p class="empty">No web builds found in <code>build/web-*</code> yet. Build one with <code>scripts/launcher.py</code> or <code>scripts/port.sh</code>.</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PS2 Web Recomp — Web Launcher</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; min-height: 100vh; background: #0b0d13; color: #e2e7f2; font: 14px/1.5 system-ui, sans-serif; }}
  .wrap {{ max-width: 780px; margin: 0 auto; padding: 32px 20px; }}
  header {{ display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 24px; border-bottom: 1px solid #1e2536; padding-bottom: 14px; }}
  h1 {{ margin: 0; font-size: 22px; }}
  .sub {{ color: #8c9bb8; font-size: 13px; }}
  .card {{ background: #131722; border: 1px solid #242c40; border-radius: 10px; padding: 16px 18px; margin-bottom: 14px; }}
  .card-head {{ display: flex; align-items: center; justify-content: space-between; gap: 16px; }}
  .card h2 {{ margin: 0 0 4px; font-size: 18px; }}
  .meta {{ color: #95a4c2; font-size: 12px; }}
  .opts {{ display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-top: 12px; padding-top: 12px; border-top: 1px solid #1e2536; font-size: 12px; color: #b7c4dd; }}
  select {{ background: #1e2840; color: #fff; border: 1px solid #304166; border-radius: 5px; padding: 4px 8px; margin-left: 6px; }}
  .chk {{ display: flex; align-items: center; gap: 6px; }}
  .play-btn {{ background: #345ea8; color: #fff; border: 0; border-radius: 6px; padding: 9px 20px; font-size: 14px; font-weight: 600; cursor: pointer; }}
  .play-btn:hover {{ background: #4170c2; }}
  .empty {{ color: #95a4c2; background: #131722; border: 1px solid #242c40; border-radius: 10px; padding: 20px; }}
  footer {{ margin-top: 24px; color: #7584a3; font-size: 12px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>PS2 Web Recomp</h1>
      <div class="sub">Web Launcher &middot; local ISO picker &amp; optional patch add-ons on launch</div>
    </div>
    <div class="sub">{len(games)} web build{'s' if len(games) != 1 else ''} ready</div>
  </header>
  {body}
  <footer>Tip: On the game start screen, you can also pick a local <code>.iso</code> or drag-and-drop an optional <code>.pnach</code> patch file.</footer>
</div>
<script>
function launchGame(name) {{
  const card = document.querySelector('.card[data-game="' + name + '"]');
  const scale = card.querySelector('.opt-scale').value;
  const aspect = card.querySelector('.opt-aspect').value;
  const copy = card.querySelector('.opt-copy').checked;
  const q = new URLSearchParams();
  if (scale !== '1') q.set('PS2_SCALE', scale);
  q.set('aspect', aspect);
  if (copy) q.set('copy', '1');
  location.href = '/play/' + encodeURIComponent(name) + '/?' + q.toString();
}}
</script>
</body>
</html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def resolve_context(self):
        raw_path = self.path.split('?', 1)[0]
        if LAUNCHER:
            m = PLAY_PATH.match(raw_path)
            if not m:
                return None, raw_path, None, None, None
            name = m.group(1)
            sub = m.group(2) or '/'
            build_dir = os.path.join(BUILDS_DIR, 'web-' + name)
            game_dir = os.path.join(GAMES_DIR, name)
            disc = os.path.join(game_dir, 'disc.iso')
            return name, sub, build_dir, disc, game_dir
        return None, raw_path, BUILD, DISC, None

    def target(self):
        name, path, build_dir, disc, _game_dir = self.resolve_context()
        if not build_dir or not os.path.isdir(build_dir):
            return None
        if path in ('/', '/index.html'):
            path = '/ps2web.html'
        if path == '/disc.iso':
            return disc if (disc and os.path.isfile(disc)) else None
        if path.endswith('/'):
            path += 'index.html'
        rel = os.path.normpath(path.lstrip('/'))
        if rel.startswith('..') or rel == '.':
            return None
        full = os.path.join(build_dir, rel)
        return full if os.path.isfile(full) else None

    def headers_for(self, path, length, encoding=None, content_type=None):
        self.send_header('Content-Type', content_type or TYPES.get(os.path.splitext(path)[1], 'application/octet-stream'))
        if encoding:
            self.send_header('Content-Encoding', encoding)
            self.send_header('Vary', 'Accept-Encoding')
        self.send_header('Content-Length', str(length))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Embedder-Policy', 'require-corp')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.end_headers()

    def send_json(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def room_get(self, code, me):
        match = re.search(r'after=(\d+)', self.path)
        after = int(match.group(1)) if match else 0
        deadline = time.time() + 20
        with ROOMS_CHANGED:
            while True:
                room = ROOMS.get(code)
                if room is None:
                    self.send_json({'error': 'no such room'}, 404)
                    return
                room['seen'] = time.time()
                inbox = room['inboxes'].setdefault(me, [])
                left = deadline - time.time()
                if len(inbox) > after or left <= 0:
                    messages = inbox[after:]
                    break
                ROOMS_CHANGED.wait(left)
        self.send_json({'messages': messages, 'next': after + len(messages)})

    def do_POST(self):
        match = ROOM_PATH.match(self.path.split('?', 1)[0])
        length = int(self.headers.get('Content-Length', '0'))
        if not match or length > 65536:
            self.send_error(404 if not match else 413)
            return
        body = self.rfile.read(length)
        code, to = match.groups()
        with ROOMS_CHANGED:
            now = time.time()
            for old in [c for c, r in ROOMS.items() if now - r['seen'] > ROOM_IDLE]:
                del ROOMS[old]
            if not code:
                code = ''.join(secrets.choice(ROOM_LETTERS) for _ in range(6))
                while code in ROOMS:
                    code = ''.join(secrets.choice(ROOM_LETTERS) for _ in range(6))
                ROOMS[code] = {'inboxes': {}, 'seen': now}
                result = {'room': code}
            elif code in ROOMS:
                try:
                    message = json.loads(body)
                except ValueError:
                    message = None
                if not isinstance(message, dict):
                    self.send_json({'error': 'bad message'}, 400)
                    return
                ROOMS[code]['inboxes'].setdefault(to, []).append(message)
                ROOMS[code]['seen'] = now
                ROOMS_CHANGED.notify_all()
                result = {}
            else:
                self.send_json({'error': 'no such room'}, 404)
                return
        self.send_json(result)

    def do_HEAD(self):
        path = self.target()
        if not path:
            self.send_error(404)
            return
        self.send_response(200)
        self.headers_for(path, os.path.getsize(path))

    def do_GET(self):
        raw_path = self.path.split('?', 1)[0]
        match = ROOM_PATH.match(raw_path)
        if match and match.group(1):
            self.room_get(*match.groups())
            return
        if LAUNCHER:
            if raw_path in ('/', '/index.html'):
                body = render_hub_html().encode('utf-8')
                self.send_response(200)
                self.headers_for('index.html', len(body), content_type='text/html; charset=utf-8')
                self.wfile.write(body)
                return
            if raw_path == '/api/games':
                self.send_json([{
                    'name': g['name'],
                    'boot': g['boot'],
                    'disc_size': g['disc_size'],
                    'patches': g['patches'],
                } for g in discover_web_games()])
                return
            m = PLAY_PATH.match(raw_path)
            if m and not m.group(2):
                qs = ('?' + self.path.split('?', 1)[1]) if '?' in self.path else ''
                self.send_response(301)
                self.send_header('Location', raw_path + '/' + qs)
                self.end_headers()
                return
        path = self.target()
        if not path:
            self.send_error(404)
            return
        packed = path + '.gz'
        if ('Range' not in self.headers and 'gzip' in self.headers.get('Accept-Encoding', '') and os.path.isfile(packed)
                and os.path.getmtime(packed) >= os.path.getmtime(path)):
            self.send_response(200)
            self.headers_for(path, os.path.getsize(packed), 'gzip')
            with open(packed, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
            return
        size = os.path.getsize(path)
        match = re.match(r'bytes=(\d+)-(\d*)', self.headers.get('Range', ''))
        start, end = 0, size - 1
        if match:
            start = int(match.group(1))
            end = min(int(match.group(2)) if match.group(2) else size - 1, size - 1)
            self.send_response(206)
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        else:
            self.send_response(200)
        self.headers_for(path, end - start + 1)
        with open(path, 'rb') as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(left, 1 << 20))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_PUT(self):
        raw_path = urllib.parse.unquote(self.path.split('?', 1)[0])
        entries_path = ENTRIES
        record_dir = RECORD
        sub_path = raw_path
        if LAUNCHER:
            m = PLAY_PATH.match(raw_path)
            if not m:
                self.send_error(404)
                return
            game_dir = os.path.join(GAMES_DIR, m.group(1))
            sub_path = m.group(2) or '/'
            entries_path = os.path.join(game_dir, 'entries.txt')
            record_dir = os.path.join(game_dir, 'vu1')
        entry = re.match(r'^/entry/((?:[A-Za-z0-9_.-]{1,64}:)?[0-9a-f]{1,8})$', sub_path)
        if entry:
            if not entries_path:
                self.send_error(501)
                return
            with ENTRY_LOCK:
                os.makedirs(os.path.dirname(entries_path), exist_ok=True)
                known = set(open(entries_path).read().split()) if os.path.exists(entries_path) else set()
                if entry.group(1) not in known:
                    with open(entries_path, 'a') as f:
                        f.write(entry.group(1) + '\n')
                    print('recorded entry point', entry.group(1), flush=True)
            self.send_response(201)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        match = re.match(r'^/vu1/([0-9A-F]{16}_[0-9A-F]{4}\.bin)$', sub_path)
        length = int(self.headers.get('Content-Length', '0'))
        if not record_dir or not match or length != 16384:
            self.send_error(501 if not record_dir else 400)
            return
        data = self.rfile.read(length)
        target = os.path.join(record_dir, match.group(1))
        if not os.path.exists(target):
            os.makedirs(record_dir, exist_ok=True)
            with open(target, 'wb') as f:
                f.write(data)
            print('recorded', match.group(1), flush=True)
        self.send_response(201)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, fmt, *args):
        pass


if LAUNCHER:
    print('serving Web Launcher Hub on http://%s:%d/' % (HOST, PORT), flush=True)
else:
    print('serving %s and %s on http://%s:%d/' % (BUILD, DISC, HOST, PORT), flush=True)
http.server.ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
