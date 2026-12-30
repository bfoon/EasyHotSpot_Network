---
title: Docker apps & build tools
icon: bi-boxes
summary: Web servers and apps in Docker with one click, CI/CD from the box's own Git, Android and Windows apps built in tools that update on their own, and a live monitor of the server.
pages: /docker/
---

Run websites and apps on the box, deploy them from your repositories, and build Android and Windows programs.
Switch on **Docker apps & build tools** in [[System › Modules]], then open [[Docker apps & tools › Server monitor]].

## Install Docker and watch the server {#docker-monitor}
<!-- pages: /docker/ · keys: docker install engine monitor server resources cpu memory ram disk temperature network containers services load cores live dashboard -->

[[Docker apps & tools › Server monitor]] first checks the box: a 64-bit processor, 4 GB of memory for web apps
(8 GB to build Android apps), and 15 GB of free disk (40 GB with the Android tools). **Install Docker** takes a few
minutes. Then press **Apply** once so the apps can reach the internet.

It uses Docker's own packages, and installs curl first if the box has none. If Docker's site can't be reached, it uses
the distribution's packages instead. When it fails, the red line says which step failed, and shows Docker's own last
words if the engine was installed but does not start.

After that the page is the box's live monitor, refreshed every few seconds:

- **CPU, memory, disk and temperature** gauges, each with its trend, and a bar for every processor core.
- **The last hours**: the box's CPU, Docker's CPU and memory, over 1 hour to 2 days.
- **Network**: download and upload of every line and port. **Disks**: free space of each.
- **Web apps** and **Containers**: what each one uses right now.
- **Services**: Docker, nginx, the box's own services and the database, with their memory; the Windows build PCs.
- **Builds**: the pipeline steps that ran in a build tool, deployed an app, or ran on a Windows PC.

A container that keeps restarting, or an app that stops answering, is a box alert like any other
([details](help:alerts)).

## Web apps in one click {#docker-apps}
<!-- pages: /docker/apps/ · keys: web server website wordpress ghost nextcloud n8n uptime kuma adminer php nginx image container start deploy app address apps.lan subdomain staff office network internet port upload zip -->

[[Docker apps & tools › Web apps]] › **New web app**:

- **Ready-made**: a website from files, a PHP site, WordPress, a Ghost blog, Nextcloud, n8n automations,
  Uptime Kuma or Adminer. Passwords between an app and its database are made by the box.
- **From GitHub**: paste a project's address and press **Create** — see [From GitHub](help:docker-github).
- **Any image**: a name like `nginx:1.27-alpine` or `ghcr.io/owner/app:1.4`, its web port, and the folder where it
  keeps its data.
- **My repository**: see [CI/CD](help:docker-cicd).

