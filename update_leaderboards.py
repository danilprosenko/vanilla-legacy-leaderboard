"""Собирает ADM, обновляет data-файлы на сервере, рендерит и постит лидерборды."""

from __future__ import annotations

import argparse
import io
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import paramiko

from collect_stats_adm import PARSER_VERSION, collect_stats, upload_cache
from env_loader import load_env
from render_leaderboards import make_background, render_metric

BASE = Path(__file__).resolve().parent
load_env(BASE / "bot.env")
MSK = timezone(timedelta(hours=3))

METRICS = ("playtime", "kills", "distance")
VALUE_KEYS = {"playtime": "seconds", "kills": "kills", "distance": "meters"}
DATA_FILES = {
    "playtime": "playtime.json",
    "kills": "kills.json",
    "distance": "distance.json",
}
IMAGE_FILES = {
    "playtime": "leaderboard_playtime.png",
    "kills": "leaderboard_kills.png",
    "distance": "leaderboard_distance.png",
}
LABELS = {
    "playtime": "время на сервере",
    "kills": "убийства",
    "distance": "дальность убийства",
}


def load_config() -> dict:
    path = BASE / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))

    sftp = config.get("sftp") or {}
    if not sftp.get("host") or not sftp.get("username"):
        bot_config = BASE.parent / "bot ds" / "OnlineBot_Config.json"
        if bot_config.is_file():
            bot_data = json.loads(bot_config.read_text(encoding="utf-8"))
            config["sftp"] = bot_data["instances"][0]["server"].get("statusFile") or {}

    return config


def _connect(sftp_cfg: dict):
    host = str(sftp_cfg.get("host", ""))
    port = int(sftp_cfg.get("port", 2022))
    username = str(sftp_cfg.get("username", ""))
    password = str(sftp_cfg.get("password", "") or "")
    if not password:
        env_name = str(sftp_cfg.get("passwordEnv", "") or "")
        if env_name:
            password = os.environ.get(env_name, "")
    if not host or not username or not password:
        raise RuntimeError("SFTP: не заданы host/username/password")

    transport = paramiko.Transport((host, port))
    transport.banner_timeout = float(sftp_cfg.get("timeoutSeconds", 8))
    transport.connect(username=username, password=password)
    return transport, paramiko.SFTPClient.from_transport(transport)


def adm_signature(config: dict) -> tuple:
    sftp_cfg = config.get("sftp") or {}
    adm_dir = str(config.get("admDir", "profiles")).rstrip("/")
    transport, sftp = _connect(sftp_cfg)
    try:
        items = []
        for attr in sftp.listdir_attr(adm_dir):
            if attr.filename.upper().endswith(".ADM"):
                items.append((attr.filename, attr.st_size or 0, round(float(attr.st_mtime or 0), 2)))
        return tuple(sorted(items))
    finally:
        sftp.close()
        transport.close()


def _ensure_dir(sftp: paramiko.SFTPClient, path: str) -> None:
    try:
        sftp.stat(path)
    except IOError:
        sftp.mkdir(path)


def upload_data(config: dict, payloads: dict) -> None:
    sftp_cfg = config.get("sftp") or {}
    data_dir = str(config.get("dataDir", "profiles/VANILLA_LEGACY")).rstrip("/")

    transport, sftp = _connect(sftp_cfg)
    try:
        _ensure_dir(sftp, data_dir)
        for metric, filename in DATA_FILES.items():
            body = json.dumps(payloads[metric], ensure_ascii=False, indent=2).encode("utf-8")
            target = f"{data_dir}/{filename}"
            temp = target + ".tmp"
            sftp.putfo(io.BytesIO(body), temp)
            try:
                sftp.posix_rename(temp, target)
            except Exception:
                try:
                    sftp.remove(target)
                except IOError:
                    pass
                sftp.rename(temp, target)
            print(f"Загружен {target}")
    finally:
        sftp.close()
        transport.close()


