# main_node.py - shared store node (door / showcase / lightfan)
# chunk 1: escape hatch + reconnect skeleton
# chunk 2: sensors per NODE + JSON state + since + 10 s heartbeat
# chunk 3 (12/17): door node buzzer - judge when the door closes / door/cmd
import json, time, network, ssl, machine, ntptime, binascii
from umqtt.simple import MQTTClient
from machine import Pin

# --- A. settings ---
with open("config.json") as f:
    cfg = json.load(f)

NODE = None        # None -> use "node" in config.json (door / showcase / lightfan)
if NODE is None:
    NODE = cfg.get("node", "door")
print("NODE =", NODE)
HOST = "ef62721d.ala.asia-southeast1.emqxsl.com"
BASE = b"khu/pcomp/2200/" + NODE.encode() + b"/"
MAX_FAILS = 12
BEAT = 10          # heartbeat seconds
LIGHT_TH = cfg.get("light_th", 2000)   # CdS raw; 12/15 store: all off ~0, ceiling only ~520 -> 250
FAN_TH = 10.0      # (not used any more: fan now uses the gyro, see C. lightfan)

wlan = network.WLAN(network.STA_IF)

# --- watchdog: if the program freezes (e.g. I2C hang), the board resets itself ---
# started only in run(), so the BOOT escape below never starts it.
# NOTE: after Ctrl+C from mpremote the board resets in 60 s (watchdog is still on).
WD = {"t": None}
def feed():
    if WD["t"]:
        WD["t"].feed()

# --- 0. escape hatch: press BOOT (GPIO0) within 5 s -> do not start ---
def stop_requested():
    btn = Pin(0, Pin.IN, Pin.PULL_UP)
    print("Press BOOT within 5 s to stop main.py")
    for i in range(50):
        if btn.value() == 0:
            return True
        time.sleep_ms(100)
    return False

# --- B. connect: WiFi -> clock -> MQTT ---
def wifi_connect():
    wlan.active(True)
    if wlan.isconnected():
        return
    found = [n[0] for n in wlan.scan() if cfg["wifi"].encode() in n[0]]
    if not found:
        raise OSError("WiFi not found")
    wlan.disconnect()
    bssid = cfg.get("wifi_bssid")      # same-name APs nearby -> pin our router
    if bssid:
        wlan.connect(found[0], cfg["wifi_pw"], bssid=binascii.unhexlify(bssid))
    else:
        wlan.connect(found[0], cfg["wifi_pw"])
    for i in range(40):                # 40 x 0.5 s = 20 s
        feed()
        if wlan.isconnected():
            print("WiFi OK", wlan.ifconfig()[0])
            return
        time.sleep(0.5)
    raise OSError("WiFi fail")

NTP_HOSTS = ("pool.ntp.org", "time.google.com", "time.cloudflare.com")

def time_sync():
    if time.localtime()[0] >= 2025:
        return
    ntptime.timeout = 3
    for host in NTP_HOSTS:
        ntptime.host = host
        try:
            ntptime.settime()
            print("NTP OK (UTC):", host, time.localtime()[:6])
            return
        except OSError as e:
            print("NTP try failed:", host, e)
            time.sleep(1)
    raise OSError("NTP fail")

def mqtt_connect():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile="emqxsl-ca.crt")
    c = MQTTClient("node-" + NODE + "-2200", HOST, port=8883,
                   user="2200-node", password=cfg["mqtt_pw"],
                   keepalive=60, ssl=ctx)
    c.set_last_will(BASE + b"status", b"offline", retain=True)
    c.connect()
    c.publish(BASE + b"status", b"online", retain=True)
    print("MQTT OK")
    subscribe(c)
    return c

