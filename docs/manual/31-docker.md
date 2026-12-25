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

## CI/CD: deploy from your repository {#docker-cicd}
<!-- pages: /docker/apps/ /forge/ · keys: ci cd continuous deployment push deploy dockerfile build image roll back rollback version pipeline automatic deploy every push health check -->

Link a repository of [[Code & pipelines › Repositories]] to a web app (**New web app › My repository**). Every push
to its branch then deploys it, with no pipeline file needed:

1. The box builds the image from the commit's `Dockerfile`. No Dockerfile yet? The app page commits one for
   Node.js, Python, PHP or a static site.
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
