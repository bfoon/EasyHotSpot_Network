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
repository — tokens can be clone-only). Accounts with the role **Developer** see only this module.

In the browser: browse and edit files, read commits and differences, create branches and tags.

- **Merge requests:** push a branch and ask for it to be merged. Others comment — also on a file and line —
  and approve. *Merge* is refused while the pipeline fails, a line comment is open or approvals are missing.
- **Protected branches** (Settings): they change only through merge requests; a direct `git push` is refused.
- **Mirror:** pull from GitHub / GitLab every 15 minutes (the box is your copy), or push to it.

> **Tip:** Add “Code & pipelines: every repository” to a backup job — see [Jobs](help:vault-jobs).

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
