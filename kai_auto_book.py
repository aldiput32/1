#!/usr/bin/env python3
"""
Bot Auto-Booking Tiket Kereta Api (KAI) via Traveloka API + AWS WAF Solver
===========================================================================
Fitur:
  - Search kereta, pilih, booking, payment VA
  - AWS WAF Challenge solver (tanpa browser) untuk bypass payment protection
  - Proxy support
  - Multi penumpang dari file TXT

Usage:
  python kai_auto_book.py                 (pakai data.txt)
  python kai_auto_book.py --file data.txt
  python kai_auto_book.py --template

Install:
  pip install requests rnet pyscrypt structlog cryptography
"""

import base64
import json
import os
import random
import re
import string
import sys
import time
import asyncio
import hashlib
from datetime import datetime

try:
    import requests
except ImportError:
    print("ERROR: pip install requests rnet pyscrypt structlog cryptography")
    sys.exit(1)

# ============================================================
# CONFIG
# ============================================================
BASE_URL = "https://www.traveloka.com/en-id"
BASE_API_URL = "https://www.traveloka.com/api/v2"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/132.0.0.0 Safari/537.36"
)
BOOKING_FEE = 7500
DEFAULT_DATA_FILE = "data.txt"

# AWS WAF Config
AWS_WAF_SDK_URL = "https://d9253bf4bdfd.edge.sdk.awswaf.com/d9253bf4bdfd/1fcfec27aa97"

# Proxy Config
PROXY_URL = "http://hwjgptue-rotate:php0f28h7vtv@p.webshare.io:80"
USE_PROXY = True

# ============================================================
# STASIUN POPULER
# ============================================================
STASIUN_POPULER = {
    "GMR": "GAMBIR", "PSE": "PASAR SENEN", "BD": "BANDUNG",
    "SGU": "SURABAYA GUBENG", "YK": "YOGYAKARTA", "SMT": "SEMARANG TAWANG",
    "SLO": "SOLO BALAPAN", "ML": "MALANG", "CN": "CIREBON",
    "PWK": "PURWOKERTO", "KAC": "KIARACONDONG", "JNG": "JATINEGARA",
    "BOO": "BOGOR", "BKS": "BEKASI", "CKP": "CIKAMPEK",
    "TSM": "TASIKMALAYA", "KTA": "KUTOARJO", "KD": "KEDIRI",
    "BL": "BLITAR", "MN": "MADIUN", "JR": "JEMBER",
    "BA": "BANYUWANGI", "LPN": "LEMPUYANGAN", "SMC": "SEMARANG PONCOL",
    "AK": "SURABAYA PASAR TURI", "TPK": "TANJUNG PRIOK",
    "MRI": "MANGGARAI", "THB": "TEGAL", "PB": "PEKALONGAN",
}

# ============================================================
# METODE PEMBAYARAN VA
# ============================================================
PAYMENT_METHODS = [
    {"scope": "VIRTUAL_ACCOUNT_V2_BCA", "name": "BCA Virtual Account"},
    {"scope": "VIRTUAL_ACCOUNT_V2_BNI", "name": "BNI Virtual Account"},
    {"scope": "VIRTUAL_ACCOUNT_V2_MANDIRI", "name": "Mandiri Virtual Account"},
    {"scope": "VIRTUAL_ACCOUNT_V2_BRI", "name": "BRI Virtual Account"},
    {"scope": "VIRTUAL_ACCOUNT_V2_PERMATA", "name": "Permata Virtual Account"},
    {"scope": "VIRTUAL_ACCOUNT_V2_CIMB_NIAGA", "name": "CIMB Niaga Virtual Account"},
]



# ============================================================
# AWS WAF SOLVER (integrated from Switch3301/Aws-Waf-Solver)
# ============================================================
BWDTH_SIZES = {1: 1024, 2: 10240, 3: 102400, 4: 1048576, 5: 10485760}


def _solve_bandwidth(difficulty):
    sz = BWDTH_SIZES.get(difficulty, 1024)
    return base64.b64encode(b"\x00" * sz).decode()


def _check_zeros(h, difficulty):
    z = 0
    for b in h:
        if b == 0:
            z += 8
        else:
            for i in range(7, -1, -1):
                if (b & (1 << i)) == 0:
                    z += 1
                else:
                    break
            break
    return z >= difficulty


def _solve_pow_sha256(challenge_input, checksum, difficulty):
    base = (challenge_input + checksum).encode()
    for n in range(100000000):
        if _check_zeros(hashlib.sha256(base + str(n).encode()).digest(), difficulty):
            return str(n)
    return "0"


