#!/bin/bash

# --- Настройки путей ---
# Получаем абсолютный путь к папке, где лежит этот скрипт
PROJECT_DIR=$(cd "$(dirname "$0")" && pwd)

# Проверка, что скрипт запущен из Git Bash (нужен для mintty)
if [[ "$OSTYPE" != "msys" && "$OSTYPE" != "cygwin" ]]; then
    echo "Этот скрипт предназначен для Git Bash на Windows."
    exit 1
fi

echo "Запуск микросервисов из $PROJECT_DIR..."

# Функция для запуска окна
# $1 - Имя окна
# $2 - Папка сервиса
# $3 - Порт
start_service() {
    local window_title="$1"
    local service_dir="$2"
    local port="$3"
    
    # Команда, которая выполнится внутри нового окна
    local cmd="cd '$PROJECT_DIR/$service_dir' && source ../venv/Scripts/activate && echo '=== $window_title (Порт $port) ===' && uvicorn main:app --port $port --reload"
    
    # Запускаем mintty (терминал Git Bash) в новом окне
    mintty -t "$window_title" -e bash -c "$cmd" &
}

# Запускаем все 4 сервиса
start_service "Catalog Service (8001)" "catalog_service" "8001"
sleep 1 # Небольшая пауза, чтобы окна не открывались строго одновременно
start_service "Room Service (8002)" "room_service" "8002"
sleep 1
start_service "API Gateway (8000)" "gateway" "8000"
sleep 1
start_service "Frontend (8003)" "frontend" "8003"

echo "Все окна запущены!"
echo "Сайт будет доступен по адресу: http://127.0.0.1:8003"