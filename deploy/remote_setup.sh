#!/usr/bin/env bash
# Установка и обновление volley на VPS. Запускается НА сервере от root,
# идемпотентно: первый прогон разворачивает, следующие обновляют.
set -euo pipefail

NAME=volley
REPO=${VOLLEY_REPO:-git@github.com:brilliantflux/volley.git}
CODE=/opt/$NAME
DATA=/var/lib/$NAME
BACKUPS=/var/backups/$NAME
ENV_DIR=/etc/$NAME
ENV_FILE=$ENV_DIR/env
KEY=/root/.ssh/id_$NAME
GIT_SSH="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"

id -u "$NAME" >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$NAME"
mkdir -p "$CODE" "$DATA"
# каталог копий создаётся один раз, существующий не трогаем: права и владельцы копий внутри остаются как есть
[ -d "$BACKUPS" ] || install -d -m 750 -o "$NAME" -g "$NAME" "$BACKUPS"
install -d -m 750 -o root -g "$NAME" "$ENV_DIR"

if [ -d "$CODE/.git" ]; then
    GIT_SSH_COMMAND="$GIT_SSH" git -C "$CODE" pull --ff-only
else
    GIT_SSH_COMMAND="$GIT_SSH" git clone "$REPO" "$CODE"
fi

# env создаётся один раз пустым: токен вписывает человек, деплой его не трогает. Читает группа volley (юнит идёт от volley), остальным закрыт
if [ ! -f "$ENV_FILE" ]; then
    printf 'VOLLEY_BOT_TOKEN=\nVOLLEY_DB=%s/state.db\nVOLLEY_OWNER_ID=\n' "$DATA" > "$ENV_FILE"
    chown "root:$NAME" "$ENV_FILE"
    chmod 640 "$ENV_FILE"
fi

# --- проверка VOLLEY_DB ---
# база обязана лежать в $DATA: юнит пишет только туда (ProtectSystem=strict), а без VOLLEY_DB бот берёт базу в домашнем каталоге (ProtectHome).
# Разбор как у EnvironmentFile: отступ перед именем и кавычки вокруг значения допустимы. Иначе бот упал бы уже после рестарта
DB_IN_ENV=$(sed -n -E 's/^[[:space:]]*VOLLEY_DB=//p' "$ENV_FILE" | tail -n 1 | sed -E "s/^[[:space:]]*[\"']?//; s/[\"']?[[:space:]]*$//")
if [ "$DB_IN_ENV" != "$DATA/state.db" ]; then
    echo "‼ VOLLEY_DB в $ENV_FILE не задан или не равен $DATA/state.db: поправь env и запусти деплой снова (сервис не тронут)" >&2
    exit 1
fi
# --- конец проверки VOLLEY_DB ---

if command -v uv >/dev/null 2>&1; then
    [ -d "$CODE/.venv" ] || uv venv "$CODE/.venv" --python 3.12
    uv pip install --python "$CODE/.venv/bin/python" -r "$CODE/requirements.txt"
else
    [ -d "$CODE/.venv" ] || python3 -m venv "$CODE/.venv"
    "$CODE/.venv/bin/pip" install --quiet --upgrade pip
    "$CODE/.venv/bin/pip" install --quiet -r "$CODE/requirements.txt"
fi

# код принадлежит root (юниту он нужен только на чтение), писать volley может в данные
chown -R "$NAME:$NAME" "$DATA"
install -m 644 "$CODE/deploy/$NAME.service" "/etc/systemd/system/$NAME.service"
systemctl daemon-reload

if grep -qE '^VOLLEY_BOT_TOKEN=.+' "$ENV_FILE"; then
    systemctl enable "$NAME"
    systemctl restart "$NAME"
    sleep 2
    systemctl is-active "$NAME" && echo "✅ $NAME работает"
else
    systemctl enable "$NAME"
    echo "⚠️  токен не вписан. Вставь его в $ENV_FILE и запусти: systemctl start $NAME"
fi
