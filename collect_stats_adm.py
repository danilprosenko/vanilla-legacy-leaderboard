"""Собирает статистику из DayZ .ADM логов по SFTP.

Считает:
  - игровое время (по connect/disconnect);
  - убийства игроков;
  - максимальную дистанцию убийства.

Кэширует разобранные файлы в adm_cache.json, чтобы не парсить всё заново.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import paramiko

TIME_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2})")
CONNECT_RE = re.compile(
    r'Player "(?P<name>[^"]+)"\s*'
    r'(?:\(id=(?P<id_before>[^,\s)]+)[^)]*\)\s*)?'
    r'is connected'
    r'(?:\s*\(id=(?P<id_after>[^,\s)]+)[^)]*\))?'
)
DISCONNECT_RE = re.compile(
    r'Player "(?P<name>[^"]+)"\s*\(id=(?P<id>[^,\s)]+)[^)]*\)\s+has been disconnected'
)
KILL_RE = re.compile(
    r'Player "(?P<victim>[^"]+)"\s*(?:\(DEAD\)\s*)?\(id=(?P<vid>[^,\s)]+)[^)]*\)\s+'
    r'killed by\s+(?:Player\s+)?"(?P<killer>[^"]+)"\s*\(id=(?P<kid>[^,\s)]+)[^)]*\)\s+'
    r'with\s+.+?\s+from\s+(?P<dist>[\d.]+)\s+meters'
)
KILL_NODIST_RE = re.compile(
    r'Player "(?P<victim>[^"]+)"\s*(?:\(DEAD\)\s*)?\(id=(?P<vid>[^,\s)]+)[^)]*\)\s+'
    r'killed by\s+(?:Player\s+)?"(?P<killer>[^"]+)"\s*\(id=(?P<kid>[^,\s)]+)[^)]*\)\s+'
    r'with\s+(?P<weapon>.+)'
)
FILE_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})")

MSK = timezone(timedelta(hours=3))
PARSER_VERSION = 5


def _base_datetime(name: str, mtime: float) -> datetime:
    match = FILE_DATE_RE.search(name)
    if match:
        return datetime(*(int(part) for part in match.groups()))
    return datetime.fromtimestamp(mtime)


def _parse_file(
    sftp: paramiko.SFTPClient,
    remote: str,
    name: str,
    size: int,
    mtime: float,
    extend_seconds: float = 0.0,
) -> dict:
    base_dt = _base_datetime(name, mtime)
    open_sessions: dict[str, tuple[datetime, str]] = {}
    playtime: defaultdict[str, float] = defaultdict(float)
    kills: defaultdict[str, int] = defaultdict(int)
    distance: defaultdict[str, float] = defaultdict(float)
    names: dict[str, str] = {}
    last_dt: datetime | None = None

    with sftp.open(remote, "r") as handle:
        for raw in handle:
            line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
            time_match = TIME_RE.match(line)
            if not time_match:
                continue

            hour, minute, second = (int(part) for part in time_match.groups())
            current = base_dt.replace(hour=hour, minute=minute, second=second)
            if last_dt and current < last_dt - timedelta(hours=12):
                current += timedelta(days=1)
            last_dt = current

            connect = CONNECT_RE.search(line)
            if connect:
                player_id = connect.group("id_before") or connect.group("id_after")
                if not player_id:
                    continue
                player_name = connect.group("name")
                names[player_id] = player_name
                if player_id in open_sessions:
                    started, _ = open_sessions[player_id]
                    playtime[player_id] += max(0.0, (current - started).total_seconds())
                open_sessions[player_id] = (current, player_name)
                continue

            disconnect = DISCONNECT_RE.search(line)
            if disconnect:
                player_id = disconnect.group("id")
                names[player_id] = disconnect.group("name")
                session = open_sessions.pop(player_id, None)
                if session:
                    playtime[player_id] += max(0.0, (current - session[0]).total_seconds())
                continue

            kill = KILL_RE.search(line)
            if not kill:
                kill = KILL_NODIST_RE.search(line)
            if kill:
                killer_id = kill.group("kid")
                victim_id = kill.group("vid")
                if killer_id == victim_id:
                    continue
                names[killer_id] = kill.group("killer")
                names[victim_id] = kill.group("victim")
                kills[killer_id] += 1
                distance_value = kill.groupdict().get("dist")
                if distance_value:
                    distance[killer_id] = max(distance[killer_id], float(distance_value))

    if last_dt:
        end_dt = last_dt + timedelta(seconds=max(0.0, extend_seconds))
        for player_id, (started, _) in open_sessions.items():
            playtime[player_id] += max(0.0, (end_dt - started).total_seconds())

    return {
        "size": size,
        "mtime": mtime,
        "playtime": {key: round(value, 1) for key, value in playtime.items()},
        "kills": dict(kills),
        "distance": {key: round(value, 2) for key, value in distance.items()},
        "names": names,
    }


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _connect(sftp_cfg: dict) -> tuple[paramiko.Transport, paramiko.SFTPClient]:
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


def _upload_cache(config: dict, cache_path: Path) -> None:
    sftp_cfg = config.get("sftp") or {}
    data_dir = str(config.get("dataDir", "profiles/VANILLA_LEGACY")).rstrip("/")
    try:
        transport, sftp = _connect(sftp_cfg)
        try:
            try:
                sftp.stat(data_dir)
            except IOError:
                sftp.mkdir(data_dir)

            target = f"{data_dir}/adm_cache.json"
            temp = target + ".tmp"
            sftp.putfo(io.BytesIO(cache_path.read_bytes()), temp)
            try:
                sftp.posix_rename(temp, target)
            except Exception:
                try:
                    sftp.remove(target)
                except IOError:
                    pass
                sftp.rename(temp, target)
            print(f"Кэш статистики сохранён на сервере: {target}")
        finally:
            sftp.close()
            transport.close()
    except Exception as exc:
        print(f"Не удалось сохранить кэш на сервере: {exc}")


def upload_cache(config: dict, cache_path: Path) -> None:
    _upload_cache(config, cache_path)


def collect_stats(config: dict, base_dir: Path) -> dict:
    sftp_cfg = config.get("sftp") or {}
    adm_dir = str(config.get("admDir", "profiles")).rstrip("/")
    data_dir = str(config.get("dataDir", "profiles/VANILLA_LEGACY")).rstrip("/")
    since_raw = str(config.get("since") or "")
    since = datetime.fromisoformat(since_raw).date() if since_raw else None
    cache_path = base_dir / "adm_cache.json"
    cache = _load_json(cache_path)
    season = str(config.get("season") or "1")
    since_key = str(config.get("since") or "")
    if (
        int(cache.get("__version__", 0) or 0) != PARSER_VERSION
        or str(cache.get("__season__", "")) != season
        or str(cache.get("__since__", "")) != since_key
    ):
        print("Кэш ADM устарел или сменился сезон — пересобираю заново")
        cache = {}

    transport, sftp = _connect(sftp_cfg)
    try:
        # Кэш — это и есть накопленная статистика. Если контейнер пересобрали,
        # забираем его с игрового сервера, чтобы не потерять старые сессии.
        try:
            with sftp.open(f"{data_dir}/adm_cache.json", "r") as handle:
                raw = handle.read()
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            remote_cache = json.loads(raw)
            if (
                remote_cache
                and int(remote_cache.get("__version__", 0) or 0) == PARSER_VERSION
                and str(remote_cache.get("__season__", "")) == season
                and str(remote_cache.get("__since__", "")) == since_key
                and str(remote_cache.get("__updated__", "")) > str(cache.get("__updated__", ""))
            ):
                print("Кэш статистики загружен с игрового сервера")
                cache = remote_cache
        except (IOError, ValueError):
            pass

        entries = []
        for attr in sftp.listdir_attr(adm_dir):
            if not attr.filename.upper().endswith(".ADM"):
                continue
            base_dt = _base_datetime(attr.filename, attr.st_mtime or 0)
            if since and base_dt.date() < since:
                continue
            entries.append((base_dt, attr.filename, attr.st_size or 0, attr.st_mtime or 0))

        entries.sort(key=lambda item: item[0])
        if not entries:
            if not any(not key.startswith("__") for key in cache):
                raise RuntimeError("В папке profiles не найдено ни одного .ADM лога")
            print("ADM не найдены — использую накопленный кэш статистики")

        latest_name = entries[-1][1] if entries else None
        new_cache = dict(cache)
        new_cache["__version__"] = PARSER_VERSION
        new_cache["__season__"] = season
        new_cache["__since__"] = since_key
        new_cache["__updated__"] = datetime.now(MSK).isoformat()
        for base_dt, name, size, mtime in entries:
            if name == latest_name:
                # Текущий лог переразбираем каждый раз: игрок может быть ещё
                # на сервере, и время сессии нужно тянуть до «сейчас».
                extend_seconds = max(0.0, time.time() - float(mtime))
                print(f"Парсим текущий {name} ({size} байт)...")
                new_cache[name] = _parse_file(
                    sftp, f"{adm_dir}/{name}", name, size, mtime, extend_seconds
                )
                continue

            cached = cache.get(name)
            if cached and int(cached.get("size", -1)) == int(size) and abs(float(cached.get("mtime", 0)) - float(mtime)) < 0.001:
                new_cache[name] = cached
                continue

            print(f"Парсим {name} ({size} байт)...")
            parsed = _parse_file(sftp, f"{adm_dir}/{name}", name, size, mtime)
            new_cache[name] = parsed
    finally:
        sftp.close()
        transport.close()

    # Агрегируем.
    total_playtime: defaultdict[str, float] = defaultdict(float)
    total_kills: defaultdict[str, int] = defaultdict(int)
    total_distance: defaultdict[str, float] = defaultdict(float)
    names: dict[str, str] = {}

    for name in sorted(new_cache):
        if name.startswith("__"):
            continue
        parsed = new_cache[name]
        for key, value in (parsed.get("names") or {}).items():
            names[key] = value
        for key, value in (parsed.get("playtime") or {}).items():
            total_playtime[key] += float(value)
        for key, value in (parsed.get("kills") or {}).items():
            total_kills[key] += int(value)
        for key, value in (parsed.get("distance") or {}).items():
            total_distance[key] = max(total_distance[key], float(value))

    cache_path.write_text(json.dumps(new_cache, ensure_ascii=False), encoding="utf-8")
    _upload_cache(config, cache_path)

    playtime = [
        {"id": key, "name": names.get(key, key), "seconds": round(value, 1)}
        for key, value in sorted(total_playtime.items(), key=lambda item: item[1], reverse=True)[:100]
    ]
    kills = [
        {"id": key, "name": names.get(key, key), "kills": value}
        for key, value in sorted(total_kills.items(), key=lambda item: item[1], reverse=True)[:100]
    ]
    distance = [
        {"id": key, "name": names.get(key, key), "meters": round(value, 1)}
        for key, value in sorted(total_distance.items(), key=lambda item: item[1], reverse=True)[:100]
    ]

    return {
        "season": str(config.get("season") or "1"),
        "updated": datetime.now(MSK).isoformat(),
        "playtime": playtime,
        "kills": kills,
        "distance": distance,
    }