def download_data(config: dict) -> dict:
    sftp_cfg = config.get("sftp") or {}
    data_dir = str(config.get("dataDir", "profiles/VANILLA_LEGACY")).rstrip("/")

    transport, sftp = _connect(sftp_cfg)
    result: dict = {}
    try:
        for metric, filename in DATA_FILES.items():
            try:
                with sftp.open(f"{data_dir}/{filename}", "r") as handle:
                    raw = handle.read()
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", errors="replace")
                result[metric] = json.loads(raw)
            except (IOError, ValueError):
                continue
    finally:
        sftp.close()
        transport.close()
    return result


def _load_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_exclude() -> dict:
    data = _load_json(BASE / "exclude.json", {"names": [], "ids": []})
    return {
        "names": [str(item) for item in data.get("names", [])],
        "ids": [str(item) for item in data.get("ids", [])],
    }


def stats_to_payload(stats: dict, metric: str) -> dict:
    key = VALUE_KEYS[metric]
    players = []
    for item in stats.get(metric, []):
        players.append(
            {
                "id": str(item.get("id", "")),
                "name": str(item.get("name", "")),
                key: item.get(key, 0),
            }
        )
    return {
        "season": str(stats.get("season") or "1"),
        "updated": str(stats.get("updated") or datetime.now(MSK).isoformat()),
        "players": players,
    }


def payloads_to_stats(payloads: dict, season: str, updated: str) -> dict:
    stats = {"season": season, "updated": updated, "playtime": [], "kills": [], "distance": []}
    for metric in METRICS:
        payload = payloads.get(metric) or {}
        key = VALUE_KEYS[metric]
        for item in payload.get("players", []) or []:
            stats[metric].append(
                {
                    "id": str(item.get("id", "")),
                    "name": str(item.get("name", "")),
                    key: item.get(key, 0),
                }
            )
        if payload.get("updated"):
            stats["updated"] = str(payload["updated"])
        if payload.get("season"):
            stats["season"] = str(payload["season"])
    return stats


def filter_stats(stats: dict, exclude: dict) -> dict:
    excluded_names = {str(item) for item in exclude.get("names", [])}
    excluded_ids = {str(item) for item in exclude.get("ids", [])}

    result = dict(stats)
    for metric in METRICS:
        result[metric] = [
            item
            for item in stats.get(metric, [])
            if str(item.get("name", "")) not in excluded_names
            and str(item.get("id", "")) not in excluded_ids
        ]
    return result


def list_players() -> list[dict]:
    """Все известные игроки из кэша и последней статистики."""
    found: dict[str, dict] = {}
    cache = _load_json(BASE / "adm_cache.json", {})
    for entry in cache.values():
        if not isinstance(entry, dict):
            continue
        for player_id, player_name in (entry.get("names") or {}).items():
            key = str(player_id) or str(player_name)
            found[key] = {"id": str(player_id), "name": str(player_name)}
    stats_path = BASE / "stats.json"
    if stats_path.is_file():
        stats = _load_json(stats_path, {})
        for metric in METRICS:
            for item in stats.get(metric, []) or []:
                player_id = str(item.get("id") or "")
                player_name = str(item.get("name") or "")
                key = player_id or player_name
                if key:
                    found[key] = {"id": player_id, "name": player_name}
    return sorted(found.values(), key=lambda item: item["name"].casefold())


def find_players(query: str) -> list[dict]:
    """Ищет игрока по точному нику или ADM id в накопленном кэше."""
    query = query.strip()
    if not query:
        return []
    found: dict[str, dict] = {}
    cache = _load_json(BASE / "adm_cache.json", {})
    for name, entry in cache.items():
        if not isinstance(entry, dict):
            continue
        for player_id, player_name in (entry.get("names") or {}).items():
            if str(player_id) == query or str(player_name).casefold() == query.casefold():
                found[str(player_id)] = {"id": str(player_id), "name": str(player_name)}
    stats_path = BASE / "stats.json"
    if stats_path.is_file():
        stats = _load_json(stats_path, {})
        for metric in METRICS:
            for item in stats.get(metric, []) or []:
                if (
                    str(item.get("id")) == query
                    or str(item.get("name", "")).casefold() == query.casefold()
                ):
                    found[str(item.get("id"))] = {
                        "id": str(item.get("id")),
                        "name": str(item.get("name")),
                    }
    return sorted(found.values(), key=lambda item: item["name"].casefold())


