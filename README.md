# Pubtracker

Заметки об игроках, которых встречаешь в пабах Dota 2: комментарии, отношение (👍/👎) и тиры их героев.
Окно открывается само: когда нашёлся матч, и ещё раз после игры, чтобы оставить комментарии.

Работает локально на Linux, Python 3.10+ без внешних зависимостей. Данные лежат в `~/.local/share/pubtracker/pubtracker.db` (SQLite).

## Как это работает

- **Game State Integration** — официальный механизм Valve. Dota отправляет на `127.0.0.1:47170/gsi` номер матча, стадию игры и твой аккаунт. По этим данным Pubtracker понимает, что начался драфт или закончилась игра.
- **Начало матча.** Открывается окно: поиск игрока по нику, ID или ссылке и список тех, о ком у тебя уже есть заметки.
  Состав лобби Dota с 2022 года никому не отдаёт: Valve перестала писать ID в `server_log.txt`.
- **Конец матча.** Pubtracker берёт номер матча, ждёт, пока OpenDota узнает о нём (обычно 1–5 минут), и показывает всех 10 игроков:
  союзников и соперников, сколько раз вы уже встречались, прошлые заметки, кнопки тира на сыгранного героя и поле для комментария.
- **Эксперимент.** Во время матча `logwatch.py` ищет Steam ID в `console.log` (Dota пишет его с параметром `-condebug`) и в `rich_presence_persistent_data.txt`.
  Найденное показывается как «возможно, в этом лобби», а сырые строки сохраняются в `~/.local/share/pubtracker/debug/`.

Игроков со скрытыми данными матчей OpenDota показывает анонимами, привязать к ним заметку нельзя.

## Установка

```bash
./install.sh
```

Скрипт:
- кладёт `gamestate_integration_pubtracker.cfg` в `…/dota 2 beta/game/dota/cfg/gamestate_integration/`;
- создаёт и запускает systemd user-сервис `pubtracker.service`;
- добавляет пункт «Pubtracker» в меню приложений.

Затем в Steam: **Dota 2 → Свойства → Параметры запуска**, допиши `-gamestateintegration -condebug` и перезапусти Dota.

Удаление: `./install.sh --uninstall`. Заметки при этом остаются.

## Настройки

Файл `~/.config/pubtracker/config.json`:

| ключ | по умолчанию | |
|---|---|---|
| `port` | 47170 | после смены перезапусти `./install.sh` |
| `token` | случайный | секрет между Dota и Pubtracker |
| `dota_path` | ищется сам | `…/steamapps/common/dota 2 beta/game/dota` |
| `browser` | Chrome/Chromium | команда для окна (`--app=` режим) |
| `auto_open` | true | открывать окно автоматически |

## Разработка

```bash
python3 -m pubtracker -v                      # запустить вручную
python3 -m unittest discover -s tests -t .    # тесты
python3 tools/fake_gsi.py MATCH_ID --account ID   # сыграть «матч» без Dota
```

Карточку игрока можно открыть ссылкой `http://127.0.0.1:47170/#player=ACCOUNT_ID`.
