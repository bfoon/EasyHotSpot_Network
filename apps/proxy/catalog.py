"""What the proxy knows about the internet: site categories for rules, and the download networks it can cache.

Plain data, no Django: the engine and the pages both read it.  A site matches a domain when it IS the domain or
ends with "." + domain (so "googlevideo.com" covers "rr3---sn-4g5e.googlevideo.com")."""

import re

# key: (label, icon, what it is for people choosing a rule, domains)
CATEGORIES = {
    "video": ("Video streaming", "bi-play-btn",
              "YouTube, TikTok, Netflix, Showmax… — the biggest data users on any hotspot",
              ["youtube.com", "googlevideo.com", "ytimg.com", "youtu.be", "youtube-nocookie.com",
               "netflix.com", "nflxvideo.net", "nflximg.net", "nflxso.net",
               "tiktok.com", "tiktokcdn.com", "tiktokv.com", "tiktokcdn-us.com", "byteoversea.com", "ibyteimg.com",
               "muscdn.com", "primevideo.com", "aiv-cdn.net", "disneyplus.com", "dssott.com", "bamgrid.com",
               "vimeo.com", "vimeocdn.com", "dailymotion.com", "dmcdn.net", "twitch.tv", "ttvnw.net", "jtvnw.net",
               "showmax.com", "dstv.com", "dstv.stream", "iroko.tv", "irokotv.com", "kick.com"]),
    "social": ("Social media", "bi-people",
               "Facebook, Instagram, X, Snapchat…",
               ["facebook.com", "fbcdn.net", "fb.com", "fbsbx.com", "instagram.com", "cdninstagram.com",
                "twitter.com", "x.com", "twimg.com", "t.co", "snapchat.com", "sc-cdn.net", "snap-dev.net",
                "linkedin.com", "licdn.com", "pinterest.com", "pinimg.com", "reddit.com", "redd.it",
                "redditmedia.com", "redditstatic.com", "threads.net", "tumblr.com"]),
    "messaging": ("Messaging & calls", "bi-chat-dots",
                  "WhatsApp, Telegram, Messenger, Zoom… — what people need to keep working",
                  ["whatsapp.com", "whatsapp.net", "wa.me", "telegram.org", "t.me", "telegram.me", "signal.org",
                   "messenger.com", "viber.com", "imo.im", "skype.com", "zoom.us", "zoom.com",
                   "teams.microsoft.com", "meet.google.com", "discord.com", "discord.gg", "discordapp.com",
                   "discordapp.net"]),
    "updates": ("System updates", "bi-arrow-repeat",
                "Windows, Apple, Android and Linux updates — big downloads that start by themselves",
                ["windowsupdate.com", "update.microsoft.com", "delivery.mp.microsoft.com", "officecdn.microsoft.com",
                 "swcdn.apple.com", "swdist.apple.com", "updates.cdn-apple.com", "appldnld.apple.com",
                 "mesu.apple.com", "oscdn.apple.com", "gvt1.com", "dl.google.com", "android.clients.google.com",
                 "ospserver.net", "d.miui.com", "update.dbankcdn.com", "update.hicloud.com",
                 "archive.ubuntu.com", "security.ubuntu.com", "deb.debian.org", "security.debian.org"]),
    "games": ("Games & game downloads", "bi-controller",
              "Steam, PlayStation, Xbox, Free Fire, PUBG, Roblox…",
              ["steamcontent.com", "steampowered.com", "steamstatic.com", "steamcommunity.com", "epicgames.com",
               "xboxlive.com", "playstation.net", "playstation.com", "riotgames.com", "riotcdn.net", "blizzard.com",
               "battle.net", "roblox.com", "rbxcdn.com", "pubgmobile.com", "igamecj.com", "freefiremobile.com",
               "garena.com", "ea.com", "origin.com", "callofduty.com", "activision.com", "supercell.com"]),
    "music": ("Music & radio", "bi-music-note-beamed",
              "Spotify, Audiomack, Boomplay, SoundCloud…",
              ["spotify.com", "scdn.co", "spotifycdn.com", "audiomack.com", "boomplay.com", "boomplaymusic.com",
               "soundcloud.com", "sndcdn.com", "deezer.com", "dzcdn.net", "music.apple.com", "tidal.com"]),
    "storage": ("Cloud backup & storage", "bi-cloud-upload",
                "iCloud, Google Drive, OneDrive, Dropbox — phones backing up photos eat a whole plan",
                ["icloud.com", "icloud-content.com", "drive.google.com", "docs.googleusercontent.com",
                 "photos.google.com", "onedrive.live.com", "1drv.com", "1drv.ms", "sharepoint.com", "dropbox.com",
                 "dropboxusercontent.com", "mega.nz", "mega.co.nz", "mega.io", "wetransfer.com", "box.com"]),
    "appstores": ("App stores", "bi-bag",
                  "Google Play and the App Store",
                  ["play.google.com", "play.googleapis.com", "apps.apple.com", "itunes.apple.com",
                   "galaxystore.samsung.com", "appgallery.huawei.com"]),
    "ads": ("Ads & trackers", "bi-megaphone",
            "Ad networks and trackers — data customers pay for and never asked for",
            ["doubleclick.net", "googlesyndication.com", "googleadservices.com", "adservice.google.com",
             "app-measurement.com", "adnxs.com", "criteo.com", "criteo.net", "taboola.com", "outbrain.com",
             "unityads.unity3d.com", "applovin.com", "applvn.com", "moatads.com", "scorecardresearch.com",
             "adsrvr.org", "rubiconproject.com", "pubmatic.com", "amazon-adsystem.com", "mopub.com",
             "inmobi.com", "ironsrc.com", "vungle.com", "chartboost.com"]),
}

