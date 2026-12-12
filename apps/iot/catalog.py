"""What the box knows about things: kinds of devices, their properties, how each kind alarms, and the gateways
(the ways the box hears them).

Every gateway turns what it hears into the same **canonical properties**, so a rule written for "a door opened"
works the same for a Zigbee contact, a Tuya sensor, a Hikvision door controller, a camera's alarm input or an
ESP32 posting to a webhook:

    contact      "open" | "closed"          doors, windows, gates, cabinets
    occupancy    True | False               motion / presence sensors
    smoke, gas, water_leak, co, panic, tamper, vibration, glass_break      True = alarm
    temperature  °C       humidity  %       power  W      energy  kWh      voltage  V     current  A
    battery      %        state     "on" | "off"         lock  "locked" | "unlocked"
    action       "single" | "double" | "long" | …         (buttons, remotes)
    door         "open" | "closed" | "forced" | "held"    (access-control doors)
    access       "granted" | "denied"                     (the last card / finger / face at a reader)
    input        True | False                             (alarm inputs of cameras and controllers)
    online       True | False
"""

# ------------------------------------------------------------------ zones (how a device alarms, like an alarm panel)
ZONES = [
    ("entry", "Entry door — alarms when armed (Home, Away, Night)"),
    ("perimeter", "Perimeter — windows, gates, fences (Home, Away, Night)"),
    ("interior", "Inside — motion and inner doors (Away only)"),
    ("24h", "24 hours — smoke, gas, water, panic: always alarms"),
    ("info", "Information only — never alarms by itself (rules can still use it)"),
]
ZONE_MODES = {"entry": ["home", "away", "night"], "perimeter": ["home", "away", "night"], "interior": ["away"],
              "24h": ["disarmed", "home", "away", "night"], "info": []}

# ------------------------------------------------------------------ device kinds
# key: label, icon, zone by default, the property that alarms and its alarm value(s), properties shown on tiles
KINDS = {
    "door": {"label": "Door / window contact", "icon": "bi-door-open", "zone": "entry", "alarm": ("contact", ["open"]),
             "show": ["contact", "battery"]},
    "motion": {"label": "Motion / presence sensor", "icon": "bi-person-walking", "zone": "interior",
               "alarm": ("occupancy", [True]), "show": ["occupancy", "battery"]},
    "smoke": {"label": "Smoke / fire detector", "icon": "bi-fire", "zone": "24h", "alarm": ("smoke", [True]),
              "show": ["smoke", "battery"]},
    "gas": {"label": "Gas / CO detector", "icon": "bi-cloud-haze2", "zone": "24h", "alarm": ("gas", [True]),
            "show": ["gas", "co"]},
    "water": {"label": "Water leak sensor", "icon": "bi-droplet-half", "zone": "24h", "alarm": ("water_leak", [True]),
              "show": ["water_leak", "battery"]},
    "panic": {"label": "Panic / SOS button", "icon": "bi-exclamation-octagon", "zone": "24h", "alarm": ("panic", [True]),
              "show": ["panic", "battery"]},
    "vibration": {"label": "Vibration / glass break", "icon": "bi-soundwave", "zone": "perimeter",
                  "alarm": ("vibration", [True]), "show": ["vibration", "battery"]},
    "button": {"label": "Button / remote", "icon": "bi-record-circle", "zone": "info", "alarm": None,
               "show": ["action", "battery"]},
    "climate": {"label": "Temperature / humidity", "icon": "bi-thermometer-half", "zone": "info", "alarm": None,
                "show": ["temperature", "humidity", "battery"]},
    "switch": {"label": "Switch / relay / plug", "icon": "bi-toggle-on", "zone": "info", "alarm": None,
               "show": ["state", "power"], "commands": ["on", "off", "toggle"]},
    "light": {"label": "Light", "icon": "bi-lightbulb", "zone": "info", "alarm": None, "show": ["state"],
              "commands": ["on", "off", "toggle"]},
    "siren": {"label": "Siren / sounder", "icon": "bi-megaphone", "zone": "info", "alarm": None, "show": ["state"],
              "commands": ["on", "off"]},
    "lock": {"label": "Smart lock", "icon": "bi-lock", "zone": "info", "alarm": None, "show": ["lock", "battery"],
             "commands": ["lock", "unlock"]},
    "access": {"label": "Access-control door / reader", "icon": "bi-door-closed", "zone": "entry",
               "alarm": ("door", ["forced", "held"]), "show": ["door", "access"], "commands": ["open"]},
    "attendance": {"label": "Time attendance terminal", "icon": "bi-fingerprint", "zone": "info", "alarm": None,
                   "show": ["access", "online"], "commands": ["sync", "reboot"]},
    "meter": {"label": "Power / energy meter", "icon": "bi-lightning-charge", "zone": "info", "alarm": None,
              "show": ["power", "energy", "voltage"]},
    "input": {"label": "Alarm input (camera / controller)", "icon": "bi-plug", "zone": "perimeter",
              "alarm": ("input", [True]), "show": ["input"]},
    "sensor": {"label": "Other sensor", "icon": "bi-cpu", "zone": "info", "alarm": None, "show": []},
}
KIND_CHOICES = [(k, v["label"]) for k, v in KINDS.items()]

