# Обновление: логины и читаемые коды

Распакуйте архив поверх резервной копии существующего проекта или в отдельную папку. Для сохранения существующего Docker volume запускайте с прежним именем compose-проекта (лучше заменить файлы в прежней папке). Не используйте `docker compose down -v`. Перед обновлением сделайте резервную копию MongoDB.

```
docker compose down
docker compose up -d --build --wait
```

Сайт http://localhost:8003/ ; админ http://localhost:8003/admin ; Swagger http://localhost:8000/docs ; Compass mongodb://localhost:27018. Админ-токен admin (учебный).

При старте каталог назначает старым пользователям уникальные логины на основе части email до @, а фильмам — уникальные коды. При совпадении добавляется случайный суффикс. Посмотрите логины в админ-панели. Старые ID и связи сохраняются. Старые клиенты API с email/ID поддерживаются. Для нового входа на сайте используйте логин, не email. Если сайт хранит старую сессию, выйдите и войдите снова.

## Swagger

1. POST /catalog/users/register: {"username":"testuser1","password":"Test12345","display_name":"Анна"}
2. POST /catalog/users/login: {"username":"testuser1","password":"Test12345"}
3. POST /catalog/users/{username}/checkout: username=testuser1; body {"plan":"monthly","promo":"DEMO10","success":true}.
4. GET /catalog/films: скопируйте поле code двух фильмов (например big-buck-bunny, sintel; фактические коды из ответа).
5. POST /rooms/rooms: owner_username=testuser1, room_code=room01, film_code оставить пустым.
6. POST /rooms/rooms/{room_code}/poll: room_code=room01, username=testuser1, body ["big-buck-bunny","sintel"] (фактические коды).
7. POST /rooms/by-code/{room_code}/poll/vote/{film_code}: room01, выбранный код фильма, username=testuser1.
8. POST /rooms/by-code/{room_code}/poll/finish: room01, username=testuser1.
9. DELETE /rooms/admin/rooms/{room_code}: room01, x-admin-token=admin.
10. DELETE /catalog/users/{username}/subscription: testuser1.

Коды фильмов генерируются автоматически, сохраняются при изменении названия и отображаются в админ-панели. Старые маршруты голосования по ID остаются для совместимости. Внутренние имена некоторых полей (например friend_email) сохранены для совместимости; в Swagger показаны понятные имена параметров.


Ограничение: учебная система сохраняет прежнюю упрощённую модель идентификации по переданному пользователю; логин не является токеном авторизации. Полноценная сессионная/JWT-авторизация не реализована. Не публикуйте сервисы в интернете.