Each app answers at `http://NAME.apps.lan` (your box's domain) for the **office and management networks**, the
phone app's tunnel and the extra management addresses, but never the hotspot or guest networks. On its page:

- **Open**, **Restart**, **Stop**; **Update** downloads newer images (WordPress, Ghost…). If they don't answer
  within a minute, the version before runs again.
- **Logs** of each part, live. **Settings**: its environment (NAME=value), memory and CPU limits.
- **The website's files** (website and PHP apps): upload a .zip and it is live.
- **On the internet**: the app also answers on one port of the internet line (8100–8199), from anyone or from
  the addresses you list. Press **Apply** to open it. Behind another router, forward the same port to the box.
- **Remove**: its containers go. Tick *also its data* to remove its databases and uploads too.

> **Note:** An app's containers listen only on the box itself (127.0.0.1). The box's web server is the only way in,
> and the box checks every app before it runs: no privileged containers, no host network, no devices.

## When the address does not open {#docker-apps-reach}
<!-- keys: does not open doesn't open not found apps.lan dns hosts file office address internet port 8100 cannot reach site can't be reached -->

The app page looks at the computer you are using and tells you which address opens from it. **Open** uses that one.
When the office address can't work from your computer, the page shows **From this computer** with the reason:

- **Not on the office networks.** Your computer is on the box's internet side (for example behind the box, on
  another router's network) or on the hotspot. Switch on **On the internet** and press **Apply**: **Open** then uses
  `http://BOX-ADDRESS:81xx`. To let in only your computer, put its address in *Only from*.
- **Press Apply once.** The box's name service learns `NAME.apps.lan` at the first **Apply** after Docker was
  installed.
- **This network does not get its addresses from the box.** Its computers may ask another router for names. Add the
  line the page shows to the computer's *hosts* file, or set the computer's DNS to the box.

From the internet side, press **Let this computer in**. The box opens the app's internet port for that computer's
address only and runs **Apply** (keep or undo, as always). **Open** then uses that port.

## When an app runs but does not answer {#docker-doctor}
<!-- pages: /docker/apps/ · keys: did not answer within health failed deploy port expose 127.0.0.1 0.0.0.0 localhost bind network repair find out why slow start -->

The box looks at the running program, whatever language or framework it is, and puts right what it can while it deploys:

| What it finds | What it does |
|---|---|
| It listens on another port than the box asks | Asks there from now on |
| It listens for itself only (`127.0.0.1`) | Starts it on `0.0.0.0`, when its start command says where it listens |
| The way to its network is broken, or something else uses the same addresses | Gives it a new network; its data stays |
| It is only slow | Leaves the first version running and asks every 2 minutes: it goes live by itself |
| It answers with an error, speaks https itself, or waits for something | Says so, with the last error of its log |

What was put right is written in the deploy log and on the app's page. **Find out why, and repair it** on that page does the
same at any time, and the box does it by itself, at most once an hour, for an app that stopped answering.

## From GitHub {#docker-github}
<!-- pages: /docker/apps/ · keys: github import project deploy repository clone react vite angular next node express python flask fastapi django php laravel go static dockerfile detect stack token push pull linked -->

**New web app › From GitHub**: paste `github.com/owner/project` (a branch link works too), give it a name, press
**Create**. In one go, the box:

1. **Brings the project in** as a repository of [Code & pipelines](help:forge-github), linked to GitHub.
2. **Works out what it is**, in this order:
   - its own `Dockerfile`, whose `EXPOSE` gives the port;
   - Node.js: Next.js, or a site built with Vite / React / Angular / Vue (served by nginx), or a server with
     `npm start`;
   - Python: Django (with gunicorn), FastAPI (with uvicorn), Flask;
   - PHP and Laravel;
   - Go;
   - a static site, with `index.html` at the top or in `public/`, `docs/`, `site/`, `dist/`…
3. **Reads its `docker-compose.yml`**, if it has one: the database, cache or other parts listed there run next to
   the app, with their settings. The app's own settings from that file go into its **Settings**. Their data is kept
   from one version to the next. Ports, folders of the developer's computer and development commands (`runserver`,
   `npm run dev`…) are left out: **About it** lists what was left out and why.
4. **Django**: it runs with the box's [Django kit](help:docker-django). Before every start, the database is brought up
   to date (`python manage.py migrate`). A first administrator, `admin`, is made. Its password is
   `DJANGO_SUPERUSER_PASSWORD` in **Settings**: change it after signing in.
5. **Builds and runs** the first version. The page shows it while it builds (**Logs › build**). If the build fails,
   it shows the end of the log and a **Try again** button. If the new version runs but doesn't answer, the page
   quotes the last error of the app's own log and what usually helps.

GitHub is never changed by that. A Dockerfile the project lacks is kept on the box only: **See it** on the app page.
Push your own `Dockerfile` to the project and that one is used instead. The app page can also put the box's choice into
the project (*commit it to the project*) or pick another kind.

