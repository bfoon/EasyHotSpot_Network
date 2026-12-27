"""What the box looks for: for each weakness its name, how bad it is, its place in the OWASP Top 10 (2021) and CWE, why it
matters to the owner in plain words, and what to do. The finders (pycode, textcode, deps, probe) only say where."""

AREAS = {"A01": "Who may do what", "A02": "Secrets & encryption", "A03": "Injection", "A04": "Design", "A05": "Settings", "A06": "Old libraries",
         "A07": "Signing in", "A08": "Trusting data", "A09": "Logs", "A10": "Reaching inside"}
LEVELS = ("critical", "high", "medium", "low", "info")
RANK = {k: i for i, k in enumerate(LEVELS)}
SURE = {"sure": 1.0, "likely": 0.7, "maybe": 0.35}

# key: (title, level, area, CWE, why, how)
R = {
    "sql": ("Database commands built from what a visitor sends", "critical", "A03", 89,
            "Somebody can type a piece of SQL into a form or address and read, change or empty your whole database.",
            "Give the values apart from the command: cursor.execute(\"… WHERE id = %s\", [value]), or use the ORM."),
    "sql-built": ("A database command glued together from variables", "medium", "A03", 89,
                  "It is safe only as long as none of these variables ever comes from outside. One later change opens the database.",
                  "Pass the values as parameters. For table or column names compare with a fixed list first."),
    "cmd": ("A command for the server built from what a visitor sends", "critical", "A03", 78,
            "Somebody can add a command of their own and run programs on your server.",
            "Call the program with a list and without a shell: subprocess.run([\"tool\", value]), and check the value first."),
    "shell": ("A command run through the shell with variables in it", "medium", "A03", 78,
              "A space, ; or $ in one of these values becomes a command of its own.", "Use a list of arguments and leave shell=True out."),
    "code": ("Text from a visitor is run as program code", "critical", "A03", 95,
             "Whoever sends it can do everything your program can.", "Never eval or exec it. For values use json.loads or ast.literal_eval; for choices a fixed list."),
    "eval": ("Text is run as program code", "medium", "A03", 95, "If anything of this text ever comes from outside, it runs on your server.",
             "Replace eval/exec by json, ast.literal_eval or a table of functions."),
    "deserial": ("Data that can carry a program is unpacked", "critical", "A08", 502,
                 "Python's pickle (and PHP's unserialize) runs what is hidden in the data while it opens it. Here the data comes from outside.",
                 "Use JSON. If it must be pickle, sign the data and check the signature first."),
    "pickle": ("Data is unpacked with pickle", "low", "A08", 502, "Fine for files only your program writes. Dangerous when somebody else can put one there.",
               "Use JSON where you can, and never open a pickle that came from outside."),
    "yaml": ("YAML is read in the unsafe way", "high", "A08", 502, "A prepared YAML file can run programs while it is read.", "Use yaml.safe_load(…)."),
    "path": ("A visitor chooses which file is opened", "high", "A01", 22,
             "With ../../ in the name somebody reads your settings, or overwrites files.",
             "Keep only the name (os.path.basename), join it to a fixed folder, and check that the result is still inside it."),
    "ssrf": ("A visitor chooses which address your server opens", "high", "A10", 918,
             "Your server can reach what visitors can't: the database's network, the router, the box itself.",
             "Allow only the hosts you know, or build the address yourself and take just the number or name."),
    "redirect": ("A visitor chooses where people are sent", "medium", "A01", 601,
                 "A link to your site can lead to a false login page. People trust it, because it starts with your name.",
                 "Check it with url_has_allowed_host_and_scheme(…), or send people only to your own pages."),
    "xss": ("What a visitor types is shown as part of the page", "high", "A03", 79,
            "Somebody can hide a script in a name or message. It runs in the browser of everyone who opens the page, and can act as them.",
            "Let the template escape it (leave mark_safe and |safe away), or clean the HTML first with nh3 or DOMPurify."),
    "safe": ("A page shows text without making it harmless", "low", "A03", 79, "If people can write this text, they can put scripts in your page.",
             "Take |safe away, or clean the HTML before you store it."),
    "ssti": ("A visitor's text is used as a page template", "critical", "A03", 1336, "Templates can call code: this gives a visitor your server.",
             "Use a fixed template and hand the text over as a value."),
    "mass": ("A visitor chooses which fields are saved", "high", "A08", 915, "They can add fields you did not think of, such as is_admin or price.",
             "Name each field you accept."),
    "debug": ("Debug mode is on", "high", "A05", 489, "After any error visitors see your code, your settings and parts of your database.",
              "DEBUG = os.environ.get(\"DEBUG\") == \"1\", and do not set it on the server."),
    "hosts": ("The app answers to any name", "low", "A05", 644, "Links in password e-mails can be made to point at somebody else's site.", "Put your own names in ALLOWED_HOSTS."),
    "cors": ("Any website may use your API in a visitor's name", "medium", "A05", 942, "A page elsewhere can read what your visitor sees, if cookies are allowed too.",
             "List only your own sites in CORS_ALLOWED_ORIGINS."),
    "csrf": ("Protection against forged forms is off", "medium", "A01", 352, "Another website can send this form for a visitor who is signed in at yours.",
             "Remove @csrf_exempt. For a webhook, check its signature instead."),
    "csrf-form": ("A form without its security token", "medium", "A01", 352, "The form is either refused, or its protection is switched off somewhere.", "Put {% csrf_token %} inside the form."),
    "tls": ("The other side's certificate is not checked", "high", "A02", 295, "Somebody on the way can pretend to be the other server and read along, passwords too.",
            "Take verify=False away. For your own server, give its certificate: verify=\"/path/ca.pem\"."),
    "http": ("Data goes over the internet unencrypted", "low", "A02", 319, "Everyone on the way can read and change it.", "Use https://."),
    "hash": ("Passwords are kept with a weak method", "high", "A02", 916, "MD5 and SHA-1 are so fast that a stolen list is cracked in minutes.",
             "Use the framework: make_password / check_password, password_hash, bcrypt or argon2."),
    "random": ("A secret is made with predictable numbers", "medium", "A02", 338, "random can be calculated ahead: somebody guesses the code or token.", "Use the secrets module: secrets.token_urlsafe(32), secrets.randbelow(10**6)."),
    "jwt": ("Sign-in tokens are accepted without a check", "critical", "A07", 347, "Anybody can write a token that says they are the administrator.",
            "Verify the signature and name the algorithm: jwt.decode(token, KEY, algorithms=[\"HS256\"])."),
    "open-write": ("Anyone can change data here, without signing in", "high", "A01", 306, "This address saves or deletes something and does not ask who you are.",
                   "Put @login_required on it (or LoginRequiredMixin, or a permission class)."),
    "owner": ("Is this theirs? The page does not ask", "low", "A01", 639, "It takes a number from the address and changes that record. Whoever is signed in can try the next number.",
              "Look it up together with its owner: get_object_or_404(Order, pk=pk, user=request.user)."),
    "api-open": ("The API is open by default", "medium", "A01", 306, "Without DEFAULT_PERMISSION_CLASSES every new API address is open to everybody.",
                 "Set DEFAULT_PERMISSION_CLASSES to IsAuthenticated, and open single ones on purpose."),
    "api-any": ("This API address is open to everybody", "low", "A01", 306, "It says AllowAny. That is right for sign-in and public lists only.", "Check that it should be open, else use IsAuthenticated."),
    "all-fields": ("The API gives and takes every field", "low", "A01", 213, "New fields, private ones too, show up in the API by themselves.", "List the fields."),
    "all-user": ("The API gives and takes every field of the accounts", "high", "A01", 213, "That can include password hashes and the switch that makes somebody an administrator.", "List the fields you mean."),
    "tar": ("An archive is unpacked without a check", "medium", "A01", 22, "A prepared archive writes files outside the folder.", "tar.extractall(path, filter=\"data\")."),
    "mktemp": ("A temporary file with a guessable name", "low", "A01", 377, "Another program can put its own file there first.", "Use tempfile.NamedTemporaryFile or mkstemp."),
    "storage": ("The sign-in token lies where any script can read it", "low", "A07", 922, "One script hidden in a page, and the token is gone.", "Keep it in a cookie with HttpOnly."),
    "postmsg": ("Messages go to any website", "low", "A01", 346, "Whichever page holds yours reads them.", "Name the receiver instead of \"*\"."),
    "docker-root": ("The container runs as root", "low", "A05", 250, "Who breaks out of the app is root in the container.", "Add a user in the Dockerfile and switch to it: USER app."),
    "docker-sock": ("The container controls Docker itself", "high", "A05", 250, "With docker.sock inside, whoever gets into the app owns the whole server.", "Take the docker.sock line away."),
    "docker-priv": ("The container has all rights on the server", "high", "A05", 250, "privileged takes away the wall between the app and the server.", "Remove privileged: true and give only what it needs."),
    "db-port": ("The database is open to the network", "medium", "A05", 668, "ports: on a database lets everyone who reaches the server try passwords.", "Leave ports: away. The app reaches it by name inside Docker."),
    "dep": ("A library with a known hole", "high", "A06", 1395, "The hole is public, and programs search the internet for apps that still have it.", "Update it."),
    "secret": ("A password or key in the code", "high", "A07", 798, "Everyone who ever gets a copy of the code has it.", "Open the project's Secrets page: the box moves it out for you."),
    # seen from outside, on the running app
    "live-debug": ("Visitors see the debug page", "high", "A05", 489, "The running app shows its code and settings after an error.", "Switch debug off on the server and start the app again."),
    "live-file": ("A private file can be downloaded", "critical", "A05", 538, "The running app hands out a file that is meant for the server only.", "Do not serve the project's folder. Move the file, or refuse it in the web server."),
    "live-sql": ("The database answers to a visitor's quote mark", "critical", "A03", 89, "A single ' in this field caused a database error: the text reaches the database as a command.", "Use parameters for this query."),
    "live-xss": ("The page repeats HTML that a visitor sends", "high", "A03", 79, "The box sent a harmless marker, and the page gave it back as real HTML. A script would run just the same.", "Escape it where it is shown."),
    "live-redirect": ("The app sends people to any website", "medium", "A01", 601, "A link that begins with your address can end on a false page.", "Allow only your own addresses."),
    "live-path": ("A visitor can read files of the server", "critical", "A01", 22, "With ../ in the address the app gave back a file from the system.", "Check the file name, and stay inside one folder."),
    "live-open": ("A page for signed-in people opens without signing in", "medium", "A01", 306, "Its name says it is for staff, and the running app shows it to anybody.", "Ask for a sign-in."),
    "live-host": ("The app believes any name it is called by", "low", "A05", 644, "It wrote the false name we sent into its own links. Password e-mails could carry a link to somebody else's site.", "Set ALLOWED_HOSTS, or a fixed address for links."),
    "live-cors": ("Other websites may read answers with the visitor's cookies", "high", "A05", 942, "A page elsewhere can use your app as the visitor who is signed in.", "Allow only your own sites."),
    "live-cookie": ("The sign-in cookie is not protected", "medium", "A05", 1004, "Without HttpOnly a script can steal it.", "Set HttpOnly, SameSite=Lax and, with https, Secure."),
    "live-headers": ("Browser protections are not switched on", "low", "A05", 693, "Browsers can refuse foreign scripts and hidden frames, if the app asks for it.", "Send Content-Security-Policy, X-Content-Type-Options: nosniff and X-Frame-Options."),
    "live-list": ("A folder shows its list of files", "medium", "A05", 548, "Anybody can browse and download what lies there.", "Switch directory listing off."),
}


def rule(key):
    t = R[key]
    return {"title": t[0], "level": t[1], "area": t[2], "cwe": t[3], "why": t[4], "how": t[5]}


def found(key, path, line, code="", sure="likely", flow=None, fn="", source="code", **kw):
    """One finding, as every finder gives it. kw may change title, level, why, how."""
    return {"rule": key, "path": path, "line": int(line or 0), "code": (code or "").strip()[:400], "sure": sure, "flow": flow or [], "fn": fn, "source": source,
            **rule(key), **kw}


def lower(level, by=1):
    return LEVELS[min(RANK[level] + by, 3)]


def score(rows):
    """100 down to 0 for the open ones, and a letter. A sure critical hole never leaves more than an F, a sure high one no more than a C+."""
    import math
    weight = {"critical": 25, "high": 12, "medium": 4, "low": 1, "info": 0}
    s = round(100 * math.exp(-sum(weight[r["level"]] * SURE.get(r["sure"], .5) for r in rows) / 55))
    if any(r["level"] == "critical" and r["sure"] != "maybe" for r in rows):
        s = min(s, 39)
    elif any(r["level"] == "high" and r["sure"] != "maybe" for r in rows):
        s = min(s, 74)
    return s, grade(s)


def grade(s):
    return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"
