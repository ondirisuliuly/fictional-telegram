#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
maranatha.org — автоматический донат $0.10 своей виртуальной картой.
Гейтвей: Authorize.Net (inline-поля / hosted iframe / Accept UI лайтбокс).

Файл карт: одна карта на строку, разделитель "|":
    5374652000853759|12|2030|151

Требуется рядом файл stealth.js.

Запуск:
    python main.py --card card.txt --proxy native.cometvpn.com:12323:USER:PASS
    python main.py --card card.txt --proxy-file proxies.txt --attempts 5
    python main.py --card card.txt --line 0 --headed
    python main.py --card card.txt --check
"""

import argparse
import json
import random
import re
import sys
import tempfile
import time
from pathlib import Path

from faker import Faker
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

GIVE_URL = "https://maranatha.org/give/"
DONATE_ENDPOINT = "https://maranatha.org/wp-json/maranatha/v1/donation"

STEALTH_FILE = Path(__file__).with_name("stealth.js")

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

GEOS = {
    "us": ("en-US", "America/New_York"),
    "uk": ("en-GB", "Europe/London"),
    "de": ("de-DE", "Europe/Berlin"),
    "ca": ("en-CA", "America/Toronto"),
    "fr": ("fr-FR", "Europe/Paris"),
    "nl": ("nl-NL", "Europe/Amsterdam"),
}

SCREENS = [(1920, 1080), (1536, 864), (1600, 900), (1366, 768), (2560, 1440), (1680, 1050)]

WEBGL_POOL = [
    ("Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)",
     "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)",
     "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)",
     "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
]

PLUGINS = [
    ["PDF Viewer", "internal-pdf-viewer", "Portable Document Format"],
    ["Chrome PDF Viewer", "internal-pdf-viewer", "Portable Document Format"],
    ["Chromium PDF Viewer", "internal-pdf-viewer", "Portable Document Format"],
    ["Microsoft Edge PDF Viewer", "internal-pdf-viewer", "Portable Document Format"],
    ["WebKit built-in PDF", "internal-pdf-viewer", "Portable Document Format"],
]

MIMES = [
    ["application/pdf", "pdf", "Portable Document Format"],
    ["text/pdf", "pdf", "Portable Document Format"],
]

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-infobars",
    "--disable-dev-shm-usage",
    "--password-store=basic",
    "--use-mock-keychain",
    "--disable-sync",
    "--metrics-recording-only",
    "--mute-audio",
    "--force-color-profile=srgb",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--enforce-webrtc-ip-permission-check",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-ipc-flooding-protection",
    "--disable-features=Translate,TranslateUI,MediaRouter,OptimizationHints",
]

_VER_CACHE = {"v": None}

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


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_card_line(line):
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
    cards = []
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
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


def pick_card(cards, index):
    if index is not None:
        if not (0 <= index < len(cards)):
            sys.exit(f"--line {index} вне диапазона, карт в файле: {len(cards)}")
        return cards[index]
    if len(cards) > 1:
        log(f"В файле {len(cards)} карт — взял случайную")
    return random.choice(cards)


def parse_proxy(raw):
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
        for line in Path(args.proxy_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append(line)
    proxies = [p for p in (parse_proxy(x) for x in items) if p]
    random.shuffle(proxies)
    return proxies


def chromium_version(p):
    if _VER_CACHE["v"]:
        return _VER_CACHE["v"]
    b = p.chromium.launch(headless=True)
    try:
        _VER_CACHE["v"] = b.version
    finally:
        b.close()
    return _VER_CACHE["v"]


def make_fp(args, version):
    geo = GEOS.get(args.geo, GEOS["us"])
    locale, tz = geo
    if args.locale:
        locale = args.locale
    if args.tz:
        tz = args.tz

    langs = []
    for l in (locale, locale.split("-")[0], "en-US", "en"):
        if l not in langs:
            langs.append(l)

    major = version.split(".")[0]
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )
    brands = [
        {"brand": "Chromium", "version": major},
        {"brand": "Google Chrome", "version": major},
        {"brand": "Not?A_Brand", "version": "24"},
    ]

    sw, sh = random.choice(SCREENS)
    vw, vh = sw, max(sh - random.randint(110, 160), 560)
    vendor, renderer = random.choice(WEBGL_POOL)

    return {
        "seed": random.getrandbits(32),
        "ua": ua,
        "appVersion": ua.replace("Mozilla/", ""),
        "fullVersion": version,
        "brands": brands,
        "locale": locale,
        "timezone": tz,
        "languages": langs,
        "acceptLanguage": f"{locale},{locale.split('-')[0]};q=0.9,en;q=0.8",
        "platform": "Win32",
        "hardwareConcurrency": random.choice([4, 8, 8, 12, 16]),
        "deviceMemory": random.choice([4, 8, 8, 16]),
        "webglVendor": vendor,
        "webglRenderer": renderer,
        "plugins": PLUGINS,
        "mimeTypes": MIMES,
        "connection": {
            "rtt": random.choice([50, 75, 100, 150]),
            "downlink": random.choice([7.5, 10.0, 10.0, 15.0]),
            "effectiveType": random.choice(["4g", "4g", "4g", "3g"]),
        },
        "screen": {
            "w": sw, "h": sh,
            "aw": sw, "ah": sh - random.randint(30, 70),
            "vw": vw, "vh": vh,
            "colorDepth": 24,
        },
        "outer": {"w": vw, "h": vh + random.randint(80, 100)},
    }


def load_or_create_fp(profile_dir, args, version):
    fp_file = Path(profile_dir) / "fingerprint.json"
    if fp_file.exists():
        try:
            fp = json.loads(fp_file.read_text(encoding="utf-8"))
            log(f"Fingerprint из профиля: {fp['locale']}/{fp['timezone']}, "
                f"{fp['screen']['w']}x{fp['screen']['h']}")
            return fp
        except Exception:
            log("Fingerprint в профиле битый — генерирую новый")

    fp = make_fp(args, version)
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    fp_file.write_text(json.dumps(fp, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Новый fingerprint: {fp['locale']}/{fp['timezone']}, "
        f"{fp['screen']['w']}x{fp['screen']['h']}, "
        f"cores={fp['hardwareConcurrency']}, ram={fp['deviceMemory']}GB")
    return fp


def stealth_js(fp):
    if not STEALTH_FILE.exists():
        sys.exit(f"Нет файла {STEALTH_FILE.name} рядом со скриптом")
    tpl = STEALTH_FILE.read_text(encoding="utf-8")
    return tpl.replace("__CFG__", json.dumps(fp, ensure_ascii=False))


def open_context(p, fp, proxy, args, profile_dir):
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    lock = profile_dir / "SingletonLock"
    try:
        if lock.is_symlink() and not lock.exists():
            lock.unlink()
    except Exception:
        pass

    ctx = p.chromium.launch_persistent_context(
        str(profile_dir),
        headless=not args.headed,
        proxy=proxy,
        args=LAUNCH_ARGS + [
            f"--lang={fp['locale']}",
            f"--window-size={fp['screen']['w']},{fp['screen']['h'] - 90}",
        ],
        ignore_default_args=["--enable-automation"],
        locale=fp["locale"],
        timezone_id=fp["timezone"],
        viewport={"width": fp["screen"]["vw"], "height": fp["screen"]["vh"]},
        screen={"width": fp["screen"]["w"], "height": fp["screen"]["h"]},
        user_agent=fp["ua"],
        extra_http_headers={"Accept-Language": fp["acceptLanguage"]},
        device_scale_factor=1,
        is_mobile=False,
        has_touch=False,
        color_scheme="light",
        reduced_motion="no-preference",
        java_script_enabled=True,
        accept_downloads=False,
        ignore_https_errors=True,
    )

    if not args.no_stealth:
        ctx.add_init_script(stealth_js(fp))

    ctx.set_default_timeout(30000)

    page = ctx.pages[0] if ctx.pages else ctx.new_page()

    if not args.no_stealth:
        try:
            cdp = ctx.new_cdp_session(page)
            cdp.send(
                "Emulation.setUserAgentOverride",
                {
                    "userAgent": fp["ua"],
                    "acceptLanguage": fp["acceptLanguage"],
                    "platform": fp["platform"],
                    "userAgentMetadata": {
                        "brands": fp["brands"],
                        "fullVersionList": fp["brands"],
                        "fullVersion": fp["fullVersion"],
                        "platform": "Windows",
                        "platformVersion": "10.0.0",
                        "architecture": "x86",
                        "model": "",
                        "mobile": False,
                        "bitness": "64",
                        "wow64": False,
                    },
                },
            )
            cdp.send(
                "Emulation.setHardwareConcurrencyOverride",
                {"hardwareConcurrency": fp["hardwareConcurrency"]},
            )
        except Exception as e:
            log(f"CDP-оверрайд не применился: {e}")

    return ctx, page


def human_move(page):
    try:
        vp = page.viewport_size or {"width": 1440, "height": 900}
        for _ in range(random.randint(2, 4)):
            page.mouse.move(
                random.randint(60, max(vp["width"] - 60, 120)),
                random.randint(60, max(vp["height"] - 60, 120)),
                steps=random.randint(8, 24),
            )
            page.wait_for_timeout(random.randint(80, 220))
    except Exception:
        pass


def human_scroll(page, times=None):
    try:
        for _ in range(times or random.randint(1, 3)):
            page.mouse.wheel(0, random.randint(120, 420))
            page.wait_for_timeout(random.randint(120, 320))
    except Exception:
        pass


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


def add_donation(page, amount):
    log(f"Открываю {GIVE_URL}")
    page.goto(GIVE_URL, wait_until="domcontentloaded")
    page.wait_for_selector(".inline-donation-widget", timeout=30000)

    widget = page.locator(".inline-donation-widget").first
    widget.scroll_into_view_if_needed()
    human_move(page)

    other = widget.locator("[data-inline-donation-other]").first
    if other.count():
        other.click()
        page.wait_for_timeout(random.randint(150, 350))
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


def fill_billing(page, fake):
    classic = page.locator("#billing_first_name").count() > 0
    state = random.choice(US_STATES)

    zipc = re.sub(r"\D", "", fake.postcode())[:5].ljust(5, "0")
    phone = re.sub(r"\D", "", fake.phone_number())[-10:].rjust(10, "5")

    data = {
        "first": fake.first_name(),
        "last": fake.last_name(),
        "addr": fake.street_address(),
        "city": fake.city(),
        "state": state,
        "zip": zipc,
        "email": fake.email(),
        "phone": phone,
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
                page.wait_for_timeout(random.randint(40, 160))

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
                page.wait_for_timeout(random.randint(40, 160))
        try:
            page.locator("#billing-state input, #billing-state").first.fill(state)
            page.keyboard.press("Enter")
        except Exception:
            pass

    log(f"Биллинг: {data['first']} {data['last']}, {data['city']}, {state} {zipc}")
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
    try:
        loc.fill("")
    except Exception:
        pass
    for ch in str(value):
        delay = random.randint(30, 120)
        try:
            loc.press_sequentially(ch, delay=delay)
        except AttributeError:
            loc.type(ch, delay=delay)
        if random.random() < 0.05:
            time.sleep(random.uniform(0.06, 0.18))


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
    page.wait_for_timeout(800)
    human_move(page)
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
                page.wait_for_timeout(1800)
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
                page.wait_for_timeout(1800)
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


def fill_card(page, card):
    try:
        page.locator("#payment, .wc-block-checkout__payment-method, .wc-block-components-radio-control")
        page.locator("#payment, .wc-block-checkout__payment-method").first.scroll_into_view_if_needed()
    except Exception:
        pass
    page.wait_for_timeout(600)
    human_scroll(page, times=1)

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

        page.wait_for_timeout(500)

    shots = Path("shots")
    shots.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(shots / "card_not_found.png"), full_page=True)
    (shots / "card_not_found.html").write_text(page.content(), encoding="utf-8")
    raise RuntimeError("Поля карты Authorize.Net не найдены — см. shots/card_not_found.png")


def _handle_accept_ui(page, card):
    deadline = time.time() + 12
    while time.time() < deadline:
        cont = page.locator(
            "#AcceptUI, iframe[name='AcceptUI'], iframe[id*='AcceptUI'], iframe[id*='accept']"
        ).first
        try:
            visible = cont.count() and cont.is_visible()
        except Exception:
            visible = False
        if visible:
            page.wait_for_timeout(1200)
            sel = None
            try:
                tag = cont.evaluate("e => e.tagName.toLowerCase()")
            except Exception:
                tag = ""
            if tag == "iframe":
                fid = cont.get_attribute("id")
                sel = f'iframe[id="{fid}"]' if fid else "iframe[name='AcceptUI']"
            else:
                inner = cont.locator("iframe").first
                if inner.count():
                    iid = inner.get_attribute("id")
                    sel = f'#{iid}' if iid else "#AcceptUI iframe"
            if not sel:
                return False
            fl = page.frame_locator(sel)
            if not _fill_card_scope(fl, card):
                page.wait_for_timeout(600)
                if not _fill_card_scope(fl, card):
                    return False
            log("Заполнил Accept UI")
            sub = _first_visible_in(fl, ACCEPT_SUBMIT_SELS)
            if sub:
                log("Жму Submit внутри Accept UI")
                sub.click()
            return True
        page.wait_for_timeout(400)
    return False


def place_order(page, card):
    btn = first_visible(page, PLACE_SELS, timeout=30000)
    if not btn:
        raise RuntimeError("Кнопка оформления заказа не найдена")

    human_move(page)
    page.wait_for_timeout(random.randint(250, 700))
    log("Жму Place order")
    btn.click()

    if _handle_accept_ui(page, card):
        log("Сработал Accept UI-путь")

    try:
        page.wait_for_url(re.compile(r"order-received"), timeout=90000)
        return True
    except PWTimeout:
        pass

    page.wait_for_timeout(3000)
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

    body = page.inner_text("body")[:4000].lower()
    return any(k in body for k in ("thank you", "order received", "order number"))


def profile_path(base, card, proxy):
    host = "direct"
    if proxy:
        host = re.sub(r"[^A-Za-z0-9.-]", "", proxy["server"].split("://")[-1].split(":")[0]) or "proxy"
    return Path(base) / f"{card['number'][-4:]}_{host}"


def run_once(playwright, card, proxy, args, shots, fake, attempt, version):
    log(f"--- попытка {attempt}: карта ****{card['number'][-4:]}, "
        f"прокси {proxy['server'] if proxy else 'напрямую'} ---")

    if args.no_profile:
        profile_dir = Path(tempfile.mkdtemp(prefix="fp_"))
    else:
        profile_dir = profile_path(args.profile_dir, card, proxy)

    fp = load_or_create_fp(profile_dir, args, version)
    ctx, page = open_context(playwright, fp, proxy, args, profile_dir)

    try:
        checkout_url = add_donation(page, args.amount)
        log(f"Перехожу на checkout: {checkout_url}")
        page.goto(checkout_url, wait_until="domcontentloaded")

        page.wait_for_selector(
            "input#billing_first_name, input#email, "
            "input[id*='credit-card-number'], iframe[id*='credit-card']",
            timeout=45000,
        )
        page.wait_for_timeout(1500)
        human_move(page)

        fill_billing(page, fake)
        page.wait_for_timeout(random.randint(700, 1500))

        select_card_gateway(page)
        fill_card(page, card)
        page.screenshot(path=str(shots / f"a{attempt}_before.png"), full_page=True)

        ok = place_order(page, card)
        page.wait_for_timeout(2500)
        page.screenshot(path=str(shots / f"a{attempt}_result.png"), full_page=True)

        if ok:
            log(f"УСПЕХ. Донат ${args.amount:.2f} оформлен: {page.url}")
        else:
            log(f"Не подтвердилось, смотри скриншот a{attempt}_result.png")
        return ok

    except PWTimeout as e:
        try:
            page.screenshot(path=str(shots / f"a{attempt}_timeout.png"), full_page=True)
        except Exception:
            pass
        log(f"Таймаут: {e}")
        return False
    except Exception as e:
        try:
            page.screenshot(path=str(shots / f"a{attempt}_error.png"), full_page=True)
            (shots / f"a{attempt}_error.html").write_text(page.content(), encoding="utf-8")
        except Exception:
            pass
        log(f"Ошибка: {e}")
        return False
    finally:
        if args.keep_open and args.headed:
            page.wait_for_timeout(1500)
            input("Enter — закрыть браузер...")
        try:
            ctx.close()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser(description="Донат $0.10 на maranatha.org своей картой")
    ap.add_argument("--card", required=True, help="файл карт: number|MM|YYYY|CVV")
    ap.add_argument("--line", type=int, help="индекс карты в файле (с 0)")
    ap.add_argument("--amount", type=float, default=0.10)
    ap.add_argument("--proxy", help="один прокси host:port:user:pass")
    ap.add_argument("--proxy-file", help="файл со списком прокси")
    ap.add_argument("--attempts", type=int, default=1, help="сколько раз пробовать")
    ap.add_argument("--headed", action="store_true", help="показать окно (нужен X/xvfb)")
    ap.add_argument("--keep-open", action="store_true", help="не закрывать окно")
    ap.add_argument("--shots", default="shots", help="папка скриншотов")
    ap.add_argument("--check", action="store_true", help="только проверить парсинг карт")
    ap.add_argument("--geo", default="us", choices=sorted(GEOS), help="гео-профиль")
    ap.add_argument("--locale", help="переопределить locale")
    ap.add_argument("--tz", help="переопределить timezone")
    ap.add_argument("--profile-dir", default="profiles", help="база папок профилей")
    ap.add_argument("--no-profile", action="store_true", help="временный профиль без сохранения")
    ap.add_argument("--no-stealth", action="store_true", help="отключить JS-патчи и CDP")
    args = ap.parse_args()

    cards = load_cards(args.card)

    if args.check:
        for i, c in enumerate(cards):
            print(f"{i}: {c['number']}  {c['exp_mm']}/{c['exp_yy']}  cvv={c['cvv']}")
        print(f"Всего валидных карт: {len(cards)}")
        return 0

    card = pick_card(cards, args.line)
    proxies = load_proxies(args)
    if proxies:
        log(f"Загружено прокси: {len(proxies)}")

    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)
    fake = Faker("en_US")
    Faker.seed()

    with sync_playwright() as p:
        version = chromium_version(p)
        log(f"Движок Chromium {version}")
        for attempt in range(1, args.attempts + 1):
            proxy = proxies[(attempt - 1) % len(proxies)] if proxies else None
            if run_once(p, card, proxy, args, shots, fake, attempt, version):
                return 0
            if attempt < args.attempts:
                log("Пауза 5 с перед следующей попыткой")
                time.sleep(5)

    log("Все попытки исчерпаны")
    return 1


if __name__ == "__main__":
    sys.exit(main())
