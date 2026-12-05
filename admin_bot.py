"""Админ-бот лидербордов: команды для принудительного обновления и превью."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from env_loader import load_env
import update_leaderboards as lb

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("lb-admin-bot")
logger.info("LEADERBOARD BUILD: 2026-12-05-autocomplete")

BASE = Path(__file__).resolve().parent
load_env(BASE / "bot.env")

CONFIG = lb.load_config()
BOT_CONFIG = CONFIG.get("bot") or {}
TOKEN = os.environ.get(str(BOT_CONFIG.get("tokenEnv") or "LEADERBOARD_BOT_TOKEN")) or str(
    BOT_CONFIG.get("token") or ""
)
if not TOKEN:
    raise ValueError(
        "Не задан токен админ-бота. Укажи LEADERBOARD_BOT_TOKEN в bot.env "
        "или bot.token в config.json"
    )

ADMIN_IDS = {int(item) for item in BOT_CONFIG.get("adminUserIds", []) or []}
ADMIN_ROLE_IDS = {int(item) for item in BOT_CONFIG.get("adminRoleIds", []) or []}
AUTO_WATCH = bool(BOT_CONFIG.get("autoWatch", True))

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)
UPDATE_LOCK = asyncio.Lock()
watch_task: asyncio.Task | None = None


async def is_admin(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        raise app_commands.CheckFailure("Команда доступна только на сервере")

    user = interaction.user
    if ADMIN_IDS or ADMIN_ROLE_IDS:
        if user.id in ADMIN_IDS:
            return True
        if ADMIN_ROLE_IDS and isinstance(user, discord.Member):
            if any(role.id in ADMIN_ROLE_IDS for role in user.roles):
                return True
        raise app_commands.CheckFailure("Нет прав на эту команду")

    if isinstance(user, discord.Member) and user.guild_permissions.manage_guild:
        return True
    raise app_commands.CheckFailure("Нужны права «Управление сервером»")


async def watch_loop() -> None:
    poll = max(10, int(CONFIG.get("pollSeconds", 60)))
    settle = max(10, int(CONFIG.get("settleSeconds", 90)))

    last_signature = None
    pending_since = None

    logger.info("Автообновление включено: poll %s c, settle %s c", poll, settle)

    while True:
        try:
            signature = await asyncio.to_thread(lb.adm_signature, CONFIG)
        except Exception as exc:
            logger.error("Не удалось проверить ADM: %s", exc)
            await asyncio.sleep(poll)
            continue

        if last_signature is None:
            last_signature = signature
            pending_since = time.monotonic()
        elif signature != last_signature:
            logger.info("Новые/изменённые ADM — жду завершения записи")
            last_signature = signature
            pending_since = time.monotonic()

        if pending_since is not None and time.monotonic() - pending_since >= settle:
            try:
                async with UPDATE_LOCK:
                    await asyncio.to_thread(lb.run_once, CONFIG)
            except Exception:
                logger.exception("Ошибка автообновления лидербордов")
            pending_since = None

        await asyncio.sleep(poll)


@bot.event
async def on_ready() -> None:
    global watch_task

    logger.info("Админ-бот подключён как %s (id=%s)", bot.user, bot.user.id)
    if bot.user and bot.user.avatar:
        CONFIG["webhookAvatarUrl"] = bot.user.display_avatar.url
        logger.info("Аватар бота будет использоваться в вебхуках")
    try:
        synced = await bot.tree.sync()
        logger.info("Синхронизировано команд: %s", len(synced))
    except Exception:
        logger.exception("Не удалось синхронизировать команды")

    if AUTO_WATCH and (watch_task is None or watch_task.done()):
        watch_task = asyncio.create_task(watch_loop())


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: Exception) -> None:
    if isinstance(error, app_commands.CheckFailure):
        message = str(error) or "Нет прав"
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
        return

    logger.error("Ошибка команды: %s", error)
    text = f"Ошибка: {error}"
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="lb_update", description="Собрать ADM и отправить новые лидерборды в каналы")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_update(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        async with UPDATE_LOCK:
            await asyncio.to_thread(lb.run_once, CONFIG)
        await interaction.followup.send(
            "✅ Статистика собрана, data-файлы обновлены, лидерборды отправлены в каналы.",
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_update")
        await interaction.followup.send(f"❌ Не удалось обновить: {exc}", ephemeral=True)


@bot.tree.command(name="lb_render", description="Перерисовать лидерборды из data-файлов и отправить в каналы")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_render(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        async with UPDATE_LOCK:
            await asyncio.to_thread(lb.render_only, CONFIG)
        await interaction.followup.send(
            "✅ Лидерборды перерисованы из data-файлов и отправлены в каналы.",
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_render")
        await interaction.followup.send(f"❌ Не удалось отрисовать: {exc}", ephemeral=True)


class ResetConfirmView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.author_id = author_id

    async def _check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Эта кнопка не для тебя.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Да, очистить", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check(interaction):
            return

        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Очищаю статистику...", view=self)

        try:
            async with UPDATE_LOCK:
                result = await asyncio.to_thread(lb.reset_all, CONFIG)
            await interaction.edit_original_response(content=result, view=None)
        except Exception as exc:
            logger.exception("lb_reset")
            await interaction.edit_original_response(content=f"❌ Не удалось: {exc}", view=None)

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check(interaction):
            return
        await interaction.response.edit_message(content="Отменено.", view=None)


@bot.tree.command(name="lb_reset", description="Полностью очистить статистику и старые сообщения")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_reset(interaction: discord.Interaction) -> None:
    view = ResetConfirmView(interaction.user.id)
    await interaction.response.send_message(
        "⚠️ Полностью удалить статистику?\n\n"
        "Будут удалены:\n"
        "• все ADM-логи в profiles;\n"
        "• кэш статистики;\n"
        "• playtime.json / kills.json / distance.json;\n"
        "• старые картинки в каналах.\n\n"
        "После сброса перезапусти сервер, чтобы начался новый ADM.",
        view=view,
        ephemeral=True,
    )


async def player_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    players = await asyncio.to_thread(lb.list_players)
    query = current.casefold().strip()
    matches = [
        player
        for player in players
        if not query
        or query in player["name"].casefold()
        or query in player["id"].casefold()
    ]
    return [
        app_commands.Choice(
            name=f"{player['name']} · {player['id'][:14]}".strip()[:100],
            value=player["id"] or player["name"],
        )
        for player in matches[:25]
    ]


@bot.tree.command(name="lb_player_clear", description="Очистить статистику игрока и исключить его")
@app_commands.autocomplete(player=player_autocomplete)
@app_commands.describe(player="Ник или ADM ID", confirm="Подтвердить очистку")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_player_clear(
    interaction: discord.Interaction, player: str, confirm: bool = False
) -> None:
    if not confirm:
        await interaction.response.send_message(
            f"Очистить статистику **{player}** и больше не учитывать его?\n"
            "Повтори команду с `confirm:True`.",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    try:
        target = await asyncio.to_thread(lb.clear_player, CONFIG, player)
        await asyncio.to_thread(lb.run_once, CONFIG)
        await interaction.followup.send(
            f"✅ Статистика **{target['name']}** очищена и игрок исключён.",
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_player_clear")
        await interaction.followup.send(f"❌ {exc}", ephemeral=True)


@bot.tree.command(name="lb_player_exclude", description="Не учитывать статистику игрока")
@app_commands.autocomplete(player=player_autocomplete)
@app_commands.describe(player="Ник или ADM ID")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_player_exclude(interaction: discord.Interaction, player: str) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        target = await asyncio.to_thread(lb.exclude_player, player)
        await asyncio.to_thread(lb.run_once, CONFIG)
        await interaction.followup.send(
            f"✅ **{target['name']}** исключён из статистики.",
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_player_exclude")
        await interaction.followup.send(f"❌ {exc}", ephemeral=True)


@bot.tree.command(name="lb_player_include", description="Снова учитывать статистику игрока")
@app_commands.autocomplete(player=player_autocomplete)
@app_commands.describe(player="Ник или ADM ID")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_player_include(interaction: discord.Interaction, player: str) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        target = await asyncio.to_thread(lb.include_player, player)
        await asyncio.to_thread(lb.run_once, CONFIG)
        await interaction.followup.send(
            f"✅ **{target['name']}** снова учитывается. "
            "Старая история может вернуться из ADM-логов.",
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_player_include")
        await interaction.followup.send(f"❌ {exc}", ephemeral=True)


@bot.tree.command(name="lb_preview", description="Показать новые лидерборды только администрации")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_preview(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        async with UPDATE_LOCK:
            stats = await asyncio.to_thread(lb.stats_from_remote, CONFIG)
            out_dir = await asyncio.to_thread(lb.render_all, CONFIG, stats)

        files = [
            discord.File(out_dir / lb.IMAGE_FILES[metric], filename=lb.IMAGE_FILES[metric])
            for metric in lb.METRICS
        ]
        await interaction.followup.send(
            content="📊 Превью лидербордов (в каналы не отправлено):",
            files=files,
            ephemeral=True,
        )
    except Exception as exc:
        logger.exception("lb_preview")
        await interaction.followup.send(f"❌ Не удалось сделать превью: {exc}", ephemeral=True)


@bot.tree.command(name="lb_status", description="Показать последнюю собранную статистику")
@app_commands.guild_only()
@app_commands.check(is_admin)
async def lb_status(interaction: discord.Interaction) -> None:
    stats_path = BASE / "stats.json"
    if not stats_path.is_file():
        await interaction.response.send_message("Статистика ещё не собиралась.", ephemeral=True)
        return

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    embed = discord.Embed(title="VANILLA LEGACY • лидерборды", color=discord.Color.green())
    embed.add_field(name="Обновлено", value=str(stats.get("updated") or "—"), inline=False)
    embed.add_field(name="Время", value=str(len(stats.get("playtime", []))), inline=True)
    embed.add_field(name="Убийства", value=str(len(stats.get("kills", []))), inline=True)
    embed.add_field(name="Дистанция", value=str(len(stats.get("distance", []))), inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


def main() -> None:
    bot.run(TOKEN)


if __name__ == "__main__":
    main()
