"""What can be run in a project: its language, the usual commands of its framework, its own scripts and Makefile targets,
and every file that is a script. Read from the box's Git, so the page knows before anything runs."""
import json
import re
import shlex

from . import git as G

SKIP = re.compile(r"(^|/)(node_modules|vendor|\.venv|venv|dist|build|target|\.git|migrations|__pycache__|static|assets)/")
# a script's ending: (how it runs, language)
RUNNERS = {"py": ("python {f}", "python"), "sh": ("bash {f}", ""), "js": ("node {f}", "node"), "mjs": ("node {f}", "node"), "cjs": ("node {f}", "node"),
           "ts": ("npx --yes tsx {f}", "node"), "php": ("php {f}", "php"), "rb": ("ruby {f}", "ruby"), "go": ("go run {f}", "go"),
           "pl": ("perl {f}", "perl"), "lua": ("lua {f}", ""), "r": ("Rscript {f}", "r"), "jl": ("julia {f}", "julia"),
           "ex": ("elixir {f}", "elixir"), "exs": ("elixir {f}", "elixir"), "dart": ("dart run {f}", "flutter"), "swift": ("swift {f}", "swift"),
           "java": ("java {f}", "java"), "c": ("gcc -o /tmp/a.out {f} && /tmp/a.out", "c"), "cpp": ("g++ -o /tmp/a.out {f} && /tmp/a.out", "c"),
           "rs": ("rustc -o /tmp/a.out {f} && /tmp/a.out", "rust")}
NAMES = re.compile(r"^[A-Za-z0-9 ._:@+/-]{1,80}$")


def runner(path):
    """(the command line, the language it needs) for one file, or None."""
    ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    if ext not in RUNNERS:
        return None
    line, tool = RUNNERS[ext]
    return line.replace("{f}", shlex.quote(path)), tool


