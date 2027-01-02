"""The templates of Docs and Slides: whole examples, written in the marks of rich.py and compose.py. What stands in [brackets] is for the person
to fill in (a click on it takes all of it). {me} {today} {month} {year} {next} are filled in when a template is opened."""

# key: (name, icon, group, look, more of the document, text)
DOCS = {
    "letter": ("Letter", "bi-envelope-paper", "Letters", "office", {}, """:::right
{me}
[Street and town]
{today}
:::

:::lines
[Name]
[Organisation]
[Address]
:::

**Subject: [what this is about]**

Dear [Sir or Madam],

[Say in one sentence why you write.]

[Give the facts the reader needs: dates, amounts, names.]

[Say what you ask for, and by when.]

Yours faithfully,

[space to sign]

{me}"""),
    "cover": ("Job application", "bi-person-badge", "Letters", "river", {}, """# {me}

:::small
[Town] · [phone] · [email]
:::

{today}

**Application for the post of [post], reference [number]**

Dear [name],

I apply for the post of [post] that you announced on [date]. For [number] years I have [what you do], and the part of it I do best is exactly what you ask for: [the main task of the post].

- **[First thing they ask for]:** [what you did, with a number: “I ran the network of 40 schools with two colleagues”]
- **[Second thing]:** [a result]
- **[Third thing]:** [a result]

I would like to work at [organisation] because [one honest reason]. I can start on [date], and I am glad to come for a talk.

Kind regards,

{me}"""),
    "cv": ("CV, modern", "bi-person-vcard", "Letters", "boardroom", {"margin": 18}, """# {me}

:::lead
[Your profession] with [number] years of experience in [field]. [One sentence on what you are known for.]
:::

:::cols
## Contact

[Phone]

[Email]

[Town, country]

## Skills

- [Skill you use every day]
- [Skill]
- [Skill]
- [Software]

## Languages

- English, fluent
- [Language], [level]
---
## Work

**[Post], [employer]** · [from] to today

- [What you are responsible for]
- [A result with a number]

**[Post], [employer]** · [from] to [until]

- [What you did]
- [A result with a number]

## Education

**[Degree], [school]** · [year]

**[Certificate], [school]** · [year]
:::

## References

On request."""),
    "memo": ("Memo", "bi-file-text", "Office", "classic", {}, """# Memorandum

| | |
|---|---|
| **To** | [all staff of …] |
| **From** | {me} |
| **Date** | {today} |
| **Subject** | [one line] |

:::lead
[The one sentence everybody must read.]
:::

## Why

[Two or three sentences on the reason.]

## What changes

- From [date], [what is new]
- [What stays as it is]

## What you do now

1. [First step, by when]
2. [Second step]

Questions: [name, phone]."""),
    "report": ("Report with a cover", "bi-journal-bookmark", "Reports", "boardroom", {"numbers": "of"}, """:::cover
:::small
{me}
:::
# [Title of the report]
[One line that says what it is about]

{month}
:::

# Summary

:::lead
[The whole report in three sentences: the question, the answer, and what should happen now.]
:::

:::numbers
- [87%]: [what this number is]
- [1,240]: [what this number is]
- [14]: [what this number is]
:::

## What we looked at

[Where the facts come from, who was asked, and from when they are. [^ Name the source here, for example a survey and its date. ]]

## What we found

### [First finding, said as a sentence]

[Two or three sentences, with the evidence.]

### [Second finding]

[Two or three sentences.]

| What | Before | Now |
|---|---|---|
| [Measure] | [value] | [value] |
| [Measure] | [value] | [value] |

## What we recommend

1. **[Do this]:** [who, by when, at what cost]
2. **[Then this]:** [who, by when]

:::note
**Decision needed:** [what the reader has to decide, and until when.]
:::

## Next steps

- [ ] [Step], [name], [date]
- [ ] [Step], [name], [date]"""),
    "mission": ("Mission report", "bi-geo-alt", "Reports", "office", {}, """# Mission report

| | |
|---|---|
| **Place** | [town, region] |
| **Dates** | [from] to [until] |
| **Team** | {me}, [names] |
| **Purpose** | [why you went] |

## Summary

[What was done and the most important thing you saw, in four sentences at most.]

## Day by day

| Date | Place | What was done | People met |
|---|---|---|---|
| [date] | [place] | [work] | [names] |
| [date] | [place] | [work] | [names] |

## What we found

- **[Topic]:** [finding]
- **[Topic]:** [finding]

:::warn
**Needs attention:** [something that cannot wait]
:::

## Follow-up

| What | Who | By when |
|---|---|---|
| [action] | [name] | [date] |

## Costs

| Item | GMD |
|---|---|
| Fuel | [amount] |
| Accommodation | [amount] |
| **Total** | [amount] |"""),
    "incident": ("Incident report", "bi-exclamation-triangle", "Reports", "engineer", {}, """# Incident report

:::warn
**[What happened, in one line]**, [date] at [time]
:::

| | |
|---|---|
| **Reported by** | {me} |
| **Place or system** | [where] |
| **Who or what was affected** | [people, offices, services] |
| **How long** | from [time] to [time] |
| **State now** | [solved, watched, open] |

## What happened

| Time | Event |
|---|---|
| [08:12] | [first sign] |
| [08:30] | [what was done] |
| [09:05] | [back to normal] |

## Why it happened

[The cause as far as it is known. Say so if it is only a guess.]

## What we did

1. [Step]
2. [Step]

## So that it does not happen again

- [ ] [Measure], [name], [date]
- [ ] [Measure], [name], [date]"""),
    "proposal": ("Business proposal", "bi-lightbulb", "Business", "savanna", {"numbers": "of"}, """:::cover
:::small
Proposal for [customer]
:::
# [What you will do for them]
Prepared by {me}, {today}
:::

# In short

:::lead
[The customer's problem in one sentence. What you will do about it. What it costs and when it is ready.]
:::

## What you told us

- [Need they named]
- [Need they named]
- [What must not happen]

## What we will do

:::cols
### Part 1: [name]

[What is done and what they have in their hands afterwards.]
---
### Part 2: [name]

[What is done and what they have in their hands afterwards.]
:::

## When

| Step | Start | Ready |
|---|---|---|
| Survey | [date] | [date] |
| Installation | [date] | [date] |
| Training | [date] | [date] |

## What it costs

| Item | Quantity | Price (GMD) | Amount (GMD) |
|---|---|---|---|
| [item] | [1] | [price] | [amount] |
| [item] | [1] | [price] | [amount] |
| **Total** | | | **[total]** |

:::small
The offer is good for 30 days. [Half is paid when we begin, half when the work is handed over.]
:::

## Why us

:::numbers
- [12]: years of work in [field]
- [60]: customers
- [24 h]: until somebody is there
:::

## Yes, go ahead

:::sign
- For [customer]; Name and date
- For {me}; Name and date
:::"""),
    "tor": ("Terms of reference", "bi-clipboard-check", "Business", "classic", {"numbers": "of"}, """# Terms of reference

:::center
**[Title of the assignment]**
:::

| | |
|---|---|
| **Type of contract** | [consultant, company] |
| **Duty station** | [place] |
| **Duration** | [number] working days from [date] |
| **Reports to** | [post] |

## 1. Background

[Who asks for this work and why now.]

## 2. Objective

[What is true at the end that is not true today. One sentence.]

## 3. Scope of work

1. [Task]
2. [Task]
3. [Task]

## 4. Deliverables and payment

| No. | Deliverable | Due | Payment |
|---|---|---|---|
| 1 | Inception report | [date] | 20% |
| 2 | [Draft] | [date] | 40% |
| 3 | Final version, accepted | [date] | 40% |

## 5. Who we look for

- [Degree or experience], at least [number] years
- [Knowledge of …]
- [Language]

## 6. How offers are judged

| Criterion | Points |
|---|---|
| Method and work plan | 40 |
| Experience | 30 |
| Price | 30 |

## 7. How to apply

Send [documents] to [address] until [date, time]. Offers that come later are not opened."""),
    "contract": ("Service agreement", "bi-file-earmark-check", "Business", "classic", {"numbers": "of"}, """# Service agreement

This agreement is made on **{today}** between **[customer]** (“the Customer”) and **{me}** (“the Provider”).

## 1. The services

The Provider will [describe the work]. Anything else is agreed in writing before it begins.

## 2. Time

The work begins on [date] and is finished on [date].

## 3. Payment

The Customer pays GMD [amount]: [part] when the agreement is signed and [part] when the work is accepted. An invoice is paid within [30] days.

## 4. What the Customer provides

- [Access to the place, electricity, a person to ask]

## 5. Confidentiality

Neither side tells others what it learns about the other's business, also after this agreement ends.

## 6. Guarantee

The Provider repairs faults of the work free of charge for [six] months.

## 7. Ending the agreement

Either side can end it in writing with [30] days' notice. Work that is done is paid.

## 8. Disputes

The parties first try to settle a dispute by talking. This agreement follows the law of [The Gambia].

:::small
This is an example, not legal advice. Have an agreement about much money read by a lawyer.
:::

:::sign
- The Customer; Name and date
- The Provider; Name and date
:::"""),
    "lease": ("Rental agreement", "bi-house-door", "Business", "classic", {}, """# Rental agreement

This agreement is made on **{today}** between **[landlord]** (the landlord) and **[tenant]** (the tenant).

## 1. The property

[Address, number of rooms, what belongs to it]

## 2. Rent

GMD [amount] a month, paid on the [1st]. A deposit of GMD [amount] is paid before moving in and returned within [30] days after moving out.

## 3. Duration

From [start] for [12] months. Each side can end it with three months' notice in writing.

## 4. Who pays what

| | Landlord | Tenant |
|---|---|---|
| Water and electricity | | ✓ |
| Repairs of the building | ✓ | |
| Small repairs inside | | ✓ |

## 5. Signatures

:::sign
- Landlord; Name and date
- Tenant; Name and date
:::

:::small
This is an example, not legal advice. Send it for signing with EasySign.
:::"""),
    "invoice": ("Invoice", "bi-receipt", "Business", "river", {}, """# Invoice

:::cols
**From**

{me}

[Address, phone]
---
**To**

[Customer]

[Address]
:::

| Invoice no. | Date | Pay until |
|---|---|---|
| [001] | {today} | [date] |

| Item | Quantity | Price (GMD) | Amount (GMD) |
|---|---|---|---|
| Wi-Fi vouchers, 1 day | 50 | 25 | 1,250 |
| [item] | | | |
| **Total** | | | **1,250** |

:::note
Pay by Wave to [number] or to account [name of the bank] and write the invoice number. Thank you!
:::"""),
    "pricelist": ("Price list", "bi-tags", "Business", "savanna", {}, """# Price list

Good from {today}.

| Plan | Speed | Price |
|---|---|---|
| 1 hour | 5 Mbps | GMD 10 |
| 1 day | 5 Mbps | GMD 25 |
| 1 week | 10 Mbps | GMD 120 |

:::ok
**Every tenth voucher is free.** Ask at the counter.
:::"""),
    "minutes": ("Meeting minutes", "bi-people", "Office", "office", {}, """# Meeting minutes

| | |
|---|---|
| **Date** | {today} |
| **Place** | [room or link] |
| **Present** | [names] |
| **Excused** | [names] |

## Agenda

1. [Topic]
2. [Topic]

## What was said

### 1. [Topic]

[The points that matter.]

## Decisions

:::ok
**Decided:** [what, in one sentence]
:::

## Actions

| What | Who | By when |
|---|---|---|
| [action] | [name] | [date] |

Next meeting: [date, time]."""),
    "plan": ("Project plan", "bi-diagram-3", "Office", "engineer", {"numbers": "of"}, """# Project plan: [name]

:::lead
[What will be there at the end, for whom, and until when.]
:::

:::numbers
- [12]: weeks
- [5]: people
- [GMD 250,000]: budget
:::

## Goals

1. [Something one can measure]
2. [Something one can measure]

**Not part of it:** [what somebody might expect, but will not get]

## Steps

| Step | Who | Start | Ready |
|---|---|---|---|
| 1. Survey | [name] | [date] | [date] |
| 2. Build | [name] | [date] | [date] |
| 3. Test | [name] | [date] | [date] |
| 4. Hand over | [name] | [date] | [date] |

## Risks

| What can go wrong | How likely | What we do about it |
|---|---|---|
| [risk] | [low, medium, high] | [measure] |

## Who is who

- **Decides:** [name]
- **Leads:** {me}
- **Is kept informed:** [names]"""),
    "sop": ("How-to for the office", "bi-list-check", "Office", "engineer", {}, """# How to [do something]

:::lead
For [who]. Takes about [10] minutes.
:::

:::note
**You need:** [tools, access, papers]
:::

## Step by step

1. [Begin with a verb: “Open …”]
2. [One action in each step]
3. [Say what one sees when it worked]

:::warn
**Careful:** [what goes wrong most often, and how to notice]
:::

## When it does not work

| What you see | What to do |
|---|---|
| [message] | [answer] |
| [something else] | Call [name, phone] |

:::small
Version 1, {today}. Kept up to date by {me}.
:::"""),
    "policy": ("Policy", "bi-shield-check", "Office", "boardroom", {"numbers": "of"}, """# [Name of the policy]

| Version | In force from | Decided by |
|---|---|---|
| 1.0 | [date] | [name, post] |

## 1. What it is for

[One paragraph: what this protects, and from what.]

## 2. Who it is for

[Staff, visitors, partners …]

## 3. The rules

1. [A rule that says what to do]
2. [A rule]
3. [A rule]

:::ok
**Allowed:** [examples]
:::

:::warn
**Not allowed:** [examples]
:::

## 4. Exceptions

[Who can allow one, and how one asks.]

## 5. If a rule is broken

[What happens. Who is told.]

## 6. Review

Read again every [12] months, next on [date]."""),
    "press": ("Press release", "bi-newspaper", "Public", "magazine", {}, """:::small
PRESS RELEASE · {today} · For immediate release
:::

# [The news in one line, with a verb]

:::lead
[Town], {today}. [Who does what, where, when and why, in two sentences.]
:::

[The details that matter to readers: how many, how much, from when.]

> “[A sentence a person would really say.]” [Name, post]

[What happens next, and how people can take part.]

## About [organisation]

[Three sentences.]

:::note
**For the press:** [name], [phone], [email]. Pictures on request.
:::"""),
    "newsletter": ("Newsletter", "bi-layout-text-window", "Public", "garden", {}, """# [Name of the newsletter]

:::small
{month} · [number]
:::

:::lead
[Two warm sentences on what is in this issue.]
:::

:::cols
## [First story]

[Five sentences. Who, what, and why it is good.]

**Read on:** [link]
---
## [Second story]

[Five sentences.]
:::

---

## Dates

| When | What | Where |
|---|---|---|
| [date] | [event] | [place] |
| [date] | [event] | [place] |

:::ok
**Thank you** to [names] for [what they did].
:::"""),
    "notice": ("Notice to put up", "bi-megaphone", "Public", "bold", {}, """:::center
# [Closed on Friday]
:::

:::center
## [Friday 15 January, all day]
:::

:::lead
[Why, in one sentence.]
:::

- [What people can do instead]
- [When you are back]

:::note
Questions? Call **[phone]**.
:::

:::right
{me}, {today}
:::"""),
    "program": ("Programme of an event", "bi-calendar-event", "Public", "letterpress", {}, """:::center
# [Name of the event]

[Day and date], [place]
:::

| Time | What | Who |
|---|---|---|
| 09:00 | People arrive, tea and coffee | |
| 09:30 | Welcome | [name] |
| 10:00 | [First talk] | [name] |
| 11:30 | Break | |
| 12:00 | [Second talk] | [name] |
| 13:30 | Lunch | |
| 15:00 | Questions and closing words | [name] |

:::center
Please switch your phone to silent. Wi-Fi: **[name of the network]**
:::"""),
    "invitation": ("Invitation", "bi-balloon-heart", "Public", "invite", {}, """:::center
[With joy the families of]

# [Awa and Lamin]

[invite you to their wedding]

## [Saturday, 14 February {next}]

[at 4 in the afternoon]

[Place, street, town]
:::

---

:::center
Please tell us by [date] if you will come: [phone]
:::"""),
    "lesson": ("Lesson plan", "bi-mortarboard", "School", "school", {}, """# Lesson: [topic]

| Class | Subject | Length | Date |
|---|---|---|---|
| [class] | [subject] | [45] minutes | {today} |

:::ok
**At the end pupils can** [something you can see or hear them do].
:::

## What is needed

- [Board, exercise books, …]

## How it goes

| Minutes | Teacher | Pupils |
|---|---|---|
| 5 | Asks what they know already | Answer |
| 15 | Explains [idea] with an example | Write it down |
| 15 | Walks around and helps | Work in pairs on [task] |
| 10 | Collects answers, sums up | Say what they learned |

## Homework

[One task.]

## Afterwards

[What worked, what to change next time.]"""),
    "essay": ("Essay or thesis", "bi-book", "School", "letterpress", {"numbers": "of"}, """:::cover light
# [Title]
[Kind of work], [subject], [school or university]

{me}

{today}
:::

# Abstract

[The question, the method, the result: 150 words.]

[[page]]

# 1. Introduction

[Why the question matters. What is known already. [^ Author, Title, year, page. ]] [What you will show, and in which order.]

# 2. Method

[What you did, so that somebody else could do it again.]

# 3. Results

[What came out. Tables and pictures with a number and a name.]

| | [Group A] | [Group B] |
|---|---|---|
| [Measure] | [value] | [value] |

# 4. Discussion

[What it means, and what it does not mean.]

# 5. Conclusion

[The answer to the question of the introduction.]

# Sources

- [Author (year): Title. Place, publisher.]"""),
}

