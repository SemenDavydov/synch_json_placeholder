# JSONPlaceholder → SQLite (idempotent)

Скрипт скачивает `users`, `posts`, `comments` с `jsonplaceholder.typicode.com`, сохраняет в SQLite и поддерживает повторный запуск **без дублей** (UPSERT по `id`).

## Запуск (Windows / PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python .\sync_jsonplaceholder.py --db .\data.sqlite
```

Повторный запуск (дубли не появятся):

```powershell
python .\sync_jsonplaceholder.py --db .\data.sqlite
```

## Параметры

- `--db`: путь к SQLite (по умолчанию `data.sqlite`)
- `--base-url`: базовый URL API (по умолчанию `https://jsonplaceholder.typicode.com`)
- `--connect-timeout`: таймаут установления соединения (по умолчанию `5`)
- `--read-timeout`: таймаут чтения ответа (по умолчанию `120`)
- `--retries`: число ретраев при временных ошибках (по умолчанию `5`)
- `--backoff`: backoff factor для ретраев (по умолчанию `0.5`)

## Что создаётся в БД

Таблицы: `users`, `posts`, `comments` (+ индексы на `posts.userId`, `comments.postId`).