# The download networks the update cache keeps (like a game-LAN "lancache"): big files that are the same for
# everybody and are fetched over plain HTTP, so the box can keep one copy and hand it to every device after.
# key: (label, icon, hosts, keep the query string in the cache key?)
DOWNLOADS = {
    "windows": ("Windows & Office updates", "bi-windows",
                ["windowsupdate.com", "update.microsoft.com", "delivery.mp.microsoft.com", "officecdn.microsoft.com",
                 "officecdn.microsoft.com.edgesuite.net"], False),
    "xbox": ("Xbox & Microsoft Store games", "bi-xbox", ["xboxlive.com", "dlassets.xboxlive.com"], False),
    "apple": ("Apple updates (iPhone, iPad, Mac)", "bi-apple",
              ["swcdn.apple.com", "swdist.apple.com", "updates.cdn-apple.com", "appldnld.apple.com",
               "oscdn.apple.com", "updates-http.cdn-apple.com", "iosapps.itunes.apple.com",
               "osxapps.itunes.apple.com"], False),
    "google": ("Android & Chrome downloads", "bi-android2",
               ["gvt1.com", "dl.google.com", "dl.l.google.com", "edgedl.me.gvt1.com"], False),
    # phone makers' own system updates (firmware over plain web, signed by the maker)
    "phones": ("Samsung, Xiaomi & Huawei phone updates", "bi-phone",
               ["ospserver.net", "d.miui.com", "update.dbankcdn.com", "update.dbankcdn.cn", "update.hicloud.com"],
               False),
    "steam": ("Steam games", "bi-steam", ["steamcontent.com", "steampowered.com"], False),
    "epic": ("Epic Games", "bi-controller", ["download.epicgames.com", "download2.epicgames.com",
                                              "download3.epicgames.com", "download4.epicgames.com",
                                              "epicgames-download1.akamaized.net", "fastly-download.epicgames.com"],
             False),
    "blizzard": ("Blizzard (Battle.net)", "bi-controller", ["blzddist1-a.akamaihd.net", "level3.blizzard.com",
                                                            "dist.blizzard.com"], False),
    "riot": ("Riot Games (League, Valorant)", "bi-controller", ["dyn.riotcdn.net", "lol.secure.dyn.riotcdn.net"],
             False),
    "linux": ("Ubuntu & Debian packages", "bi-ubuntu", ["archive.ubuntu.com", "security.ubuntu.com",
                                                         "deb.debian.org", "security.debian.org"], True),
}

