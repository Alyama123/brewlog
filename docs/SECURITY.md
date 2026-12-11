# Security and operation

## What this project protects against, and what it doesn't

BrewLog has **user accounts with separate journals**. Each account only sees
its own beans, brews, recipes and equipment.

| | |
| --- | --- |
| Sign-in | Username and password, optionally a passkey as well |
| Session | HttpOnly cookie, 30 days, can be ended individually |
| Machines | Their own device tokens, revocable one by one |
| Creating accounts | Admin only; the first account becomes the admin |
| The server speaks | HTTP, **not** HTTPS |

**Passkeys need HTTPS.** Browsers only enable WebAuthn in a "secure context".
Over a LAN address, password sign-in is the only option, which is why passkeys
are an additional method, never the only one.

A passkey is also bound to the domain it was registered under. If you open
your instance sometimes by IP and sometimes by name, you need one for each.

Built in:

- **Passwords hashed with scrypt.** Memory-hard, with a salt per password.
  Only the hash is stored in the database.
- **Constant-time comparisons.** A naive `==` stops at the first wrong
  character, so response times would let an attacker guess a secret character
  by character. Sign-in also does the full work for unknown usernames, so the
  response time doesn't reveal which accounts exist.
- **Only hashes stored.** Session and device tokens are stored exclusively as
  hashes. Someone who steals the database file cannot take over a session with
  it.
- **Lockout after failed attempts.** Eight failures per origin within 15
  minutes, then a 15-minute lockout with `429` and `Retry-After`.
- **Ownership checks on every write.** A record ID that belongs to another
  account is rejected, whether it comes from the web UI, a backup import or
  the AI connector.
- **Read-only tokens** can only use read methods; this is enforced centrally,
  not per endpoint.
- **Idea-inbox access** (device token scope `ideas`, OAuth scope
  `brewlog:ideas`) reads like a read-only token and may only add recipe
  ideas through the connector's `suggest_recipe` tool. Ideas are always
  stored as "idea", never change existing data, and the inbox holds at most
  30 untried ideas.
- **Security headers.** A strict Content Security Policy (no third-party
  sources, no inline scripts, no embedding in other sites), `nosniff`,
  `no-referrer`.

**Encryption** is not built in. Operation has to take care of that.

## How to run it

### Home network only (default)

Nothing else to do. The container publishes its port on the local network.
Your router must **not** forward that port to the internet.

To check: look at port forwarding in your router. A DNS record alone doesn't
make anything reachable; only port forwarding opens the door.

### Reachable from outside: Cloudflare Tunnel with Access

The recommended way if you need access on the go. Benefits:

- **No open port.** The tunnel connects from the inside out; the router stays
  closed.
- **TLS** is handled by Cloudflare.
- **Access** puts a real sign-in in front, e.g. a one-time code by email.
  Anyone who fails it never even reaches the server.

That gives you two independent locks in a row: the Cloudflare sign-in and the
BrewLog account.

If you use the AI connector, the paths it needs (`/mcp`, `/oauth/*` and
`/.well-known/*`) have to bypass Access, because the AI provider's servers
can't pass the Access sign-in. Those paths are protected by OAuth instead.

Setup in short:

1. In Cloudflare Zero Trust under *Networks → Tunnels*, create a tunnel and
   copy its token.
2. Add a *public hostname* with the address you want, target
   `http://brewlog:8000`.
3. Put the token in `.env` as `CLOUDFLARE_TUNNEL_TOKEN`, then run
   `docker compose -f docker-compose.yml -f docker-compose.tunnel.yml up -d`.
4. Under *Access → Applications*, create an application for that address with
   a policy that allows your own email address.
5. **Remove** any port forwarding from your router. An existing DDNS entry is
   no longer needed; the tunnel maintains its DNS record itself.

Also set `BREWLOG_TRUST_PROXY=1` on the server. Without it, all requests appear
to come from the tunnel container, and a single attacker's failed attempts
would lock everyone else out.

> **Important:** With `BREWLOG_TRUST_PROXY=1` the server trusts the
> `CF-Connecting-IP` and `X-Forwarded-*` headers. If it is also reachable
> directly (e.g. its port in your home network), add `BREWLOG_TRUSTED_PROXIES`:
> the tunnel's names, IPs or networks, comma-separated. The headers then only
> count for requests from there, and nobody can get a fresh failure count with
> a made-up header. If the tunnel runs in a different Docker network and comes
> in through the host port, use the gateway address of the BrewLog network
> (`docker inspect brewlog` → `Gateway`).

## If something goes wrong

Failed sign-ins show up in the container log:

```bash
docker logs brewlog | grep -i sign-in
```

If you suspect a device token has leaked: revoke it under Settings → Device
tokens and create a new one. It stops working immediately.

Forgotten password: the admin issues a one-time password under Settings →
Accounts. If the admin is locked out, use the container console:

```bash
docker exec -it brewlog python -m brewlog.admin reset-password
```

Without a name it resets the only admin; `users` lists the accounts,
`reset-password <name>` resets a specific one. The password is only shown in
the console, never in the log.

## The legacy API key

Older installations had a single `BREWLOG_API_KEY`. It still works as a device
token acting on behalf of the **first** account, so existing clients keep
working after an update. New installations don't set it. If it is set, the
server refuses to start with a weak value: placeholders, common words and
anything under 16 characters. If you don't need it anymore, remove it from
`.env`; the server starts fine without it.

Data from the time before accounts has no owner. It is assigned to the first
account that gets created. **Whoever sets up the instance gets the existing
data**, so the operator should create the first account themselves before
giving anyone else access.

## Deliberately left open

- **The session lives in a cookie**, not in `localStorage`, so JavaScript
  can't read it. Injected code could still *use* it while running on the same
  origin. The strict CSP makes that unlikely.
- **The database is not encrypted.** Anyone with access to the Docker volume
  can read everything.
- **No audit log** of who changed what. Only admin password resets are logged.

For a brewing journal that's acceptable. If you manage anything more sensitive
with it, these three points are where to add protection.
