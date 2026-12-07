"""Who the simulated devices are: names, phones, browsers — so logs read like a real crowd."""
import random

FIRST = ["Awa", "Lamin", "Fatou", "Ebrima", "Isatou", "Modou", "Mariama", "Ousman", "Binta", "Alieu", "Kaddy",
         "Momodou", "Haddy", "Bakary", "Jainaba", "Sainabou", "Omar", "Ndey", "Musa", "Aminata", "Pa", "Yusupha",
         "Fanta", "Abdoulie", "Nyima", "Sheriff", "Adama", "Kumba", "Saikou", "Oumie", "Malick", "Rohey",
         "Babucarr", "Mam", "Seedy", "Hawa", "Lamin K.", "Muhammed", "Ida", "Buba", "Satou", "Dawda", "Tida"]

DEVICES = [
    ("Galaxy A14", "android", "Mozilla/5.0 (Linux; Android 14; SM-A145F) AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/131.0.0.0 Mobile Safari/537.36", 28),
    ("Tecno Spark 20", "android", "Mozilla/5.0 (Linux; Android 13; TECNO KJ5) AppleWebKit/537.36 (KHTML, like Gecko) "
                                  "Chrome/130.0.0.0 Mobile Safari/537.36", 22),
    ("Infinix Hot 40", "android", "Mozilla/5.0 (Linux; Android 13; Infinix X6836) AppleWebKit/537.36 (KHTML, like "
                                  "Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", 16),
    ("iPhone 12", "ios", "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like "
                         "Gecko) Version/17.6 Mobile/15E148 Safari/604.1", 10),
    ("iPhone 15", "ios", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like "
                         "Gecko) Version/18.1 Mobile/15E148 Safari/604.1", 5),
    ("Redmi Note 13", "android", "Mozilla/5.0 (Linux; Android 14; 23129RAA4G) AppleWebKit/537.36 (KHTML, like Gecko) "
                                 "Chrome/131.0.0.0 Mobile Safari/537.36", 9),
    ("HP laptop", "windows", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0", 6),
    ("MacBook Air", "macos", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like "
                             "Gecko) Version/18.1 Safari/605.1.15", 2),
    ("Smart TV", "tv", "Mozilla/5.0 (Linux; Android 11; Smart TV Build/RP1A) AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36", 2),
]

PROBES = {   # what each OS fetches to decide "is there a captive portal?"
    "android": ("connectivitycheck.gstatic.com", "/generate_204"),
    "ios": ("captive.apple.com", "/hotspot-detect.html"),
    "macos": ("captive.apple.com", "/hotspot-detect.html"),
    "windows": ("www.msftconnecttest.com", "/connecttest.txt"),
    "tv": ("connectivitycheck.gstatic.com", "/generate_204"),
}


def person(rng=random):
    model, os_, ua, _ = rng.choices(DEVICES, weights=[d[3] for d in DEVICES])[0]
    name = rng.choice(FIRST)
    host = (name.split()[0] + "-" + model.split()[0]).replace(" ", "")
    return {"name": f"{name}'s {model}", "model": model, "os": os_, "ua": ua, "hostname": host}
