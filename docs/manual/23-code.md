---
title: Code & pipelines
icon: bi-git
summary: A private Git server with review and pipelines that test and deploy on the box — and the history of the box's own configuration, one commit per Apply.
pages: /forge/
---

Keep your code on the box: no accounts elsewhere, and it works without the internet. Switch on
**Code & pipelines (Git + CI/CD)** in [[System › Modules]].

## Repositories {#forge-repos}
<!-- pages: /forge/ · keys: git repository repo clone push code version control github gitlab import mirror branch tag merge request review protected access token developer role -->

[[Code & pipelines › Repositories]] › **New repository** (or import one from a Git address). Then on your computer:

    git clone https://BOX/git/shop.git

The first time on a computer, git asks to [know your box](help:forge-connect) (*self-signed certificate*).

Sign in with your box user name and password, or an **access token** as the password (Settings tab of the
repository — tokens can be clone-only). With an SSH key: `git clone git@BOX:shop.git` — see
[Connect from anywhere](help:forge-connect). Accounts with the role **Developer** see only this module.

In the browser: browse and edit files, read commits and differences, create branches and tags.

- **Merge requests:** push a branch and ask for it to be merged. Others comment — also on a file and line —
  and approve. *Merge* is refused while the pipeline fails, a line comment is open or approvals are missing.
- **Protected branches** (Settings): they change only through merge requests; a direct `git push` is refused.
- **Mirror:** copy from GitHub / GitLab every 15 minutes (the box is a copy, overwritten), or copy to it. To work on
  both sides, link it instead — see [GitHub, both ways](help:forge-github).

> **Tip:** Add “Code & pipelines: every repository” to a backup job — see [Jobs](help:vault-jobs).

## GitHub, both ways {#forge-github}
<!-- pages: /forge/ /docker/apps/ · keys: github gitlab link linked pull push both ways sync token personal access token public private project import clone branch diverged merge fine-grained -->

[[Code & pipelines › Repositories]] › **From GitHub**: paste the project's address the way the browser shows it
(`github.com/owner/project`, `owner/project`, or a `…/tree/branch` link). The box checks it as you paste: the
branches, the default one, and a free name. A public project needs nothing more.

With **Stay linked** on, the box follows the project:

- **Its changes come in** every 15 minutes (or press **Pull** on the repository): new branches arrive, and a branch
  that only moved on GitHub moves on the box too. Web apps built from it deploy by themselves.
- **Your work goes out** when you press **Push** — or by itself after every push to the box, if you switch on
  *Push back by itself*. Pushing needs a token (below).
- **Nothing is ever forced.** A branch changed on both sides stays as it is on each side and the repository says
  *merge needed*: merge on either side, then push or pull again. A branch deleted on GitHub is deleted on the box only
  when all its commits are already on GitHub. If it has work of its own, the box keeps it and does not send it back.
  To send it, push it by name from **Settings**. The default branch is never deleted.

**The token** — only for a private project, or to push back. On GitHub: **Settings › Developer settings ›
Personal access tokens › Fine-grained tokens › Generate new token**. Choose only this project, with
**Contents: Read and write**. Paste it when you bring the project in, or later in the repository's
**Settings › GitHub**. The box keeps it sealed, sends it only to that host and never shows it again. Classic tokens
(`ghp_…`) work too.

Already have code on the box? In the repository's **Settings › GitHub**, choose *Linked both ways*, paste the address
of a new, **empty** GitHub project and a token, then press **Save and push**: your branches go there.

> **Tip:** GitLab, Gitea and other Git hosts work the same way: paste their `https://` address.

## Secrets: passwords out of the code {#forge-secrets}
<!-- pages: /forge/r/ /docker/apps/ · keys: secrets password token api key leak leaked .env environment github public remove history old commits rotate revoke gmail twilio stripe held back -->

A password in the code is known to everyone who can read the project. On a public GitHub project, that is anyone. The
box looks for passwords, tokens and keys when a project arrives and after every push, and says so on the app page and in
the alerts. **Code & pipelines › the project › Secrets** settles it in three steps.

