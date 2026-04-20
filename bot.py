import asyncio
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin

import cloudscraper
import discord
import requests
from bs4 import BeautifulSoup
from discord import app_commands

BASE_URL = "https://www.forexfactory.com"
NEWS_URL = os.getenv("FOREXFACTORY_NEWS_URL", f"{BASE_URL}/news")
SOURCE_MODE = os.getenv("SOURCE_MODE", "rss").strip().lower()  # rss | ff_html
RSS_FEED_URL = os.getenv("RSS_FEED_URL", "https://www.forexlive.com/feed/")
PROXY_URL = os.getenv("PROXY_URL", "").strip()
HTTP_PROXY = os.getenv("HTTP_PROXY", "").strip() or PROXY_URL
HTTPS_PROXY = os.getenv("HTTPS_PROXY", "").strip() or PROXY_URL
STATE_FILE = Path(os.getenv("STATE_FILE", "ff_news_state.json"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))
FETCH_LIMIT = int(os.getenv("FETCH_LIMIT", "8"))
ANNOUNCE_ON_START = os.getenv("ANNOUNCE_ON_START", "false").strip().lower() in {"1", "true", "yes", "on"}
TEXT_COMMANDS_ENABLED = os.getenv("TEXT_COMMANDS_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
LOGGER = logging.getLogger("forexfactory-news-bot")


@dataclass
class NewsItem:
    key: str
    title: str
    url: str
    source: str
    age: str
    preview: str


class ForexFactoryClient:
    def __init__(self) -> None:
        self.scraper = self._create_scraper(platform="linux")
        self.session = requests.Session()
        if HTTP_PROXY or HTTPS_PROXY:
            self.session.proxies.update(
                {
                    "http": HTTP_PROXY or HTTPS_PROXY,
                    "https": HTTPS_PROXY or HTTP_PROXY,
                }
            )

    def fetch_latest(self, limit: int = FETCH_LIMIT) -> list[NewsItem]:
        response = self._get_news_response()
        soup = BeautifulSoup(response.text, "lxml")

        component = self._find_latest_stories_component(soup)
        if component is None:
            raise RuntimeError("Cannot find 'News / Latest Stories' section on Forex Factory page.")

        items: list[NewsItem] = []
        for block in component.select(".news-block__item--headline"):
            title_anchor = block.select_one(".news-block__title a[href^='/news/']")
            if title_anchor is None:
                continue

            href = str(title_anchor.get("href", "")).strip()
            news_id = self._extract_news_id(href)
            if news_id is None:
                continue

            source_anchor = block.select_one(".news-block__details a.darklink[href*='/hit']")
            age_span = block.select_one(".news-block__details .nowrap")
            preview_div = block.select_one(".news-block__preview")

            items.append(
                NewsItem(
                    key=f"ff:{news_id}",
                    title=title_anchor.get_text(" ", strip=True),
                    url=urljoin(BASE_URL, href),
                    source=(source_anchor.get_text(" ", strip=True) if source_anchor else "From unknown source"),
                    age=(age_span.get_text(" ", strip=True) if age_span else "Unknown time"),
                    preview=(preview_div.get_text(" ", strip=True) if preview_div else ""),
                )
            )

            if len(items) >= limit:
                break

        return items

    def _get_news_response(self):
        errors: list[str] = []
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        }

        # Try plain requests first (works better than cloudscraper on some VPS IPs).
        for attempt in range(1, 4):
            try:
                response = self.session.get(
                    NEWS_URL,
                    timeout=30,
                    headers=headers,
                )
                if response.status_code == 200:
                    return response
                errors.append(f"requests#{attempt}:{response.status_code}")
            except Exception as exc:
                errors.append(f"requests#{attempt}:{exc}")

        # Fallback: try cloudscraper with multiple fingerprints.
        candidates = ("linux", "windows", "darwin")
        for platform in candidates:
            try:
                self.scraper = self._create_scraper(platform=platform)
                response = self.scraper.get(
                    NEWS_URL,
                    timeout=30,
                    headers=headers,
                )
                if response.status_code == 200:
                    return response
                errors.append(f"{platform}:{response.status_code}")
            except Exception as exc:
                errors.append(f"{platform}:{exc}")

        raise RuntimeError(f"Failed to fetch ForexFactory news. Attempts: {', '.join(errors)}")

    @staticmethod
    def _create_scraper(platform: str):
        scraper = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": platform, "mobile": False}
        )
        if HTTP_PROXY or HTTPS_PROXY:
            scraper.proxies.update(
                {
                    "http": HTTP_PROXY or HTTPS_PROXY,
                    "https": HTTPS_PROXY or HTTP_PROXY,
                }
            )
        return scraper

    @staticmethod
    def _extract_news_id(href: str) -> Optional[int]:
        match = re.search(r"/news/(\d+)-", href)
        return int(match.group(1)) if match else None

    @staticmethod
    def _find_latest_stories_component(soup: BeautifulSoup):
        for component in soup.select("news-block-component"):
            heading = component.select_one(".head h2")
            heading_text = heading.get_text(" ", strip=True).lower() if heading else ""
            if heading_text.startswith("news / latest stories"):
                return component
        return None


