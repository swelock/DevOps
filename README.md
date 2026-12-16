# Аудиторный фонд университета

Приложение для учёта корпусов, подразделений и помещений университета.
Для помещения сохраняются площадь, высота и вместимость; объём рассчитывается автоматически.
Номер уникален в пределах корпуса. Удаление корпуса или подразделения со связанными
помещениями запрещено.

Проект по дисциплине DevOps, тема №9, группа 241-353.
Команда: Ильин Кирилл Александрович, Исламов Евгений Русланович,
Турбабин Вадим Дмитриевич.

[CI](https://github.com/swelock/DevOps/actions/workflows/ci.yml) · [CD](https://github.com/swelock/DevOps/actions/workflows/cd.yml) · [Постоянный стенд VMware](http://172.16.114.10:18080) · [Настройка и откат](docs/VM-CD.md)

## От задачи до выпуска

[Автоматический GitFlow](docs/GITFLOW.md) · [Правила проверки](CONTRIBUTING.md) · [История запусков](https://github.com/swelock/DevOps/actions)

Начните с `make start ISSUE=23 SLUG=room-filter`, подставив номер открытой задачи и название. После коммитов команда `make submit` проверяет проект, отправляет ветку и создаёт PR. Actions собирает и проверяет образ, разворачивает его во временной Ubuntu и включает автоматическое слияние по правилам защищённой ветки. Выпуск проходит через develop, release и main. Для слияния нужен другой участник команды.

## Быстрый показ ЛР6–8

[Запрос на слияние №19](https://github.com/swelock/DevOps/pull/19) · [Прогоны Actions](https://github.com/swelock/DevOps/actions?query=branch%3Afeature%2F18-room-area) · [Протокол и план защиты](docs/LR678-VERIFICATION.md)

Для отдельного локального стенда нужны Docker с Compose v2, Python 3, Make, curl и jq.

```bash
make lab-up         # собрать и запустить проект campus-lab
make lab-status     # версия, HTTP и показатели Prometheus
make lab-incident   # остановить учебную БД, дождаться оповещения и восстановить её
make lab-down       # остановить стенд с сохранением томов
```

[Справочник](http://127.0.0.1:18080) открывается под `operator`, [Grafana](http://127.0.0.1:13000/d/campus) под `admin`. Пароли лежат в `.env.lab` под именами `LAB_PASSWORD` и `GRAFANA_ADMIN_PASSWORD`. Файл создаётся один раз с правами 0600. Не показывайте его в записи защиты. [Prometheus Alerts](http://127.0.0.1:19090/alerts) доступен без входа только на loopback. Перед опытом дождитесь готовности обеих реплик. Снимки сохраняются в `reports/lab-*/`.

## Стек

Flask, HTML/CSS/JavaScript без сборщика, SQLite для разработки и PostgreSQL
для Linux-стенда. На сервере приложение работает через Gunicorn под управлением
systemd. Стенд ЛР2/3 работает без контейнеров; ЛР4 запускается отдельно на Linux-ВМ
через Docker Compose: PostgreSQL, две реплики приложения и Nginx.

## Локальный запуск

Команды выполняются из корня репозитория:

```bash
make setup
make verify
.venv/bin/flask --app campus create-user operator
make run
```

Файл `.env` создаётся только при первой настройке; существующая конфигурация
сохраняется. Требуется Python 3.10+; установка зависимостей требует подключения
к интернету.

Адрес: `http://127.0.0.1:8000`. При занятом порту можно выбрать другой свободный
порт: `APP_PORT=8012 make run`. Остановка локального сервера — Ctrl+C.
Интерфейс открывается через HTTP, а не напрямую из `campus/templates/index.html`.

`make setup` создаёт `.venv`, устанавливает закреплённые зависимости, создаёт `.env`
со случайным `SECRET_KEY` и применяет миграции. Повторный запуск сохраняет
существующую конфигурацию и данные. Готового пароля пользователя нет.

Команда `create-user operator` попросит пароль дважды. Ввод скрыт — это нормально.
Используйте 10–128 символов. Готового общего пароля нет. Откройте приложение,
введите логин `operator` и выбранный пароль. Кнопка «Выйти» завершает сеанс.
Все вошедшие пользователи имеют одинаковый доступ к справочникам.

Первый запуск создаёт пустую SQLite. Сначала добавляются корпус и подразделение,
затем помещение. Записи сохраняются после перезапуска.

## Конфигурация

`run.py` и команды обслуживания загружают `.env`. Переменные процесса имеют приоритет над файлом.

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `APP_HOST` | `127.0.0.1` | Адрес HTTP-сервера |
| `APP_PORT` | `8000` | Порт HTTP |
| `DATABASE_ENGINE` | `sqlite` | `sqlite` или `postgresql` |
| `DATABASE_PATH` | `instance/campus.sqlite3` | SQLite-файл относительно корня проекта |

Для PostgreSQL используются `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`,
`DATABASE_USER` и `DATABASE_PASSWORD`. На Linux они хранятся отдельно от исходников
в `/etc/campus/campus.env`, права — `root:campusapp 0640`.
Рабочие пароли, приватные ключи и локальные базы в Git не входят.

## Linux-стенд

Две Ubuntu Server 24.04 ARM64 в NAT-сети VMware Fusion `172.16.114.0/24`:

| Узел | Адрес | Служба |
|---|---|---|
| `campus-app` | `172.16.114.10` | `campus.service`, HTTP 8000 |
| `campus-db` | `172.16.114.20` | PostgreSQL, порт 5432 только для сервера приложения |

Интерфейс стенда: `http://172.16.114.10:8000`.
Администрирование — SSH по ключу под `devopsadmin`; Gunicorn работает от `campusapp`.
Пользователи входят по логину и паролю; API также требует сеанс.
HTTPS на текущем стенде не настроен. Стенд рассчитан на внутреннюю сеть.
Сеанс действует до 8 часов, cookie имеет HttpOnly и SameSite=Lax.
`SECRET_KEY` обязателен, минимум 32 символа; при HTTPS задайте
`SESSION_COOKIE_SECURE=true`, при локальном HTTP оставьте `false`.

## Проверки

- `make setup` — окружение, конфигурация с ключом сессий, миграции.
- `make run` — локальный HTTP-сервер.
- `make test` — unit, интеграционные SQLite и HTTP-тесты; порог покрытия 80%.
- `make quality` — Ruff lint/format и SAST Bandit.
- `make migrate` — обновление БД до последней миграции Alembic.
- `make backup` — новая копия в `backups/`; путь можно задать `FILE=...`.
- `make restore FILE=backups/имя.sqlite3` — восстановление при остановленном приложении.
- `make mutation-check` — четыре контрольные поломки во временной копии.
- `make verify` — последовательно quality, test, mutation-check, deploy-check, diff.
- `make format` — исправление форматирования, после него нужен `make verify`.
- `make container-check` — полная изолированная приёмка контейнеров на Linux.
- `make up` — приёмка, затем сборка/запуск рабочего Compose; `make down` сохраняет том.
- `make container-env`, `make container-backup`, `make container-restore FILE=...` — секреты и копии.
- `make postgres-check` — реальные проверки на временных PostgreSQL БД на DB VM от postgres.

`make verify` не изменяет рабочую БД. Тесты создают временные файлы SQLite;
PostgreSQL-проверка отдельно создаёт две временные БД и удаляет их после прогона.
Пропуски и xfail в обязательном прогоне считаются ошибкой.
JUnit: `reports/tests.xml`; покрытие: `reports/coverage.xml` и `reports/htmlcov/index.html`;
SAST: `reports/bandit.json`; мутации: `reports/mutations.json`. Отчёты, копии и БД исключены из Git.
Порядок миграций и восстановления: [OPERATIONS.md](docs/OPERATIONS.md).

Для ЛР4 на **Linux-ВМ** выполните `make container-env` и `sudo make up`.
HTTP: `http://172.16.114.10:8080`; прямые порты приложения и БД не публикуются.
Пользователь создаётся интерактивно:
`sudo docker compose --env-file .env.container exec app1 flask --app campus create-user operator`.
На подготовленной ВМ сохранён пользователь `operator` с прежним паролем старого стенда.
Файл `.env.container` содержит случайные секреты, исключён из Git и образа.
Инструкция защиты, лимиты, backup/restore и ограничения масштабирования:
[ЛР4](docs/LR4-DEFENSE.md). Итог фактических прогонов — [верификация](docs/VERIFICATION.md).

### Запуск в VS Code

В редакторе открывается именно папка `Project_DevOps`. Для панели Testing
требуется расширение Python от Microsoft; рекомендация включена в проект.
При первой настройке окружение создаётся командой `make setup`.

- Команда `Tasks: Run Test Task` → «Тесты: понятный отчёт» запускает цветной
  русскоязычный отчёт во встроенной панели редактора.
- Панель Testing (значок колбы) позволяет запускать все тесты или отдельный тест
  кнопкой ▶ и переходить к строке ошибки. Технические имена функций сохраняются.
- Если редактор выбрал другой Python, через `Python: Select Interpreter`
  указывается `.venv/bin/python` этого проекта.

Терминал и VS Code запускают один pytest; различается только способ запуска
и отображения результатов. Настройки в `.vscode` действуют только на этот проект.

## Документация

- [Техническое задание ЛР1](docs/TZ.md).
- [Архитектура](docs/ARCHITECTURE.md).
- [HTTP API](docs/API.md) и [схема данных](docs/DATA.md).
- [Развёртывание](deploy/README.md) и [эксплуатация стенда](docs/OPERATIONS.md).
- [Результаты проверок](docs/VERIFICATION.md).
- [GitFlow и правила внесения изменений](CONTRIBUTING.md).
- Задачи: [ЛР1](docs/issues/LR1-01.md), [ЛР2](docs/issues/LR2-01.md), [ЛР4](docs/issues/LR4-01.md), [ЛР5](docs/issues/LR5-01.md), [ЛР6](https://github.com/swelock/DevOps/issues/16), [ЛР7](https://github.com/swelock/DevOps/issues/17), [ЛР8](https://github.com/swelock/DevOps/issues/18).

## Непрерывная интеграция (ЛР5)

Workflow GitHub Actions настроен на push и PR. Локально тот же набор проверок
запускается командой `make ci-verify CI_BASE=origin/develop` в отдельном
Docker-in-Docker из чистой копии текущего коммита.
Ветки `feature/*`, `hotfix/*`, `release/*`, `develop` и `main` после успешного CI разворачивают образ по SHA и digest во временной Ubuntu. PR проходит проверки без публикации.

[Подключение GitHub, локальный запуск и сценарий защиты ЛР5](docs/LR5-DEFENSE.md).

[Совместная защита ЛР5 и ЛР6](docs/DEFENSE-LR5-LR6.md). Порядок показа, роли
трёх участников и команды для живых проверок из `Защита.command`.

## Доставка, инфраструктура и наблюдаемость (ЛР6–8)

- [ЛР6. Доставка и откат](docs/LR6-DEFENSE.md). CI публикует образ после проверок.
  Staging принимает проверенный SHA и digest через выделенную SSH-учётную запись.
  Релиз принимается после проверки двух реплик, `/health`, `/version` и сценария работы со справочником.
- [ЛР7. Ansible](docs/LR7-DEFENSE.md). Одна роль настраивает Ubuntu 24.04 для
  `staging` и `demo`. Настройки хранятся отдельно, секреты передаются из Ansible Vault.
- [ЛР8. Наблюдаемость](docs/LR8-DEFENSE.md). Prometheus, Grafana и Node Exporter.
  `GET /api/rooms/summary` показывает число помещений, вместимость и общую площадь в м².
- [Результаты проверок](docs/LR678-VERIFICATION.md).

Приложение пишет JSON с временем, уровнем, событием, шаблоном маршрута,
результатом и идентификатором запроса. Для сопоставления ответа и события
используется `X-Request-ID`. При `make run` записи видны в терминале, на
стенде ЛР2 — через `sudo journalctl -u campus -n 50 --no-pager`.