### 1. Out of the code

Tick what to move (what the box is sure about is ticked already) and press **Move the ticked ones into .env**. The box:

1. Keeps the values **sealed on the box**, as the project's `.env`. Its web apps and pipelines get them.
2. **Rewrites the code** to read them from there. `EMAIL_HOST_PASSWORD = "…"` becomes
   `os.environ.get("EMAIL_HOST_PASSWORD", "")`. In `docker-compose.yml` the value becomes `${NAME}`.
3. **Proves** for each file that the new code does the same. A file it can't be sure about stays as it is and is listed for you.
4. **Builds the app and waits until it answers.** If it doesn't, the last version runs again and nothing changes, here or on GitHub.
5. Only then moves the branches and **sends the clean code to GitHub**. That needs a token on the project
   (*Contents: Read and write*).

It also adds `.env` to `.gitignore`, and an `.env.example` with the names but no values. A `.env` that was in Git moves to
the box. Key files (`.pem`, `.p12`…) move too, and are put back for each build.

It rewrites Python, JavaScript that runs on a server, `docker-compose.yml`, and notes in comments and README files. The
rest is listed as **by hand**, with the reason. A key in code for the browser is public whatever you do: limit it at its
maker.

**Your own computer** needs the `.env` too: press **For my computer** and put the file next to `manage.py` or
`package.json`. Keep it out of e-mails and chats.

### 2. Make public ones new

Taking a password out does not make it secret again: somebody may have it. **This is the step that protects you.** The
page lists what was in Git, with a link to where a new one is made. Make it there, delete the old one, and paste the new
one here. The app starts again with it. For keys that only your app uses, such as Django's `SECRET_KEY`, press
**The box makes one**.

A database password used only between the app's own parts on the box needs no change: nobody outside reaches it.

### 3. Out of old versions

Git keeps every version, so old commits still show the passwords. **Clean the old versions** makes every commit again
without them, here and on GitHub. The box checks first that today's code stays the same to the byte. GitHub takes all of
it or nothing.

> **Important:** commit ids change. On every other computer, save unfinished work, then run `git fetch` and
> `git reset --hard origin/main`. A copy of everything as it was stays on the box for 30 days. If GitHub protects the
> branch, allow force pushes for a moment. Forks and pull requests on GitHub can still show the old commits.

### Nothing new gets out

When a password is about to go to GitHub, the push waits and the project's page shows what it is and where. You choose:

- **Fix it and push**: the box moves the value into the project's `.env`, proves that the code does the same, tries the app,
  takes the value out of the commits on the way too, and pushes. If anything fails, nothing changes.
- **Not a secret**: a made-up value, say. It is pushed, and the box never asks about it again.
- **Open the file**: change it yourself, here or on your computer, then press **Push**.
- **Push anyway**: this once, as it is.

To have the same done every time, choose it in the project's **Settings › GitHub › When a password is about to go there**: ask
(as it comes), fix it by itself, hold it back quietly, or never check. Only an administrator can choose the last one. What the
box can't fix by itself still waits for you. After a fix, a computer that already had those commits needs `git fetch`, then
`git reset --hard origin/main`: save open work first.

## Connect from anywhere, SSH keys and editors {#forge-connect}
<!-- pages: /forge/connect/ · keys: build script setup install requirements venv npm run locally windows cmd powershell self-signed certificate ssl problem failed to connect could not connect timeout connect ssh key git@ clone url from home remote anywhere tunnel wireguard laptop vs code cursor windsurf jetbrains intellij pycharm github desktop sourcetree tower editor open in deploy key fingerprint ssh config port -->

[[Code & pipelines › Connect & editors]] gives each person the addresses of a repository and the buttons to open it
in their editor: **VS Code**, **Cursor**, **Windsurf**, **VSCodium**, **JetBrains** (IntelliJ, PyCharm, WebStorm…),
**GitHub Desktop**, **Sourcetree** and **Tower** — the editor asks where to keep the copy, then clones it. Any other
editor takes the address in its clone box. Each repository page has the same **Open in** menu.

