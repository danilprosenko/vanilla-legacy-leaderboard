# Лидерборды VANILLA LEGACY

Три отдельные картинки 965×800, каждая уходит в **свой** Discord-канал:

| Метрика | Файл данных | Что показывает |
|---|---|---|
| Время на сервере | `profiles/VANILLA_LEGACY/playtime.json` | часы и минуты |
| Убийства | `profiles/VANILLA_LEGACY/kills.json` | количество убийств |
| Дальность | `profiles/VANILLA_LEGACY/distance.json` | лучший выстрел, метры |

Оформление: тёмно-зелёный фон без грозы, без надписи `LEADERBOARD`,
короны **золото / серебро / бронза** за топ-3.

## Папка на сервере

```
home/container/profiles/VANILLA_LEGACY/
├── VANILLA_LEGACY_STATUS.json   (пишет init.c — статус для первого бота)
├── playtime.json
├── kills.json
└── distance.json
```

`init.c` создаёт папку и пишет статус. Скрипт лидербордов создаёт/обновляет
три файла статистики. Формат:

```json
{
  "season": "1",
  "updated": "2026-12-04T18:00:00+03:00",
  "players": [
    {"id": "765...", "name": "VOLK", "seconds": 656100}
  ]
}
```

Чтобы убрать читера — удали его объект из нужного файла (или из всех трёх) и
запусти:

```powershell
python update_leaderboards.py --render-only
```

`--render-only` только читает готовые файлы и перерисовывает картинки,
не пересобирая статистику из ADM.

Если запускаешь полный сбор (`run_once`/`--watch`), удалённый игрок
запоминается в `exclude.json` и больше не возвращается.

## Обновление каждый рестарт

```powershell
python update_leaderboards.py --watch
```

Раз в `pollSeconds` проверяет `profiles/*.ADM`; после рестарта появляется
новый лог → ждёт `settleSeconds` → пересобирает статистику, обновляет
data-файлы, рисует три PNG и постит их в вебхуки.

## Админ-бот и команды

Создай **отдельного** Discord-бота (свой токен, не как у бота онлайн-статуса),
включи `bot.env`:

```
DAYZ_SFTP_PASSWORD=пароль-панели
LEADERBOARD_BOT_TOKEN=токен-админ-бота
```

Приглашение: scopes `bot`, `applications.commands`; права —
Send Messages, Attach Files, Embed Links.

Запуск:

```powershell
start_admin_bot.bat
```

| Команда | Что делает |
|---|---|
| `/lb_update` | Полный сбор ADM → обновление data-файлов → отправка картинок в каналы |
| `/lb_render` | Перерисовать из data-файлов и отправить в каналы |
| `/lb_preview` | Показать три картинки **только администратору** (в каналы не отправляет) |
| `/lb_reset` | Полностью очистить кэш, ADM-логи, data-файлы и старые сообщения |
| `/lb_player_clear` | Очистить статистику игрока и исключить его |
| `/lb_player_exclude` | Не учитывать статистику игрока |
| `/lb_player_include` | Снова учитывать игрока |
| `/lb_status` | Последняя собранная статистика |

Доступ: ID из `config.json` → `bot.adminUserIds` / `bot.adminRoleIds`.
Если оба списка пустые — пускает тех, у кого есть право «Управление сервером».

## Вебхуки и удаление старых картинок

В `config.json`:

```json
"webhooks": {
  "playtime": "https://discordapp.com/api/webhooks/...",
  "kills": "https://discordapp.com/api/webhooks/...",
  "distance": "https://discordapp.com/api/webhooks/..."
}
```

После успешной отправки новой картинки бот удаляет предыдущее сообщение
этого же вебхука. ID хранятся в `webhook_state.json`.

## Установка

```powershell
cd D:\rabota\leaderboards
python -m pip install -r requirements.txt
copy bot.env.example bot.env
notepad bot.env
```

В `bot.env`:

```
DAYZ_SFTP_PASSWORD=пароль-панели
```

Или задай переменную окружения вручную.

`config.json`:

- `since` — дата вайпа (сейчас `2026-12-04`);
- `season` — подпись внизу;
- `dataDir` — `profiles/VANILLA_LEGACY`;
- `webhooks` — три URL.

## Запуск

```powershell
python update_leaderboards.py            # полный сбор один раз
python update_leaderboards.py --watch    # постоянно
python update_leaderboards.py --render-only  # только перерисовать data-файлы
```

Или ярлыками:

- `start_watch.bat` — постоянное обновление;
- `render_only.bat` — перерисовать после ручной правки data-файлов.

## Важно

- `adm_cache.json` — накопленная статистика по всем ADM-файлам. Он хранится
  локально и копируется на сервер в `profiles/VANILLA_LEGACY/adm_cache.json`.
  Старые ADM можно удалять: их вклад уже посчитан и остаётся в кэше.
- `published.json` — имена, которые были в data-файлах; по нему определяется
  ручное удаление игрока.
- `exclude.json` — список исключённых; можно править вручную.
- Время считается по connect/disconnect; убийства — по строкам
  `killed by "<player>" ... from N meters`.
- Шрифты: `fonts/NotoSans-BoldItalic.ttf` (кириллица) — обязателен для
  рендера; на Windows без него используется Segoe UI, на Linux — DejaVu/Noto.
- `VANILLA_LEGACY_STATUS.json` для первого бота теперь лежит в
  `profiles/VANILLA_LEGACY/` — путь в конфиге первого бота уже обновлён.

## Файлы

- `collect_stats_adm.py` — парсер ADM + кэш.
- `render_leaderboards.py` — рендер PNG.
- `update_leaderboards.py` — сборка, data-файлы, вебхуки, `--watch`,
  `--render-only`.
- `config.json` — настройки.
- `stats_example.json` — тестовые данные для превью.


## Выбор игрока

В командах /lb_player_* начни вводить ник — появится выпадающий список с ником и ADM ID, выбери нужного.

