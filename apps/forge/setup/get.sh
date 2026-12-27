#!/usr/bin/env bash
# EasyHotSpot - get @@NAME@@ and build it (macOS, Linux, Git Bash). Run it with:  bash get-@@NAME@@.sh
# Run it again to update. Works with the old bash 3.2 of macOS.
NAME='@@NAME@@'
URL='@@URL@@'
FAILED='' NOTES='' ANY=''
RUN_DIRS=() RUN_CMDS=()

say()  { printf '\n\033[36m== %s\033[0m\n' "$*"; }
note() { NOTES="$NOTES  - $*
"; printf '   \033[33m%s\033[0m\n' "$*"; }
bad()  { FAILED="${FAILED:+$FAILED, }$1"; }
have() { command -v "$1" >/dev/null 2>&1; }
step() { local what=$1; shift; printf '   \033[2m> %s\033[0m\n' "$what"; "$@" </dev/null || { bad "$what"; printf '   \033[31mThis step failed: %s\033[0m\n' "$what"; return 1; }; }
start_with() { RUN_DIRS+=("$1"); RUN_CMDS+=("$2"); }

set_env() {   # .env from the project's example, made to fit one computer
  [ -e .env ] && return
  local from='' f; for f in .env.example .env.sample env.example .env.dist; do [ -f "$f" ] && { from=$f; break; }; done
  [ -n "$from" ] || return
  local secret; secret=$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom 2>/dev/null | head -c 48)
  awk -v secret="$secret" '
    function val(s) { sub(/^[^=]*=[ \t]*/, "", s); gsub(/["\047\r]/, "", s); sub(/[ \t]+$/, "", s); return s }
    function key(s) { sub(/[ \t]*=.*/, "", s); gsub(/[ \t]/, "", s); return s }
    function group(k) { if (match(k, /^[A-Za-z]+/)) return substr(k, 1, RLENGTH); return k }
    BEGIN { inside = "(^|@|//)(db|database|postgres|postgresql|mysql|mariadb|redis|rabbitmq|mongo|mongodb|memcached|minio)(:[0-9]+)?(/|$)"
            service = "^(DB|DATABASE|POSTGRES|POSTGRESQL|PG|SQL|MYSQL|MARIADB|REDIS|CELERY|CACHE|CHANNEL|CHANNELS|BROKER|RABBITMQ|MONGO|MONGODB|MEMCACHED|MINIO)$" }
    { line[NR] = $0; sub(/\r$/, "", line[NR]) }
    /^[ \t]*[A-Za-z][A-Za-z0-9_]*[ \t]*=/ { g = group(key($0)); if (toupper(g) ~ service && val($0) ~ inside) off[g] = 1 }
    END { for (i = 1; i <= NR; i++) { s = line[i]
      if (s ~ /^[ \t]*[A-Za-z][A-Za-z0-9_]*[ \t]*=/) { k = key(s); v = val(s); lv = tolower(v)
        if ((group(k) in off) || v ~ inside) s = "# (only between Docker containers) " s
        else if (k ~ /(SECRET_KEY$|^APP_SECRET$)/ && (v == "" || lv ~ /replace|change|your|example|secret|insecure|xxx/)) s = k "=" secret
        else if (k ~ /(^|_)DEBUG$/ && lv ~ /^(0|false|no|off)$/) s = k "=1" }
      print s } }' "$from" > .env
  note "Settings: .env is made from $from. Look through it for passwords and keys the project needs."
}

python_of() { local p; for p in python3 python py; do have $p && [ "$($p -c 'import sys; print(sys.version_info[0])' 2>/dev/null)" = 3 ] && { echo $p; return; }; done; return 1; }
build_python() {
  local d=$1 py p ok=1; say "Python: $d"
  py=.venv/bin/python; [ -d .venv/Scripts ] && py=.venv/Scripts/python.exe
  if [ ! -x "$py" ]; then
    p=$(python_of) || { bad Python; note 'Python 3 is missing: install it (python.org, or your package manager), then run this again.'; return; }
    step 'make .venv' "$p" -m venv .venv || { note 'On Debian and Ubuntu: sudo apt install python3-venv'; rm -rf .venv; return; }
    [ -d .venv/Scripts ] && py=.venv/Scripts/python.exe
  fi
  if [ -f requirements.txt ]; then step 'install requirements.txt' "$py" -m pip install --disable-pip-version-check -q -r requirements.txt || ok=
  elif [ -f pyproject.toml ] || [ -f setup.py ]; then step 'install the project' "$py" -m pip install --disable-pip-version-check -q -e . || ok=; fi
  if [ -f manage.py ]; then
    [ -n "$ok" ] && { step 'prepare the database (migrate)' "$py" manage.py migrate --noinput || note 'The database could not be prepared: check the database settings in .env.'; }
    start_with "$d" "$py manage.py runserver"
    note "A first administrator: cd \"$d\" && $py manage.py createsuperuser"
  elif [ -n "$ok" ]; then local f; for f in main.py app.py; do [ -f $f ] && { start_with "$d" "$py $f"; break; }; done; fi
}
script_of() { node -e 'const s=(JSON.parse(require("fs").readFileSync("package.json","utf8")).scripts)||{};process.exit(s[process.argv[1]]?0:1)' "$1"; }
build_node() {
  local d=$1 r; say "Node.js: $d"
  have npm || { bad Node.js; note 'Node.js is missing: install it from nodejs.org, then run this again.'; return; }
  if [ -f pnpm-lock.yaml ]; then step 'pnpm install' npx --yes pnpm install || return
  elif [ -f yarn.lock ]; then step 'yarn install' npx --yes yarn install || return
  elif [ -f package-lock.json ]; then step 'npm ci' npm ci --no-fund --no-audit || return
  else step 'npm install' npm install --no-fund --no-audit || return; fi
  script_of build && step 'npm run build' npm run build
  for r in dev start serve; do script_of $r && { start_with "$d" "npm run $r"; break; }; done
}
simple() {    # title, tool, where to get it, how it starts, arguments...
  local title=$1 tool=$2 where=$3 run=$4; shift 4; say "$title: $PWD"
  have "$tool" || { bad "$title"; note "$title is missing ($tool): $where"; return; }
  step "$tool $*" "$tool" "$@" && [ -n "$run" ] && start_with "$PWD" "$run"
}
build_dir() {
  local d=$1 here=$PWD f found=''; cd "$d" || return 1
  if [ -f manage.py ] || [ -f requirements.txt ] || [ -f pyproject.toml ] || [ -f setup.py ]; then set_env; build_python "$d"; found=1; fi
  if [ -f package.json ]; then set_env; build_node "$d"; found=1; fi
  if [ -f composer.json ]; then set_env; simple PHP composer 'get it from getcomposer.org' '' install --no-interaction; found=1
    if [ -f artisan ] && have php; then step 'php artisan key:generate' php artisan key:generate; start_with "$d" 'php artisan serve'; fi; fi
  if [ -f pubspec.yaml ]; then simple Flutter flutter 'get it from flutter.dev' 'flutter run' pub get; found=1
  elif [ -f gradlew ]; then say "Gradle: $d"; step 'gradlew assemble' bash ./gradlew assemble; found=1
  elif [ -f pom.xml ]; then simple Maven mvn 'get it from maven.apache.org' '' -q package -DskipTests; found=1; fi
  for f in *.sln *.csproj *.fsproj; do [ -f "$f" ] && { simple .NET dotnet 'get it from dot.net' 'dotnet run' build; found=1; break; }; done
  if [ -f go.mod ]; then simple Go go 'get it from go.dev' 'go run .' build ./...; found=1; fi
  if [ -f Cargo.toml ]; then simple Rust cargo 'get it from rustup.rs' 'cargo run' build; found=1; fi
  cd "$here" || exit 1; [ -n "$found" ] && ANY=1
}

have git || { echo 'Git is missing: install it from git-scm.com (or your package manager), then run this again.'; exit 1; }
@@TRUST_SH@@
DIR="$PWD/$NAME"; [ "$(basename "$PWD")" = "$NAME" ] && [ -d .git ] && DIR=$PWD
if [ -d "$DIR/.git" ]; then
  say "Updating $DIR"; git -C "$DIR" pull --ff-only || note 'Not updated: you have changes of your own there, or the box did not answer. It is built as it is.'
elif [ -d "$DIR" ] && [ -n "$(ls -A "$DIR")" ]; then echo "There is another folder with this name already: $DIR. Rename it, or run this somewhere else."; exit 1
else say "Getting $NAME into $DIR"; echo '   When git asks: your user name and password of the box.'
  git clone "$URL" "$DIR" || { echo 'It could not be cloned: see what git says above.'; exit 1; }; fi

if [ -f "$DIR/.ehs/setup.sh" ]; then
  say "The project's own setup (.ehs/setup.sh)"; (cd "$DIR" && bash .ehs/setup.sh) || bad .ehs/setup.sh; ANY=1
else
  build_dir "$DIR"
  if [ ! -f "$DIR/pubspec.yaml" ]; then for s in "$DIR"/*/; do s=${s%/}; [ -d "$s" ] || continue
    case "${s##*/}" in node_modules|vendor|venv|env|build|dist|target|docs|static|android|ios) ;; *) build_dir "$s";; esac; done; fi
fi

echo
if [ -n "$FAILED" ]; then printf '\033[31mGot %s, but not everything worked: %s.\033[0m\n' "$NAME" "$FAILED"
elif [ -n "$ANY" ]; then printf '\033[32m%s is ready in %s\033[0m\n' "$NAME" "$DIR"
else printf '\033[32m%s is in %s. There is nothing to build in it.\033[0m\n' "$NAME" "$DIR"; fi
printf '%s' "$NOTES"
for f in docker-compose.yml docker-compose.yaml compose.yml compose.yaml; do [ -f "$DIR/$f" ] && {
  printf '  - It also runs whole, with its database, in Docker:\n      cd "%s"\n' "$DIR"
  grep -q '^# (only between Docker containers) ' "$DIR/.env" 2>/dev/null && echo "      sed -i.bak 's/^# (only between Docker containers) //' .env      (switches the Docker settings on)"
  echo '      docker compose up -d --build'; break; }; done
if [ ${#RUN_DIRS[@]} -gt 0 ]; then
  echo 'To start it:'; i=0; while [ $i -lt ${#RUN_DIRS[@]} ]; do echo "  cd \"${RUN_DIRS[$i]}\" && ${RUN_CMDS[$i]}"; i=$((i+1)); done
  if [ -z "$FAILED" ] && [ -z "$EHS_NO_ASK" ] && [ -t 0 ]; then
    printf 'Start it now? (y/N) '; read -r a; case $a in y*|Y*) cd "${RUN_DIRS[0]}" && echo 'Ctrl+C stops it.' && exec ${RUN_CMDS[0]};; esac; fi
fi
[ -z "$FAILED" ]