# what the pages offer for "who does this rule apply to"
WHO = [
    ("everyone", "Everyone"),
    ("customers", "Hotspot customers (any code or member)"),
    ("trial", "Free-trial users"),
    ("vouchers", "Voucher users"),
    ("members", "Members"),
    ("plans", "People on these plans"),
    ("networks", "Devices on these networks"),
    ("office", "The office (networks that are not hotspot)"),
    ("staff", "Staff signed in to the office proxy"),
]


def matches(host, domain):
    host, domain = host.lower().rstrip("."), domain.lower().strip().lstrip("*").lstrip(".").rstrip(".")
    return bool(domain) and (host == domain or host.endswith("." + domain))


def category_of(host):
    """The category a site belongs to, or "" (the longest matching domain wins: music.apple.com is music)."""
    best, best_len = "", 0
    for key, (_l, _i, _d, domains) in CATEGORIES.items():
        for d in domains:
            if len(d) > best_len and matches(host, d):
                best, best_len = key, len(d)
    return best


# The same file comes from many numbered nodes of one network: Google sends each phone to its own
# "r3---sn-4g5e6nsz.gvt1.com", Windows to "7.tlu.dl.delivery.mp.microsoft.com", Steam to "cache4-ams1.steamcontent.com".
# Keyed by node, every device downloaded its own copy again (TapTap K, 21 Dec 2026: 46.8 GB on gvt1.com, nothing
# from the box). The cache keeps one copy per network instead, as game-LAN caches do. (group, host pattern, one name)
MIRRORS = [
    ("google", re.compile(r"(^|\.)gvt1\.com$"), "gvt1.com"),
    ("google", re.compile(r"^dl(\.l)?\.google\.com$"), "dl.google.com"),
    ("windows", re.compile(r"(^|\.)dl\.delivery\.mp\.microsoft\.com$"), "dl.delivery.mp.microsoft.com"),
    ("windows", re.compile(r"(^|\.)download\.windowsupdate\.com$"), "download.windowsupdate.com"),
    ("apple", re.compile(r"^updates(-http)?\.cdn-apple\.com$"), "updates.cdn-apple.com"),
    ("xbox", re.compile(r"(^|\.)xboxlive\.com$"), "xboxlive.com"),
    ("steam", re.compile(r"(^|\.)steamcontent\.com$"), "steamcontent.com"),
    ("epic", re.compile(r"."), "epicgames"),
    ("blizzard", re.compile(r"."), "blizzard"),
    ("phones", re.compile(r"(^|\.)ospserver\.net$"), "ospserver.net"),
    ("phones", re.compile(r"(^|\.)d\.miui\.com$"), "d.miui.com"),
]


def mirror_of(group, host):
    """The one name a download network's nodes are kept under ("r3---sn-4g5e6nsz.gvt1.com" → "gvt1.com")."""
    host = (host or "").lower().rstrip(".")
    for g, rx, name in MIRRORS:
        if g == group and rx.search(host):
            return name
    return host


def download_group(host):
    """Which download network a host belongs to (for the update cache), or None."""
    for key, (_l, _i, hosts, _q) in DOWNLOADS.items():
        if any(matches(host, h) for h in hosts):
            return key
    return None


def site_of(host):
    """The name a site is shown and counted under: the registered domain, not every CDN node
    ("rr3---sn-4g5e.googlevideo.com" → "googlevideo.com", "news.bbc.co.uk" → "bbc.co.uk")."""
    host = (host or "").lower().rstrip(".")
    if not host or host.replace(".", "").isdigit() or ":" in host:
        return host
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    # two-part public suffixes that are common here and around the world
    if parts[-2] in ("co", "com", "org", "net", "gov", "edu", "ac", "or", "ne", "go") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])