Then, every push on GitHub arrives within 15 minutes (or press **Pull now** on the app's **GitHub** card) and deploys.
To send work done on the box back, add a token on the card. Press **Push to GitHub**, or switch on *Send work done
here to GitHub by itself*. The card lists each branch: *in step*, *to push*, *newer on GitHub* or *changed on both
sides: merge*.

An app made from a repository before the box read these files is looked at by itself at its next deploy. If it never
ran, it gets everything: its compose parts and the migrations. If it already ran, it keeps its parts and only gets
the migrations. Changed the project's Dockerfile or `docker-compose.yml` since? Press **Look at the project again**
under **CI/CD**: the box reads them again and deploys. Settings you changed on the box stay.

An app made from your own repository can be linked too: **GitHub › Link** on its page. Paste an empty GitHub project
and the box's code goes there. Paste one that has code and its changes come here.

The app sees the name **and port** the browser used (`10.10.10.2:8101`), so its forms pass their same-site checks,
such as Django's CSRF, and the links it makes keep the port. The box also sends `X-Forwarded-Proto`,
`X-Forwarded-Host` and `X-Forwarded-Port`.

## Django apps {#docker-django}
<!-- pages: /docker/apps/ · keys: django admin css style static files whitenoise collectstatic media uploads sqlite database lost debug secret key allowed hosts administrator password migrations runserver gunicorn celery localhost -->

A Django project is written for a developer's computer. On a server, its admin has no style, uploads don't show, and a
SQLite database disappears with the next version. The box's **Django kit** settles that from outside: **your project is
not changed**, here or on GitHub. An app that ran before this update shows **Restart with it** on its **Django** card.
A restart or a new deploy does it too, and its database and uploads come along.

What the kit does:

- **CSS, JavaScript and images** are served with `DEBUG` on or off. WhiteNoise and `collectstatic` are not needed.
  When a project does need `collectstatic` (file names made from their content), the box runs it. If that fails because
  a stylesheet names a missing image, plain file names are used instead of an error on every page.
- **Uploads** (`MEDIA_URL`) are shown. An address your project answers itself keeps your rules.
- **A SQLite database and uploads stay** from one version to the next, in a volume of the app. A project that keeps
  them in a volume or in PostgreSQL already is left as it is.
- **The app's addresses** are added to `ALLOWED_HOSTS`: its office name, its internet port, its public address through
  TapTap. New ones count within seconds. https behind the box is known to Django.
- **Sign-in at the office** works over plain http, also when the project asks for https-only cookies. On public
  addresses those cookies stay https-only.
- **`runserver`** in the project's start command becomes gunicorn, when gunicorn is in `requirements.txt`.

The card's check-up shows what is fine and what needs you, with a button where the box can settle it:

- **DEBUG is on**: errors show your code and settings. Turn it off, above all when the app is public.
- **Its SECRET_KEY is the one in the code**: **Give it its own** makes one that only the box knows. Everyone signs in again.
- **Migrations not applied**, or **models changed without a migration** (run `makemigrations` in the project and
  commit the new files).
- **Something points to `localhost`**, such as Celery's Redis. Inside a container that is the app itself. Add the service
  to the project's `docker-compose.yml` and use its name.

The card also makes an administrator or sets a **forgotten password**, and runs a few commands: migrate, show
migrations, Django's security check, clear old sign-ins.

If the project starts with SQLite and later uses PostgreSQL or MySQL, the kit moves the data over at the next start. If
that fails, the app stays on SQLite, and the card says why.

## Many apps on one box {#docker-many}
<!-- pages: /docker/apps/ · keys: several apps multiple django same framework worker celery beat scheduler redis postgres env_file .env did not answer within 240 seconds slow start memory isolation -->

Run as many apps as the box has memory for, of the same framework or not. Each has its own network, database, files,
settings, port and queue. A slow or broken one does not hold back the others.

**All of the project runs.** From its `docker-compose.yml` the box takes the web part, databases and caches, and parts
built from the same project with another command, such as a Celery `worker` and `beat`. Parts with a `profile` stay off.
An older app that misses some shows **Set up the rest**.

**Its settings.** A project that reads a `.env` gets one on the box, made from its `.env.example`. The box makes the keys
only the app uses, and fills in its address. What comes from somewhere else, such as Twilio or a mail password, stays
empty: fill it in under **Code & pipelines › the project › Secrets**.

**Starting takes the time it takes.** While an app visibly works at its start (migrations, for example), the box waits up
to 20 minutes. One that stops again and again is given up within about a minute. The pipeline's log then shows the app's
own last lines, and the version before runs again.

**No room, no start.** With less than 150 MB of memory or 500 MB of disk free, a new version is not started, so the others
keep running. Let apps you rarely use [sleep](help:resources), or stop one.

## An API for every web app {#docker-api}
<!-- pages: /docker/access/ /docker/apps/ · keys: api key token rest json phone app connect database tables mcp claude code openapi cors rate limit stop revoke access gateway -->

[[Docker apps & tools › API & access]] › **New key**: choose the app, tick what the key may do, press **Make the key**.
The key is shown once. Copy it into your phone app, website or script.

- **Call the app itself**: its own pages and API, after `/app`.
- **Read / Change its database**: rows of the tables you tick, as JSON. PostgreSQL only. Columns that look like
  passwords, tokens or codes are never shown.
- **See how it is doing**, **Read its code**, **Commit code**, **Deploy and restart it**.

The key's page shows its addresses and examples to copy. On the office network they start with
`http://BOX/gw/APP/`; from anywhere, with the public address below.

```
curl -H "X-API-Key: ehk_…" http://BOX/gw/shop/data/orders/?status=paid&order=-id&limit=20
curl -H "X-API-Key: ehk_…" -X POST http://BOX/gw/shop/do/logs -d '{"lines": 50}'
```

Under **Limits**: when it ends, calls a minute, which websites may call it from a browser, and from which addresses.

**Stop something**: every row has **Stop**. **Stop everything** at the top ends all of it at once: keys, the AI, and the
public addresses. It counts from the next call; open connections are cut within seconds. **Allow again** brings
everything back as it was.

**Another AI on your computer** (Claude Code, for example): the key's page has the line to paste. It gets the same
operations and the same limits as the key.

## A public address through TapTap {#docker-public}
<!-- keys: public internet https share relay taptap link expose carrier nat no port forward visitors close -->

On the app's page, **Public through TapTap**: choose *The whole app and its API* or *Only its API*, for how long, and
press **Make public**. Anyone can then open the address shown, also when the box sits behind another router. The box
calls out to TapTap over one encrypted line, so no port is opened. **Close it now** ends it within seconds.

TapTap's server needs its app relay running (its administrator starts it once), and the box needs the same relay
subscription as the phone app. TapTap passes the visitors' traffic on, so use it for what is meant to be public.

## A copy on another box {#docker-copies}
<!-- pages: /team/apps/ · keys: copy app second box failover load balancing easymove high availability -->

With a second box in the team, an app can keep a live copy there that takes over when this box is gone, or works along to
make it faster: [EasyMove](help:team-apps).

## Apps that sleep {#docker-sleep}
<!-- keys: sleep idle nap memory save wake waking up -->

On the app's page or on [[System › Resources]], choose after how long without visitors an app may sleep. It is stopped
and gives its memory back; its data stays. The first visitor sees *waking up* for a few seconds. Leave it on *never* for
an app with its own background jobs.

## CI/CD: deploy from your repository {#docker-cicd}
<!-- pages: /docker/apps/ /forge/ · keys: ci cd continuous deployment push deploy dockerfile build image roll back rollback version pipeline automatic deploy every push health check -->

Link a repository of [[Code & pipelines › Repositories]] to a web app (**New web app › My repository**). Every push
to its branch then deploys it, with no pipeline file needed:

1. The box builds the image from the commit's `Dockerfile`. No Dockerfile yet? The app page lets the box choose
   one — kept on the box, or committed to the project — for Node.js, React, Python, Django, PHP, Go or a static site.
2. The new version runs. If it doesn't answer within a minute, the one before runs again by itself.
3. Every version stays under **Versions**: **Roll back** runs any of them again.

To test first, add a deploy step to `.ehs-ci.yml`. The automatic deploy then waits for it:

    tests:
      stage: test
      image: node
      script: [npm ci, npm test]
    go live:
      stage: deploy
      deploy: shop
      only: [main]

The image is built from the commit together with the artifacts of the steps before it, so a `dist/` folder built by
an earlier step can go straight into the image.

## Build tools: Android, Windows and more {#docker-tools}
<!-- pages: /docker/tools/ · keys: build tools flutter android sdk gradle apk aab app bundle dotnet .net windows exe electron wine installer nsis mingw c c++ cmake go golang rust java node python inno setup image cache update version independent -->

[[Docker apps & tools › Build tools]] lists the tools pipelines build in, each a Docker image with its own version:

| Tool | Builds |
|---|---|
| Flutter | Android APKs and App Bundles, web |
| Android SDK (Gradle) | Kotlin / Java apps, React Native's Android side |
| .NET SDK | Windows .exe (C#, WPF, WinForms), Linux |
| Electron + Wine | Windows installers (.exe), Linux AppImage |
| C / C++ for Windows (MinGW) | Windows .exe with CMake or make |
| Inno Setup | a Windows setup.exe from an .iss script |
| Go, Rust, Java | programs for Windows, Linux and more |
| Node.js, Python | websites, tests |

A step runs in one with `image:`:

    android app:
      stage: build
      image: flutter
      script:
        - flutter pub get
        - flutter build apk --release
      artifacts: [build/app/outputs/flutter-apk/app-release.apk]

Each tool's **Recipe** shows such a step; **Add to it** commits it into a repository's `.ehs-ci.yml`. The built
files are the pipeline's artifacts, downloadable from the pipeline.

**Updating the tools apart from the box:** **Update** downloads a newer build of a tool, or switches it to
another version, straight from where it is made. **Update every tool** does them all, and *every Sunday night*
does it by itself. The box's own updates never change them. The list of tools itself is read from the update
source every 6 hours, so a new tool or version arrives without a box update.

> **Tip:** A tool's downloads (Gradle, pub, npm, NuGet, Go modules) stay in its build cache, so the second build is
> much faster. A step sees only its own folder, with the memory and CPU set in
> [[Docker apps & tools › Docker engine]].

## Windows build PCs {#docker-windows}
<!-- pages: /docker/helpers/ · keys: windows pc build helper flutter windows visual studio msbuild c++ powershell runs_on windows agent runner -->

Flutter for Windows and Visual Studio projects need Windows itself. [[Docker apps & tools › Windows build PCs]] ›
**Add a PC**, then download its **ehs-build-helper.ps1** (it carries that PC's key) and run it on the PC in
PowerShell as Administrator:

    powershell -ExecutionPolicy Bypass -File .\ehs-build-helper.ps1 -Install

It starts with Windows from then on and reports the tools it finds (Flutter, .NET, MSBuild, Node, Python, Git, CMake,
Go, Cargo, Inno Setup). A step goes to it with `runs_on: windows`, and `needs` picks a PC that has those tools:

    windows app:
      stage: build
      runs_on: windows
      needs: [flutter]
      script: [flutter pub get, flutter build windows --release]
      artifacts: [build/windows/x64/runner/Release/]

The PC only ever asks the box for work; the box never connects to it. Its log shows live in the pipeline, and its
files come back as the step's artifacts. With no PC online for 10 minutes, the step fails rather than waiting
forever. **New key** replaces a PC's key (its old helper stops working).

## Containers, images and the disk {#docker-containers}
<!-- pages: /docker/containers/ · keys: containers images volumes disk space clean up prune logs restart stop remove cache layers -->

[[Docker apps & tools › Containers & images]] shows every container (apps, pipeline steps, anything else) with
its CPU, memory, network and **logs**, and every image: build tools, app versions and others. **Clean up** removes
stopped build containers, unused layers and build cache older than a week; the box also does this every night.
**And unused images** removes every image no container uses; tools download again on their next build. **Build
caches** can be emptied one by one.

## The Docker engine {#docker-engine}
<!-- pages: /docker/engine/ · keys: docker engine version update restart stop data root disk mirror registry address pool memory cpu limits build forward iptables -->

[[Docker apps & tools › Docker engine]]: Docker's version, **Update Docker** (only Docker's packages, never the
box's), **Restart**, **Stop**. **Settings**: memory and CPU for one build step, another disk for Docker's data, a
registry mirror, the nightly clean-up and the Sunday tool updates.

The box gives Docker addresses that never overlap its own networks, and keeps Docker from blocking the box's
routing (Docker would set the system's forwarding policy to *drop*). The card *Customers keep routing* confirms
that.

## The fast lane: live in seconds {#docker-fast}
<!-- pages: /docker/ · keys: fast lane deploy seconds slow build push hot reload live quick whole build deploy now -->

An app that is built from a project of the box does not need a whole build for every push.

| You changed | What happens |
|---|---|
| Pages, styles, scripts, pictures | They go into the running app. Nobody notices a break |
| Python code | The server reads it again. With gunicorn there is no break; with daphne or uvicorn about two or three seconds |
| Settings, migrations, start scripts | A new start with the changed files, without a build |
| Packages, the Dockerfile, more than 60 files, or code that a build step uses (`npm run build`) | The whole build, as before |

- **Tried first:** a page with a mistake or code that does not load is taken out again before anybody sees it. The push is marked as failed, with the file and the line.
- **If anything is unclear,** the box takes the whole build. After 40 fast ones it makes one whole build too.
- **Roll back** works as before.
- **Deploy now** on the app's page always builds everything.
- **Switch it off** for one app: its page › Settings › *Fast lane*.

An app that was started before this update takes its first push with a new start. After that it is fast.
