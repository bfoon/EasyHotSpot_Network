---
title: Crowd & attack lab
icon: bi-people-fill
summary: Rehearse a busy day or an attack on your own box before it happens for real.
pages: /lab/
---

The lab simulates hundreds of phones logging in and browsing, attackers and infected devices — against your own box —
so you can see how the hotspot, the internet links and Shield cope.

## Run a simulation {#lab-run}
<!-- pages: /lab/ · keys: lab simulate crowd load test phones attackers infected scenario stress test -->

Open [[Lab › Crowd & attack lab]], pick a **scenario** — *smoke-test*, *cafe*, *market-day*, *payday*, *evening-streaming*,
*stadium-rush*, *red-team* (attackers), *outbreak* (infected phones) or *city-scale* — the number of devices and how
long, and start it. Watch the dashboard, sessions and Shield react while it runs; the lab page shows what each
simulated device did. Stop it at any time; **cleanup** removes every trace of the lab devices — sessions, vouchers, purchases, alerts,
incidents, blocks and leases.

Terminal: `ehs lab scenarios`, `ehs lab run cafe --devices 200 --duration 10m`, `ehs lab watch`, `ehs lab stop`,
`ehs lab cleanup`.

> **Careful:** a simulation is real traffic on your box. Run big ones outside business hours, and turn the module off in
> [[System › Modules]] when you don't need it.