# --- C. sensors: check() = fast on/off states, measure() = numbers for heartbeat ---
if NODE == "door":
    from machine import PWM
    door = Pin(4, Pin.IN, Pin.PULL_UP)
    # 5C-38 is NC: magnet near (door closed) -> contact open -> pin 1
    # flip it so that "door": 1 always means OPEN (same as the twin)
    def check():
        return {"door": 1 - door.value()}
    def measure():
        return {}
    # --- buzzer (passive, LOW trigger) on GPIO5: 1 = quiet ---
    BUZ = 5
    Pin(BUZ, Pin.OUT, value=1)
    TEMP_MAX = cfg.get("temp_max", 10)          # showcase: 4.6~7.1 C measured 12/15
    T_LF = b"khu/pcomp/2200/lightfan/state"
    T_SC = b"khu/pcomp/2200/showcase/state"
    T_CMD = BASE + b"cmd"
    OTHERS = {}                                 # last state of the other nodes (retain)
    def beep(n, ms=300):
        for i in range(n):
            pwm = PWM(Pin(BUZ), freq=2000, duty_u16=32768)
            time.sleep_ms(ms)
            pwm.deinit()
            Pin(BUZ, Pin.OUT, value=1)
            time.sleep_ms(200)
            feed()
    def problems():
        out = []
        lf = OTHERS.get(T_LF, {})
        if lf.get("light") == 1:
            out.append("light")
        if lf.get("fan") == 1:
            out.append("fan")
        t = OTHERS.get(T_SC, {}).get("temp")
        if t is not None and t > TEMP_MAX:
            out.append("temp")
        return out
    def judge(why):
        p = problems()
        print("judge (%s):" % why, p if p else "OK")
        if p:
            beep(5)                             # something is left on -> 5 beeps
    def on_msg(topic, msg):
        if topic == T_CMD:
            if b"check" in msg:                 # "check" or {"cmd":"check"}
                judge("cmd")
            elif b"beep" in msg:                # test: one beep
                beep(1, 500)
            return
        try:
            OTHERS[topic] = json.loads(msg)
        except Exception:
            pass
    def subscribe(c):
        c.set_callback(on_msg)
        for t in (T_LF, T_SC, T_CMD):
            c.subscribe(t)
        print("subscribed: lightfan, showcase, door/cmd")
    def poll(c):
        c.check_msg()                           # non-blocking: handle one message if any
    def on_change(old, new):
        if old.get("door") == 1 and new.get("door") == 0:
            judge("door closed")

elif NODE == "showcase":
    import onewire, ds18x20
    ds = ds18x20.DS18X20(onewire.OneWire(Pin(4)))
    roms = ds.scan()
    print("DS18B20 found:", len(roms))
    def check():
        return {}
    def measure():
        if not roms:
            return {"temp": None}
        ds.convert_temp()
        time.sleep_ms(750)
        t = ds.read_temp(roms[0])
        # 0.0 = data line stuck low (all-zero bytes pass the CRC)
        # 85.0 = power-on value (no real conversion) -> both are not real
        if t in (0.0, 85.0):
            print("bad temp ignored:", t)
            return {}
        return {"temp": round(t, 1)}

