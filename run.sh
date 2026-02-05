#!/bin/bash
# Browser Agent - простой запуск
# Использование: ./run.sh "твоя задача"
# Пример: ./run.sh "Зайди на google.com и найди информацию о Python"

cd "$(dirname "$0")"

# Load .env
[ -f .env ] && export $(grep -v '^#' .env | xargs)

# Check API key
if [ -z "$ANTHROPIC_API_KEY" ]; then
    echo "ANTHROPIC_API_KEY не найден."
    read -p "Вставь API ключ: " key
    echo "ANTHROPIC_API_KEY=$key" > .env
    export ANTHROPIC_API_KEY="$key"
    echo "Ключ сохранён в .env"
fi

# Check venv
if [ ! -f "venv/bin/python" ]; then
    echo "Создаю виртуальное окружение..."
    python3 -m venv venv
    ./venv/bin/pip install -r requirements.txt
    ./venv/bin/playwright install firefox
    echo "Установка завершена!"
fi

exec ./venv/bin/python main.py "$@"