# property → label, unit, words for values (for tiles, rules and messages)
PROPS = {
    "contact": ("Contact", "", {"open": "open", "closed": "closed"}),
    "occupancy": ("Motion", "", {True: "movement", False: "clear"}),
    "smoke": ("Smoke", "", {True: "SMOKE", False: "clear"}),
    "gas": ("Gas", "", {True: "GAS", False: "clear"}),
    "co": ("Carbon monoxide", "", {True: "CO", False: "clear"}),
    "water_leak": ("Water", "", {True: "LEAK", False: "dry"}),
    "panic": ("Panic", "", {True: "PRESSED", False: "ok"}),
    "tamper": ("Tamper", "", {True: "TAMPERED", False: "ok"}),
    "vibration": ("Vibration", "", {True: "shaking", False: "still"}),
    "glass_break": ("Glass break", "", {True: "BROKEN", False: "ok"}),
    "temperature": ("Temperature", "°C", {}),
    "humidity": ("Humidity", "%", {}),
    "power": ("Power", "W", {}),
    "energy": ("Energy", "kWh", {}),
    "voltage": ("Voltage", "V", {}),
    "current": ("Current", "A", {}),
    "battery": ("Battery", "%", {}),
    "state": ("State", "", {"on": "on", "off": "off"}),
    "lock": ("Lock", "", {"locked": "locked", "unlocked": "unlocked"}),
    "action": ("Button", "", {}),
    "door": ("Door", "", {"open": "open", "closed": "closed", "forced": "FORCED OPEN", "held": "HELD OPEN"}),
    "access": ("Access", "", {"granted": "granted", "denied": "DENIED"}),
    "input": ("Input", "", {True: "ACTIVE", False: "normal"}),
    "online": ("Online", "", {True: "online", False: "OFFLINE"}),
    "illuminance": ("Light level", "lx", {}),
    "pressure": ("Pressure", "hPa", {}),
    "pm25": ("PM2.5", "µg/m³", {}),
}
ALARM_TRUE = {"smoke", "gas", "co", "water_leak", "panic", "tamper", "vibration", "glass_break"}


def label_of(prop):
    return PROPS.get(prop, (prop.replace("_", " ").capitalize(), "", {}))[0]


def say(prop, value):
    """A value in words: 'open', 'SMOKE', '24.5 °C'."""
    lab, unit, words = PROPS.get(prop, (prop, "", {}))
    if value in words:
        return words[value]
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        value = round(value, 1)
    return f"{value} {unit}".strip() if unit else str(value)


def guess_kind(props):
    """The kind of a new device from the properties it reports."""
    p = set(props)
    for prop, kind in (("smoke", "smoke"), ("gas", "gas"), ("co", "gas"), ("water_leak", "water"), ("panic", "panic"),
                       ("contact", "door"), ("door", "access"), ("occupancy", "motion"), ("vibration", "vibration"),
                       ("glass_break", "vibration"), ("lock", "lock"), ("action", "button"), ("input", "input")):
        if prop in p:
            return kind
    if p & {"power", "energy", "voltage", "current"} and "state" not in p:
        return "meter"
    if "state" in p:
        return "switch"
    if p & {"temperature", "humidity", "pressure", "pm25", "illuminance"}:
        return "climate"
    return "sensor"