class RssFeedClient:
    def __init__(self, feed_url: str) -> None:
        self.feed_url = feed_url

    def fetch_latest(self, limit: int = FETCH_LIMIT) -> list[NewsItem]:
        proxies = None
        if HTTP_PROXY or HTTPS_PROXY:
            proxies = {
                "http": HTTP_PROXY or HTTPS_PROXY,
                "https": HTTPS_PROXY or HTTP_PROXY,
            }

        response = requests.get(
            self.feed_url,
            timeout=30,
            proxies=proxies,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                )
            },
        )
        response.raise_for_status()

        root = ET.fromstring(response.content)
        channel = root.find("channel")
        if channel is None:
            raise RuntimeError("RSS feed has no <channel> node.")

        source_title = (channel.findtext("title") or "RSS Feed").strip()
        items: list[NewsItem] = []

        for node in channel.findall("item"):
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            guid = (node.findtext("guid") or "").strip()
            pub_date = (node.findtext("pubDate") or "").strip()
            description_raw = (node.findtext("description") or "").strip()
            description = BeautifulSoup(description_raw, "lxml").get_text(" ", strip=True)

            key = guid or link or title
            if not title or not key:
                continue

            items.append(
                NewsItem(
                    key=f"rss:{key}",
                    title=title,
                    url=link or self.feed_url,
                    source=f"From {source_title}",
                    age=pub_date or "Unknown time",
                    preview=description,
                )
            )
            if len(items) >= limit:
                break

        return items


