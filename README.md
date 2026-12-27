<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="web/icons/favicon-dark.svg">
    <img src="web/icons/favicon.svg" alt="BrewLog logo" width="120">
  </picture>
</p>

<h1 align="center">BrewLog</h1>

> [!WARNING]
> **This is a vibecoded project.** All of the code was written by an AI
> (Claude). I contributed the ideas, direction and feedback, not a single
> line of code. It is tested
> and in daily use, but it has not been reviewed line by line by an
> experienced developer. Use at your own risk, and do not expose it to the
> internet without a protection layer in front of it. See
> [docs/SECURITY.md](docs/SECURITY.md).

> [!NOTE]
> **Tea support is a work in progress.** Coffee is the main focus and fully
> usable. The tea parts (tea inventory, tea brewers such as gaiwan or kyusu)
> are only partly done: many screens, fields and suggestions are still
> designed for coffee.

A self-hosted coffee and tea journal. BrewLog records your brews, keeps track
of beans and tea, recipes and equipment, and guides you through dial-in
sessions with concrete suggestions. It runs in the browser on desktop and
phone, and the interface is available in German and English.

## Screenshots

*All screenshots show made-up demo data.*

![Home screen with bean of the day, dial-in progress and recent brews](docs/screenshots/home.png)

| Logging a brew with a recipe | Dial-in suggestion |
| --- | --- |
| ![Brew form with the V60 recipe expanded and the current pour highlighted](docs/screenshots/brew.png) | ![Dial-in session reporting the shot as dialed in](docs/screenshots/dialin.png) |

![Statistics by equipment and beans](docs/screenshots/stats.png)

<p>
  <img src="docs/screenshots/home-mobile.png" alt="Home screen on a phone" width="280">
  &nbsp;
  <img src="docs/screenshots/welcome-mobile.png" alt="Welcome screen on first run" width="280">
</p>

## Features

- **Brews**: dose, yield, ratio, time, temperature, grind setting, pressure,
  TDS, rating and taste axes, and what it became in the glass (straight,
  cortado, flat white, latte, ... plus milk amount). Built-in timer; the
  selected recipe can be expanded while brewing, with the current step
  highlighted.
- **Beans and tea**: inventory with roaster, origin, process, roast level and
  roast date. Stock is deducted automatically when you log a brew. Tea is
  work in progress, see the note above.
- **Dial-in**: sessions per bean and brewer. From your last brew, BrewLog
  suggests a concrete adjustment: grind finer or coarser, time, dose, yield.
  Sessions can be closed once you're dialed in. With the optional **AI
  assistant** switched on, an AI connected through the connector can see the
  whole session and leave its tip for the next round right in the app.
- **Bean of the day** on the home screen: the bean to use now, with your best
  brew of it to repeat in one tap. A switch for what you're in the mood for
  (straight, with milk, surprise me) picks the bean and brew that fit.
- **Recipes** with optional timed steps, **statistics**.
- **Tea and gongfu sessions**: with a gaiwan or small teapot one brew is the
  whole session. A timer counts each infusion and suggests the next one (from
  your last session with that tea, otherwise from starting values per tea
  type); notes and thumbs per infusion; leaf amount from the vessel volume.
- **Recipe catalog**: each recipe is an idea, tried, proven or discarded, with
  a source and what it suits (process, roast level, pressure profiling). The
  bean of the day offers an untried recipe as "new" when it suits the bean and
  your gear. An AI with "read + recipe ideas" access can drop ideas into the
  catalog through the connector, without being able to change anything else.
- **Equipment with a gear profile**: optionally model, available temperature
  settings, pressure profiling and notes per machine, plus your grinder and
  its scale. Suggestions, and any connected AI, stick to what your gear can
  actually do.
- **First run**: welcome screens with setup (coffee, tea or both; starter
  brewers and recipes), a short guided tour, and "What's new" after updates.
- **Accounts**: multiple users with separate journals, passkeys, and device
  tokens (optionally read-only) for Home Assistant and similar tools.
- **AI connector**: an MCP server with OAuth at `/mcp`, so an AI assistant
  such as Claude can read your journal and, if allowed, log brews.
- **Backup**: export and import as JSON.

## Installation

You need Docker. There are two ways; both end up the same.

### Quick start

A ready-made image (amd64 and arm64, e.g. Raspberry Pi) is published with
every change:

```bash
docker run -d --name brewlog --restart unless-stopped \
  -p 8080:8000 -v brewlog-data:/data ghcr.io/alyama123/brewlog:latest
```

To update later:

```bash
docker pull ghcr.io/alyama123/brewlog:latest
docker rm -f brewlog
```

Then start it again with the same `docker run`. Your data stays in the
`brewlog-data` volume.

If you'd rather build the image yourself, Docker can do that straight from
this repository, no clone needed:

```bash
docker build -t brewlog:latest https://github.com/Alyama123/brewlog.git#main
```

### With Docker Compose

```bash
git clone https://github.com/Alyama123/brewlog.git && cd brewlog
cp .env.example .env          # optional: change the port
docker compose up -d
```

To update: `git pull && docker compose up -d --build`.

### First start

Open `http://<server-ip>:8080` (or the port from your `.env`). On first visit
you create the admin account. The admin adds further accounts under
Settings → Accounts; there is deliberately no open sign-up.

Data is stored as a SQLite file in the `brewlog-data` volume.

### Portainer

Paste `docker-compose.portainer.yml` into Portainer's web editor
(Stacks → Add stack). It uses the ready-made image, so there is nothing to
build.

### Access from outside your network

Use a Cloudflare Tunnel with Cloudflare Access in front of it, see
`docker-compose.tunnel.yml` and [docs/SECURITY.md](docs/SECURITY.md). The
server itself only speaks plain HTTP.

## Configuration

Everything is configured through environment variables, all optional:

| Variable | Purpose |
| --- | --- |
| `BREWLOG_DB` | Database path, `/data/brewlog.db` inside the container |
| `BREWLOG_PORT` | Host port in `docker-compose.yml`, default 8000 |
| `BREWLOG_TRUST_PROXY` | `1` behind a tunnel or reverse proxy: honor forwarded client IP and HTTPS headers |
| `BREWLOG_TRUSTED_PROXIES` | Only trust those headers from these proxies (names, IPs, networks); recommended if the server is also reachable directly |
| `BREWLOG_PUBLIC_URL` | Fixed public URL, e.g. for the AI connector |
| `BREWLOG_RP_ID` | Passkey domain, if it differs from the request host |
| `BREWLOG_TZ` | Time zone for the AI connector, default `Europe/Berlin` |
| `BREWLOG_API_KEY` | Legacy installations only; don't set it on new ones |

## Forgot your password?

The admin can issue a one-time password under Settings → Accounts. If the
admin is locked out:

```bash
docker exec -it brewlog python -m brewlog.admin reset-password
```

## Development

Without Docker, using Python 3.12:

```bash
pip install -r requirements.txt
BREWLOG_DB=./dev.db uvicorn brewlog.main:app --reload
```

Tests are plain scripts, no test framework:

```bash
for t in tests/test_*.py; do [ "$t" = tests/test_endpoints.py ] || python3 "$t"; done
```

`tests/test_endpoints.py` needs a running server with an empty database and
takes its URL as an argument:

```bash
python3 tests/test_endpoints.py http://localhost:8000
```

Code comments and `docs/SYNC.md` are written in German.

## License

MIT, see [LICENSE](LICENSE).
