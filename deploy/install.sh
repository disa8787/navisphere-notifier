#!/usr/bin/env bash
# Установка сервиса на VPS рядом с dispatcher-bot.
# Запускать из корня проекта от root: sudo bash deploy/install.sh <linux-user>
#
# На сервере бот работает в режиме BROWSER_MODE=own: своего окна нет, он сам
# открывает ссылки лейнов из search.json готовой сессией storage_state.json.
set -euo pipefail

APP_DIR=/opt/navisphere-notifier
SERVICE_USER="${1:-$(logname)}"

echo "==> Каталог ${APP_DIR} для пользователя ${SERVICE_USER}"
mkdir -p "${APP_DIR}"
# Локальные артефакты на сервере не нужны: профиль Chrome, exe, сборка, память
# о показанных грузах (сервер наберёт свою при первом запуске).
rsync -a \
  --exclude '.venv' \
  --exclude '.git' \
  --exclude 'probe' \
  --exclude 'build' \
  --exclude 'chrome-profile' \
  --exclude '__pycache__' \
  --exclude '.pytest_cache' \
  --exclude '*.exe' \
  --exclude 'seen_loads.json' \
  --exclude 'alert_state.json' \
  ./ "${APP_DIR}/"
chown -R "${SERVICE_USER}:${SERVICE_USER}" "${APP_DIR}"

echo "==> Виртуальное окружение и зависимости"
sudo -u "${SERVICE_USER}" python3 -m venv "${APP_DIR}/.venv"
sudo -u "${SERVICE_USER}" "${APP_DIR}/.venv/bin/pip" install --upgrade pip
sudo -u "${SERVICE_USER}" "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "==> Chromium для Playwright (+ системные библиотеки)"
sudo -u "${SERVICE_USER}" "${APP_DIR}/.venv/bin/playwright" install chromium
"${APP_DIR}/.venv/bin/playwright" install-deps chromium

echo "==> Права на секреты"
chmod 600 "${APP_DIR}/.env" 2>/dev/null || echo "    .env пока нет — скопируйте и заполните"
chmod 600 "${APP_DIR}/storage_state.json" 2>/dev/null \
  || echo "    storage_state.json пока нет — снимите его локально командой export-session"

if [ -f "${APP_DIR}/.env" ] && ! grep -q '^BROWSER_MODE=own' "${APP_DIR}/.env"; then
  echo "    ВНИМАНИЕ: в .env нужно BROWSER_MODE=own — на сервере нет вашего браузера"
fi

echo "==> systemd"
sed "s/^User=.*/User=${SERVICE_USER}/" deploy/navisphere-notifier.service \
  > /etc/systemd/system/navisphere-notifier.service
systemctl daemon-reload
systemctl enable navisphere-notifier

cat <<'NEXT'

Осталось:
  1) /opt/navisphere-notifier/.env — заполнить, BROWSER_MODE=own, chmod 600
  2) storage_state.json — скопировать с вашей машины (scp), там же chmod 600
  3) search.json — уже со ссылками лейнов, снятыми командой `navisphere lanes`
  4) sudo systemctl start navisphere-notifier
  5) journalctl -u navisphere-notifier -f

Когда сессия протухнет, бот напишет в Telegram и остановится (код 3).
Лечение: локально `python -m navisphere export-session`, scp файла, restart.
NEXT