**Get it and build it, in one step.** Under this name the page has one file per repository, for Windows (`.cmd`) and for
macOS and Linux (`.sh`). Put it where you keep your projects and run it. It makes git trust the box, clones the project,
installs what it needs, builds it, and asks whether to start it. Run it again to update. For the first time it makes `.env`
from the project's `.env.example`, with a secret of its own; what only works between Docker containers is switched off
there, so Django uses SQLite on your computer. It holds no password: git asks for your box user name and password.
To run it whole in Docker instead, follow the lines it prints at the end: they switch those settings on again.
A project with steps of its own puts them in `.ehs/setup.ps1` (Windows) and `.ehs/setup.sh`.

**"SSL certificate problem: self-signed certificate".** The box makes its own certificate, so each computer has to be
told once that it is yours. The page has the commands for it under **First time on this computer**: run them, then clone
again. They also keep Windows' password helper quiet (*could not establish trust relationship*). Git then accepts this box's own key and nothing else, so a device that pretends to be the box is refused.

**"Failed to connect" or a time-out.** The address is the tunnel's, and this computer has not joined the tunnel. Use the
address you open the box's pages with, or connect the computer as below.

**From anywhere.** In the office the box is simply on the network. From home or on the road, press **Connect a
computer**: download its tunnel file within 15 minutes and import it in WireGuard (wireguard.com/install, for Windows,
macOS and Linux). The computer joins the **box's own encrypted tunnel**, the one the phone app uses; the tunnel's
address of the box then works wherever you are. Nothing is opened on the internet for Git, and each computer can be
disconnected on the page. The tunnel needs **Phone app & secure tunnel** switched on in [[System › Modules]].

**SSH keys.** An admin presses **Turn on Git over SSH** once. Then everyone pastes their public key (the page shows how
to make one: `ssh-keygen -t ed25519`) and clones without a password:

    git clone git@BOX:shop.git

The key can only run git — no shell, no forwarding — with the same rights as the web pages: a viewer can clone, a
developer or admin can push, and protected branches still take changes only through merge requests. The page shows the
box's own fingerprints to check on the first connection, and a `~/.ssh/config` entry so `git clone ehs:shop.git` is
the same address in the office and away. If the router forwards another port to the box's SSH, enter it under
**Router forwards port**.

**Deploy keys** are for servers: one repository, clone only, or **May push** for a robot.

Terminal: `ehs git ssh on|off|status`, `ehs git keys`, `ehs git key add USER "ssh-ed25519 …"`, `ehs git connect shop`.

## Code security: weak spots, a break-in test, and what your code does {#forge-security}
<!-- pages: /codesec/ · keys: security scan vulnerability vulnerabilities pentest penetration test hacker weak spot sql injection xss owasp cwe grade score radar report pdf csv osv dependencies libraries what does my code do explain -->

[[Code & pipelines › Code security]] reads every project after each push to its main branch, and once a week. It reads the
code; it does not run it. Each project gets a grade from A to F.

**The radar.** Each dot is an open weak spot. The nearer to the middle, the more dangerous. The ten directions are the kinds
of the OWASP Top 10. Click a dot to open it.

**Weak spots.** Choose one and you see:

- **The way in:** how something a visitor sends travels through your code to the place where it does harm. Click a step to
  see its lines.
- Why it matters, how to repair it, and which commit brought it.
- *Sure*, *Likely* or *Please check*: how certain the box is. It can be wrong. If something is all right, press
  **It is all right here** and write why. It no longer counts, and the reason stays.

**Write the repair.** For some of them the box can write the change: reading YAML safely, a missing form token, debug mode,
an unchecked certificate, unpacking archives. You get a merge request. Nothing changes until you merge it. The box does not
start your app to try the change, so let your tests run first.