class NewsDiscordBot(discord.Client):
    def __init__(self, channel_id: int) -> None:
        intents = discord.Intents.default()
        intents.message_content = TEXT_COMMANDS_ENABLED
        super().__init__(intents=intents)

        self.tree = app_commands.CommandTree(self)
        self.channel_id = channel_id
        self.source_mode = SOURCE_MODE
        if self.source_mode == "ff_html":
            self.client = ForexFactoryClient()
        elif self.source_mode == "rss":
            self.client = RssFeedClient(RSS_FEED_URL)
        else:
            raise RuntimeError("SOURCE_MODE must be 'rss' or 'ff_html'.")

        state = self._load_state()
        self.last_seen_key: str = str(state.get("last_seen_key", "")).strip()
        self.last_seen_url: str = str(state.get("last_seen_url", "")).strip()
        self.last_seen_title: str = str(state.get("last_seen_title", "")).strip()
        self.poll_interval_seconds: int = int(state.get("poll_interval_seconds", POLL_INTERVAL_SECONDS))
        self.paused: bool = bool(state.get("paused", False))

        self.poll_task: Optional[asyncio.Task] = None
        self.commands_synced = False
        self.commands_sync_task: Optional[asyncio.Task] = None

        self._register_slash_commands()

    async def on_ready(self) -> None:
        LOGGER.info("Logged in as %s (ID: %s)", self.user, self.user.id if self.user else "unknown")
        LOGGER.info("Source mode: %s", self.source_mode)
        LOGGER.info("Proxy enabled: %s", bool(HTTP_PROXY or HTTPS_PROXY))
        if self.source_mode == "rss":
            LOGGER.info("Monitoring RSS URL: %s", RSS_FEED_URL)
        else:
            LOGGER.info("Monitoring URL: %s", NEWS_URL)
        LOGGER.info(
            "Poll interval: %ss | Paused: %s | Text commands enabled: %s | State file: %s",
            self.poll_interval_seconds,
            self.paused,
            TEXT_COMMANDS_ENABLED,
            STATE_FILE,
        )

        if not self.commands_synced and self.commands_sync_task is None:
            self.commands_sync_task = asyncio.create_task(self._sync_commands_once())

        if self.poll_task is None:
            self.poll_task = asyncio.create_task(self._poll_loop())

    async def close(self) -> None:
        if self.poll_task and not self.poll_task.done():
            self.poll_task.cancel()
        await super().close()

    def _load_state(self) -> dict[str, Any]:
        defaults = {
            "last_seen_key": "",
            "last_seen_url": "",
            "last_seen_title": "",
            "poll_interval_seconds": POLL_INTERVAL_SECONDS,
            "paused": False,
        }
        if not STATE_FILE.exists():
            return defaults

        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "last_seen_key": str(data.get("last_seen_key", "")).strip(),
                    "last_seen_url": str(data.get("last_seen_url", "")).strip(),
                    "last_seen_title": str(data.get("last_seen_title", "")).strip(),
                    "poll_interval_seconds": max(int(data.get("poll_interval_seconds", POLL_INTERVAL_SECONDS)), 10),
                    "paused": bool(data.get("paused", False)),
                }
        except Exception as exc:
            LOGGER.warning("Failed to load state file (%s), using defaults", exc)
        return defaults

    def _save_state(self) -> None:
        payload = {
            "last_seen_key": self.last_seen_key,
            "last_seen_url": self.last_seen_url,
            "last_seen_title": self.last_seen_title,
            "poll_interval_seconds": self.poll_interval_seconds,
            "paused": self.paused,
        }
        STATE_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    async def on_message(self, message: discord.Message) -> None:
        if not TEXT_COMMANDS_ENABLED:
            return
        if message.author.bot:
            return

        content = message.content.strip()
        if not content.startswith("!"):
            return

        parts = content.split()
        command = parts[0].lower()
        args = parts[1:]

        if command == "!ping":
            await message.reply("pong")
            return

        if command == "!status":
            await message.reply(self._status_line())
            return

        if command in {"!pause", "!resume", "!setinterval"} and not self._can_control(message):
            await message.reply("Na tieto prikazy potrebujes opravnenie `Manage Server`.")
            return

        if command == "!pause":
            if self.paused:
                await message.reply("Monitoring je uz pozastaveny.")
                return
            self.paused = True
            self._save_state()
            await message.reply("Monitoring pozastaveny.")
            return

        if command == "!resume":
            if not self.paused:
                await message.reply("Monitoring uz bezi.")
                return
            self.paused = False
            self._save_state()
            await message.reply("Monitoring obnoveny.")
            return

        if command == "!setinterval":
            if len(args) != 1:
                await message.reply("Pouzitie: `!setinterval 10|15|30|60|120`")
                return
            try:
                value = int(args[0])
            except ValueError:
                await message.reply("Interval musi byt cele cislo v sekundach.")
                return
            if value < 10:
                await message.reply("Minimalny interval je 10 sekund.")
                return
            self.poll_interval_seconds = value
            self._save_state()
            await message.reply(f"Interval nastaveny na {self.poll_interval_seconds}s.")

    def _register_slash_commands(self) -> None:
        @self.tree.command(name="ping", description="Simple connectivity test.")
        async def ping(interaction: discord.Interaction) -> None:
            await interaction.response.send_message("pong", ephemeral=True)

        @self.tree.command(name="status", description="Show monitoring status.")
        async def status(interaction: discord.Interaction) -> None:
            await interaction.response.send_message(self._status_line(), ephemeral=True)

        @self.tree.command(name="pause", description="Pause monitoring.")
        async def pause(interaction: discord.Interaction) -> None:
            if not self._can_control_interaction(interaction):
                await interaction.response.send_message(
                    "Na tento prikaz potrebujes opravnenie `Manage Server`.",
                    ephemeral=True,
                )
                return
            if self.paused:
                await interaction.response.send_message("Monitoring je uz pozastaveny.", ephemeral=True)
                return
            self.paused = True
            self._save_state()
            await interaction.response.send_message("Monitoring pozastaveny.", ephemeral=True)

        @self.tree.command(name="resume", description="Resume monitoring.")
        async def resume(interaction: discord.Interaction) -> None:
            if not self._can_control_interaction(interaction):
                await interaction.response.send_message(
                    "Na tento prikaz potrebujes opravnenie `Manage Server`.",
                    ephemeral=True,
                )
                return
            if not self.paused:
                await interaction.response.send_message("Monitoring uz bezi.", ephemeral=True)
                return
            self.paused = False
            self._save_state()
            await interaction.response.send_message("Monitoring obnoveny.", ephemeral=True)

        @self.tree.command(name="setinterval", description="Set polling interval in seconds (min 10).")
        @app_commands.describe(seconds="Polling interval in seconds, minimum 10.")
        async def setinterval(interaction: discord.Interaction, seconds: int) -> None:
            if not self._can_control_interaction(interaction):
                await interaction.response.send_message(
                    "Na tento prikaz potrebujes opravnenie `Manage Server`.",
                    ephemeral=True,
                )
                return
            if seconds < 10:
                await interaction.response.send_message("Minimalny interval je 10 sekund.", ephemeral=True)
                return
            self.poll_interval_seconds = seconds
            self._save_state()
            await interaction.response.send_message(
                f"Interval nastaveny na {self.poll_interval_seconds}s.",
                ephemeral=True,
            )

    def _status_line(self) -> str:
        last_url = self.last_seen_url or "none"
        last_title = (self.last_seen_title[:60] + "...") if len(self.last_seen_title) > 63 else (self.last_seen_title or "none")
        return (
            f"running={not self.paused} | mode={self.source_mode} | "
            f"poll_interval={self.poll_interval_seconds}s | last_title={last_title} | "
            f"last_url={last_url} | "
            f"channel_id={self.channel_id}"
        )

    async def _sync_commands_once(self) -> None:
        try:
            await asyncio.wait_for(self.tree.sync(), timeout=30)
            self.commands_synced = True
            LOGGER.info("Slash commands synced")
        except Exception as exc:
            LOGGER.warning("Slash command sync skipped/failed: %s", exc)
        finally:
            self.commands_sync_task = None

    @staticmethod
    def _can_control(message: discord.Message) -> bool:
        if message.guild is None:
            return True
        perms = message.author.guild_permissions
        return bool(perms and perms.manage_guild)

    @staticmethod
    def _can_control_interaction(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            return True
        user = interaction.user
        perms = getattr(user, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    async def _poll_loop(self) -> None:
        await self.wait_until_ready()

        channel = self.get_channel(self.channel_id)
        if channel is None:
            channel = await self.fetch_channel(self.channel_id)

        if not isinstance(channel, discord.abc.Messageable):
            raise RuntimeError(f"Channel {self.channel_id} is not messageable.")

        while not self.is_closed():
            try:
                if self.paused:
                    LOGGER.debug("Polling skipped because monitoring is paused.")
                else:
                    latest_items = await asyncio.to_thread(self.client.fetch_latest, FETCH_LIMIT)
                    if not latest_items:
                        LOGGER.warning("No items parsed from source.")
                    else:
                        await self._handle_items(channel, latest_items)
            except Exception:
                LOGGER.exception("Polling cycle failed")

            await asyncio.sleep(self.poll_interval_seconds)

    async def _handle_items(self, channel: discord.abc.Messageable, latest_items: list[NewsItem]) -> None:
        current_top_key = latest_items[0].key
        current_top_url = latest_items[0].url
        current_top_title = latest_items[0].title

        # Migration/backfill path: older state may have key only.
        if self.last_seen_key and (not self.last_seen_url or not self.last_seen_title):
            matched = next((it for it in latest_items if it.key == self.last_seen_key), None)
            if matched:
                self.last_seen_url = matched.url
                self.last_seen_title = matched.title
            else:
                self.last_seen_url = current_top_url
                self.last_seen_title = current_top_title
            self._save_state()

        if not self.last_seen_key:
            self.last_seen_key = current_top_key
            self.last_seen_url = current_top_url
            self.last_seen_title = current_top_title
            self._save_state()
            LOGGER.info("Initialized baseline with key %s", self.last_seen_key)

            if ANNOUNCE_ON_START:
                await channel.send(
                    f"Monitor started. Baseline set to: **{latest_items[0].title}**\n{latest_items[0].url}"
                )
            return

        new_items: list[NewsItem] = []
        for item in latest_items:
            if item.key == self.last_seen_key:
                break
            new_items.append(item)

        if not new_items:
            return

        for item in reversed(new_items):
            embed = self._build_embed(item)
            await channel.send(embed=embed)
            LOGGER.info("Posted news key %s | %s", item.key, item.title)

        self.last_seen_key = current_top_key
        self.last_seen_url = current_top_url
        self.last_seen_title = current_top_title
        self._save_state()

    @staticmethod
    def _build_embed(item: NewsItem) -> discord.Embed:
        embed = discord.Embed(
            title=item.title[:256],
            url=item.url,
            color=discord.Color.orange(),
        )
        if item.preview:
            embed.description = item.preview[:400]
        embed.add_field(name="Source", value=item.source[:1024], inline=True)
        embed.add_field(name="Published", value=item.age[:1024], inline=True)
        embed.set_footer(text=f"Item key: {item.key[:120]}")
        return embed


def main() -> None:
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise RuntimeError("Missing DISCORD_BOT_TOKEN environment variable.")

    channel_id_raw = os.getenv("DISCORD_CHANNEL_ID")
    if not channel_id_raw:
        raise RuntimeError("Missing DISCORD_CHANNEL_ID environment variable.")

    try:
        channel_id = int(channel_id_raw)
    except ValueError as exc:
        raise RuntimeError("DISCORD_CHANNEL_ID must be a numeric Discord channel ID.") from exc

    if POLL_INTERVAL_SECONDS < 10:
        raise RuntimeError("POLL_INTERVAL_SECONDS must be at least 10 seconds.")

    bot = NewsDiscordBot(channel_id=channel_id)
    bot.run(token)


if __name__ == "__main__":
    main()