# key: (name, icon, group, theme, text)
DECKS = {
    "pitch": ("Business pitch", "bi-rocket-takeoff", "Business", "savanna", """# Fast Wi-Fi for every shop
sub: Our plan for {next}
# The problem
- Dear: mobile data costs more than a meal
- Slow: shops lose customers without Wi-Fi
- Messy: there is no simple way to sell internet time
> Ask who in the room bought data this morning.
# Our answer
kind: panel
- An EasyHotSpot box in every market
- Vouchers that resellers sell
- People pay with Wave or cash
# How it works
- Connect: the phone finds the network
- Choose: an hour, a day or a week
- Pay: with Wave, cash or a voucher
- Surf: until the time is over
# Customers a month
| Month | Customers |
|---|---|
| Jan | 800 |
| Feb | 1500 |
| Mar | 2600 |
| Apr | 4200 |
- It doubles every six weeks
- Without advertising
# What we have
- 14 markets
- 62 resellers
- 87% of customers come back
# What we ask for
- **GMD 500,000** for ten new markets
# Thank you
sub: {me}"""),
    "report": ("Monthly report", "bi-bar-chart", "Business", "boardroom", """# Monthly report
sub: {month}
# The month in numbers
- 12% more sales
- 2 new resellers
- 5 min longest outage
# Sales by plan
| Plan | GMD |
|---|---|
| 1 hour | 5400 |
| 1 day | 7750 |
| 1 week | 5040 |
- The day pass sells best
# What went well
- Resellers: two new ones in Brikama
- Service: every call answered the same day
- Cost: the power bill is lower
# What worries us
- [What went wrong, and since when]
- [What we do about it]
# Next month
kind: timeline
- Week 1: [step]
- Week 2: [step]
- Week 3: [step]
- Week 4: [step]
# Questions?
kind: end
sub: {me}"""),
    "status": ("Project status", "bi-speedometer2", "Business", "blueprint", """# [Name of the project]
sub: Where we stand, {today}
# In short
kind: cards
- Time: [on track]
- Money: [60% is spent]
- Quality: [two things are open]
# Done since last time
- [What is finished]
- [What is finished]
- [What is finished]
# What comes next
kind: timeline
- [Date]: [step]
- [Date]: [step]
- [Date]: [step]
- [Date]: [the end]
# Risks
| Risk | How likely | What we do |
|---|---|---|
| [risk] | [high] | [measure] |
| [risk] | [low] | [measure] |
# We need a decision
kind: big
- [Shall we order the second antenna now?]"""),
    "profile": ("About the company", "bi-building", "Business", "river", """# [Name of the company]
sub: [What you do, in six words]
# Who we are
kind: panel
- [Since when, and where]
- [What you are known for]
- [Whom you work for]
# What we do
kind: cards
- [Service]: [one sentence]
- [Service]: [one sentence]
- [Service]: [one sentence]
- [Service]: [one sentence]
# In numbers
- [12] years
- [60] customers
- [25] people
# How we work
- Listen: we come and look
- Plan: you get a clear price
- Build: by our own people
- Stay: we answer the phone
# A customer says
kind: quote
sub: [Name, organisation]
- [A sentence somebody really said.]
# Let us talk
kind: end
sub: [phone] · [email]"""),
    "strategy": ("Strategy", "bi-compass", "Business", "editorial", """# Where we go
sub: Strategy {next}
# Where we stand
kind: two
- Strong: [what you do better than others]; [what people trust you for]; [what you own]
- Weak: [what costs too much]; [what you cannot do yet]; [whom you depend on]
# Our goal
kind: big
- [In three years, every village has …]
# Three roads to it
- [First]: [one sentence]
- [Second]: [one sentence]
- [Third]: [one sentence]
# The first year
kind: timeline
- [Spring]: [step]
- [Summer]: [step]
- [Autumn]: [step]
- [Winter]: [step]
# How we know it works
| Measure | Today | In a year |
|---|---|---|
| [customers] | [value] | [value] |
| [income] | [value] | [value] |
# What it takes
- [Money, and from where]
- [People]
- [A decision today]"""),
    "training": ("Training", "bi-mortarboard", "Teach", "market", """# How to sell vouchers
sub: Training for resellers
# Today
kind: agenda
- What a voucher is
- Selling one, step by step
- Questions customers ask
- Try it yourself
# Step by step
- Open: the reseller app
- Choose: the plan
- Take: the payment
- Give: print or send the voucher
# Customers ask
kind: cards
- How long?: as long as the plan says, from the first login
- Can I share it?: one voucher, one phone
- It does not connect: switch Wi-Fi off and on, then type the code again
# Try it
kind: section
sub: Sell a voucher to the person beside you
# What to remember
kind: panel
- Money first, voucher second
- Write the phone number down
- Call us when something is odd
# Questions?
kind: end
sub: {me}"""),
    "lesson": ("Lesson", "bi-book", "Teach", "chalk", """# [Topic of today]
sub: [Class], [subject]
# What do you know already?
kind: big
- [A question that wakes everybody up]
# What you will learn
- [First thing]
- [Second thing]
- [Third thing]
# The idea
kind: picture
- [Explain it in two short sentences]
- [An example from daily life]
# How to do it
- First: [step]
- Then: [step]
- At last: [step]
# Your turn
kind: section
sub: [A task for two. Ten minutes.]
# What did we learn?
- [Ask pupils to fill this in]"""),
    "research": ("Research talk", "bi-search", "Teach", "paper", """# [Title of the study]
sub: {me} · [institution] · {month}
# The question
kind: big
- [What nobody knew before]
# How we looked
- Who: [people or things, how many]
- Where: [place, time]
- How: [method]
# What came out
| Group | Before | After |
|---|---|---|
| A | 42 | 61 |
| B | 40 | 44 |
- [What one should see here]
# What it means
- [First conclusion]
- [Second conclusion]
- [What it does not show]
# What comes next
- [The next study]
- [What practice can use today]
# Thank you
sub: [email]"""),
    "event": ("Event or launch", "bi-stars", "Public", "royal", """# [Name of the evening]
sub: [Day, place]
# Tonight
kind: agenda
- Welcome
- [The first speaker]
- [Music]
- [The surprise]
- Dinner
# Here it is
kind: picture
- [What is new about it]
- [Who it is for]
- [When you can have it]
# Why people will like it
- [Simple]: [one sentence]
- [Fast]: [one sentence]
- [Yours]: [one sentence]
# Thank you for coming
kind: end
sub: [link or phone]"""),
    "community": ("Community meeting", "bi-people", "Public", "kente", """# [Name of the community]
sub: Meeting of {today}
# What we talk about
kind: agenda
- What we did with the money
- What people ask for
- What we do next
# Where the money went
| For what | GMD |
|---|---|
| School | 40000 |
| Water | 25000 |
| Road | 15000 |
chart: doughnut
# You told us
- [First wish]: [who asked, how many]
- [Second wish]: [who asked]
- [Third wish]: [who asked]
# What shall we do first?
kind: section
sub: Raise your hand
# Who helps
- [ ] [task], [name]
- [ ] [task], [name]"""),
    "campaign": ("Poster talk", "bi-megaphone", "Public", "signal", """# [Three loud words]
sub: [who says it]
# [1 in 4]
kind: big
- [1 in 4] [what is wrong]
# It does not have to be
- [First fact]
- [Second fact]
- [Third fact]
# What you can do
- Today: [something small]
- This week: [something bigger]
- This year: [something that lasts]
# [Do it now]
kind: end
sub: [link or phone]"""),
    "weekly": ("Weekly stand-up", "bi-calendar-week", "Business", "forest", """# This week
sub: {today}
# Done, doing, stuck
kind: cards
- Done: [what]
- Doing: [what]
- Stuck: [what, and who can help]
# One number
kind: big
- [42] [what it counts]
# Until next week
- [ ] [task], [name]
- [ ] [task], [name]"""),
}


def fill(text, me):
    import datetime
    d = datetime.date.today()
    for k, v in {"me": me or "[your name]", "today": f"{d.day} {d:%B %Y}", "month": f"{d:%B %Y}", "year": str(d.year), "next": str(d.year + 1)}.items():
        text = text.replace("{" + k + "}", v)
    return text


def document(key, me=""):
    from . import looks
    from .html import blank_doc
    from .rich import dress
    _name, _icon, _group, look, more, text = DOCS[key]
    d = blank_doc(dress(fill(text, me)))
    d["look"] = looks.named(look)
    if more.get("margin"):
        d["page"]["margin"] = more["margin"]
    if more.get("numbers"):
        d["numbers"] = more["numbers"]
    return d


def deck(key, me=""):
    from . import compose
    _name, _icon, _group, theme, text = DECKS[key]
    return compose.deck(compose.read(fill(text, me)), theme)