**Break-in test.** Needs a [web app](help:docker-apps) of this project that runs on the box. Press **Try the doors**. The box
visits it like a stranger: private files (`.env`, `.git`, databases), debug pages, staff pages without sign-in, fields that let
scripts, SQL or `../` through, false links, cookies. Only this app, only from inside the box, only by opening pages, at most 420
times. It leaves out links that look like they sign out, delete, send or pay, and addresses that change data as far as the box
can see in your code. If a page still changes something just by being opened, the test can set it off: try it on a copy first
if that worries you.

**What your code does.** A few sentences, a map of the parts with the services they talk to, what it knows about people, all
its addresses and whether they ask for a sign-in, and what each file is for. *Why it is there* comes from your commit messages:
"Let members report a fault" says something there, "push 70" does not.

**Libraries.** The versions in your lock files (`requirements.txt`, `package-lock.json`, `composer.lock`, `pubspec.lock`, …) are
compared with OSV.dev. It gets their names and versions, never your code. You can switch this off. A library without a fixed
version cannot be compared: write `name==1.2.3`.

**Report** gives a PDF for the owner or a customer, **Table** a CSV for Excel. Keep both private.

**Ask the AI** explains one weak spot. The button's hint says whether that is the box's own AI or a service outside; then the
lines around it go there, with passwords covered.

**Alerts.** By default new weak spots that are high or critical raise an alert. Change that under *When it looks, and who it
tells*; who gets it by email, WhatsApp or text is the line *Code security* in [Notifications](help:notifications).

Python is followed step by step, also through several files. JavaScript, TypeScript, PHP, templates, Docker files, Dart, Java,
Kotlin, Go, C# and Ruby are searched for known mistakes. No program finds everything: for money or health, let a person test too.

## A terminal for each project {#forge-terminal}
<!-- pages: /forge/r/ · keys: terminal shell console ide run script command python django node npm php laravel composer java go rust ruby dotnet flutter c++ database postgres redis localhost port preview runserver debug live container -->

[[Code & pipelines › Repositories]] › a project › **Terminal** opens a terminal like the one in your IDE, on the box. It has
your own copy of the project's code, and `git pull` and `git push` work without a password. It needs
[Docker](help:docker-monitor) on the box, and is for administrators and accounts with the role **Developer**.

- **Any language.** The box sees what the project is and opens that language. **+** opens a tab in another: Python, Node.js,
  PHP, Java, Go, .NET, Flutter, Ruby, Rust, C and C++ and more. All tabs share the same files and the same `localhost`. The
  first use of a language downloads it, which can take some minutes.
- **Ready to run.** A tab prepares the project by itself when it opens: the packages of its language (`.venv` for Python,
  `node_modules`, `vendor` …), a `.env` for development from the project's `.env.example`, and Django's database. The first
  time takes a while; after that only what changed. Type `ready` after a `git pull` that brought new packages, or
  `ready again` to do everything anew. All of it stays in your workspace: the live app and its data are not touched.
- **Run.** On the right are the usual commands of the project's framework, its `package.json` scripts, its Makefile and every
  script file. One click types the command. A script in the code browser has a **Run** button too.
- **See what you develop.** When a program opens a port, **Open port 8000** appears below the terminal. The page opens in your
  browser for you only, also when the program listens on `127.0.0.1` only. The first time, an administrator presses **Apply**
  once, so that the firewall lets these pages in (ports 8200 to 8215).
- **Databases beside it.** Switch on PostgreSQL, Redis, MariaDB or MongoDB. They answer on `localhost`, and new tabs get
  `DATABASE_URL`, `REDIS_URL` and the like. They are for trying things out and are apart from your live data.
- **In the running app** (administrators): a shell where a web app of this project runs now, with its real data. Use it for
  `python manage.py createsuperuser`, for example. Files changed there are gone at the next deploy.

Your files, installed packages and databases stay when you close the page. What runs goes on for up to 12 hours; without an
open tab the workspace rests after half an hour. **Workspace › Delete it** starts afresh: changes you did not push are gone.
The project's sealed `.env` is not put in there: the terminal's own one comes from the example, with a new secret key.

