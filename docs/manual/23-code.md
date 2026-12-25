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

    git clone http://BOX/git/shop.git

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

## Connect from anywhere, SSH keys and editors {#forge-connect}
<!-- pages: /forge/connect/ · keys: connect ssh key git@ clone url from home remote anywhere tunnel wireguard laptop vs code cursor windsurf jetbrains intellij pycharm github desktop sourcetree tower editor open in deploy key fingerprint ssh config port -->

[[Code & pipelines › Connect & editors]] gives each person the addresses of a repository and the buttons to open it
in their editor: **VS Code**, **Cursor**, **Windsurf**, **VSCodium**, **JetBrains** (IntelliJ, PyCharm, WebStorm…),
**GitHub Desktop**, **Sourcetree** and **Tower** — the editor asks where to keep the copy, then clones it. Any other
editor takes the address in its clone box. Each repository page has the same **Open in** menu.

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