def scan(repo, rev=None):
    """{"tool", "groups": [{"title", "tool", "items": [{"label", "line"}]}], "scripts": [{"path", "line", "tool"}], "wants": [services]}"""
    sha = G.resolve(repo, rev or repo.default_branch)
    if not sha:
        return {"tool": "", "groups": [], "scripts": [], "wants": []}
    files = [f for f in G.git(repo, "ls-tree", "-r", "--name-only", "-z", sha, timeout=60).split("\0") if f][:20000]
    have = set(files)

    def read(path):
        try:
            return G.blob(repo, sha, path)[0][:300_000].decode(errors="replace")
        except G.GitError:
            return ""
    groups = []
    dirs = [""] + sorted({f.split("/")[0] + "/" for f in files if "/" in f and not SKIP.search(f) and not f.startswith(".")})[:40]
    for d in dirs:
        cd = f"cd {shlex.quote(d.rstrip('/'))} && " if d else ""
        where = f" · {d.rstrip('/')}" if d else ""

        def add(title, tool, items, cd=cd, where=where):
            groups.append({"title": title + where, "tool": tool, "items": [{"label": lb, "line": (f"({cd}{ln})" if cd else ln)} for lb, ln in items]})
        py = have & {d + "requirements.txt", d + "pyproject.toml", d + "manage.py", d + "Pipfile", d + "setup.py"}
        if py:
            inst = "-r requirements.txt" if d + "requirements.txt" in have else "-e ." if have & {d + "pyproject.toml", d + "setup.py"} else ""
            act = ". .venv/bin/activate && "
            items = [("Set up", f"python -m venv .venv && {act}pip install {inst or 'django'}" if d else
                      f"python -m venv .venv && {act}pip install {inst or 'django'}")]
            use = act if d else ""
            if d + "manage.py" in have:
                items += [("Start", use + "python manage.py runserver"), ("Migrate", use + "python manage.py migrate"),
                          ("Make migrations", use + "python manage.py makemigrations"), ("Make an administrator", use + "python manage.py createsuperuser"),
                          ("Django shell", use + "python manage.py shell"), ("Tests", use + "python manage.py test"), ("Check", use + "python manage.py check")]
            else:
                src = next((f for f in ("main.py", "app.py") if d + f in have), "")
                text = read(d + src) if src else ""
                m = re.search(r"(?m)^(\w+)\s*=\s*FastAPI\s*\(", text)
                if m:
                    items.append(("Start", f"{use}uvicorn {src[:-3]}:{m.group(1)} --reload"))
                elif src:
                    items.append(("Start", f"{use}python {src}"))
                items.append(("Tests", use + "python -m pytest"))
            add("Django" if d + "manage.py" in have else "Python", "python", items)
        if d + "package.json" in have:
            try:
                pkg = json.loads(read(d + "package.json") or "{}")
            except ValueError:
                pkg = {}
            pm = "npx --yes pnpm" if d + "pnpm-lock.yaml" in have else "npx --yes yarn" if d + "yarn.lock" in have else "npm"
            scripts = pkg.get("scripts") if isinstance(pkg, dict) and isinstance(pkg.get("scripts"), dict) else {}
            names = [k for k in scripts if isinstance(k, str) and NAMES.match(k)]
            names.sort(key=lambda k: (["dev", "start", "serve", "build", "test", "lint"].index(k) if k in ("dev", "start", "serve", "build", "test", "lint") else 9))
            add("Node.js", "node", [("Set up", f"{pm} install")] + [(k, f"{pm} run {shlex.quote(k)}") for k in names[:14]])
        if d + "composer.json" in have or d + "artisan" in have or (not d and "index.php" in have):
            items = [("Set up", "composer install")] if d + "composer.json" in have else []
            items += [("Start", "php artisan serve"), ("Migrate", "php artisan migrate"), ("Tinker", "php artisan tinker"), ("Tests", "php artisan test")] \
                if d + "artisan" in have else [("Start", "php -S 0.0.0.0:8000" + (" -t public" if d + "public/index.php" in have else ""))]
            add("Laravel" if d + "artisan" in have else "PHP", "php", items)
        if d + "pubspec.yaml" in have:
            add("Flutter", "flutter", [("Set up", "flutter pub get"), ("Start in the browser", "flutter run -d web-server --web-port 8080 --web-hostname 0.0.0.0"),
                                       ("Tests", "flutter test"), ("Look for mistakes", "flutter analyze"), ("Build the APK", "flutter build apk --release")])
        elif d + "gradlew" in have:
            android = d + "app/build.gradle" in have or d + "app/build.gradle.kts" in have or d + "settings.gradle" in have and d + "gradle.properties" in have
            add("Gradle", "android" if android else "java", [("Build", "bash ./gradlew build"), ("Tests", "bash ./gradlew test"), ("Its tasks", "bash ./gradlew tasks")])
        elif d + "pom.xml" in have:
            mvn = "bash ./mvnw" if d + "mvnw" in have else "mvn"
            add("Maven", "java", [("Build", f"{mvn} package"), ("Tests", f"{mvn} test")] + ([("Start", f"{mvn} spring-boot:run")] if "spring-boot" in read(d + "pom.xml") else []))
        if any(f.startswith(d) and "/" not in f[len(d):] and f.endswith((".csproj", ".sln", ".fsproj")) for f in files):
            add(".NET", "dotnet", [("Set up", "dotnet restore"), ("Start", "dotnet run"), ("Build", "dotnet build"), ("Tests", "dotnet test")])
        if d + "go.mod" in have:
            add("Go", "go", [("Start", "go run ."), ("Build", "go build ./..."), ("Tests", "go test ./...")])
        if d + "Cargo.toml" in have:
            add("Rust", "rust", [("Start", "cargo run"), ("Build", "cargo build --release"), ("Tests", "cargo test")])
        if d + "Gemfile" in have:
            rails = d + "bin/rails" in have
            add("Rails" if rails else "Ruby", "ruby", [("Set up", "bundle install")] + ([("Start", "bin/rails server -b 0.0.0.0"), ("Migrate", "bin/rails db:migrate"),
                                                                                      ("Console", "bin/rails console"), ("Tests", "bin/rails test")] if rails else []))
        if d + "mix.exs" in have:
            add("Elixir", "elixir", [("Set up", "mix deps.get"), ("Tests", "mix test"), ("Start", "mix run")])
        if d + "deno.json" in have or d + "deno.jsonc" in have:
            add("Deno", "deno", [("Its tasks", "deno task")])
        if d + "CMakeLists.txt" in have:
            add("CMake", "c", [("Build", "cmake -B build && cmake --build build -j")])
        mk = next((d + f for f in ("Makefile", "makefile", "GNUmakefile") if d + f in have), "")
        if mk:
            targets = [t for t in dict.fromkeys(re.findall(r"(?m)^([A-Za-z0-9][A-Za-z0-9_-]*)\s*:(?!=)", read(mk)))][:14]
            if targets:
                add("Makefile", "", [(t, f"make {t}") for t in targets])
    scripts = []
    for f in sorted((f for f in files if not SKIP.search(f)), key=lambda f: (f.count("/"), f)):
        r = runner(f)
        if r and not re.search(r"(^|/)(__init__|conftest|setup|manage)\.py$|\.(min|config|test|spec|d)\.[jt]s$", f):
            scripts.append({"path": f, "line": r[0], "tool": r[1]})
    if groups:
        tool = next((g["tool"] for g in groups if g["tool"]), "")
    else:
        count = {}
        for s in scripts:
            if s["tool"]:
                count[s["tool"]] = count.get(s["tool"], 0) + 1
        tool = max(count, key=count.get) if count else ""
    hints = " ".join(read(f) for f in ("requirements.txt", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "package.json",
                                       ".env.example") if f in have).lower()
    wants = [k for k, rx in (("postgres", r"psycopg|postgres|\"pg\""), ("redis", r"redis"), ("mariadb", r"mysql|mariadb"), ("mongo", r"mongo")) if re.search(rx, hints)]
    return {"tool": tool, "groups": groups[:20], "scripts": scripts[:400], "wants": wants}