> **Safe by design:** a terminal runs in a container with limits. It gets no folder of the box, cannot open the box's pages,
> and reaches only its own project in the box's Git. Protected branches stay protected.

## EasyCode: write software in the browser, or let Easy build it {#forge-ide}
<!-- pages: /ide/ · keys: ide editor easycode vs code pycharm cursor ai assistant copilot completion vibe coding build app website prompt chat live preview time machine history undo debugger intellisense refactor monaco phone tablet -->

**EasyCode editor** in the menu is a programming studio in your browser. Nothing is installed on your computer, and it also works on
a phone. There is also [a program for Windows and Linux](help:easycode-app) that goes on without the box. Everybody has their own copy of a project, so two people never write over each other.

### Start

- **What shall we build?** Say it in one sentence, for example *a page for my bakery with prices and a WhatsApp button*. The box makes
  a project, and Easy starts to write. You see each file while he writes it, and the page beside it.
- Or press one of your projects, here or with the **EasyCode** button on its page.

Two ways to work, at the top:

| | What you see |
|---|---|
| **Code** | Files, the editor, a terminal below, Easy on the right |
| **Vibe** | Only Easy and the page. You talk, he builds, you look |

### What Easy does for you

| You want | Do this |
|---|---|
| Something new, or a change over many files | Tell him in the chat, with **Build** on. `@` names a file; chosen lines go along by themselves |
| Only an answer | Switch to **Ask**: he changes nothing |
| Other words for a few lines | Choose them, **Ctrl+K**, say what should be different. You see old and new before you take it |
| Code while you type | Grey text shows how it could go on. **Tab** takes it. Switch it off at the bottom right |
| Change something you see | **Point**, click it in the page, and say what should change: *make this green* |
| Repair a mistake | The small wand beside a problem, **Fix it** in the terminal, or **Repair it** when the page has an error |
| A commit message | The stars in the Git panel |

After he writes, the box checks his work, and mistakes go back to him. **Take it all back** undoes everything of one turn; files you
changed since then stay as they are.

> [!tip] Rules for one project
> *⋮ › Rules for Easy in this project* opens `AGENTS.md`. Write there which language the pages are in, which libraries to use, and how
> tests run. Easy reads it before every job.

**Commands** run only in your container, never on the box, and only after your yes. With **Go ahead** ordinary ones run without
asking. Commands that delete or send something always wait for you.

### The rest of the studio

- **Ctrl+P** finds files. Then `>` finds commands, `@` a name in this file, `#` a name in the whole project, `?` asks Easy.
- Mistakes and **weak spots** are underlined while you type, with how to repair them. This needs no AI.
- For Python, JavaScript and TypeScript: completion, *go to where it is defined* (F12) and *where is it used* (Shift+F12).
- **Git**: see what changed, commit, send, fetch, make a branch and a merge request. A protected branch stays protected.
- **[Live stream](help:ide-stream)**: complete code is committed and sent by itself.
- **[Skills](help:ide-skills)**: what Easy learned about this project, after your yes.
- **Time machine** (the clock): every version of every file, by you, by Easy or by a command, also between two commits. Move the
  slider, or press play and watch the file grow. The last 150 versions of each file are kept.
- **Page**: your page beside the code, as wide as a computer, a tablet or a phone. It follows when you save. If the project is deployed, you
  see [the live app](help:ide-live).
- Files are saved while you type. If two windows change the same file, you see both versions and choose.

### With a container, or without

At the bottom right you see which one you have.

- **Container**: a terminal, and programs of any language. This is the same workspace as the [terminal](help:forge-terminal), and it needs
  Docker on the box.
- **No container**: editing, Git, Easy, and web pages of HTML, CSS and JavaScript. It starts at once and is light for a small box.
  A project made from one sentence starts this way.

To show a program's page beside the code, open the box with `https://`. The first time, the browser may ask you to accept the address
of the page: open it once in a tab.