def _solve_pow_scrypt(challenge_input, checksum, difficulty, memory=128):
    import pyscrypt
    combined = challenge_input + checksum
    salt = checksum.encode()
    for n in range(100000000):
        if _check_zeros(pyscrypt.hash(f"{combined}{n}".encode(), salt, memory, 8, 1, 32), difficulty):
            return str(n)
    return "0"


async def solve_aws_waf_token(site=None, ua=None, proxy=None):
    """Solve AWS WAF challenge and return token string."""
    from rnet import Client, Impersonate, Proxy as RProxy
    from waf.crypto import encode, encrypt
    from waf.signal import build_signal
    from waf.metrics import build_metrics

    site = site or "https://www.traveloka.com"
    ua = ua or USER_AGENT
    proxy = proxy or (PROXY_URL if USE_PROXY else None)
    domain = site.split("//")[1].split("/")[0]
    chal_url = AWS_WAF_SDK_URL

    opts = {"impersonate": Impersonate.Chrome132, "cookie_store": True}
    if proxy:
        opts["proxies"] = [RProxy.all(proxy)]
    client = Client(**opts)

    hdrs = {
        "accept": "*/*",
        "accept-language": "en-US,en;q=0.9",
        "origin": site,
        "referer": f"{site}/",
        "sec-ch-ua": '"Not A(Brand";v="24", "Chromium";v="132", "Google Chrome";v="132"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "cross-site",
        "user-agent": ua,
    }

    token = None
    for round_idx in range(2):
        has_token = round_idx > 0
        metrics_list, fp_metrics = build_metrics(has_token=has_token)
        fp = build_signal(f"{site}/", fp_metrics, ua)
        encoded = encode(fp)
        checksum = encoded.split("#")[0]
        encrypted = encrypt(encoded)

        t_inp = time.time()
        resp = await client.get(f"{chal_url}/inputs?client=browser", headers=hdrs)
        inp_latency = round((time.time() - t_inp) * 1000, 1)
        inputs = json.loads(await resp.text())
        challenge = inputs["challenge"]
        decoded = json.loads(base64.b64decode(challenge["input"]))
        ctype = decoded.get("challenge_type", "")
        difficulty = decoded.get("difficulty", 1)

        if has_token:
            metrics_list.insert(0, {"name": "0", "value": inp_latency, "unit": "2"})

        if ctype == "NetworkBandwidth":
            sol_data = _solve_bandwidth(difficulty)
            meta = {
                "challenge": challenge, "solution": None,
                "signals": [{"name": "Zoey", "value": {"Present": encrypted}}],
                "checksum": checksum, "existing_token": None,
                "client": "Browser", "domain": domain, "metrics": metrics_list,
            }
            boundary = "----WebKitFormBoundary" + "".join(
                random.choices("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", k=16))
            parts = [
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"solution_data\"\r\n\r\n{sol_data}",
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"solution_metadata\"\r\n\r\n{json.dumps(meta, separators=(',',':'))}",
                f"--{boundary}--\r\n",
            ]
            body = "\r\n".join(parts)
            ct = f"multipart/form-data; boundary={boundary}"
            endpoint = "mp_verify"
        elif ctype == "HashcashScrypt":
            memory = decoded.get("memory", 128)
            solution = _solve_pow_scrypt(challenge["input"], checksum, difficulty, memory)
            d = {
                "challenge": challenge, "solution": solution,
                "signals": [{"name": "Zoey", "value": {"Present": encrypted}}],
                "checksum": checksum, "existing_token": None,
                "client": "Browser", "domain": domain, "metrics": metrics_list,
            }
            body = json.dumps(d, separators=(",", ":"))
            ct = "text/plain;charset=UTF-8"
            endpoint = "verify"
        else:  # SHA256
            solution = _solve_pow_sha256(challenge["input"], checksum, difficulty)
            d = {
                "challenge": challenge, "solution": solution,
                "signals": [{"name": "Zoey", "value": {"Present": encrypted}}],
                "checksum": checksum, "existing_token": None,
                "client": "Browser", "domain": domain, "metrics": metrics_list,
            }
            body = json.dumps(d, separators=(",", ":"))
            ct = "text/plain;charset=UTF-8"
            endpoint = "verify"

        h2 = {**hdrs, "content-type": ct}
        resp2 = await client.post(f"{chal_url}/{endpoint}", body=body, headers=h2)
        result = json.loads(await resp2.text())
        token = result.get("token", token)

    return token