elif NODE == "lightfan":
    import struct
    from machine import ADC, I2C
    adc = ADC(Pin(1))
    adc.atten(ADC.ATTN_11DB)
    i2c = I2C(0, scl=Pin(9), sda=Pin(8))
    i2c.writeto_mem(0x68, 0x6B, b"\x00")            # wake up MPU6050
    i2c.writeto_mem(0x68, 0x1B, b"\x10")            # gyro range +-1000 deg/s
    # The fan switch is a LEFT/RIGHT rocker -> it turns around the vertical axis,
    # so gravity (tilt) never changes. Use the gyro: while the plate is moving,
    # add up how far it turned (only ~0.5 s, so no drift - W09.2).
    # The snap-back goes the other way and cancels out in the sum.
    AXIS = {"x": 0, "y": 1, "z": 2}[cfg.get("fan_axis", "y")]
    SIGN = cfg.get("fan_sign", 1)          # +1 / -1 so that "ON click" is +
    MOVE_TH = 10                           # deg/s: "the plate starts moving"
    QUIET_TH = 5                           # deg/s: "the plate stopped"
    NET_TH = cfg.get("fan_net_th", 4)      # deg: real click, not a tap
    F = {"fan": 0, "net": 0.0}
    # light: must stay bright/dark for LIGHT_HOLD ms before it counts
    # (a phone flashlight passing by is short -> ignored)
    LIGHT_HOLD = int(cfg.get("light_hold_s", 5) * 1000)
    L = {"light": 1 if adc.read() > LIGHT_TH else 0, "cand": None, "t": 0}
    def light_state():
        want = 1 if adc.read() > LIGHT_TH else 0
        now = time.ticks_ms()
        if want == L["light"]:
            L["cand"] = None                   # back to the known state
        elif want != L["cand"]:
            L["cand"] = want                   # a new change starts now
            L["t"] = now
        elif time.ticks_diff(now, L["t"]) >= LIGHT_HOLD:
            L["light"] = want                  # held long enough -> accept
            L["cand"] = None
        return L["light"]
    try:
        with open("fan_state.txt") as f:   # remember the last state over resets
            F["fan"] = int(f.read())
    except Exception:
        pass
    def gyro_raw():
        g = struct.unpack(">hhh", i2c.readfrom_mem(0x68, 0x43, 6))
        return g[AXIS] / 32.8 * SIGN       # deg/s at +-1000 range
    # zero offset: a gyro shows 1~3 deg/s even when still -> measure 1 s and subtract
    time.sleep_ms(100)
    total = 0.0
    for _ in range(200):                   # 200 x 5 ms = 1 s
        total += gyro_raw()
        time.sleep_ms(5)
    BIAS = total / 200
    print("gyro zero offset: %.2f deg/s (do not touch the switch at start)" % BIAS)
    def gyro():
        return gyro_raw() - BIAS
    def click():
        # follow one movement: sample every 2 ms, add angle, stop after 0.2 s quiet
        net = 0.0
        t = start = quiet = time.ticks_us()
        while True:
            w = gyro()
            now = time.ticks_us()
            net += w * time.ticks_diff(now, t) / 1000000
            t = now
            if abs(w) > QUIET_TH:
                quiet = now
            if time.ticks_diff(now, quiet) > 200000 or time.ticks_diff(now, start) > 2000000:
                return net
            time.sleep_ms(2)
    def check():
        if abs(gyro()) > MOVE_TH:
            net = click()
            F["net"] = net
            print("fan click: %.1f deg" % net)
            new = 1 if net > NET_TH else 0 if net < -NET_TH else F["fan"]
            if new != F["fan"]:
                F["fan"] = new
                try:
                    with open("fan_state.txt", "w") as f:
                        f.write(str(new))
                except Exception:
                    pass
        return {"light": light_state(), "fan": F["fan"]}
    def measure():
        return {"light_raw": adc.read(), "fan_net": round(F["net"], 1)}

if NODE != "door":                  # only the door node listens and beeps
    def subscribe(c):
        pass
    def poll(c):
        pass
    def on_change(old, new):
        pass

# --- D. state + since (kept across reconnects) ---
def now_s():
    return time.time() + 946684800

S = {"cur": None, "since": {}}

def publish_state(c):
    msg = dict(S["cur"])
    for k in S["since"]:
        msg["since_" + k] = S["since"][k]
    try:
        msg.update(measure())       # a sensor glitch must not drop MQTT
    except Exception as e:
        print("sensor error:", repr(e))
    msg["t"] = now_s() * 1000
    c.publish(BASE + b"state", json.dumps(msg).encode(), retain=True)

def node_loop(c):
    if S["cur"] is None:
        S["cur"] = check()
        for k in S["cur"]:
            S["since"][k] = now_s()
    publish_state(c)
    last_beat = last_ping = time.time()
    while True:
        feed()
        if not wlan.isconnected():
            raise OSError("WiFi lost")
        poll(c)
        new = check()
        if new != S["cur"]:
            time.sleep_ms(50)
            if check() == new:
                for k in new:
                    if new[k] != S["cur"][k]:
                        S["since"][k] = now_s()
                old = S["cur"]
                S["cur"] = new
                publish_state(c)
                print("changed", new)
                on_change(old, new)
        if time.time() - last_beat >= BEAT:
            publish_state(c)
            c.publish(BASE + b"status", b"online", retain=True)
            last_beat = time.time()
        if time.time() - last_ping > 20:
            c.ping()
            last_ping = time.time()
        time.sleep_ms(20)

# --- E. run forever: on error wait 5 s and connect again ---
def run():
    WD["t"] = machine.WDT(timeout=60000)   # 60 s without feed() -> reset
    fails = 0
    while True:
        feed()
        c = None
        try:
            wifi_connect()
            feed()
            time_sync()
            feed()
            c = mqtt_connect()
            feed()
            fails = 0
            node_loop(c)
        except Exception as e:
            fails += 1
            print("error:", repr(e), "| fails", fails, "/", MAX_FAILS)
            if c:
                try:
                    c.sock.close()
                except Exception:
                    pass
            if fails >= MAX_FAILS:
                print("too many fails -> reset")
                time.sleep(1)
                machine.reset()
            time.sleep(5)
            feed()

if stop_requested():
    print("Stopped. REPL is free.")
else:
    run()