### Which AI, and what it sees

An administrator chooses on the start page of EasyCode:

| | Building and answering | Suggestions while you type |
|---|---|---|
| **The AI service from AI settings** | Best results. Your words and the files it needs go to that service | Quick, but each pause in typing uses some of the day's budget |
| **The box's own AI only** | Nothing leaves the box. Small models are slow, and make more mistakes with large jobs | Good with a small coding model such as `qwen2.5-coder:1.5b` |
| **No AI** | The editor works without it | |

*Keep everything in the box* in [AI settings](help:ai-setup) goes before this choice. Files that hold passwords (`.env`, keys) never go to an AI, and
their passwords are hidden wherever else they turn up, for example in what a command prints. Easy cannot write those files
either: he tells you what to add.

> [!warning] Look before you publish
> An AI can be wrong with great confidence. Read what it changed before you put it on the internet, and look at the project's
> [security grade](help:forge-security).

## EasyCode: the live stream, code that sends itself {#ide-stream}
<!-- pages: /ide/ · keys: live stream auto push autopush automatic commit git send continuous save seconds held broken take back revert deploy branch tests gate -->

You work, and the box commits and sends for you. Open the **Git** panel and switch on **Live stream**. The small **Live** sign at the
top counts the seconds. A click on it opens the panel.

1. You, Easy or a command change a file. The seconds start.
2. Every new change starts them again. Choose how long under **How it flows**, from 3 seconds to 2 minutes; 8 is normal.
3. When it is quiet, the box looks whether the code is complete. Then it goes out as one commit.

It goes on when you close the page.

### What stops it

| It says | What to do |
|---|---|
| **The code is not complete yet** | Something is half typed or broken. Click the line, or press **Let Easy do it**. When it is repaired, it flows by itself |
| **There is a password or a key in the code** | It stays here, and there is no button to send it anyway. See [Secrets](help:forge-secrets) |
| **Easy is still working** or **waits for your yes** | When he is done, all his work goes out in one piece |
| **You and somebody else changed the same lines** | Work of others comes in by itself. Only when both changed the same lines you choose what stays |
| **The branch is protected** | Make a branch. The stream goes there |
| **The container sleeps** | **Wake it up** |

Mistakes that were in the code before you started do not stop it. If the box is wrong, press **Send it all the same**.

`.env` and key files, logs, database files and files over 5 MB always stay on your desk. The panel names them.

> [!note] What it can check
> Python, JSON and YAML: mistakes of the language, and names that do not exist. JavaScript, CSS and pages: brackets, texts and
> tags that are not closed. Whether your program does the right thing, only tests can say. In a container, write your test command
> into **Only when this passes**, and nothing goes out before it.

### Messages, and taking back

When Easy did the work, your words to him are the message. For the rest the box writes the plain facts, such as *Update app.py: total*.
**Easy writes the messages** gives better ones and uses some of the day's AI budget.

The arrow beside the newest line takes that push back with a new commit. Nothing is lost: your version stays in the time machine.

> [!warning] A web app that deploys each push
> If a [web app](help:docker-apps) is built from this branch by itself, everything that goes out is live for your visitors. The panel says so.
> To try things first, work on a branch.

Is the project linked to [GitHub](help:forge-github)? Then it goes there too when the link is set to push by itself.

## EasyCode: skills, what Easy learns in your project {#ide-skills}
<!-- pages: /ide/ · keys: skill skills learn accept decline proposal teach easy project knowledge slash command SKILL.md memory habits -->

While the work goes on, Easy notices what will be needed again: how this project is tested, a job that comes back, a mistake that cost
time. He writes it down as a **skill** and asks you.

- **Accept**: he follows it from the next job on. In the chat you see *uses the skill …*.
- **Decline**: he forgets it and does not propose the same again.
- **Change**: first make the words yours, then accept.

Nothing is used before somebody says yes. Read a skill before you accept it: it tells Easy how to work.

