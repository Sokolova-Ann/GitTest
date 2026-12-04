# Запуск в Docker Desktop (Windows)
1. Запустите Docker Desktop в режиме Linux containers. Остановите старые локальные серверы на портах 8000–8003.
2. В терминале в папке с compose.yaml: `docker compose up -d --build --wait`.
3. `docker compose ps` — проверка состояния. Сайт: http://127.0.0.1:8003, Swagger: порты 8000, 8001, 8002, путь /docs.
5. Остановить тестовый проект: `docker compose -p cinema-test down`. Запустить основной: `docker compose up -d --wait`.
4. Логи: `docker compose logs -f rooms`. Остановка: `docker compose down`. Не добавляйте -v, если хотите сохранить данные.

MongoDB использует отдельный именованный том, локальная база не импортируется. Сайт изначально может быть пустым; добавьте фильмы через Swagger с x-admin-token: admin. Адреса JavaScript остаются адресами хоста, поскольку код выполняется в браузере. Токен admin оставлен для учебного локального запуска. Порты опубликованы только на loopback. Docker runtime не проверен в среде подготовки архива.
