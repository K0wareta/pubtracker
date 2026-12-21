#!/usr/bin/env bash
# Pubtracker install for Linux: GSI config in Dota, systemd user service, menu entry.
# Run again after moving the repo or changing the port. Remove with ./install.sh --uninstall
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
UNIT="$HOME/.config/systemd/user/pubtracker.service"
DESKTOP="$HOME/.local/share/applications/pubtracker.desktop"
PY="$(command -v python3)"

if [[ "${1:-}" == "--uninstall" ]]; then
    systemctl --user disable --now pubtracker.service 2>/dev/null || true
    rm -f "$UNIT" "$DESKTOP"
    systemctl --user daemon-reload
    DOTA="$("$PY" -c 'import sys; sys.path.insert(0, sys.argv[1]); from pubtracker import config; print(config.load().get("dota_path") or "")' "$REPO")"
    [[ -n "$DOTA" ]] && rm -f "$DOTA/cfg/gamestate_integration/gamestate_integration_pubtracker.cfg"
    echo "Удалено. Заметки остались в ~/.local/share/pubtracker/"
    exit 0
fi

"$PY" -c 'import sys; assert sys.version_info >= (3, 10), "нужен Python 3.10+"'

cd "$REPO"
"$PY" -m pubtracker --install-gsi
PORT="$("$PY" -c 'from pubtracker import config; print(config.load()["port"])')"

mkdir -p "$(dirname "$UNIT")" "$(dirname "$DESKTOP")"
cat > "$UNIT" <<EOF
[Unit]
Description=Pubtracker: notes about Dota 2 players
PartOf=graphical-session.target
After=graphical-session.target

[Service]
WorkingDirectory=$REPO
ExecStart=$PY -m pubtracker
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
EOF

BROWSER_CMD="$("$PY" -c 'from pubtracker import config; print(config.find_browser() or "")')"
if [[ -n "$BROWSER_CMD" ]]; then
    EXEC="$BROWSER_CMD --app=http://127.0.0.1:$PORT/ --window-size=1280,860 --class=pubtracker"
else
    EXEC="xdg-open http://127.0.0.1:$PORT/"
fi
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Pubtracker
Comment=Заметки об игроках Dota 2
Exec=$EXEC
Icon=input-gaming
Categories=Game;
StartupWMClass=pubtracker
EOF

systemctl --user daemon-reload
systemctl --user enable pubtracker.service >/dev/null
systemctl --user restart pubtracker.service
sleep 1
systemctl --user is-active --quiet pubtracker.service && echo "Сервис запущен: http://127.0.0.1:$PORT/"

cat <<'EOF'

Остался один шаг руками — параметры запуска Dota 2 в Steam
(Библиотека → Dota 2 → Свойства → Параметры запуска), допиши в конец:
    -gamestateintegration -condebug
-gamestateintegration включает передачу состояния матча (без него Pubtracker не узнает о матче),
-condebug пишет console.log для эксперимента с автоопределением лобби.
Перезапусти Dota, если она открыта.
EOF