def clear_player(config: dict, query: str) -> dict:
    players = find_players(query)
    if not players:
        raise RuntimeError(f"Игрок «{query}» не найден в статистике")
    if len(players) > 1:
        names = ", ".join(f"{p['name']} ({p['id']})" for p in players[:10])
        raise RuntimeError(f"Найдено несколько игроков: {names}. Укажи ID.")

    player = players[0]
    player_id = player["id"]
    player_name = player["name"]

    cache_path = BASE / "adm_cache.json"
    cache = _load_json(cache_path, {})
    for name, entry in list(cache.items()):
        if not isinstance(entry, dict):
            continue
        for key in ("playtime", "kills", "distance", "names"):
            values = entry.get(key)
            if isinstance(values, dict):
                values.pop(player_id, None)
    _save_json(cache_path, cache)
    try:
        upload_cache(config, cache_path)
    except Exception as exc:
        print(f"Не удалось выгрузить очищенный кэш: {exc}")

    published = _load_json(BASE / "published.json", {})
    for metric in METRICS:
        names = [n for n in published.get(metric, []) if n != player_name]
        published[metric] = names
    _save_json(BASE / "published.json", published)

    exclude = load_exclude()
    if player_name not in exclude["names"]:
        exclude["names"].append(player_name)
    _save_json(BASE / "exclude.json", exclude)
    return player


def exclude_player(query: str) -> dict:
    players = find_players(query)
    if not players:
        raise RuntimeError(f"Игрок «{query}» не найден в статистике")
    if len(players) > 1:
        names = ", ".join(f"{p['name']} ({p['id']})" for p in players[:10])
        raise RuntimeError(f"Найдено несколько игроков: {names}. Укажи ID.")
    player = players[0]
    exclude = load_exclude()
    if player["name"] not in exclude["names"]:
        exclude["names"].append(player["name"])
    _save_json(BASE / "exclude.json", exclude)
    return player


def include_player(query: str) -> dict:
    query = query.strip()
    exclude = load_exclude()
    if query in exclude["names"]:
        player = {"id": "", "name": query}
    elif query in exclude["ids"]:
        player = {"id": query, "name": query}
    else:
        players = find_players(query)
        if not players:
            raise RuntimeError(f"Игрок «{query}» не найден ни в статистике, ни в исключениях")
        if len(players) > 1:
            names = ", ".join(f"{p['name']} ({p['id']})" for p in players[:10])
            raise RuntimeError(f"Найдено несколько игроков: {names}. Укажи ID.")
        player = players[0]

    exclude["names"] = [n for n in exclude["names"] if n != player["name"]]
    if player["id"]:
        exclude["ids"] = [i for i in exclude["ids"] if i != player["id"]]
    _save_json(BASE / "exclude.json", exclude)
    return player


def detect_manual_removals(remote: dict, published: dict, exclude: dict) -> None:
    names = set(exclude.get("names", []))
    for metric in METRICS:
        payload = remote.get(metric)
        if not payload:
            continue
        remote_names = {str(item.get("name", "")) for item in payload.get("players", []) or []}
        old_names = {str(item) for item in published.get(metric, []) or []}
        for removed in old_names - remote_names:
            if removed:
                names.add(removed)
    exclude["names"] = sorted(names)


def _webhook_base(url: str) -> str:
    normalized = url.replace("https://discordapp.com", "https://discord.com")
    return normalized.split("?", 1)[0].rstrip("/")


