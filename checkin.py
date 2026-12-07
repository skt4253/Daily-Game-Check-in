import os, time, hmac, hashlib, json, requests
from datetime import datetime, timezone, timedelta

HOYO_COOKIE  = os.environ["HOYO_COOKIE"]
SK_CRED      = os.environ["SK_CRED"]
SK_GAME_ROLE = os.environ["SK_GAME_ROLE"]
SK_TOKEN     = os.environ.get("SK_TOKEN", "")
DISCORD_WEBHOOK = os.environ["DISCORD_WEBHOOK_URL"]
FORCE_NOTIFY = os.environ.get("FORCE_NOTIFY", "").lower() == "true"

TIMEOUT = 20
SESSION = requests.Session()  # 같은 호스트 요청 간 연결 재사용

HOYO_GAMES = [
    ("원신",          "https://sg-hk4e-api.hoyolab.com/event/sol/sign",               "e202102251931481", "https://act.hoyolab.com/ys/event/signin-sea-v3/index.html?act_id=e202102251931481", {}),
    ("붕괴 스타레일",  "https://sg-public-api.hoyolab.com/event/luna/os/sign",         "e202303301540311", "https://act.hoyolab.com/bbs/event/signin/hkrpg/e202303301540311.html",             {}),
    # ("젠레스 존 제로","https://sg-public-api.hoyolab.com/event/luna/zzz/os/sign",     "e202406031448091", "https://act.hoyolab.com/bbs/event/signin/zzz/e202406031448091.html",               {"x-rpc-signgame": "zzz"}),
    ("쁘띠 플래닛",    "https://sg-act-public-api.hoyolab.com/event/luna/hyg/os/sign", "e202611201450041", "https://act.hoyolab.com/planet/mx-community/signin/index.html",                    {"x-rpc-signgame": "hyg"}),
]

HOYO_BASE_HEADERS = {
    "Cookie": HOYO_COOKIE,
    "Content-Type": "application/json",
    "x-rpc-app_version": "2.34.1",
    "x-rpc-client_type": "5",
    "x-rpc-language": "ko-kr",
    "Origin": "https://act.hoyolab.com",
}

HOYO_RESULTS = {
    0:     "✅ {name}: 출석 완료",
    -5003: "☑️ {name}: 이미 출석함",
    -100:  "❌ {name}: 쿠키 만료/무효 (retcode=-100) → HOYO_COOKIE 갱신 필요",
}

SK_HOST = "https://zonai.skport.com"
SK_ATTENDANCE_PATH = "/web/v1/game/endfield/attendance"
SK_BASE_HEADERS = {
    "Accept": "*/*",
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://game.skport.com/",
    "Origin": "https://game.skport.com",
    "platform": "3",
    "vName": "1.0.0",
}

def hoyo_checkin(name, url, act_id, referer, extra):
    try:
        r = SESSION.post(url, headers={**HOYO_BASE_HEADERS, "Referer": referer, **extra},
                         json={"act_id": act_id, "lang": "ko-kr"}, timeout=TIMEOUT)
        j = r.json()
    except Exception as e:
        return f"❌ {name}: 요청 실패 ({type(e).__name__})"

    code = j.get("retcode", -1)
    msg  = j.get("message", "")
    print(f"[DEBUG] {name}: retcode={code}, message={msg}")

    template = HOYO_RESULTS.get(code, "❌ {name}: 실패 (retcode={code}, {msg})")
    return template.format(name=name, code=code, msg=msg)

def sk_generate_sign(path, body, token):
    ts = str(int(time.time()))
    header_obj = {"platform": "3", "timestamp": ts, "dId": "", "vName": "1.0.0"}
    string_to_sign = path + body + ts + json.dumps(header_obj, separators=(',', ':'))
    hmac_hex = hmac.new(token.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()
    sign = hashlib.md5(hmac_hex.encode()).hexdigest()
    return sign, ts

def sk_refresh_token():
    try:
        r = SESSION.get(f"{SK_HOST}/web/v1/auth/refresh",
                        headers={**SK_BASE_HEADERS, "cred": SK_CRED}, timeout=TIMEOUT)
        data = r.json()
        if data.get("code") == 0:
            return data["data"]["token"]
        print(f"[DEBUG] SK refresh 실패: {r.text[:120]}")
    except Exception as e:
        print(f"[DEBUG] SK refresh 예외: {type(e).__name__}")
    return None

def sk_attend(token):
    sign, ts = sk_generate_sign(SK_ATTENDANCE_PATH, "", token)
    headers = {
        **SK_BASE_HEADERS,
        "cred": SK_CRED,
        "sk-game-role": SK_GAME_ROLE,
        "timestamp": ts,
        "sign": sign,
    }
    resp = SESSION.post(f"{SK_HOST}{SK_ATTENDANCE_PATH}", headers=headers, timeout=TIMEOUT)
    try:
        code = resp.json().get("code", -1)
    except ValueError:
        code = -1
    raw = resp.text[:80]
    print(f"[DEBUG] 엔드필드: code={code}, raw={raw}")
    return code, raw

def sk_checkin():
    token = SK_TOKEN or sk_refresh_token()
    # 토큰 만료(10000)면 한 번만 갱신 후 재시도
    for retry in (False, True):
        if not token:
            return "❌ 엔드필드: 토큰 갱신 실패 → SK_CRED 갱신 필요"
        try:
            code, raw = sk_attend(token)
        except Exception as e:
            return f"❌ 엔드필드: 요청 실패 ({type(e).__name__})"

        if code == 0:
            return "✅ 엔드필드: 출석 완료"
        if code == 10001:
            return "☑️ 엔드필드: 이미 출석함"
        if code != 10000 or retry:
            return f"❌ 엔드필드: 실패 ({raw})"
        token = sk_refresh_token()

def send_discord(msg):
    try:
        r = SESSION.post(DISCORD_WEBHOOK, json={"content": msg}, timeout=TIMEOUT)
        if not r.ok:
            print(f"[WARN] 디스코드 전송 실패: HTTP {r.status_code}")
    except Exception as e:
        print(f"[WARN] 디스코드 전송 실패: {type(e).__name__}")

if __name__ == "__main__":
    results = []
    for i, game in enumerate(HOYO_GAMES):
        if i:
            time.sleep(1)  # 연속 요청 간격
        results.append(hoyo_checkin(*game))
    results.append(sk_checkin())

    KST = timezone(timedelta(hours=9))
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    msg = f"🎮 일일 출석체크 ({now})\n\n" + "\n".join(results)
    print(msg)

    # 하루 여러 번 실행되므로, 전부 '이미 출석함'이면 알림 생략
    if FORCE_NOTIFY or not all(r.startswith("☑️") for r in results):
        send_discord(msg)
    else:
        print("[INFO] 모두 이미 출석함 → 디스코드 알림 생략")