# ------------------------------------------------------------------ gateways
GATEWAYS = {
    "mqtt": {"label": "MQTT (Zigbee2MQTT, Tasmota, Shelly, ESPHome, Home Assistant)", "icon": "bi-broadcast",
             "help": "The box's own MQTT broker, or any broker on your network. Zigbee sensors through Zigbee2MQTT "
                     "(Sonoff, Aqara, Tuya Zigbee… — thousands of models), Tasmota and Shelly relays, ESPHome / "
                     "Home Assistant discovery, and any device that publishes JSON. Devices are found by themselves.",
             "fields": ["host", "port", "username", "password", "topics", "flavours"]},
    "hikvision": {"label": "Hikvision access control, face terminals, alarm inputs (ISAPI)", "icon": "bi-door-closed",
                  "help": "Door controllers and face / fingerprint terminals (DS-K…), and the alarm inputs of "
                          "Hikvision cameras and NVRs. The box listens to the device's event stream: doors "
                          "opened, forced or held open, cards, faces and fingers — attendance included — and can "
                          "open a door.",
                  "fields": ["host", "port", "username", "password", "doors"]},
    "dahua": {"label": "Dahua / Amcrest access control and alarm inputs", "icon": "bi-door-closed-fill",
              "help": "Dahua door controllers and face terminals (ASI…) and the alarm inputs of Dahua cameras / "
                      "NVRs: door status, cards, faces, fingerprints and alarms; doors can be opened.",
              "fields": ["host", "port", "username", "password", "doors"]},
    "zklan": {"label": "ZKTeco attendance machine on the network (TCP 4370)", "icon": "bi-fingerprint",
              "help": "The box reaches the machine itself — nothing to set on it but, at most, its Comm Key. Staff, "
                      "every punch, live punches, its clock, opening the door. Easiest: Sense › Attendance › Add a "
                      "machine › Find it on the network.",
              "fields": ["host", "port", "comm_key", "area"]},
    "zkteco": {"label": "ZKTeco time attendance (push / ADMS)", "icon": "bi-fingerprint",
               "help": "ZKTeco, Entropia and other ADMS-push attendance machines (fingerprint, face, card). On the "
                       "machine: Comm. › Cloud server setting › server address = this box, port 8081 (or 80). "
                       "Punches arrive within seconds, staff are synced to the machines from the box.",
               "fields": ["allow_from", "auto_accept"]},
    "shelly": {"label": "Shelly (Wi-Fi relays, plugs, sensors — HTTP)", "icon": "bi-toggles",
               "help": "Shelly Gen1 / Plus / Pro devices on your network, read every few seconds and switched "
                       "directly. Battery sensors (Door/Window, Flood, H&T) report through their 'action URLs' "
                       "to the box's webhook.",
               "fields": ["host", "username", "password", "interval"]},
    "tuya": {"label": "Tuya / Smart Life (cloud)", "icon": "bi-cloud",
             "help": "Every device in a Tuya / Smart Life account: alarm hubs, door and PIR sensors, smoke, water, "
                     "plugs, sirens. Needs a Tuya IoT project (Access ID / Secret) linked to the app account.",
             "fields": ["region", "access_id", "access_secret", "interval"]},
    "modbus": {"label": "Modbus TCP (meters, PLCs, generators, UPS)", "icon": "bi-cpu",
               "help": "Read registers from energy meters, solar inverters, generator controllers, UPS and PLCs.",
               "fields": ["host", "port", "registers", "interval"]},
    "webhook": {"label": "Webhook (ESP32, Arduino, Sonoff, any HTTP device)", "icon": "bi-link-45deg",
                "help": "Anything that can call a web address: GET or POST to the address shown, with the device and "
                        "its values (?device=gate&contact=open, or JSON). Shelly action URLs, ESP32 sketches, "
                        "Node-RED, alarm-receiver software.",
                "fields": []},
}
GATEWAY_CHOICES = [(k, v["label"]) for k, v in GATEWAYS.items()]

MQTT_FLAVOURS = [("zigbee2mqtt", "Zigbee2MQTT"), ("tasmota", "Tasmota"), ("shelly", "Shelly (MQTT)"),
                 ("homeassistant", "Home Assistant / ESPHome discovery"), ("json", "Any JSON topic")]

# Modbus register maps for common meters and controllers (filled into a Modbus gateway with one click)
MODBUS_PRESETS = {
    "Eastron SDM120": [{"unit": 1, "fc": 4, "address": a, "type": "f32", "scale": 1, "prop": p}
                       for a, p in ((0, "voltage"), (6, "current"), (12, "power"), (342, "energy"))],
    "Eastron SDM630 (3-phase)": [{"unit": 1, "fc": 4, "address": a, "type": "f32", "scale": 1, "prop": p}
                                 for a, p in ((0, "voltage"), (6, "current"), (52, "power"), (342, "energy"))],
    "Generator controller (lab)": [{"unit": 1, "fc": 3, "address": 0, "type": "u16", "scale": 1, "prop": "state"},
                                   {"unit": 1, "fc": 3, "address": 1, "type": "u16", "scale": 1, "prop": "fuel"},
                                   {"unit": 1, "fc": 3, "address": 2, "type": "u16", "scale": 0.1, "prop": "voltage"}],
}

TUYA_REGIONS = {"eu": "https://openapi.tuyaeu.com", "us": "https://openapi.tuyaus.com",
                "cn": "https://openapi.tuyacn.com", "in": "https://openapi.tuyain.com",
                "weu": "https://openapi-weaz.tuyaeu.com", "eus": "https://openapi-ueaz.tuyaus.com",
                "custom": ""}            # "custom": a test cloud (EHS Device Lab) at the address given

# ------------------------------------------------------------------ attendance
PUNCH_METHODS = [("finger", "Fingerprint"), ("face", "Face"), ("card", "Card"), ("pin", "PIN / password"),
                 ("palm", "Palm"), ("wifi", "Phone on the Wi-Fi"), ("manual", "Entered by hand"),
                 ("app", "Phone app"), ("other", "Other")]
PUNCH_DIRS = [("auto", "Automatic"), ("in", "In"), ("out", "Out"), ("break_out", "Break start"),
              ("break_in", "Break end"), ("ot_in", "Overtime in"), ("ot_out", "Overtime out")]
# ZKTeco "verify" codes and "status" codes
ZK_VERIFY = {0: "pin", 1: "finger", 2: "card", 3: "pin", 4: "card", 9: "card", 15: "face", 25: "palm"}
ZK_STATUS = {0: "in", 1: "out", 2: "break_out", 3: "break_in", 4: "ot_in", 5: "ot_out", 255: "auto"}