def post_webhook_file(
    url: str,
    filename: str,
    data: bytes,
    content: str = "",
    avatar_url: str = "",
) -> str:
    boundary = "----VLB" + uuid.uuid4().hex
    body = bytearray()
    payload = {"username": "LEGACY LEADERBOARD"}
    if content:
        payload["content"] = content
    if avatar_url:
        payload["avatar_url"] = avatar_url

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="payload_json"\r\n')
    body.extend(b"Content-Type: application/json\r\n\r\n")
    body.extend(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    body.extend(b"\r\n")

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="files[0]"; filename="{filename}"\r\n'.encode()
    )
    body.extend(b"Content-Type: image/png\r\n\r\n")
    body.extend(data)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    execute_url = _webhook_base(url) + ("&" if "?" in url else "?") + "wait=true"
    request = urllib.request.Request(
        execute_url,
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "VANILLA-LEGACY-Leaderboards/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read()
    message = json.loads(raw or b"{}")
    return str(message.get("id") or "")


def delete_webhook_message(url: str, message_id: str) -> None:
    if not message_id:
        return
    delete_url = f"{_webhook_base(url)}/messages/{message_id}"
    request = urllib.request.Request(
        delete_url,
        method="DELETE",
        headers={"User-Agent": "VANILLA-LEGACY-Leaderboards/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30):
            pass
    except urllib.error.HTTPError as exc:
        if exc.code not in (404, 403):
            raise
    except Exception:
        pass


def publish_images(config: dict, out_dir: Path, stats: dict) -> None:
    webhooks = config.get("webhooks") or {}
    state_path = BASE / "webhook_state.json"
    state = _load_json(state_path, {})

    for metric in METRICS:
        url = str(webhooks.get(metric) or "")
        if not url:
            continue
        image_path = out_dir / IMAGE_FILES[metric]
        if not image_path.is_file():
            continue

        content = ""
        avatar_url = str(config.get("webhookAvatarUrl") or "")
        try:
            new_id = post_webhook_file(
                url, IMAGE_FILES[metric], image_path.read_bytes(), content, avatar_url
            )
        except Exception as exc:
            print(f"Не удалось отправить {metric}: {exc}")
            continue

        old_id = str(state.get(metric) or "")
        if old_id:
            try:
                delete_webhook_message(url, old_id)
            except Exception as exc:
                print(f"Не удалось удалить старое сообщение {metric}: {exc}")

        state[metric] = new_id
        _save_json(state_path, state)
        print(f"Отправлено {metric} -> message {new_id}")


def render_all(config: dict, stats: dict) -> Path:
    out_dir = BASE / str(config.get("outDir", "out"))
    out_dir.mkdir(parents=True, exist_ok=True)
    background = make_background()
    for metric in METRICS:
        path = out_dir / IMAGE_FILES[metric]
        render_metric(background, stats, metric, path)
        print(f"OK: {path}")
    return out_dir


def run_once(config: dict) -> None:
    print("Собираю статистику из ADM...")
    stats = collect_stats(config, BASE)

    remote = download_data(config)
    published = _load_json(BASE / "published.json", {})
    exclude = load_exclude()
    detect_manual_removals(remote, published, exclude)
    _save_json(BASE / "exclude.json", exclude)

    stats = filter_stats(stats, exclude)
    payloads = {metric: stats_to_payload(stats, metric) for metric in METRICS}

    try:
        upload_data(config, payloads)
        _save_json(
            BASE / "published.json",
            {metric: [item.get("name", "") for item in payloads[metric]["players"]] for metric in METRICS},
        )
    except Exception as exc:
        print(f"Не удалось обновить data-файлы на сервере: {exc}")

    _save_json(BASE / "stats.json", stats)
    out_dir = render_all(config, stats)
    publish_images(config, out_dir, stats)


def reset_all(config: dict) -> str:
    """Полный сброс: ADM-логи, кэш, data-файлы и старые сообщения."""
    webhooks = config.get("webhooks") or {}
    state = _load_json(BASE / "webhook_state.json", {})

    deleted_messages = 0
    for metric, message_id in list(state.items()):
        url = str(webhooks.get(metric) or "")
        if not url or not message_id:
            continue
        try:
            delete_webhook_message(url, str(message_id))
            deleted_messages += 1
        except Exception as exc:
            print(f"Не удалось удалить сообщение {metric}: {exc}")

    now = datetime.now(MSK).isoformat()
    season = str(config.get("season") or "1")
    since_key = str(config.get("since") or "")
    empty_cache = {
        "__version__": PARSER_VERSION,
        "__season__": season,
        "__since__": since_key,
        "__updated__": now,
    }

    sftp_cfg = config.get("sftp") or {}
    adm_dir = str(config.get("admDir", "profiles")).rstrip("/")
    data_dir = str(config.get("dataDir", "profiles/VANILLA_LEGACY")).rstrip("/")

    removed_adm = 0
    errors: list[str] = []

    transport, sftp = _connect(sftp_cfg)
    try:
        _ensure_dir(sftp, data_dir)

        for attr in sftp.listdir_attr(adm_dir):
            if not attr.filename.upper().endswith(".ADM"):
                continue
            try:
                sftp.remove(f"{adm_dir}/{attr.filename}")
                removed_adm += 1
            except Exception as exc:
                errors.append(f"{attr.filename}: {exc}")

        cache_body = json.dumps(empty_cache, ensure_ascii=False, indent=2).encode("utf-8")
        sftp.putfo(io.BytesIO(cache_body), f"{data_dir}/adm_cache.json")

        for metric, filename in DATA_FILES.items():
            payload = {"season": season, "updated": now, "players": []}
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            sftp.putfo(io.BytesIO(body), f"{data_dir}/{filename}")
    finally:
        sftp.close()
        transport.close()

    _save_json(BASE / "adm_cache.json", empty_cache)
    for filename in ("stats.json", "published.json", "exclude.json", "webhook_state.json"):
        try:
            (BASE / filename).unlink()
        except FileNotFoundError:
            pass

    out_dir = BASE / str(config.get("outDir", "out"))
    for image in out_dir.glob("leaderboard_*.png"):
        try:
            image.unlink()
        except OSError:
            pass

    result = (
        f"Статистика очищена. Удалено ADM: {removed_adm}. "
        f"Старых сообщений: {deleted_messages}. "
        "Data-файлы обнулены. Перезапусти сервер, чтобы начался новый ADM."
    )
    if errors:
        result += "\nНе удалось удалить часть ADM: " + "; ".join(errors[:5])
    return result


def stats_from_remote(config: dict) -> dict:
    payloads = download_data(config)
    if not payloads:
        raise RuntimeError("Не удалось прочитать data-файлы с сервера")

    season = str(config.get("season") or "1")
    updated = datetime.now(MSK).isoformat()
    stats = payloads_to_stats(payloads, season, updated)
    return filter_stats(stats, load_exclude())


def render_only(config: dict) -> None:
    stats = stats_from_remote(config)
    out_dir = render_all(config, stats)
    publish_images(config, out_dir, stats)


def watch(config: dict) -> None:
    poll = max(10, int(config.get("pollSeconds", 60)))
    settle = max(10, int(config.get("settleSeconds", 90)))
    periodic = max(0, int(config.get("periodicMinutes", 240))) * 60

    last_signature = None
    pending_since = None
    last_run = 0.0

    while True:
        try:
            signature = adm_signature(config)
        except Exception as exc:
            print(f"Не удалось проверить ADM: {exc}")
            time.sleep(poll)
            continue

        if last_signature is None:
            last_signature = signature
            pending_since = time.monotonic()
        elif signature != last_signature:
            print("Новые/изменённые ADM — жду завершения записи...")
            last_signature = signature
            pending_since = time.monotonic()

        now = time.monotonic()
        if pending_since is not None and now - pending_since >= settle:
            try:
                run_once(config)
                last_run = now
            except Exception as exc:
                print(f"Ошибка обновления: {exc}")
            pending_since = None

        if periodic and now - last_run >= periodic:
            try:
                run_once(config)
                last_run = now
            except Exception as exc:
                print(f"Ошибка периодического обновления: {exc}")

        time.sleep(poll)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true", help="следить за новыми ADM")
    parser.add_argument("--render-only", action="store_true", help="только отрисовать data-файлы с сервера")
    args = parser.parse_args()

    config = load_config()
    if args.render_only:
        render_only(config)
    elif args.watch:
        watch(config)
    else:
        run_once(config)


if __name__ == "__main__":
    main()