def get_aws_waf_token():
    """Synchronous wrapper to get AWS WAF token."""
    try:
        token = asyncio.run(solve_aws_waf_token())
        return token
    except Exception as e:
        print(f"[ERROR] AWS WAF solve failed: {e}")
        return None



# ============================================================
# FILE LOADER & VALIDATORS
# ============================================================
def load_data_file(filepath):
    if not os.path.isfile(filepath):
        print(f"\nERROR: File '{filepath}' tidak ditemukan!")
        print("Jalankan: python kai_auto_book.py --template")
        sys.exit(1)

    config = {"tanggal": "", "kereta": "", "kelas": "", "max_harga": ""}
    passengers = []
    current = {}
    passenger_keys = {"title", "nama", "nik", "email", "telepon", "kursi"}
    config_keys = set(config.keys())

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                if current and any(k in current for k in passenger_keys):
                    passengers.append(current)
                    current = {}
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().lower()
            value = value.strip()
            if key in config_keys:
                config[key] = value
            elif key in passenger_keys:
                current[key] = value

    if current and any(k in current for k in passenger_keys):
        passengers.append(current)

    if not passengers:
        print(f"ERROR: Tidak ada data penumpang di file '{filepath}'.")
        sys.exit(1)

    for i, p in enumerate(passengers, 1):
        missing = [k for k in ("title", "nama", "nik", "email", "telepon") if k not in p or not p[k]]
        if "kursi" not in p:
            p["kursi"] = ""
        if missing:
            print(f"ERROR: Penumpang {i} data kurang: {', '.join(missing)}")
            sys.exit(1)
        p["title"] = p["title"].upper()
        if p["title"] not in ("MR", "MRS", "MS"):
            print(f"ERROR: Title penumpang {i} harus MR/MRS/MS")
            sys.exit(1)
        if not (p["nik"].isdigit() and len(p["nik"]) == 16):
            print(f"ERROR: NIK penumpang {i} tidak valid (harus 16 digit)")
            sys.exit(1)

    return config, passengers


def print_data_template():
    print("""# ============================================
# KONFIGURASI BOOKING TIKET KAI
# ============================================
tanggal=2026-06-01
kereta=
kelas=
max_harga=

# ============================================
# DATA PENUMPANG (pisah dengan baris kosong)
# ============================================
title=MR
nama=John Doe
nik=1234567890123456
email=john@email.com
telepon=081234567890
kursi=

# --- Penumpang 2 ---
title=MRS
nama=Jane Doe
nik=6543210987654321
email=jane@email.com
telepon=089876543210
kursi=
""")


def parse_phone_number(phone):
    clean = phone.strip().replace("-", "").replace(" ", "")
    if clean.startswith("+62"):
        return "+62", clean[3:]
    elif clean.startswith("62"):
        return "+62", clean[2:]
    elif clean.startswith("0"):
        return "+62", clean[1:]
    return "+62", clean


def resolve_station(input_str):
    val = input_str.strip().upper()
    if val in STASIUN_POPULER:
        return val
    for code, name in STASIUN_POPULER.items():
        if val == name:
            return code
    matches = [(c, n) for c, n in STASIUN_POPULER.items() if val in n]
    if len(matches) == 1:
        return matches[0][0]
    if len(matches) > 1:
        print(f"\nDitemukan {len(matches)} stasiun cocok:")
        for i, (c, n) in enumerate(matches, 1):
            print(f"  {i}. {n} ({c})")
        while True:
            try:
                idx = int(input(f"Pilih (1-{len(matches)}): ")) - 1
                if 0 <= idx < len(matches):
                    return matches[idx][0]
            except (ValueError, EOFError):
                pass
    return val


def generate_search_id(length=9):
    return "".join(random.choice(string.ascii_uppercase + string.digits) for _ in range(length))


def safe_get(d, key, default=None):
    if not isinstance(d, dict):
        return default
    val = d.get(key, default)
    return val if val is not None else default



