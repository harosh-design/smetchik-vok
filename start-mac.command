#!/bin/sh
# Запуск Сметчика двойным щелчком (macOS). Первый запуск ставит всё нужное в эту папку,
# дальше сеть не нужна. Из терминала можно передать параметры ui.py: ./start-mac.command --port 9000
cd "$(dirname "$0")" || exit 1
PATH="$PATH:$PWD/.uv:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"

fail() {
  echo
  echo "Не получилось: $1"
  echo "Проверьте интернет и запустите ещё раз."
  exit 1
}

uv --version >/dev/null 2>&1 || {
  echo "Первый запуск: скачиваю установщик uv."
  curl -LsSf https://astral.sh/uv/install.sh | UV_UNMANAGED_INSTALL="$PWD/.uv" sh
  uv --version >/dev/null 2>&1 || fail "uv не скачался."
}
.venv/bin/python -c "" 2>/dev/null || {
  echo "Первый запуск: ставлю Python и библиотеки, это несколько минут."
  uv venv --python 3.12 --seed --clear .venv || fail "Python не установился."
}
uv pip install --python .venv -r requirements.txt || fail "библиотеки не установились."

echo
echo "Не закрывайте это окно, пока работаете со Сметчиком."
exec .venv/bin/python ui.py "$@"