The proposals come in the chat, and in the **Skills** panel (the hat on the left; on a phone in the ⋮ menu). There you also:

| You want | Do this |
|---|---|
| A look back now | **What did we learn?** |
| Write one yourself | **+** |
| Let one rest | The switch beside it |
| Call one by name | Type `/` in the chat and choose it |
| Better words from Easy | He proposes them. New lines are green, old ones crossed out. **Words of before** brings the old text back |
| Take one along with the code | **Into the project** makes `.easy/skills/…/SKILL.md` |
| Teach it to the box's [AI assistant](help:ai-skills) too | **Also for the assistant** (administrators) |
| A declined one after all | Open **Declined** at the end |

Accepted skills are for everybody who works on this project in EasyCode. By himself Easy looks back after about three jobs, at most every ten
minutes; that is one short question to the AI. Switch it off at the end of the panel. Without an AI, the box still makes one skill from the
commands that worked in your container.

Passwords are covered before the AI sees anything, and a skill with a password in it is thrown away.

## EasyCode: the live app beside the code {#ide-live}
<!-- keys: easycode page preview live deployed web app docker my copy compare put it live start your program away outside taptap public address -->

When the project runs as a [web app](help:docker-apps) on this box, **Page** shows that app. You need not start anything.

| | What you see |
|---|---|
| **Live** | The project as it is deployed, with its real data. Be careful with what you change in it |
| **My copy** | What runs in your own copy of the code, before anybody else sees it |

- The line below says which version is live, how old it is, and whether you have changes that are not in it.
- **Compare** lays both pages over each other. Pull the handle to the left or right. They scroll together. Your copy must be running.
- **Commit and send**, and a small plane shows the way: sent, trying it, live. A few changed files are live in seconds ([the fast lane](help:docker-fast)).
- **You never need to refresh.** The new version loads behind the page and takes its place. Where you were and what you typed stay (passwords do not), and what is new glows for a moment.
- **Put it live** does the same for commits that are not live yet.
- **"Not put live"** means the box found a mistake first. It names the file and the line, and the version of before runs on.
- An app that sleeps is woken up. When it could not start, you see why.
- The project runs under another name? An administrator finds the box's other web apps in the list. You can also type the address
  of a web app, such as `shop.apps.lan`, in the bar.

## EasyCode: the live app when you are away {#ide-live-away}
<!-- keys: away outside taptap public address live page beside frame point day -->

Away from the box, **Live** shows the app through its [public address](help:docker-public). Links, signing in, **Point** and new versions work as at home.

- **No public address yet?** An administrator presses **Make it public for a day**. Everybody who has the address can then open the app, not only you.
- Only EasyCode of your own box may show the app inside its page. For all other visitors the app stays as it is.
- **My copy** shows from away when you work without a container. What runs in a container of the box shows on the box's own network only.
- An app with a very strict policy may show, but not answer to **Point**. It always opens in a tab.

The page opens only for you, while you are signed in to the box. The app never sees that sign-in.

## EasyCode as a program for Windows and Linux {#easycode-app}
<!-- pages: /ide/ · keys: easycode desktop app program windows linux exe deb appimage tabs offline without internet folder on this computer sync merge commit terminal powershell away taptap relay knock -->

The same editor, in a window of its own, with your projects on your computer.

1. Open the program. It finds the box. Press it, and sign in once. **From far away**, type the box's TapTap address, press **Knock**, and
   tell the number to somebody at the box.
2. **Projects**, the first tab, has every project. Press one: it opens in a tab. Or write what you want to build and press **Start it**.
3. The program asks once: **Keep the projects you open on this computer?** Say yes to work without the box, and to get the terminal.

| You want | Do this |
|---|---|
| A terminal of this computer, in the project's folder | **Terminal** at the top, or **Ctrl+J** |
| Run the project here | The green buttons over the terminal: they write the usual line for this project |
| Back to the projects | **Ctrl+Shift+N**, or the first tab |
| Next tab, or tab 1 to 9 | **Ctrl+Tab**, **Ctrl+1** to **Ctrl+9** |
| Open the project in another editor | **Folder** on its card. What you save there goes to the box too |
| Take a project off this computer | The **×** on its card. In the box nothing changes |

