# Discord Forex News Bot

Bot sleduje forex news feed a pri novej polozke ju posle do Discord kanala.

Default je RSS rezim (`SOURCE_MODE=rss`) s feedom `https://www.forexlive.com/feed/`.
Alternativne mozes skusit povodny html scraping (`SOURCE_MODE=ff_html`), ale na niektorych VPS byva blokovany Cloudflare.

## Instalacia

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Discord nastavenie

- vytvor aplikaciu + bot v Discord Developer Portal
- pozvi bota na server (scope `bot`)
- prava minimalne: `View Channel`, `Send Messages`, `Embed Links`

## Spustenie

```powershell
$env:DISCORD_BOT_TOKEN="tvoj_token"
$env:DISCORD_CHANNEL_ID="123456789012345678"
python bot.py
```

## Env premenne

- `SOURCE_MODE` - `rss` (default) alebo `ff_html`
- `RSS_FEED_URL` - default `https://www.forexlive.com/feed/`
- `PROXY_URL` - volitelne, napriklad `http://user:pass@host:port`
- `HTTP_PROXY` - volitelne, ak chces oddelene od `HTTPS_PROXY`
- `HTTPS_PROXY` - volitelne, ak chces oddelene od `HTTP_PROXY`
- `POLL_INTERVAL_SECONDS` - default `30`, minimum `10`
- `FETCH_LIMIT` - default `8`
- `STATE_FILE` - default `ff_news_state.json`
- `ANNOUNCE_ON_START` - `true/false`, default `false`
- `TEXT_COMMANDS_ENABLED` - `true/false`, default `false`
- `LOG_LEVEL` - default `INFO`

## Ovladanie (slash)

- `/ping`
- `/status`
- `/pause` (Manage Server)
- `/resume` (Manage Server)
- `/setinterval seconds:<cislo>` (Manage Server)

## Ovladanie (textove, volitelne)

Funguju iba ked `TEXT_COMMANDS_ENABLED=true`:
- `!ping`
- `!status`
- `!pause`
- `!resume`
- `!setinterval <sekundy>`
