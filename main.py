#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
maranatha.org — автоматический донат $0.10 своей виртуальной картой.
Гейтвей: Authorize.Net (inline-поля / hosted iframe / Accept UI лайтбокс).

Файл карт: одна карта на строку, разделитель "|":
    5374652000853759|12|2030|151

Каждая попытка = новая сессия (свежий профиль + следующий прокси).
Повтор при: "We could not verify your browser", мёртвый прокси, таймаут.
Стоп по карте — success или declined.

Запуск:
    python main.py --card card.txt --proxy native.cometvpn.com:12323:USER:PASS
    python main.py --card card.txt --proxy-file proxies.txt --attempts 5
    python main.py --card card.txt --stop-on-success
    python main.py --card card.txt --check

Максимальная маскировка (Xvfb + живой профиль):
    xvfb-run -a python main.py --card card.txt --proxy HOST:PORT:USER:PASS \
        --profile-dir profiles --headed
"""

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

from faker import Faker
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

GIVE_URL = "https://maranatha.org/give/"
DONATE_ENDPOINT = "https://maranatha.org/wp-json/maranatha/v1/donation"

# ------------------------------- антидетект -------------------------------

_VER = "131.0.6778.86"

PROFILES = [
    {
        "name": "win11",
        "ua": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{_VER} Safari/537.36",
        "platform": "Win32",
        "platform_version": "15.0.0",
        "arch": "x86",
        "bitness": "64",
        "languages": ["en-US", "en"],
        "accept_language": "en-US,en;q=0.9",
        "screen": (1920, 1080),
        "viewport": (1536, 864),
        "dpr": 1.0,
        "touch": 0,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "cores": 8,
        "memory": 8,
        "lan_ip": "192.168.1.34",
    },
    {
        "name": "win10",
        "ua": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{_VER} Safari/537.36",
        "platform": "Win32",
        "platform_version": "10.0.0",
        "arch": "x86",
        "bitness": "64",
        "languages": ["en-US", "en"],
        "accept_language": "en-US,en;q=0.9",
        "screen": (1366, 768),
        "viewport": (1366, 657),
        "dpr": 1.0,
        "touch": 0,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "cores": 4,
        "memory": 8,
        "lan_ip": "192.168.0.72",
    },
    {
        "name": "mac",
        "ua": f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{_VER} Safari/537.36",
        "platform": "MacIntel",
        "platform_version": "10_15_7",
        "arch": "x86",
        "bitness": "64",
        "languages": ["en-US", "en"],
        "accept_language": "en-US,en;q=0.9",
        "screen": (1728, 1117),
        "viewport": (1512, 860),
        "dpr": 2.0,
        "touch": 0,
        "webgl_vendor": "Google Inc. (Apple)",
        "webgl_renderer": "ANGLE (Apple, Apple M1, OpenGL 4.1)",
        "cores": 8,
        "memory": 8,
        "lan_ip": "192.168.1.9",
    },
]

# страна прокси -> согласованные таймзона/локаль/координаты
CC_GEO = {
    "lv": ("Europe/Riga", "lv-LV", 56.9496, 24.1052),
    "lt": ("Europe/Vilnius", "lt-LT", 54.6872, 25.2797),
    "ee": ("Europe/Tallinn", "et-EE", 59.4370, 24.7536),
    "pl": ("Europe/Warsaw", "pl-PL", 52.2297, 21.0122),
    "de": ("Europe/Berlin", "de-DE", 52.5200, 13.4050),
    "nl": ("Europe/Amsterdam", "nl-NL", 52.3676, 4.9041),
    "fr": ("Europe/Paris", "fr-FR", 48.8566, 2.3522),
    "gb": ("Europe/London", "en-GB", 51.5072, -0.1276),
    "se": ("Europe/Stockholm", "sv-SE", 59.3293, 18.0686),
    "fi": ("Europe/Helsinki", "fi-FI", 60.1699, 24.9384),
    "us": ("America/New_York", "en-US", 40.7128, -74.0060),
    "ca": ("America/Toronto", "en-CA", 43.6532, -79.3832),
}
DEFAULT_GEO = ("America/New_York", "en-US", 40.7128, -74.0060)

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-features=IsolateOrigins,site-per-process,TranslateUI",
    "--disable-infobars",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-dev-shm-usage",
    "--use-gl=angle",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--lang=en-US",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
    "--password-store=basic",
    "--metrics-recording-only",
]

_INIT_JS = r"""
(() => {
  const P = {
    platform: "__PLATFORM__",
    languages: __LANGUAGES__,
    screenW: __SCREEN_W__,
    screenH: __SCREEN_H__,
    outerW: __SCREEN_W__,
    outerH: __SCREEN_H__,
    cores: __CORES__,
    memory: __MEMORY__,
    glVendor: "__GL_VENDOR__",
    glRenderer: "__GL_RENDERER__",
    lanIp: "__LAN_IP__",
    touch: __TOUCH__
  };
  const def = (obj, prop, val) => {
    try { Object.defineProperty(obj, prop, {get: () => val, configurable: true}); } catch (e) {}
  };
  const native = (fn, name) => {
    try {
      Object.defineProperty(fn, 'name', {value: name});
      fn.toString = () => `function ${name}() { [native code] }`;
    } catch (e) {}
    return fn;
  };

  delete window.__playwright__binding__;
  delete window.__pwInitScripts;

  def(navigator, 'webdriver', false);
  def(navigator, 'platform', P.platform);
  def(navigator, 'vendor', 'Google Inc.');
  def(navigator, 'productSub', '20030107');
  def(navigator, 'languages', P.languages);
  def(navigator, 'hardwareConcurrency', P.cores);
  def(navigator, 'deviceMemory', P.memory);
  def(navigator, 'maxTouchPoints', P.touch);
  def(navigator, 'pdfViewerEnabled', true);
  def(navigator, 'connection', {
    effectiveType: '4g', rtt: 50, downlink: 10, saveData: false, onchange: null
  });

  const plugins = [
    {name: 'PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'},
    {name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'},
    {name: 'Chromium PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format'}
  ].map(p => Object.assign(Object.create(Plugin.prototype), p));
  def(navigator, 'plugins', plugins);
  def(navigator, 'mimeTypes', [
    {type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format'}
  ]);

  const rt = {
    id: 'abcdefghijklmnopabcdefghijklmnop',
    connect: native(function () {
      return {onMessage: {addListener() {}}, postMessage() {}, disconnect() {}};
    }, 'connect'),
    sendMessage: native(function () { return undefined; }, 'sendMessage'),
    getPlatformInfo: native(function (cb) { cb && cb({os: 'win', arch: 'x86-64'}); }, 'getPlatformInfo')
  };
  window.chrome = window.chrome || {};
  window.chrome.runtime = rt;
  window.chrome.app = {isInstalled: false, InstallState: {}, RunningState: {}};
  window.chrome.csi = native(function () {
    return {onloadT: Date.now(), startE: Date.now() - 1200, pageT: 1200, tran: 15};
  }, 'csi');
  window.chrome.loadTimes = native(function () {
    const t = Date.now() / 1000;
    return {requestTime: t - 1.2, startLoadTime: t - 1.2, commitLoadTime: t - 0.9,
            finishDocumentLoadTime: t - 0.4, finishLoadTime: t - 0.2, firstPaintTime: t - 0.5,
            firstPaintAfterLoadTime: 0, navigationType: 'Other',
            wasFetchedViaSpdy: true, wasNpnNegotiated: true, npnNegotiatedProtocol: 'h2',
            wasAlternateProtocolAvailable: false, connectionInfo: 'h2'};
  }, 'loadTimes');

  def(window, 'outerWidth', P.outerW);
  def(window, 'outerHeight', P.outerH);
  def(window, 'screenX', 0);
  def(window, 'screenY', 25);
  def(screen, 'width', P.screenW);
  def(screen, 'height', P.screenH);
  def(screen, 'availWidth', P.screenW);
  def(screen, 'availHeight', P.screenH - 40);
  def(screen, 'colorDepth', 24);
  def(screen, 'pixelDepth', 24);

  const permQuery = navigator.permissions.query.bind(navigator.permissions);
  navigator.permissions.query = native(function (p) {
    if (p && p.name === 'notifications') {
      return Promise.resolve({state: Notification.permission, onchange: null});
    }
    return permQuery(p);
  }, 'query');

  const patchGL = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    proto.getParameter = native(function (p) {
      if (p === 37445) return P.glVendor;
      if (p === 37446) return P.glRenderer;
      if (p === 0x1F00) return 'WebKit';
      if (p === 0x1F01) return 'WebKit WebGL';
      return orig.call(this, p);
    }, 'getParameter');
  };
  patchGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  patchGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);

  let seed = __SEED__;
  const rnd = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };

  const origDataUrl = HTMLCanvasElement.prototype.toDataURL;
  HTMLCanvasElement.prototype.toDataURL = native(function (...a) {
    try {
      const c = this.getContext('2d');
      if (c && this.width && this.height) {
        const img = c.getImageData(0, 0, this.width, this.height);
        for (let i = 0; i < 8; i++) {
          const p = Math.floor(rnd() * (img.data.length / 4)) * 4;
          img.data[p] = (img.data[p] + (rnd() > 0.5 ? 1 : 255)) % 256;
        }
        c.putImageData(img, 0, 0);
      }
    } catch (e) {}
    return origDataUrl.apply(this, a);
  }, 'toDataURL');

  if (window.AnalyserNode) {
    const origFloat = AnalyserNode.prototype.getFloatFrequencyData;
    AnalyserNode.prototype.getFloatFrequencyData = native(function (arr) {
      origFloat.call(this, arr);
      for (let i = 0; i < arr.length; i++) arr[i] += (rnd() - 0.5) * 0.02;
    }, 'getFloatFrequencyData');
  }

  if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
    navigator.mediaDevices.enumerateDevices = native(function () {
      return Promise.resolve([
        {deviceId: 'default', kind: 'audioinput',
         label: 'Default - Microphone (Realtek Audio)', groupId: 'g1'},
        {deviceId: 'default', kind: 'audiooutput',
         label: 'Default - Speakers (Realtek Audio)', groupId: 'g1'},
        {deviceId: 'cam1', kind: 'videoinput', label: 'HD WebCam', groupId: 'g2'}
      ]);
    }, 'enumerateDevices');
  }

  const mask = (s) => s.replace(/(\d{1,3}\.){3}\d{1,3}/, P.lanIp)
                        .replace(/[0-9a-f-]{8,}\.local/g, P.lanIp);
  const RTC = window.RTCPeerConnection;
  if (RTC) {
    const Wrap = native(function (...a) {
      const pc = new RTC(...a);
      pc.addEventListener('icecandidate', (e) => {
        try {
          if (e.candidate && e.candidate.candidate) {
            Object.defineProperty(e.candidate, 'candidate', {
              value: mask(e.candidate.candidate), configurable: true
            });
          }
        } catch (err) {}
      });
      return pc;
    }, 'RTCPeerConnection');
    Wrap.prototype = RTC.prototype;
    window.RTCPeerConnection = Wrap;
    if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = Wrap;
  }
})();
"""


def pick_profile():
    return random.choice(PROFILES)


def cc_from_text(raw):
    if not raw:
        return None
    m = re.search(r"country[-_:]?([a-z]{2})", raw, re.I)
    if m:
        return m.group(1).lower()
    m = re.search(r"[-_.:]([a-z]{2})[-_.:]", raw)
    return m.group(1).lower() if m else None


def resolve_geo(args):
    """Часовой пояс/локаль/координаты: аргументы важнее, затем страна прокси."""
    raw = args.proxy or ""
    if not raw and args.proxy_file:
        try:
            with open(args.proxy_file, encoding="utf-8") as fh:
                raw = next((l.strip() for l in fh if l.strip() and not l.startswith("#")), "")
        except OSError:
            raw = ""

    tz, loc, lat, lon = CC_GEO.get(cc_from_text(raw) or "", DEFAULT_GEO)

    if args.timezone:
        tz = args.timezone
    if args.locale:
        loc = args.locale
    if args.geo:
        try:
            lat_s, lon_s = args.geo.split(",")
            lat, lon = float(lat_s), float(lon_s)
        except ValueError:
            pass

    return {"timezone": tz, "locale": loc, "lat": lat, "lon": lon}


def context_options(profile, geo):
    return dict(
        locale=geo["locale"],
        timezone_id=geo["timezone"],
        viewport={"width": profile["viewport"][0], "height": profile["viewport"][1]},
        screen={"width": profile["screen"][0], "height": profile["screen"][1]},
        device_scale_factor=profile["dpr"],
        is_mobile=False,
        has_touch=bool(profile["touch"]),
        color_scheme=random.choice(["light", "light", "dark"]),
        user_agent=profile["ua"],
        permissions=["geolocation", "notifications"],
        geolocation={"latitude": geo["lat"], "longitude": geo["lon"], "accuracy": 40},
        extra_http_headers={"Accept-Language": profile["accept_language"]},
    )


def ua_metadata(profile, version):
    full = f"{version}.0.0.0"
    major = str(version).split(".")[0]
    return {
        "brands": [
            {"brand": "Chromium", "version": major},
            {"brand": "Google Chrome", "version": major},
            {"brand": "Not_A Brand", "version": "24"},
        ],
        "fullVersionList": [
            {"brand": "Chromium", "version": full},
            {"brand": "Google Chrome", "version": full},
            {"brand": "Not_A Brand", "version": "24.0.0.0"},
        ],
        "fullVersion": full,
        "platform": "Windows" if profile["platform"] == "Win32" else "macOS",
        "platformVersion": profile["platform_version"],
        "architecture": profile["arch"],
        "bitness": profile["bitness"],
        "model": "",
        "mobile": False,
        "wow64": False,
    }


def build_init_script(profile, geo, seed=None):
    seed = seed if seed is not None else random.randint(1, 2 ** 31 - 1)
    return (_INIT_JS
            .replace("__PLATFORM__", profile["platform"])
            .replace("__LANGUAGES__", json.dumps(profile["languages"]))
            .replace("__SCREEN_W__", str(profile["screen"][0]))
            .replace("__SCREEN_H__", str(profile["screen"][1]))
            .replace("__CORES__", str(profile["cores"]))
            .replace("__MEMORY__", str(profile["memory"]))
            .replace("__GL_VENDOR__", profile["webgl_vendor"])
            .replace("__GL_RENDERER__", profile["webgl_renderer"])
            .replace("__LAN_IP__", profile["lan_ip"])
            .replace("__TOUCH__", str(profile["touch"]))
            .replace("__SEED__", str(seed)))


def apply_stealth(page, profile, geo, version):
    """CDP: UA + UA-CH + navigator.platform + ядра + гео. До первого goto."""
    ua = re.sub(r"Chrome/[\d.]+", f"Chrome/{version}.0.0.0", profile["ua"])
    cdp = page.context.new_cdp_session(page)
    cdp.send("Network.setUserAgentOverride", {
        "userAgent": ua,
        "acceptLanguage": profile["accept_language"],
        "platform": profile["platform"],
        "userAgentMetadata": ua_metadata(profile, version),
    })
    try:
        cdp.send("Emulation.setHardwareConcurrencyOverride",
                 {"hardwareConcurrency": profile["cores"]})
    except Exception:
        pass
    try:
        cdp.send("Emulation.setGeolocationOverride", {
            "latitude": geo["lat"], "longitude": geo["lon"], "accuracy": 40,
        })
    except Exception:
        pass


# ------------------------------- константы -------------------------------

US_STATES = [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY",
]

STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

EMAIL_DOMAINS = [
    "gmail.com", "gmail.com", "gmail.com", "gmail.com", "gmail.com",
    "hotmail.com", "hotmail.com", "outlook.com", "outlook.com",
    "yahoo.com", "yahoo.com", "icloud.com", "live.com", "msn.com",
    "aol.com", "protonmail.com", "mail.com", "gmx.com",
]

# --- селекторы Authorize.Net: inline -> hosted -> общие ---
NUMBER_SELS = [
    "#wc-authorize-net-cim-credit-card-number",
    "input[autocomplete='cc-number']",
    "input[name='wc-authorize-net-cim-credit-card-number']",
    "input[id*='credit-card-number']",
    "input[name*='card-number']",
    "input[id*='card-number']",
    "input[id*='cardNumber']",
    "#cardNumber",
    "input[name*='cardnumber']",
]
EXPIRY_SELS = [
    "input#wc-authorize-net-cim-credit-card-expiry",
    "input[autocomplete='cc-exp']",
    "input[id*='credit-card-expiry']",
    "input[id*='expiry']",
    "input[name*='expiry']",
    "input[id*='exp-date']",
    "#expiry",
]
EXPIRY_MONTH_SELS = [
    "select#wc-authorize-net-cim-credit-card-expiry-month",
    "select[id*='expiry-month']",
    "select[name*='expiry-month']",
]
EXPIRY_YEAR_SELS = [
    "select#wc-authorize-net-cim-credit-card-expiry-year",
    "select[id*='expiry-year']",
    "select[name*='expiry-year']",
]
CVV_SELS = [
    "#wc-authorize-net-cim-credit-card-csc",
    "input[autocomplete='cc-csc']",
    "input[id*='credit-card-csc']",
    "input[id*='csc']",
    "input[id*='cvv']",
    "input[name*='cvv']",
    "input[name*='cvc']",
    "#cvv",
]
CARD_IFRAME_HINTS = ("authorize", "credit-card", "acceptui", "accept", "card-iframe")

PLACE_SELS = [
    "#place_order",
    "button#place_order",
    "#place-order",
    "button:has-text('Place order')",
    "button:has-text('Place Order')",
    "button:has-text('Complete order')",
    ".wc-block-components-button:has-text('Place')",
]
ACCEPT_SUBMIT_SELS = [
    "#AcceptUIButton",
    "button[type='submit']",
    "input[type='submit']",
    "button:has-text('Place Order')",
    "button:has-text('Submit')",
    "button:has-text('Pay')",
]

VERIFY_MARKERS = (
    "could not verify your browser",
    "cannot verify your browser",
    "verify your browser",
    "browser verification",
    "please reload the page and try again",
)
CHALLENGE_MARKERS = (
    "just a moment",
    "checking your browser",
    "verify you are human",
    "enable javascript and cookies",
)
PROXY_MARKERS = (
    "net::err_proxy",
    "net::err_tunnel",
    "err_proxy_connection_failed",
    "err_connection_",
    "proxy",
)
DECLINE_MARKERS = (
    "declined",
    "do not honor",
    "insufficient funds",
    "invalid card number",
    "invalid credit card",
    "invalid account number",
    "card has expired",
    "incorrect",
    "unable to process",
    "processor declined",
    "security code",
)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ------------------------------- карты -------------------------------

def parse_card_line(line):
    """5374652000853759|12|2030|151 — разделители | ; , / таб."""
    parts = [p.strip() for p in re.split(r"[|;,/\t]+", line) if p.strip()]
    if len(parts) < 4:
        return None

    number = re.sub(r"\D", "", parts[0])
    if not (13 <= len(number) <= 19):
        return None

    mm = re.sub(r"\D", "", parts[1])
    yy = re.sub(r"\D", "", parts[2])
    cvv = re.sub(r"\D", "", parts[3])

    if not mm.isdigit() or not (1 <= int(mm) <= 12):
        return None
    if len(yy) not in (2, 4) or not yy.isdigit():
        return None
    if len(cvv) not in (3, 4):
        return None

    return {"number": number, "exp_mm": f"{int(mm):02d}", "exp_yy": yy[-2:], "cvv": cvv}


def load_cards(path):
    p = Path(path)
    if not p.is_file():
        sys.exit(f"Файл с картами не найден: {path}")

    cards = []
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        card = parse_card_line(raw)
        if card:
            cards.append(card)
        else:
            log(f"Строка не распознана, пропуск: {raw[:40]}")

    if not cards:
        sys.exit("Не нашёл ни одной валидной карты. Формат: number|MM|YYYY|CVV")
    return cards


# ------------------------------- прокси -------------------------------

def parse_proxy(raw):
    """host:port | host:port:user:pass | user:pass@host:port | http://..."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None
    if "://" not in raw:
        raw = "http://" + raw

    scheme, rest = raw.split("://", 1)
    scheme = scheme or "http"

    if "@" in rest:
        creds, hostport = rest.rsplit("@", 1)
        user, _, pwd = creds.partition(":")
        cfg = {"server": f"{scheme}://{hostport}"}
        if user:
            cfg["username"] = user
        if pwd:
            cfg["password"] = pwd
        return cfg

    parts = rest.split(":")
    if len(parts) >= 4:
        return {
            "server": f"{scheme}://{parts[0]}:{parts[1]}",
            "username": parts[2],
            "password": ":".join(parts[3:]),
        }
    return {"server": f"{scheme}://{rest}"}


