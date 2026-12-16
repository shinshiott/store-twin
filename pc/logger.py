# logger.py — 매장 노드 3대의 상태를 계속 받아 CSV 파일로 쌓는다 (5단계 로그)
# 실행: python logger.py   (끝내려면 Ctrl+C)
# - 비밀번호(2200-page)는 처음 한 번만 묻고, 이 PC의 사용자 폴더에만 저장한다
#   (Google Drive·GitHub에는 올라가지 않음)
# - 저장 위치: 이 파일 옆 logs 폴더
#     events.csv            바뀐 순간만 (문 열림/닫힘, 전등·환풍기 켜짐/꺼짐, online/offline)
#     state_YYYY-MM-DD.csv  노드별 상태를 최대 1분에 한 번 (온도 변화 등 통계용)
# - 기록 중인 CSV를 엑셀로 열면 그동안은 쓰지 못하고 모아 두었다가, 엑셀을 닫으면 이어서 씀
#   (볼 때는 메모장으로 열거나, 파일을 복사해서 복사본을 엑셀로 열면 막히지 않음)
import csv, json, os, ssl, time, getpass
from datetime import datetime
import paho.mqtt.client as mqtt

# ① 준비
HOST = "ef62721d.ala.asia-southeast1.emqxsl.com"
PORT = 8883
USER = "2200-page"
BASE = "khu/pcomp/2200/"
NODES = ("door", "showcase", "lightfan")
SAMPLE_SEC = 60                       # state_*.csv 에 같은 노드를 다시 적는 최소 간격
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
PW_FILE = os.path.join(os.path.expanduser("~"), ".store_logger_pw")

STATE_COLS = ["recv", "node", "door", "light", "fan", "temp", "light_raw", "fan_deg",
              "since_door", "since_light", "since_fan", "t"]
EVENT_COLS = ["recv", "node", "item", "value", "since", "note"]
ONOFF = ("door", "light", "fan")      # 0/1 로 바뀌는 항목

os.makedirs(LOG_DIR, exist_ok=True)

def get_password():
    if os.path.exists(PW_FILE):
        with open(PW_FILE, encoding="utf-8") as f:
            return f.read().strip()
    pw = getpass.getpass("EMQX 2200-page 비밀번호 (이 PC에만 저장): ")
    with open(PW_FILE, "w", encoding="utf-8") as f:
        f.write(pw)
    return pw

def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def to_text(sec):
    # 노드가 보낸 1970년 기준 초 → 이 PC 시각(한국) 글자
    if not sec:
        return ""
    return datetime.fromtimestamp(sec).strftime("%Y-%m-%d %H:%M:%S")

pending = []   # rows that could not be written yet (file open in Excel etc.)

def append(path, cols, row):
    pending.append((path, cols, row))
    while pending:
        p, c, r = pending[0]
        try:
            new = not os.path.exists(p)
            with open(p, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=c)
                if new:
                    w.writeheader()
                w.writerow(r)
        except OSError as e:
            # 엑셀이 파일을 열고 있으면 쓸 수 없음 → 기억해 두었다가 다음에 다시 씀
            print(f"[{now_text()}] 쓰기 보류 {len(pending)}줄 ({os.path.basename(p)}: {e.strerror}) — 엑셀을 닫으면 이어서 씀")
            return
        pending.pop(0)

# ② 노드별로 마지막으로 본 값 (바뀐 순간을 찾으려고)
last = {n: {"state": None, "status": None, "written": 0} for n in NODES}

def on_state(node, msg):
    try:
        d = json.loads(msg)
    except ValueError:
        d = None
    if not isinstance(d, dict):                       # 1단계 옛 형식 "0" / "1"
        d = {"door": int(msg)} if msg in ("0", "1") else {}
    prev = last[node]["state"]
    # 바뀐 0/1 항목 → events.csv
    for k in ONOFF:
        if k in d and (prev is None or prev.get(k) != d[k]):
            note = "logger start" if prev is None else ""
            append(os.path.join(LOG_DIR, "events.csv"), EVENT_COLS,
                   {"recv": now_text(), "node": node, "item": k, "value": d[k],
                    "since": to_text(d.get("since_" + k)), "note": note})
            if prev is not None:
                print(f"[{now_text()}] {node} {k} -> {d[k]}")
    last[node]["state"] = d
    # 상태 기록 → state_날짜.csv (바뀌었거나 1분 지났을 때만)
    changed = prev is None or any(prev.get(k) != d.get(k) for k in ONOFF)
    if changed or time.time() - last[node]["written"] >= SAMPLE_SEC:
        row = {c: d.get(c, "") for c in STATE_COLS}
        row.update({"recv": now_text(), "node": node,
                    "since_door": to_text(d.get("since_door")),
                    "since_light": to_text(d.get("since_light")),
                    "since_fan": to_text(d.get("since_fan"))})
        day = datetime.now().strftime("%Y-%m-%d")
        append(os.path.join(LOG_DIR, f"state_{day}.csv"), STATE_COLS, row)
        last[node]["written"] = time.time()

def on_status(node, msg):
    if last[node]["status"] != msg:
        note = "logger start" if last[node]["status"] is None else ""
        append(os.path.join(LOG_DIR, "events.csv"), EVENT_COLS,
               {"recv": now_text(), "node": node, "item": "status", "value": msg,
                "since": "", "note": note})
        print(f"[{now_text()}] {node} status -> {msg}")
        last[node]["status"] = msg

# ③ MQTT 콜백
def on_connect(client, userdata, flags, reason_code, properties):
    print(f"[{now_text()}] 연결 결과: {reason_code}")
    client.subscribe(BASE + "+/state")
    client.subscribe(BASE + "+/status")     # 재접속할 때마다 다시 구독

def on_disconnect(client, userdata, flags, reason_code, properties):
    print(f"[{now_text()}] 끊김: {reason_code} → 자동으로 다시 붙음")

def on_message(client, userdata, msg):
    try:
        handle(msg)
    except Exception as e:      # 메시지 하나에서 문제가 나도 기록 프로그램은 멈추지 않게
        print(f"[{now_text()}] 처리 실패: {msg.topic} {e!r}")

def handle(msg):
    parts = msg.topic.split("/")             # khu/pcomp/2200/<node>/<kind>
    if len(parts) != 5 or parts[3] not in NODES:
        return
    node, kind = parts[3], parts[4]
    text = msg.payload.decode(errors="replace")
    if kind == "state":
        on_state(node, text)
    elif kind == "status":
        on_status(node, text)

# ④ 접속하고 계속 듣기 (인터넷이 아직 없으면 30초마다 다시 시도)
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                     client_id=f"pc-logger-2200-{int(time.time()) % 10000}")
client.username_pw_set(USER, get_password())
client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
client.reconnect_delay_set(min_delay=1, max_delay=60)
client.on_connect = on_connect
client.on_disconnect = on_disconnect
client.on_message = on_message

while True:
    try:
        client.connect(HOST, PORT, keepalive=60)
        break
    except OSError as e:
        print(f"[{now_text()}] 접속 실패({e}) → 30초 뒤 다시")
        time.sleep(30)

print(f"기록 위치: {LOG_DIR}  (끝내려면 Ctrl+C)")
client.loop_forever()