# ============================================================
# TRAVELOKA CLIENT (with AWS WAF integration)
# ============================================================
class TravelokaClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json",
            "Origin": "https://www.traveloka.com",
            "Referer": "https://www.traveloka.com/en-id",
            "User-Agent": USER_AGENT,
            "x-route-prefix": "en-id",
        })
        if USE_PROXY and PROXY_URL:
            self.session.proxies = {"http": PROXY_URL, "https": PROXY_URL}
        self._init_session()

    def _init_session(self):
        payload = {
            "clientInterface": "desktop",
            "data": {"client": "MOBILE_WEB", "info": {"User-Agent": USER_AGENT}, "query": {}},
            "context": {}, "fields": [],
        }
        try:
            resp = self.session.post(
                BASE_API_URL + "/user/context/web", json=payload,
                headers={"x-domain": "user"}, timeout=15)
            if resp.status_code == 200:
                print("[OK] Session initialized")
            else:
                print(f"[WARN] Init session: HTTP {resp.status_code}")
        except Exception as e:
            print(f"[ERROR] Init session: {e}")

    def _ensure_waf_token(self):
        """Get AWS WAF token and set as cookie."""
        print("  [WAF] Solving AWS WAF challenge...")
        t0 = time.time()
        token = get_aws_waf_token()
        if token:
            self.session.cookies.set("aws-waf-token", token, domain=".traveloka.com", path="/")
            print(f"  [WAF] Token obtained in {time.time()-t0:.1f}s ({len(token)} chars)")
            return True
        else:
            print("  [WAF] Failed to get token!")
            return False

    def search_trains(self, origin, destination, depart_date, adults=1):
        if isinstance(depart_date, str):
            depart_date = datetime.strptime(depart_date, "%Y-%m-%d").date()
        payload = {
            "fields": [],
            "data": {
                "departureDate": {"day": depart_date.day, "month": depart_date.month, "year": depart_date.year},
                "returnDate": None, "destination": destination.upper(),
                "origin": origin.upper(), "numOfAdult": adults, "numOfInfant": 0,
                "providerType": "KAI", "currency": "IDR",
                "trackingMap": {"utmId": None, "utmEntryTimeMillis": 0},
            },
            "clientInterface": "desktop",
        }
        try:
            resp = self.session.post(
                BASE_API_URL + "/train/search/inventoryv2", json=payload,
                headers={"x-domain": "train"}, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                if "data" in data:
                    return data["data"].get("departTrainInventories", [])
            return None
        except Exception as e:
            print(f"[ERROR] Search: {e}")
            return None

    def pre_booking(self, selected_train, depart_date, tracking_spec):
        if isinstance(depart_date, str):
            depart_date = datetime.strptime(depart_date, "%Y-%m-%d")
        date_str_short = depart_date.strftime("%a, %d %b %Y")
        date_str_long = depart_date.strftime("%A, %d %B %Y")
        fare = safe_get(selected_train, "fare", {})
        currency_val = safe_get(fare, "currencyValue", {})
        selected_price = safe_get(currency_val, "amount", 0)

        payload = {
            "fields": [], "data": {
                "selectedProductSpec": {"trainBookingSpec": {
                    "departDetails": {"trainInventorySummary": selected_train, "departureDateString": date_str_short},
                    "numOfAdult": 1, "numOfInfant": 0,
                    "trackingMap": {"searchId": tracking_spec["searchId"], "utmId": None, "utmEntryTimeMillis": 0},
                    "feSearchFormSpec": {"departureDate": date_str_long, "returnDate": ""},
                }, "productType": "TRAIN"},
                "addOnProductSpecs": [], "trackingSpec": tracking_spec,
                "selectedPrice": {"selectedPrice": {"currency": "IDR", "amount": selected_price, "nullOrEmpty": False}},
                "currency": "IDR", "viewDescriptionContext": {"isUsingStyledVD": True},
            }, "clientInterface": "desktop",
        }
        try:
            resp = self.session.post(
                BASE_API_URL + "/trip/booking/bookingPage", json=payload,
                headers={"x-domain": "trip"}, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                return data.get("data", data)
            elif resp.status_code == 202:
                return "RATE_LIMITED"
            return None
        except Exception as e:
            print(f"[ERROR] Pre-booking: {e}")
            return None

    def create_booking(self, passengers, selected_train, depart_date, tracking_spec, seat_selections=None):
        if isinstance(depart_date, str):
            depart_date = datetime.strptime(depart_date, "%Y-%m-%d")
        date_str_short = depart_date.strftime("%a, %d %b %Y")
        date_str_long = depart_date.strftime("%A, %d %B %Y")
        fare = safe_get(selected_train, "fare", {})
        currency_val = safe_get(fare, "currencyValue", {})
        selected_price = safe_get(currency_val, "amount", 0)
        num_adults = len(passengers)
        total_price = (int(selected_price) + BOOKING_FEE) * num_adults
        contact = passengers[0]
        contact_cc, contact_num = parse_phone_number(contact["telepon"])

        adult_forms = []
        for i, p in enumerate(passengers):
            form = {"travelerForm": {
                "title": p["title"], "name.full": p["nama"],
                "name.regexName": "DEFAULT", "travelerID.type": "KTP", "travelerID.number": p["nik"],
            }}
            if seat_selections and i < len(seat_selections) and seat_selections[i]:
                form["travelerForm"]["seatNumber"] = seat_selections[i]
            adult_forms.append(form)

        payload = {
            "fields": [], "data": {
                "addOnProductSpecs": [],
                "bookingContact": {"formData": {"travelerForm": {
                    "title": "", "name.full": contact["nama"], "name.regexName": "DEFAULT",
                    "phoneNumber": {"countryCode": contact_cc, "phoneNumber": contact_num},
                    "emailAddress": contact["email"],
                }}},
                "createBookingTravelerSpecs": {"adultFormData": adult_forms, "childFormData": [], "infantFormData": []},
                "selectedPrice": {"selectedPrice": {"currency": "IDR", "amount": total_price, "nullOrEmpty": False}},
                "selectedProductSpec": {"trainBookingSpec": {
                    "departDetails": {"trainInventorySummary": selected_train, "departureDateString": date_str_short},
                    "numOfAdult": num_adults, "numOfInfant": 0,
                    "trackingMap": {"searchId": tracking_spec["searchId"], "utmId": None, "utmEntryTimeMillis": 0},
                    "feSearchFormSpec": {"departureDate": date_str_long, "returnDate": ""},
                }, "productType": "TRAIN"},
                "currency": "IDR", "trackingSpec": tracking_spec,
                "createBookingProductSpecificAddOns": [], "createBookingSimpleAddOns": [],
                "createBookingCrossSellAddOns": [], "promptItemContext": None,
            }, "clientInterface": "desktop",
        }
        try:
            resp = self.session.post(
                BASE_API_URL + "/trip/booking/createBooking", json=payload,
                headers={"x-domain": "trip"}, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                if "data" in data:
                    return data["data"]
            return None
        except Exception as e:
            print(f"[ERROR] Booking: {e}")
            return None

    def submit_payment(self, invoice_id, auth, pay_auth, scope, amount):
        """Submit payment with AWS WAF token bypass."""
        # Step 1: Solve AWS WAF challenge first
        if not self._ensure_waf_token():
            print("[WARN] Proceeding without WAF token...")

        callback_url = f"{BASE_URL}/payment/dispatcher?invoiceId={invoice_id}&auth={auth}&productType=TRAIN"
        widget_ctx = base64.b64encode(json.dumps({
            "audio_hash_id": 124.04, "available_screen_resolution": "[1920,1080]",
            "color_depth": 24, "cookies_enabled": True, "hardware_concurrency": 4,
            "indexed_db": True, "is_chrome": True, "languages": '["en-US"]',
            "local_storage": True, "platform": "Win32", "screen_resolution": "1920x1080",
            "session_storage": True, "timezone": "Asia/Jakarta", "timezone_offset": -420,
            "user_agent": USER_AGENT, "vendor": "Google Inc.",
        }).encode()).decode()

        # Try multiple amounts: exact, without fee, with fee
        amounts_to_try = [int(amount)]
        # Also try without booking fee (in case Traveloka doesn't include it)
        if BOOKING_FEE > 0:
            amounts_to_try.append(int(amount) - BOOKING_FEE)
            amounts_to_try.append(int(amount) + BOOKING_FEE)

        for try_amount in amounts_to_try:
            payload = {
                "fields": [], "data": {
                    "auth": auth, "invoiceId": str(invoice_id),
                    "callbackUrl": callback_url, "amount": try_amount,
                    "scope": scope, "token": None, "requestSaveCredential": False,
                    "useRefundBalance": False, "pointsUsedPerBucket": None,
                    "additionalContext": {"widgetContext": widget_ctx},
                    "cardExpMonth": None, "cardExpYear": None, "cardIssuer": None,
                    "cardSecurity": None, "cardType": None, "cvv": None,
                    "name": None, "phone": None, "address": None,
                    "selectedInstallment": None, "additionalNotes": None,
                    "toAttachPaymentFacility": [], "totalEarnedPoint": None,
                    "deviceData": None,
                }, "clientInterface": "desktop",
            }
            try:
                resp = self.session.post(
                    BASE_API_URL + "/payment/submitpayment", json=payload,
                    headers={"x-domain": "payment", "Cache-Control": "no-cache"}, timeout=30)
                print(f"  [PAY] HTTP {resp.status_code} (amount={try_amount:,})")
                if resp.status_code == 200:
                    data = resp.json()
                    if "data" in data:
                        d = data["data"]
                        if isinstance(d, dict):
                            status = d.get("status", "")
                            pay_status = d.get("paymentRequestStatus", "")
                            failure = d.get("failureReason", "")
                            if status == "FAILED" and "AMOUNT" in (failure or "").upper():
                                print(f"  [PAY] Amount {try_amount:,} mismatch, trying next...")
                                continue
                            if status == "FAILED":
                                print(f"  [PAY] GAGAL: {failure or status}")
                                return None
                            if status == "SUCCESS" or pay_status in ("OPEN", "PENDING", "PROCESSING"):
                                d["_payment_ok"] = True
                                return d
                        return data
                elif resp.status_code == 202:
                    print("  [PAY] HTTP 202 - retrying with fresh WAF token...")
                    if self._ensure_waf_token():
                        resp2 = self.session.post(
                            BASE_API_URL + "/payment/submitpayment", json=payload,
                            headers={"x-domain": "payment"}, timeout=30)
                        if resp2.status_code == 200:
                            data = resp2.json()
                            if "data" in data:
                                d = data["data"]
                                if isinstance(d, dict):
                                    d["_payment_ok"] = True
                                return d
                    return None
            except Exception as e:
                print(f"[ERROR] Payment: {e}")
                return None

        return None



# ============================================================
# DISPLAY HELPERS
# ============================================================
def parse_train(raw):
    dept = safe_get(safe_get(raw, "departureTime", {}), "hourMinute", {})
    arr = safe_get(safe_get(raw, "arrivalTime", {}), "hourMinute", {})
    fare = safe_get(safe_get(raw, "fare", {}), "currencyValue", {})
    dh = str(safe_get(dept, "hour", 0)).zfill(2)
    dm = str(safe_get(dept, "minute", 0)).zfill(2)
    ah = str(safe_get(arr, "hour", 0)).zfill(2)
    am = str(safe_get(arr, "minute", 0)).zfill(2)
    amount = safe_get(fare, "amount", 0)
    if isinstance(amount, str):
        amount = int(amount) if amount.isdigit() else 0
    dur = safe_get(raw, "duration", {})
    dur_h = safe_get(dur, "hour", 0)
    dur_m = safe_get(dur, "minute", 0)
    dur_str = f"{dur_h}j{dur_m}m" if dur_h and dur_m else (f"{dur_h}j" if dur_h else f"{dur_m}m")
    return {
        "name": raw.get("trainBrandLabel", "Unknown"),
        "class": raw.get("ticketLabel", ""),
        "subclass": raw.get("subClass", ""),
        "train_number": raw.get("trainNumber", ""),
        "depart": f"{dh}:{dm}", "arrive": f"{ah}:{am}",
        "price": amount,
        "seats": int(raw.get("numSeatsAvailable", 0)),
        "available": raw.get("availability", "").upper() == "AVAILABLE",
        "duration": dur_str, "raw": raw,
    }


def print_train_table(trains):
    if not trains:
        return
    print(f"\n  {'No':>3} | {'Kereta':<30} | {'Kelas':<25} | {'Brgkt':<5} | {'Tiba':<5} | {'Harga':>10} | {'Kursi':>5}")
    print("  " + "-" * 95)
    for i, t in enumerate(trains, 1):
        print(f"  {i:>3} | {t['name'][:30]:<30} | {t['class'][:25]:<25} | {t['depart']:<5} | {t['arrive']:<5} | {t['price']:>10,} | {t['seats']:>5}")
    print()


# ============================================================
# MAIN BOOKING FLOW
# ============================================================
def run_booking(origin_input, dest_input, data_file):
    config, passengers = load_data_file(data_file)
    num_pax = len(passengers)

    origin = resolve_station(origin_input)
    dest = resolve_station(dest_input)
    origin_name = STASIUN_POPULER.get(origin, origin)
    dest_name = STASIUN_POPULER.get(dest, dest)

    tanggal = config.get("tanggal", "")
    if not tanggal:
        tanggal = input("Tanggal keberangkatan (YYYY-MM-DD): ").strip()
    try:
        datetime.strptime(tanggal, "%Y-%m-%d")
    except ValueError:
        print("ERROR: Format tanggal harus YYYY-MM-DD")
        return 1

    filter_kereta = config.get("kereta", "")
    filter_kelas = config.get("kelas", "")
    filter_harga = config.get("max_harga", "")

    print("\n" + "=" * 65)
    print("  Auto-Booking Tiket KAI + AWS WAF Solver")
    print("=" * 65)
    print(f"  Rute     : {origin_name} ({origin}) -> {dest_name} ({dest})")
    print(f"  Tanggal  : {tanggal}")
    print(f"  Qty      : {num_pax} penumpang")
    for i, p in enumerate(passengers, 1):
        print(f"    {i}. {p['title']} {p['nama']}")
    print("=" * 65)

    # Step 1: Search
    client = TravelokaClient()
    print("\n[1/5] Mencari kereta...")
    trains_raw = client.search_trains(origin, dest, tanggal, adults=num_pax)
    if not trains_raw:
        print("Gagal mengambil data.")
        return 1

    trains = [parse_train(t) for t in trains_raw]
    if filter_kereta:
        trains = [t for t in trains if filter_kereta.lower() in t["name"].lower()]
    if filter_kelas:
        trains = [t for t in trains if filter_kelas.lower() in t["class"].lower()]
    if filter_harga:
        trains = [t for t in trains if t["price"] <= int(filter_harga)]

    available = [t for t in trains if t["available"] and t["seats"] >= num_pax]
    if not available:
        print(f"\nTidak ada tiket tersedia untuk {num_pax} penumpang.")
        return 1

    available.sort(key=lambda x: x["depart"])
    print(f"Ditemukan {len(available)} kereta:")
    print_train_table(available)

    # Step 2: Select
    print("[2/5] Pilih kereta...")
    while True:
        try:
            idx = int(input(f"Pilih nomor (1-{len(available)}): ")) - 1
            if 0 <= idx < len(available):
                break
        except (ValueError, EOFError):
            pass
    selected = available[idx]
    print(f"\n  Dipilih: {selected['name']} ({selected['class']})")
    print(f"  Total {num_pax} orang: Rp {(selected['price'] + BOOKING_FEE) * num_pax:,}")

    # Step 3: Seat from data.txt
    seat_selections = [p.get("kursi", "").strip() or None for p in passengers]

    confirm = input("\nLanjut booking? (y/n): ").strip().lower()
    if confirm != "y":
        print("Dibatalkan.")
        return 0

    # Step 4: Pre-booking + Booking
    print("\n[3/5] Pre-booking...")
    tracking_spec = {"contexts": {}, "searchId": generate_search_id(9),
                     "marketingContexts": {"ga_id": None, "fbp": None},
                     "marketingContextCapsule": {}}
    time.sleep(random.uniform(1, 3))

    pre_booking = client.pre_booking(selected["raw"], tanggal, tracking_spec)
    if not pre_booking or pre_booking == "RATE_LIMITED":
        print("Pre-booking gagal.")
        return 1
    if isinstance(pre_booking, dict) and "trackingSpec" in pre_booking:
        tracking_spec = pre_booking["trackingSpec"]
    print("[OK] Pre-booking berhasil")

    print("\n[4/5] Membuat booking...")
    time.sleep(1)
    booking = client.create_booking(passengers, selected["raw"], tanggal, tracking_spec, seat_selections)
    if not booking:
        print("Booking gagal.")
        return 1

    invoice_id = booking.get("invoiceId", "")
    auth = booking.get("auth", "")
    pay_auth = booking.get("payAuth", "")
    if not invoice_id or not auth:
        print("[ERROR] Gagal mendapatkan invoice.")
        return 1

    # Get exact amount from booking response (avoid AMOUNT_NOT_MATCH)
    total_amount = None
    # Try multiple paths where Traveloka returns the exact payment amount
    payment_info = booking.get("paymentInfo", {})
    if isinstance(payment_info, dict):
        total_amount = payment_info.get("totalAmount", None)
        if not total_amount:
            total_amount = payment_info.get("amount", None)
    if not total_amount:
        price_detail = booking.get("priceDetail", {})
        if isinstance(price_detail, dict):
            total_amount = price_detail.get("totalPrice", None)
            if not total_amount:
                tp = price_detail.get("totalPriceValue", {})
                if isinstance(tp, dict):
                    total_amount = tp.get("amount", None)
    if not total_amount:
        selected_price = booking.get("selectedPrice", {})
        if isinstance(selected_price, dict):
            sp = selected_price.get("selectedPrice", selected_price)
            if isinstance(sp, dict):
                total_amount = sp.get("amount", None)
    if not total_amount:
        # Last resort: search deep in booking response
        for key in ("totalPayment", "totalAmount", "payableAmount", "grandTotal"):
            if key in booking:
                val = booking[key]
                if isinstance(val, dict):
                    total_amount = val.get("amount", None)
                else:
                    total_amount = val
                if total_amount:
                    break
    if not total_amount:
        # Fallback to manual calculation
        total_amount = (selected["price"] + BOOKING_FEE) * num_pax
        print(f"[WARN] Using calculated amount (may not match exact)")

    total_amount = int(total_amount)
    print(f"[OK] Booking berhasil! Invoice: {invoice_id}")
    print(f"  Total: Rp {total_amount:,}")
    print(f"  [DEBUG] Booking response keys: {list(booking.keys())}")

    # Step 5: Payment with AWS WAF bypass
    print("\n[5/5] Pembayaran (AWS WAF Solver)...")
    print("\n  Pilih metode pembayaran:")
    for i, m in enumerate(PAYMENT_METHODS, 1):
        print(f"    {i}. {m['name']}")
    while True:
        try:
            pay_idx = int(input(f"\n  Pilih (1-{len(PAYMENT_METHODS)}): ")) - 1
            if 0 <= pay_idx < len(PAYMENT_METHODS):
                break
        except (ValueError, EOFError):
            pass

    chosen = PAYMENT_METHODS[pay_idx]
    print(f"\n  Memproses {chosen['name']}...")

    pay_result = client.submit_payment(invoice_id, auth, pay_auth, chosen["scope"], total_amount)

    payment_url = f"{BASE_URL}/payment/v2/selection?invoiceId={invoice_id}&auth={auth}&payAuth={pay_auth}"

    if pay_result and isinstance(pay_result, dict) and pay_result.get("_payment_ok"):
        print("\n" + "=" * 65)
        print("  PAYMENT BERHASIL DISUBMIT!")
        print("=" * 65)
        print(f"  Bank    : {chosen['name']}")
        print(f"  Amount  : Rp {total_amount:,}")
        req_id = pay_result.get("paymentRequestId", "")
        if req_id:
            print(f"  VA/Ref  : {req_id}")
        print(f"\n  Cek detail VA di link berikut:")
        print(f"  {payment_url}")
        print("=" * 65)
    else:
        print("\n  Payment API gagal. Silakan bayar manual:")
        print(f"  {payment_url}")

    print()
    return 0


# ============================================================
# MAIN
# ============================================================
def main():
    data_file = DEFAULT_DATA_FILE

    if len(sys.argv) >= 3 and sys.argv[1] in ("--file", "-f"):
        data_file = sys.argv[2]
    elif len(sys.argv) == 2 and sys.argv[1] == "--template":
        print_data_template()
        return
    elif len(sys.argv) == 2 and sys.argv[1] in ("--help", "-h"):
        print("""
Auto-Booking Tiket KAI + AWS WAF Solver
========================================
Usage:
  python kai_auto_book.py                 (pakai data.txt)
  python kai_auto_book.py --file xxx.txt
  python kai_auto_book.py --template
  python kai_auto_book.py --test-waf      (test WAF solver)

Install:
  pip install requests rnet pyscrypt structlog cryptography
""")
        return
    elif len(sys.argv) == 2 and sys.argv[1] == "--test-waf":
        print("Testing AWS WAF solver...")
        t0 = time.time()
        token = get_aws_waf_token()
        if token:
            print(f"[OK] Token: {token[:60]}...")
            print(f"     Length: {len(token)} chars")
            print(f"     Time: {time.time()-t0:.2f}s")
        else:
            print("[FAILED] Could not get token")
        return

    print("\n" + "=" * 65)
    print("  Auto-Booking Tiket KAI + AWS WAF Solver")
    print(f"  Data file: {os.path.abspath(data_file)}")
    print("=" * 65)
    print("\nKode stasiun: GMR=Gambir, PSE=Pasar Senen, BD=Bandung,")
    print("  SGU=Surabaya Gubeng, YK=Yogyakarta, SMT=Semarang Tawang, dll\n")

    asal = input("Stasiun ASAL: ").strip()
    if not asal:
        sys.exit(1)
    tujuan = input("Stasiun TUJUAN: ").strip()
    if not tujuan:
        sys.exit(1)

    sys.exit(run_booking(asal, tujuan, data_file))


if __name__ == "__main__":
    main()
