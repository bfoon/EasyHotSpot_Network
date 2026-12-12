"""Ready-made automations: one click makes the flow, which can then be changed freely in the editor."""


def _flow(chain, branches=()):
    """chain: [(type, cfg)…] linked one after the other (a condition continues on "yes");
    branches: [(from index, port, (type, cfg))…] extra blocks hanging from a port."""
    nodes, edges = [], []
    for i, (t, cfg) in enumerate(chain):
        nodes.append({"id": f"n{i + 1}", "type": t, "cfg": cfg, "x": 40 + i * 250, "y": 120})
        if i:
            prev = nodes[i - 1]
            edges.append({"from": prev["id"], "port": "yes" if prev["type"].startswith("if.") else "out",
                          "to": nodes[i]["id"]})
    for k, (frm, port, (t, cfg)) in enumerate(branches):
        nid = f"b{k + 1}"
        src = nodes[frm]
        nodes.append({"id": nid, "type": t, "cfg": cfg, "x": src["x"] + 250, "y": 300 + k * 150})
        edges.append({"from": src["id"], "port": port, "to": nid})
    return {"nodes": nodes, "edges": edges}


RECIPES = [
    {"key": "door_armed", "icon": "bi-door-open", "name": "Door opened while armed → show its cameras",
     "about": "Any door or window contact opens while the box is armed: the cameras that watch it come up live on "
              "every screen, pictures go to Telegram, PTZ cameras turn to it.",
     "graph": _flow([("when.thing", {"kind": "door", "prop": "contact", "op": "is", "value": "open"}),
                     ("if.armed", {"modes": ["home", "away", "night"]}),
                     ("do.show", {"title": "{thing_name} opened", "level": "critical", "cameras": "auto"})],
                    [(1, "no", ("do.notify", {"text": "{thing_name} opened ({area}) — the box is disarmed",
                                              "level": "info"}))])},
    {"key": "door_held", "icon": "bi-hourglass-split", "name": "Door left open for 2 minutes",
     "about": "A door stays open for 2 minutes: a warning with the camera picture; after 5 more minutes, the siren.",
     "graph": _flow([("when.thing", {"kind": "door", "prop": "contact", "op": "is", "value": "open",
                                     "for_seconds": 120}),
                     ("do.show", {"title": "{thing_name} has been open for 2 minutes", "level": "warning"}),
                     ("do.wait", {"seconds": 300}),
                     ("if.state", {"thing": "", "prop": "contact", "op": "is", "value": "open"}),
                     ("do.camera", {"op": "siren", "seconds": 20})])},
    {"key": "fire", "icon": "bi-fire", "name": "Smoke, gas or water → everyone, sirens, exits open",
     "about": "A smoke, gas or water detector goes off (armed or not): full-screen alert with the cameras, every "
              "siren on, and the access-controlled exits are unlocked so people can get out.",
     "graph": {"nodes": [
         {"id": "n1", "type": "when.thing", "cfg": {"prop": "smoke", "op": "is", "value": "true"}, "x": 40, "y": 40},
         {"id": "n2", "type": "when.thing", "cfg": {"prop": "gas", "op": "is", "value": "true"}, "x": 40, "y": 180},
         {"id": "n3", "type": "when.thing", "cfg": {"prop": "water_leak", "op": "is", "value": "true"}, "x": 40,
          "y": 320},
         {"id": "n4", "type": "do.show", "cfg": {"title": "🔥 {property}: {thing_name} ({area})", "level": "critical",
                                                 "takeover": True}, "x": 300, "y": 180},
         {"id": "n5", "type": "do.camera", "cfg": {"op": "siren", "seconds": 60}, "x": 560, "y": 120},
         {"id": "n6", "type": "do.thing", "cfg": {"thing": "kind:access", "command": "open"}, "x": 560, "y": 260}],
         "edges": [{"from": "n1", "port": "out", "to": "n4"}, {"from": "n2", "port": "out", "to": "n4"},
                   {"from": "n3", "port": "out", "to": "n4"}, {"from": "n4", "port": "out", "to": "n5"},
                   {"from": "n4", "port": "out", "to": "n6"}]}},
    {"key": "panic", "icon": "bi-exclamation-octagon", "name": "Panic button → all cameras of the area, alarm",
     "about": "Someone presses a panic / SOS button: the area's cameras fill the screens and the alert goes to "
              "everyone, whatever the arm mode.",
     "graph": _flow([("when.thing", {"kind": "panic", "prop": "panic", "op": "is", "value": "true"}),
                     ("do.show", {"title": "🆘 PANIC at {area}: {thing_name}", "level": "critical", "takeover": True}),
                     ("do.ai", {"question": "Security camera picture after a panic button was pressed. "
                                            "Describe who is there and if anyone looks threatened or armed."})])},
    {"key": "after_hours", "icon": "bi-moon-stars", "name": "Movement after hours → light on and look",
     "about": "Motion between 19:00 and 06:00: the light comes on, the cameras bookmark it and the AI describes "
              "what it sees.",
     "graph": _flow([("when.thing", {"kind": "motion", "prop": "occupancy", "op": "is", "value": "true"}),
                     ("if.time", {"from": "19:00", "to": "06:00"}),
                     ("do.thing", {"thing": "area:light", "command": "on", "seconds": 300}),
                     ("do.camera", {"op": "bookmark", "note": "Movement: {thing_name}"}),
                     ("do.ai", {})])},
    {"key": "person_gate_night", "icon": "bi-person-bounding-box", "name": "Person at the gate at night → lights",
     "about": "A camera sees a person while it is dark: switch on the outside lights for 5 minutes and sound a "
              "short warning on the camera.",
     "graph": _flow([("when.camera", {"kinds": ["person"]}),
                     ("if.dark", {}),
                     ("do.thing", {"thing": "", "command": "on", "seconds": 300}),
                     ("do.camera", {"op": "light", "seconds": 60})])},
    {"key": "refused", "icon": "bi-person-x", "name": "Refused at a door / unknown finger → picture",
     "about": "A card, face or finger is refused: the camera at the reader takes the picture and you get it.",
     "graph": _flow([("when.punch", {"result": "denied"}),
                     ("do.show", {"title": "Refused at {thing_name}: {person}", "level": "warning",
                                  "notify": True})])},
    {"key": "late", "icon": "bi-alarm", "name": "Someone arrives late → tell the manager",
     "about": "The first punch of the day is after the shift start plus grace: a message with the minutes late.",
     "graph": _flow([("when.punch", {"result": "late"}),
                     ("do.notify", {"text": "⏰ {person} arrived {late_minutes} min late ({thing_name})",
                                    "level": "info"})])},
    {"key": "morning_report", "icon": "bi-clipboard-data", "name": "Attendance report every weekday at 10:00",
     "about": "Who is in, who is late, who is absent — to your alert channels.",
     "graph": _flow([("when.time", {"at": "10:00", "days": [0, 1, 2, 3, 4]}), ("do.report", {})])},
    {"key": "auto_arm", "icon": "bi-shield-lock", "name": "Last person leaves → arm Away; first arrives → disarm",
     "about": "Wi-Fi presence: when the last phone leaves the office the box arms itself, and disarms for the "
              "first one in the morning.",
     "graph": {"nodes": [
         {"id": "n1", "type": "when.presence", "cfg": {"event": "last_out"}, "x": 40, "y": 80},
         {"id": "n2", "type": "do.arm", "cfg": {"mode": "away"}, "x": 290, "y": 80},
         {"id": "n3", "type": "when.presence", "cfg": {"event": "first_in"}, "x": 40, "y": 260},
         {"id": "n4", "type": "if.time", "cfg": {"from": "06:00", "to": "20:00"}, "x": 290, "y": 260},
         {"id": "n5", "type": "do.arm", "cfg": {"mode": "disarmed"}, "x": 540, "y": 260}],
         "edges": [{"from": "n1", "port": "out", "to": "n2"}, {"from": "n3", "port": "out", "to": "n4"},
                   {"from": "n4", "port": "yes", "to": "n5"}]}},
    {"key": "server_room", "icon": "bi-thermometer-high", "name": "Server room above 30 °C → AC on, alert",
     "about": "Temperature crosses 30 °C: switch the backup AC / fan on and send a warning.",
     "graph": _flow([("when.thing", {"kind": "climate", "prop": "temperature", "op": "above", "value": "30"}),
                     ("do.thing", {"thing": "area:switch", "command": "on"}),
                     ("do.notify", {"text": "🌡 {thing_name}: {value} — cooling switched on", "level": "warning"})])},
    {"key": "sunset", "icon": "bi-sunset", "name": "Sunset → outside lights on, arm Night at 22:00",
     "about": "Lights follow the sun; the box arms Night at 22:00.",
     "graph": {"nodes": [
         {"id": "n1", "type": "when.time", "cfg": {"at": "sunset", "offset": 0}, "x": 40, "y": 80},
         {"id": "n2", "type": "do.thing", "cfg": {"thing": "kind:light", "command": "on"}, "x": 290, "y": 80},
         {"id": "n3", "type": "when.time", "cfg": {"at": "22:00"}, "x": 40, "y": 260},
         {"id": "n4", "type": "do.arm", "cfg": {"mode": "night"}, "x": 290, "y": 260}],
         "edges": [{"from": "n1", "port": "out", "to": "n2"}, {"from": "n3", "port": "out", "to": "n4"}]}},
    {"key": "wan_down", "icon": "bi-wifi-off", "name": "Internet line down → switch the backup router on",
     "about": "A box alert about a WAN line: power-cycle the modem through a smart plug and tell you.",
     "graph": _flow([("when.box", {"contains": "wan", "level": "warning"}),
                     ("do.thing", {"thing": "", "command": "off", "seconds": 15}),
                     ("do.notify", {"text": "{alert} — the modem plug was power-cycled", "level": "warning"})])},
    {"key": "gate_button", "icon": "bi-hand-index", "name": "Desk button: open the gate and show it",
     "about": "A button on the security desk and in the phone app: open the gate and bring its camera up.",
     "graph": _flow([("when.button", {"label": "Open the gate"}),
                     ("do.thing", {"thing": "", "command": "open"}),
                     ("do.show", {"title": "Gate opened by {by}", "level": "info", "notify": False})])},
]
BY_KEY = {r["key"]: r for r in RECIPES}
