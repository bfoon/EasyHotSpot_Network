# The EasyHotSpot manual

These files are the box's built-in manual: *Help* in the top bar, the **?** key on any page, `ehs help` in the
terminal, and the PDF the box makes from them (*Help › Download the whole manual*). They ship with every update,
so the manual on a box always matches the code it runs.

## Writing a chapter

One file per chapter, `NN-name.md`, ordered by its number. It starts with a small header:

```
---
title: Hotspot & vouchers
icon: bi-ticket-perforated
summary: One line under the title on the manual's home page.
pages: /hotspot/
---
```

Every `## Heading` is one **tip**: what search finds, what *Help for this page* shows and what the PDF lists in
its contents. Right under a heading, an optional comment ties the tip to pages and search words:

```
## Print a batch of vouchers {#print-vouchers}
<!-- pages: /hotspot/vouchers/ /hotspot/batches/ · keys: pdf slips qr a4 -->
```

`{#id}` keeps a tip's address stable when its title changes; links from other tips use `[text](help:id)`.

Text: `**bold**`, `*italic*`, `` `code` ``, `[text](https://…)`, lists (`-` and `1.`), tables, code blocks, and
callouts: `> **Tip:**`, `> **Note:**`, `> **Careful:**`.

Menu paths: `[[Hotspot business › Vouchers]]` becomes a button that opens that page; the path is checked against
the sidebar, so a renamed menu item fails the tests until the manual follows. A page outside the sidebar:
`[[user menu › Setup wizard|/setup/]]`.

`{{ways}}` on a line of its own draws the "ways to use the box" infographic (animated on screen, drawn in the PDF).

## What's new

`changes.md` is the list admins read after an update: newest first, one `## date — title` per release. The box
adds by itself which tips changed in each update it installed (it compares every tip with the version it had
before) and the commits the update brought.

## Tests

`tests/test_help.py` checks that every chapter parses, every menu path and `help:` link resolves, every page in
the sidebar has at least one tip, and the PDF builds.
