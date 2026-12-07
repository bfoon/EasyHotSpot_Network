# EasyHotSpot Link relay

Lets the EasyHotSpot app reach a box that has no public address (carrier NAT, 4G routers).
The relay copies WireGuard packets between the phone and the box. It cannot read them: they are
encrypted end to end. It forwards only packets shaped like WireGuard, and it limits speed per phone.

## On any small Linux VPS

```
sudo sh install-relay.sh relay.example.com      # prints the address and secret to put in the box
```

Open **TCP 51831** (control) and **UDP 40000-40999** (one pair of ports per phone).

Docker: `docker run -d --name ehs-relay -p 51831:51831 -p 40000-40999:40000-40999/udp -v ehs-relay:/data
-e EHS_RELAY_SECRET=… ehs-relay --public-host relay.example.com`

Several customers on one relay: `--secrets-file` with lines `name secret`. Each box then sets *Tenant*
to its name.

## How it works

- For every paired phone, the box asks for a port pair. The request is signed with HMAC-SHA256 over the
  shared secret. The secret never crosses the network, and a request older than 5 minutes is refused.
- The box's WireGuard keeps its port open with a keepalive every 25 seconds. The phone sends to the
  other port, and the relay copies packets across in both directions.
- Port pairs are saved in `pairs.json`, so phones keep working after a restart. A pair unused for 30
  days is freed.
- TapTap Network can run the same relay. In that case boxes connected to TapTap need no secret: their
  TapTap token is enough.