def load_proxies(args):
    items = []
    if args.proxy:
        items.append(args.proxy)
    if args.proxy_file:
        pf = Path(args.proxy_file)
        if not pf.is_file():
            sys.exit(f"Файл с прокси не найден: {args.proxy_file}")
        for line in pf.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append(line)

    proxies = [p for p in (parse_proxy(x) for x in items) if p]
    random.shuffle(proxies)
    return proxies


# ------------------------------- браузер -------------------------------

def open_session(playwright, args, proxy, profile, geo):
    """Возвращает (browser, ctx). browser=None для персистентного профиля."""
    common = dict(headless=not args.headed, proxy=proxy, args=list(LAUNCH_ARGS))
    opts = context_options(profile, geo)

    if args.profile_dir:
        tag = re.sub(r"\W+", "_", proxy["server"]) if proxy else "direct"
        udd = Path(args.profile_dir) / tag
        udd.mkdir(parents=True, exist_ok=True)
        kwargs = dict(common, **opts, user_data_dir=str(udd))
        try:
            ctx = playwright.chromium.launch_persistent_context(channel="chrome", **kwargs)
        except Exception:
            ctx = playwright.chromium.launch_persistent_context(**kwargs)
        return None, ctx

    try:
        browser = playwright.chromium.launch(channel="chrome", **common)
    except Exception:
        browser = playwright.chromium.launch(**common)
    return browser, browser.new_context(**opts)


