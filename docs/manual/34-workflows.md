---
title: "Workflows: requests that travel by themselves"
icon: bi-signpost-split
summary: Draw how a request goes through your house, or let Easy draw it from your policy. Rules, approvals and signatures do the rest.
pages: /files/flows/ /files/flows/board/
---

Somebody fills in a form. The workflow looks at the answers, asks the right people, warns, approves or rejects by itself where your rules
say so, and takes who has to sign to EasySign. Everybody sees where the request is.

## Your first workflow {#flows}
<!-- pages: /files/flows/ · keys: workflow workflows flow approval approve reject request leave purchase expense automatic route policy agentic start first ready template -->

1. Open [[File server › Workflows]].
2. Take one under **Ready to use** (leave, purchase, expense, contract, document, new colleague, complaint), or describe your own ([Easy draws it](help:flows-easy)).
3. Say who sits where: **Seats and people**. A workflow names the seat ("Finance manager"), not the person. When somebody new sits there, no workflow has to change. **Who reports to whom** tells the box who "their manager" is.
4. Press **Try it**, fill in an example and let the paper boat go. It shows every step before anybody is asked.
5. Press **Switch on**. People find it under **Ask for something**.

Each request keeps the version of the workflow it began with. Changes are for new requests, and only after **Use the changes**.

## Easy draws it from your words or your policy {#flows-easy}
<!-- pages: /files/flows/ · keys: ai easy draw describe policy document upload pdf word rules quote agentic build automatically change seat -->

- **Describe it** in your own words, and add a **policy document** if you have one (Word, PDF, Excel or text, up to 40 MB). Easy makes the form, the rules, the warnings, the automatic answers and the signatures.
- **Policy** in the studio lists every rule he found, with the words it comes from. *Stands in the document* means the box looked the words up. *I do not find these words* means you must check that rule yourself.
- **What I could not find out** are his questions. Press one to answer it.
- **Change it with words:** "Over 100,000 the board must agree too." **Undo** brings the old drawing back.
- Easy only draws. Nothing is switched on until you do it.

He needs an AI under [AI settings](help:ai-setup). Your policy is then sent to that AI, unless it runs on the box. A scan without real text cannot be read.

## The studio: draw it yourself {#flows-studio}
<!-- keys: studio drag drop block line connect rule condition branch approval signature task warning message wait join parallel end undo tidy time limit late escalate -->

- **Pull a block** onto the river. On a line it goes in between. On a phone, press a block to add it after the chosen one.
- **Pull a line** from a circle to another block, or let go in the open and choose what comes next.
- **Press a block** to set it up. **Delete** removes it, **Ctrl Z** takes back, **Tidy** puts everything in order.

| Block | What it does |
|---|---|
| Approval | One person, all, or more than half say yes or no. They can also ask for more |
| Signature | Makes the document and takes people to EasySign |
| Task | Somebody does something, and adds a document if you want |
| Rule | Goes one way or another by the answers: amounts, dates, days between two dates, missing files, how many requests in 30 days |
| Automatic yes, automatic no | Ends without a person, with the reason |
| Warning | Everybody who decides after it sees it. It stops nothing |
| Easy looks | The AI reads the request and its documents against your rules. When unsure, a person should come next |
| Message, Wait, Keep the record | Tells somebody, waits, puts a PDF into Files |
| Wait for all | Brings ways together that go on at the same time (two lines from one circle) |

**Time limits:** a reminder every day, somebody else may do it too, or it counts as approved or rejected. Weekends do not count, unless you change it in the studio's **Settings**.

## Where people sign {#flows-sign}
<!-- keys: sign signature easysign place where document contract box initials date print answer order director -->

In a **Signature** block choose who signs, and what:

- **The request itself:** the box makes a document of everything asked and decided, with a page for the signatures.
- **A file from the form:** what the person uploaded. A page for the signatures comes at its end.
- **A document from Files:** press **Where to sign**, choose the person, and press the place on the page. You can print answers from the form on it too, such as the name or the amount.

Whoever has to sign finds it under **Waiting for you**. After an approval, the box takes the same person straight to their signature. The
signed PDF comes back into the request, and it is in the [EasySign ledger](help:easysign-ledger). Declining takes the *Declined* way.

## Ask, decide, follow {#flows-requests}
<!-- pages: /files/flows/ · keys: request my requests waiting for me decide approve reject ask back more information away deputy stand in give somebody else withdraw stop follow link outside customer document attach -->

- **Waiting for you** is what you have to decide, do or sign. A reason is needed to reject or to ask back.
- **Nobody decides about their own request**, unless the block allows it. It goes to their manager, or to who runs the workflow.
- **I am away:** new things go to who stands in for you.
- **Documents:** upload one into the request, or take one from Files. The people of that request can then open it.
- **People without an account** can ask too, if you allow it in the *Start* block. They get a link that shows where their request is, but not who works on it.
- **Needs help** means the box could not go on, for example because a document is gone. Who runs the workflow is told, repairs it and presses **Try again**.

## The dashboard for administrators {#flows-board}
<!-- pages: /files/flows/board/ · keys: dashboard admin superuser statistics late waiting longest busy bottleneck easysign signatures out declined remind ledger chart -->

[[File server › Flows & signatures]] shows every workflow and every EasySign document on the box: what is on its way, what is late, how it
ended, where requests wait longest, who has the most to do, and which documents wait for a signature. **Remind** tells who has to act (at
most every 30 minutes). Only administrators can open it.

To switch workflows off for everybody, use [the rooms](help:files-rooms). Requests on their way then wait.