### Without the box, and without internet

The sign at the top right turns yellow: **Without the box**. Files, search, the time machine, the page of a plain website and commits go on, also after
a restart. Easy, containers and other branches need the box.

| When the box is back | What the program does |
|---|---|
| You changed files | They go there by themselves |
| Somebody changed other lines of the same file | Both changes are in it |
| Both changed the same lines | Both stay. Yours lies beside it, with your computer's name and the date |
| You committed | The commits are made in the box, in their order |
| A commit no longer fits | It stays as a change, and the program tells you |

Folders that tools make, such as `node_modules`, `.venv` and `.git`, stay where they are. A file over 5 MB stays on its side.

### Away from the box

When an admin has [opened the box from anywhere](help:outside), the program goes through TapTap by itself as soon as you leave the network. The sign
says **Away**. With **Keep the machine room closed**, terminals in the box's containers stay closed from outside. The terminal of your computer works.
**Live** still shows the deployed app, [through its public address](help:ide-live-away).
With **Look only**, your changes wait until you are back.

> [!warning] A computer that others use too
> The folders can be read by everybody who can use your account on that computer, also files like `.env`. There, say **Not on this computer**, or
> choose **Sign out and remove the projects here** when you leave.

The program comes from the project page: *Actions › EasyCode*, or a *Release*. Windows may ask once whether you trust it, because it is not signed.

## Pipelines {#forge-pipelines}
<!-- pages: /forge/pipelines/ · keys: pipeline ci cd build test deploy stage step script artifact manual environment rollback yaml ehs-ci.yml schedule nightly -->

Put a file named `.ehs-ci.yml` at the top of a repository; every push runs it:

    stages: [test, build, deploy]
    tests:
      stage: test
      script: [pip install -r requirements.txt, pytest -q]
    package:
      stage: build
      script: make dist
      artifacts: [dist/]
    go live:
      stage: deploy
      only: [main]
      when: manual
      environment: production
      backup: This box (daily)
      script: ./deploy.sh

- Stages run in order; a failed stage skips the later ones. `artifacts` are handed to later steps.
- `only` limits a step to branches (patterns) or `tags`; `when: manual` waits for you to press ▶.
- `environment` records a **deployment**. The Environments tab lists them — **Roll back to this** runs an
  earlier commit's pipeline again.
- `backup:` runs a backup job first, so every deployment has a restore point.

[[Code & pipelines › Pipelines]] shows all of them with live logs. Schedules (nightly builds) are in a
repository's Settings.

## The box's configuration history {#forge-config}
<!-- pages: /forge/config/ · keys: configuration history apply commit diff compare rollback who changed what config as code audit box-config -->

Every **Apply** is recorded as a commit in the repository `box-config`: one readable file per kind of setting,
plus the firewall rules that were loaded. [[Code & pipelines › Box configuration history]] lists them; click
one to see exactly what that Apply changed and who did it.

**Put this state back** loads the settings of that commit again (type `ROLLBACK`). The present state is recorded
first, and nothing reaches the network until you press Apply.

## The runner and secrets {#forge-settings}
<!-- pages: /forge/settings/ · keys: runner secret variable environment sandbox ehs-ci limits memory time network token password masked -->

[[Code & pipelines › Runner & secrets]]:

- **Runner:** steps run on the box as the unprivileged user `ehs-ci`, each in its own locked-down unit — the
  system read-only, no access to the box's settings or keys, limits on time, memory and CPU. Switch the network
  off for steps that need none.
- **Secrets:** passwords and keys for your scripts. They reach steps as environment variables, are hidden in
  logs and sealed in the database. Tick *protected branches only* for deploy keys.

> **Tip:** Only give the Developer role to people you would let run programs on this box: a pipeline is a
> program, even inside its sandbox.