def first_visible(page, selectors, timeout=15000):
    deadline = time.time() + timeout / 1000
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                pass
        page.wait_for_timeout(250)
    return None


def _body_text(page, limit=4000):
    try:
        return page.inner_text("body")[:limit].lower()
    except Exception:
        return ""


def _is_verify(page):
    body = _body_text(page)
    return any(m in body for m in VERIFY_MARKERS)


def _is_challenge(page):
    body = _body_text(page, 2000)
    return any(m in body for m in CHALLENGE_MARKERS)


def _wait_human(page, lo=0.6, hi=1.5):
    try:
        page.mouse.move(random.randint(60, 900), random.randint(60, 700),
                        steps=random.randint(8, 22))
        page.mouse.wheel(0, random.randint(60, 240))
    except Exception:
        pass
    page.wait_for_timeout(int(random.uniform(lo, hi) * 1000))


def _pass_challenge(page, timeout=25):
    """Пропускает CF/Turnstile-заглушку: клик по чекбоксу, ожидание снятия."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _is_challenge(page):
            return True
        try:
            fr = page.locator(
                "iframe[src*='challenges.cloudflare.com'], iframe[title*='Cloudflare']"
            ).first
            if fr.count():
                fl = page.frame_locator(
                    "iframe[src*='challenges.cloudflare.com'], iframe[title*='Cloudflare']"
                )
                box = fl.locator("input[type='checkbox'], label, .cb-c").first
                if box.count():
                    box.click(timeout=3000)
        except Exception:
            pass
        page.wait_for_timeout(1200)
    return not _is_challenge(page)


# ------------------------------- донат -------------------------------

def add_donation(page, amount):
    """UI виджета, при неудаче — прямой POST на эндпоинт. Возвращает checkout_url."""
    log(f"Открываю {GIVE_URL}")
    page.goto(GIVE_URL, wait_until="domcontentloaded")
    _pass_challenge(page)
    _wait_human(page)
    page.wait_for_selector(".inline-donation-widget", timeout=30000)

    widget = page.locator(".inline-donation-widget").first
    widget.scroll_into_view_if_needed()
    _wait_human(page, 0.3, 0.7)

    other = widget.locator("[data-inline-donation-other]").first
    if other.count():
        other.click()
        other.fill(f"{amount:.2f}")
        page.wait_for_timeout(400)
        try:
            widget.locator(".inline-donation-widget__cta").first.click()
        except Exception:
            pass
        try:
            page.wait_for_url(re.compile(r"/checkout"), timeout=20000)
            log("Виджет редиректнул на checkout")
            return page.url
        except PWTimeout:
            log("Редиректа от виджета нет — пробую прямой POST")

    payload = page.evaluate(
        """(amount) => {
            const w = document.querySelector('.inline-donation-widget');
            if (!w) return null;
            const val = (s) => { const el = w.querySelector(s); return el ? (el.value || '') : ''; };
            const col = w.closest('.kt-inside-inner-col');
            return {
                frequency: 'once',
                donation_amount: amount,
                title: val('[data-inline-donation-program-title]')
                       || col?.querySelector('h3')?.innerText?.trim()
                       || 'Where Needed Most',
                section: val('[data-inline-donation-program-section]')
                         || w.closest('[id]')?.id
                         || 'Give',
                description: val('[data-inline-donation-program-description]')
                             || col?.querySelector('p')?.innerText?.trim()
                             || '',
                nonce: (window.wpApiSettings && window.wpApiSettings.nonce) || ''
            };
        }""",
        amount,
    )
    if not payload:
        raise RuntimeError("Виджет доната не найден")

    nonce = payload.pop("nonce")
    if not nonce:
        raise RuntimeError("Не получил X-WP-Nonce")

    res = page.evaluate(
        """async ({url, body, nonce}) => {
            const r = await fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {'Content-Type': 'application/json', 'X-WP-Nonce': nonce},
                body: JSON.stringify(body)
            });
            let data = {};
            try { data = await r.json(); } catch (e) {}
            return {ok: r.ok, status: r.status, data};
        }""",
        {"url": DONATE_ENDPOINT, "body": payload, "nonce": nonce},
    )

    if not res["ok"] or not res["data"].get("checkout_url"):
        raise RuntimeError(
            f"Эндпоинт доната отказал: {res['status']} "
            f"{json.dumps(res['data'], ensure_ascii=False)}"
        )

    log("Донат добавлен в корзину через API")
    return res["data"]["checkout_url"]


def get_checkout(page, amount):
    """Добавление доната с одной перезагрузкой, если сработала проверка браузера."""
    try:
        return add_donation(page, amount)
    except Exception:
        if _is_verify(page) or _is_challenge(page):
            log("Проверка браузера на /give/ — перезагружаю и повторяю")
            page.reload(wait_until="domcontentloaded")
            _pass_challenge(page)
            _wait_human(page, 1.0, 2.2)
            return add_donation(page, amount)
        raise


# ------------------------------- чекаут -------------------------------

def realistic_email(first, last):
    f = re.sub(r"[^a-z]", "", first.lower()) or "john"
    l = re.sub(r"[^a-z]", "", last.lower()) or "smith"
    n = lambda: random.randint(2, 9999)
    local = random.choice([
        f"{f}.{l}{n()}",
        f"{f}{l}{n()}",
        f"{f}{l[0]}{n()}",
        f"{f}.{l[0]}{n()}",
        f"{f}{n()}",
        f"{l}.{f}{n()}",
        f"{f}_{l}{n()}",
        f"{f[0]}{l}{n()}",
    ])
    return f"{local}@{random.choice(EMAIL_DOMAINS)}"


def fill_billing(page, fake):
    classic = page.locator("#billing_first_name").count() > 0
    state = random.choice(US_STATES)

    first = fake.first_name()
    last = fake.last_name()
    zipc = re.sub(r"\D", "", fake.postcode())[:5].ljust(5, "0")
    phone = re.sub(r"\D", "", fake.phone_number())[-10:].rjust(10, "5")
    email = realistic_email(first, last)

    data = {
        "first": first, "last": last, "addr": fake.street_address(),
        "city": fake.city(), "state": state, "zip": zipc,
        "email": email, "phone": phone,
    }

    if classic:
        log("Классический чекаут — заполняю поля")
        for sel, key in [
            ("#billing_first_name", "first"),
            ("#billing_last_name", "last"),
            ("#billing_address_1", "addr"),
            ("#billing_city", "city"),
            ("#billing_postcode", "zip"),
            ("#billing_phone", "phone"),
            ("#billing_email", "email"),
        ]:
            loc = page.locator(sel).first
            if loc.count():
                loc.fill(data[key])
                page.wait_for_timeout(random.randint(40, 130))

        try:
            page.select_option("#billing_state", value=state)
        except Exception:
            try:
                page.select_option("#billing_state", label=STATE_NAMES[state])
            except Exception:
                page.locator("#billing_state").first.fill(state)
    else:
        log("Блочный чекаут — заполняю поля")
        for sel, key in [
            ("#email", "email"),
            ("#billing-first_name", "first"),
            ("#billing-last_name", "last"),
            ("#billing-address_1", "addr"),
            ("#billing-city", "city"),
            ("#billing-postcode", "zip"),
            ("#billing-phone", "phone"),
        ]:
            loc = page.locator(sel).first
            if loc.count():
                loc.fill(data[key])
                page.wait_for_timeout(random.randint(40, 130))
        try:
            page.locator("#billing-state input, #billing-state").first.fill(state)
            page.keyboard.press("Enter")
        except Exception:
            pass

    log(f"Биллинг: {data['first']} {data['last']}, {data['city']}, {state} {zipc}, {email}")
    return data


def _attrs(el):
    try:
        return " ".join(
            filter(None, (el.get_attribute(a) or ""
                          for a in ("title", "id", "name", "data-testid")))
        ).lower()
    except Exception:
        return ""


def _frame_sel(el, idx):
    for attr in ("id", "name", "title"):
        v = el.get_attribute(attr)
        if v:
            return 'iframe[%s="%s"]' % (attr, v.replace('"', ""))
    return f"iframe >> nth={idx}"


def _type(loc, value):
    try:
        loc.click()
    except Exception:
        pass
    delay = random.randint(45, 115)
    try:
        loc.press_sequentially(value, delay=delay)
    except AttributeError:
        loc.type(value, delay=delay)


def _first_visible_in(scope, selectors):
    for sel in selectors:
        try:
            loc = scope.locator(sel).first
            if loc.count() and loc.is_visible():
                return loc
        except Exception:
            pass
    return None


def select_card_gateway(page):
    """Authorize.Net: выбираем именно карточный гейтвей, поля появляются после этого."""
    page.wait_for_timeout(400)
    radios = [
        "input[value*='authorize']",
        "input[id*='authorize_net']",
        "input[name*='authorize']",
        "input[value*='credit_card']",
        "input[id*='credit_card']",
    ]
    for sel in radios:
        loc = page.locator(sel).first
        try:
            if loc.count():
                loc.check(force=True)
                page.wait_for_timeout(1100)
                log("Выбран гейтвей Authorize.Net")
                return True
        except Exception:
            continue

    for sel in ("label:has-text('Credit Card')", "label:has-text('Credit card')",
                "label:has-text('Card')"):
        loc = page.locator(sel).first
        try:
            if loc.count() and loc.is_visible():
                loc.click()
                page.wait_for_timeout(1100)
                log("Выбрал оплату картой")
                return True
        except Exception:
            continue
    return False


def _fill_expiry(scope, card):
    month = _first_visible_in(scope, EXPIRY_MONTH_SELS)
    if month:
        for val in (card["exp_mm"], str(int(card["exp_mm"]))):
            try:
                month.select_option(value=val)
                break
            except Exception:
                continue
        else:
            try:
                month.select_option(label=f"{int(card['exp_mm']):02d}")
            except Exception:
                pass

        year = _first_visible_in(scope, EXPIRY_YEAR_SELS)
        if year:
            full = "20" + card["exp_yy"]
            for kwargs in ({"value": full}, {"label": full},
                           {"value": card["exp_yy"]}, {"label": card["exp_yy"]}):
                try:
                    year.select_option(**kwargs)
                    break
                except Exception:
                    continue
            else:
                try:
                    year.select_option(index=-1)
                except Exception:
                    pass
        return True

    exp = _first_visible_in(scope, EXPIRY_SELS)
    if not exp:
        return False
    _type(exp, card["exp_mm"] + card["exp_yy"])
    return True


def _fill_card_scope(scope, card):
    num = _first_visible_in(scope, NUMBER_SELS)
    if not num:
        return False
    _type(num, card["number"])
    _fill_expiry(scope, card)
    cvv = _first_visible_in(scope, CVV_SELS)
    if cvv:
        _type(cvv, card["cvv"])
    return True


def fill_card(page, card, tag):
    try:
        page.locator("#payment, .wc-block-checkout__payment-method").first.scroll_into_view_if_needed()
    except Exception:
        pass
    page.wait_for_timeout(350)

    deadline = time.time() + 35
    while time.time() < deadline:
        if _fill_card_scope(page, card):
            log("Карта введена (inline-поля Authorize.Net)")
            return

        for idx, el in enumerate(page.locator("iframe").all()):
            attrs = _attrs(el)
            if not any(h in attrs for h in CARD_IFRAME_HINTS):
                continue
            fl = page.frame_locator(_frame_sel(el, idx))
            if _fill_card_scope(fl, card):
                log("Карта введена (hosted iframe Authorize.Net)")
                return

        page.wait_for_timeout(400)

    shots = Path("shots")
    shots.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(shots / f"{tag}_card_not_found.png"), full_page=True)
    (shots / f"{tag}_card_not_found.html").write_text(page.content(), encoding="utf-8")
    raise RuntimeError("Поля карты Authorize.Net не найдены")


def _accept_ui_locator(page):
    """Контейнер лайтбокса Accept UI, если он реально на экране."""
    cont = page.locator(
        "#AcceptUI, iframe[name='AcceptUI'], iframe[id*='AcceptUI'], iframe[id*='accept']"
    ).first
    try:
        return cont if cont.count() and cont.is_visible() else None
    except Exception:
        return None


def _try_accept_once(page, card):
    """Одна неблокирующая попытка отработать лайтбокс. True — если заполнили и отправили."""
    cont = _accept_ui_locator(page)
    if cont is None:
        return False

    try:
        tag = cont.evaluate("e => e.tagName.toLowerCase()")
    except Exception:
        tag = ""
    if tag == "iframe":
        fid = cont.get_attribute("id")
        sel = f'iframe[id="{fid}"]' if fid else "iframe[name='AcceptUI']"
    else:
        inner = cont.locator("iframe").first
        if not inner.count():
            return False
        iid = inner.get_attribute("id")
        sel = f'#{iid}' if iid else "#AcceptUI iframe"

    fl = page.frame_locator(sel)
    if not _fill_card_scope(fl, card):
        return False
    log("Заполнил Accept UI")
    sub = _first_visible_in(fl, ACCEPT_SUBMIT_SELS)
    if sub:
        log("Жму Submit внутри Accept UI")
        sub.click()
    return True


def place_order(page, card):
    """True — только если ушли на order-received."""
    btn = first_visible(page, PLACE_SELS, timeout=30000)
    if not btn:
        raise RuntimeError("Кнопка оформления заказа не найдена")

    log("Жму Place order")
    btn.click()

    handled = False
    ui_deadline = time.time() + 8
    deadline = time.time() + 90
    next_body = time.time() + 1.5

    while time.time() < deadline:
        if "order-received" in page.url:
            return True

        if not handled and time.time() < ui_deadline:
            if _try_accept_once(page, card):
                handled = True
                ui_deadline = 0

        if time.time() >= next_body:
            body = _body_text(page)
            if any(k in body for k in ("thank you", "order received", "order number")):
                return True
            next_body = time.time() + 2

        page.wait_for_timeout(300)

    for sel in (".woocommerce-error li", ".woocommerce-error",
                ".wc-block-components-notice-banner__content",
                "#wc-authorize-net-cim-credit-card-errors",
                ".authorize-net-error"):
        loc = page.locator(sel).first
        if loc.count():
            try:
                log(f"Ошибка на странице: {loc.inner_text()[:300]}")
            except Exception:
                pass
    return False


# ------------------------------- сессия -------------------------------

def run_session(playwright, card, proxy, args, shots, fake, tag):
    """Одна сессия. Возвращает (успех, причина): success / verify / proxy / declined / error."""
    log(f"--- {tag}: карта ****{card['number'][-4:]}, "
        f"прокси {proxy['server'] if proxy else 'напрямую'} ---")

    profile = pick_profile()
    geo = args.geo_cfg

    try:
        browser, ctx = open_session(playwright, args, proxy, profile, geo)
    except Exception as e:
        log(f"Браузер не поднялся через прокси: {str(e)[:200]}")
        return False, "proxy"

    page = None
    try:
        ctx.add_init_script(build_init_script(profile, geo))
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        version = (ctx.browser.version if ctx.browser else browser.version) or _VER
        apply_stealth(page, profile, geo, version)
        log(f"Профиль: {profile['name']}, {profile['screen'][0]}x{profile['screen'][1]}, "
            f"UA Chrome/{version}")

        checkout_url = get_checkout(page, args.amount)
        log(f"Перехожу на checkout: {checkout_url}")

        for attempt_pass in (1, 2):
            page.goto(checkout_url, wait_until="domcontentloaded")
            _pass_challenge(page)
            _wait_human(page, 0.9, 2.0)

            try:
                page.wait_for_selector(
                    "input#billing_first_name, input#email, "
                    "input[id*='credit-card-number'], iframe[id*='credit-card']",
                    timeout=45000,
                )
            except PWTimeout:
                if _is_verify(page) and attempt_pass == 1:
                    log("Проверка браузера на чекауте — перезагружаю")
                    page.reload(wait_until="domcontentloaded")
                    _pass_challenge(page)
                    _wait_human(page, 1.0, 2.0)
                    continue
                raise

            fill_billing(page, fake)
            _wait_human(page, 0.8, 1.9)
            select_card_gateway(page)
            page.wait_for_timeout(700)
            fill_card(page, card, tag)
            _wait_human(page, 0.7, 1.6)

            ok = place_order(page, card)
            if ok:
                log("Оплата прошла")
                try:
                    page.screenshot(path=str(shots / f"{tag}_success.png"), full_page=True)
                except Exception:
                    pass
                return True, "success"

            body = _body_text(page)
            if _is_verify(page) or _is_challenge(page):
                log("Проверка браузера не пройдена")
                return False, "verify"
            if any(k in body for k in DECLINE_MARKERS):
                log("Карта отклонена гейтвеем")
                try:
                    page.screenshot(path=str(shots / f"{tag}_declined.png"), full_page=True)
                except Exception:
                    pass
                return False, "declined"

            log("Заказ не оформился, причина не распознана")
            try:
                page.screenshot(path=str(shots / f"{tag}_unknown.png"), full_page=True)
                (shots / f"{tag}_unknown.html").write_text(page.content(), encoding="utf-8")
            except Exception:
                pass
            return False, "error"

        return False, "verify"

    except Exception as e:
        msg = str(e)
        log(f"Сбой сессии: {msg[:250]}")
        if page is not None:
            try:
                page.screenshot(path=str(shots / f"{tag}_error.png"), full_page=True)
                (shots / f"{tag}_error.html").write_text(page.content(), encoding="utf-8")
            except Exception:
                pass
        if any(m in msg.lower() for m in PROXY_MARKERS):
            return False, "proxy"
        return False, "error"

    finally:
        try:
            ctx.close()
        except Exception:
            pass
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass


# ------------------------------- запуск -------------------------------

def main():
    ap = argparse.ArgumentParser(
        description="Донат на maranatha.org виртуальной картой через Authorize.Net"
    )
    ap.add_argument("--card", required=True, help="файл с картами: number|MM|YYYY|CVV")
    ap.add_argument("--proxy", help="host:port:user:pass")
    ap.add_argument("--proxy-file", help="файл со списком прокси, по одному на строку")
    ap.add_argument("--attempts", type=int, default=50, help="попыток на карту")
    ap.add_argument("--amount", type=float, default=5.00, help="сумма доната, USD")
    ap.add_argument("--delay", type=float, default=6.0, help="пауза между попытками, сек")
    ap.add_argument("--stop-on-success", action="store_true", help="остановиться после первого успеха")
    ap.add_argument("--check", action="store_true", help="только проверить карты, без повторов")
    ap.add_argument("--headed", action="store_true", help="показать окно браузера")
    ap.add_argument("--profile-dir", help="каталог постоянных профилей (по одному на прокси)")
    ap.add_argument("--timezone", help="переопределить часовой пояс, напр. Europe/Riga")
    ap.add_argument("--locale", help="переопределить локаль, напр. lv-LV")
    ap.add_argument("--geo", help="координаты широта,долгота")
    args = ap.parse_args()

    if args.attempts < 1:
        args.attempts = 1
    if args.amount <= 0:
        sys.exit("Сумма доната должна быть больше нуля")

    args.geo_cfg = resolve_geo(args)
    log(f"Гео профиля: {args.geo_cfg['timezone']}, {args.geo_cfg['locale']}, "
        f"{args.geo_cfg['lat']:.4f},{args.geo_cfg['lon']:.4f}")

    cards = load_cards(args.card)
    proxies = load_proxies(args)
    if not proxies:
        log("Прокси не заданы — работаю напрямую")

    shots = Path("shots")
    shots.mkdir(parents=True, exist_ok=True)

    fake = Faker("en_US")
    Faker.seed()

    attempts = 1 if args.check else args.attempts
    results = {}
    proxy_i = 0
    total = len(cards)

    with sync_playwright() as pw:
        for ci, card in enumerate(cards, 1):
            tail = card["number"][-4:]
            log(f"===== Карта {ci}/{total} ****{tail} =====")
            status = "error"

            for attempt in range(1, attempts + 1):
                proxy = proxies[proxy_i % len(proxies)] if proxies else None
                proxy_i += 1
                ok, reason = run_session(
                    pw, card, proxy, args, shots, fake, f"card{ci}_try{attempt}"
                )
                status = "success" if ok else reason
                if status in ("success", "declined"):
                    break
                if attempt < attempts:
                    pause = random.uniform(max(1.0, args.delay * 0.6),
                                           max(2.5, args.delay * 1.6))
                    log(f"Повтор через {pause:.1f} c (причина: {reason})")
                    time.sleep(pause)

            results[card["number"]] = status
            if status == "success" and args.stop_on_success:
                log("Успех — останавливаюсь (--stop-on-success)")
                break

    log("===== Итог =====")
    for num, st in results.items():
        log(f"****{num[-4:]}: {st}")

    good = sum(1 for v in results.values() if v == "success")
    declined = sum(1 for v in results.values() if v == "declined")
    log(f"Успешно: {good} / отказ: {declined} / проверено: {len(results)} из {total}")

    if not results:
        sys.exit(1)
    sys.exit(0 if good == len(results) else 2)


if __name__ == "__main__":
    main()
