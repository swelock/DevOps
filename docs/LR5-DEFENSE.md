# ЛР5. Continuous Integration

Группа 241-353. Ильин Кирилл Александрович, Исламов Евгений Русланович, Турбабин Вадим Дмитриевич.

[Задание преподавателя](https://docs.google.com/document/d/1QlIWz9MU86HVQT_dOnmFpPtINeE93ftO94pZjq0gx8c/edit?tab=t.fa7dm2orfwov) · [Задача LR5-01](issues/LR5-01.md)

## Как устроен CI

Workflow GitHub Actions настроен на push и PR. Удаление ветки пропускается. Для PR проверяется подготовленный GitHub результат слияния, для push — отправленный коммит. Для временного стенда разрешены push в `feature/*`, `hotfix/*`, `release/*`, `develop` и `main`. Постоянный Registry доступен только из `main` при включённом `CAMPUS_SELF_HOSTED`. На локальном стенде используется тот же DinD, тот же цикл проверок и тот же скрипт публикации.

Linux-раннер GitHub запускает отдельный привилегированный DinD на один прогон. Все команды проверки запускаются в контейнерах его внутреннего Docker. Клиенты используют Unix-сокет внутреннего демона. Для контейнерной приёмки проверяющий контейнер видит loopback внутреннего Docker, куда Compose публикует временный HTTP-порт. У проверок PR нет учётных данных Registry. GitHub возвращает отчёты и управляет кэшем снаружи DinD.

| Этап | Что выполняется и сохраняется |
| --- | --- |
| Секреты | Gitleaks сканирует снимок Git и новые коммиты. В отчётах `gitleaks-*.json` значения скрыты. |
| Зависимости и стиль | Установка из `requirements-dev.txt`, общий кэш загрузок pip. `make style` запускает Ruff lint и format-check. |
| Тесты | `make test mutation-check`, JUnit XML, покрытие XML/HTML и отчёт о контрольных мутациях. Порог покрытия 80%. |
| Миграции | Два вызова `make migrate` на отдельной временной SQLite. |
| Копирование | `make backup` и `make restore` на временных SQLite с записью корпуса, проверкой целостности и сравнением схемы и данных. |
| Безопасность | `make sast deploy-check`, `git diff --check` и pip-audit для пакетов, установленных в проверяемое окружение, включая транзитивные. |
| Контейнеры | `make container-check` проверяет Compose, миграции PostgreSQL, балансировку, сохранность данных, восстановление из дампа в новый том и graceful shutdown. |
| Сборка и сканирование | Тот же Dockerfile, тег `campus:<полный SHA>` и OCI-метка ревизии. Trivy сохраняет JSON и блокирует выпуск при HIGH/CRITICAL. |
| Публикация | После зелёного прогона `main` проверенный архив передаётся публикации в том же запуске. Публикатор в отдельном DinD проверяет SHA256 и OCI-метку и отправляет этот образ в локальный Registry. |

Для приёмки обновлены pytest до 9.0.3, Werkzeug до 3.1.9 и python-dotenv до 1.2.2. Образ использует Python 3.12.16 на Alpine 3.24 и обновления безопасности Alpine, включая krb5-libs. pip 26.3 устанавливает зависимости и удаляется в том же слое, поскольку приложению при запуске pip не требуется. Для локальных тестов нужен Python 3.10+.

[Исправление pytest](https://github.com/pytest-dev/pytest/releases/tag/9.0.3) · [Исправление Werkzeug](https://github.com/pallets/werkzeug/security/advisories/GHSA-g6x2-hccm-hh4m)

Отчёты находятся в Actions → запуск → **Artifacts → reports-N**. Они выгружаются и при отказе, если соответствующий этап успел их записать. Исходная БД приложения и рабочие тома предыдущих ЛР для CI не нужны. При отказе обязательного шага этапы сборки или экспорта пропускаются, а задача публикации получает статус skipped. Если отказ вызван обнаруженной уязвимостью, исправьте пакет или базовый образ и повторите приёмку.

## Защита веток

В GitHub для `develop` и `main` включены обязательный PR, актуальность относительно базы, успешный `DinD gates` и одно независимое одобрение. Новые коммиты сбрасывают прежнее одобрение. CODEOWNERS в базовой ветке определяет владельцев критических файлов. На первом PR, который сам добавляет этот файл, действует требование независимого review.

Для дополнительного постоянного Registry требуется собственный раннер и `CAMPUS_SELF_HOSTED=true`. Создать environment `campus-registry`, разрешить развертывание только из ветки `main`, запретить bypass и, если поддерживается, добавить независимого required reviewer. Создать environment secrets `REGISTRY_USERNAME` и `REGISTRY_PASSWORD`.

[Rulesets GitHub](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets) · [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)

## Локальный Registry на текущем стенде

На Mac Registry работает в Docker Desktop в проекте Compose `campus-lr5-local`.
Он доступен через HTTPS только на loopback порта `5500`. Конфигурация,
сертификат, bcrypt-файл и локальный пароль лежат в
`~/.local/share/campus-lr5-registry` с закрытыми правами. Данные хранятся в
именованном томе `campus-lr5-local_registry-data`.

Из корня `Project_DevOps` можно запустить Registry и публикацию проверенного
коммита следующими командами.

```bash
state="$HOME/.local/share/campus-lr5-registry"
REGISTRY_CONFIG_DIR="$state" REGISTRY_LOCAL_PORT=5500 \
  docker compose -p campus-lr5-local -f ci/registry/compose.yaml up -d --wait
REGISTRY_CA_FILE="$state/certs/domain.crt" REGISTRY_USERNAME=campus-ci \
  REGISTRY_PASSWORD="$(cat "$state/password")" \
  bash ci/local.sh feature/lr4-container --publish
```

Для показа тегов на месте используйте TLS и интерактивный ввод пароля.

```bash
curl --fail --user campus-ci \
  --resolve registry.campus.test:5500:127.0.0.1 \
  --cacert "$HOME/.local/share/campus-lr5-registry/certs/domain.crt" \
  https://registry.campus.test:5500/v2/campus/tags/list
```

## Раннер публикации для GitHub

Registry и Linux x64 self-hosted runner размещаются на одной отдельной ВМ с Docker Engine и Compose v2. Зарегистрировать раннер с меткой `campus-registry`. Пользователю раннера нужен доступ к Docker. Для репозитория с недоверенными авторами ограничьте группу раннеров доверенным workflow `.github/workflows/ci.yml@refs/heads/main`, если это поддерживается. Иначе используйте изолированную временную ВМ для контролируемой демонстрации в закрытом репозитории команды. Ограничение environment защищает секреты публикации. Доступ посторонних workflow к самому self-hosted runner регулируется отдельно.

Подготовить сертификат с SAN `DNS:registry.campus.test` и доверенный CA. Закрытый ключ Registry и файл bcrypt хранить на ВМ. В примере `domain.crt`, `domain.key` и `ca.crt` заранее подготовлены вне репозитория. `htpasswd` входит в пакет `apache2-utils` на Ubuntu и запрашивает пароль интерактивно.

```bash
sudo install -d -m 0700 /etc/campus-registry/{certs,auth}
sudo install -m 0644 domain.crt /etc/campus-registry/certs/domain.crt
sudo install -m 0600 domain.key /etc/campus-registry/certs/domain.key
sudo htpasswd -B -c /etc/campus-registry/auth/htpasswd campus-ci
sudo chmod 0600 /etc/campus-registry/auth/htpasswd
sudo install -d -m 0755 /etc/docker/certs.d/registry.campus.test:5000
sudo install -m 0644 ca.crt /etc/docker/certs.d/registry.campus.test:5000/ca.crt
sudo docker compose -f ci/registry/compose.yaml up -d
```

Команда `htpasswd -c` нужна только при первом создании файла. В Secrets использовать логин `campus-ci` и введённый пароль. Раннер и Registry общаются по отдельной Docker-сети `campus-registry`. Вне сети Registry доступен на loopback ВМ по HTTPS. Для показа списка тегов `curl --user campus-ci` запрашивает пароль интерактивно.

```bash
curl --fail --user campus-ci \
  --resolve registry.campus.test:5000:127.0.0.1 \
  --cacert /etc/docker/certs.d/registry.campus.test:5000/ca.crt \
  https://registry.campus.test:5000/v2/campus/tags/list
```

[Документация Distribution](https://distribution.github.io/distribution/about/deploying/)

## Запуск тех же проверок локально

Нужны Docker с Linux-контейнерами, Bash и Git. Сценарий берёт текущий коммит HEAD
и запускает его чистую копию во временной папке. Рабочий `.env` и данные
проекта в неё не попадают. Укажите базу сравнения для проверки новых коммитов.

```bash
make ci-verify CI_BASE=feature/lr4-container
```

`make verify` и `make container-check` остаются штатными локальными командами предыдущих работ. CI вызывает те же цели Makefile и добавляет сканирование. Совпадающие команды позволяют воспроизвести на рабочей машине тот же дефект, который остановит слияние или публикацию.

## Сценарий защиты и ожидаемые результаты

1. Показать обычный PR с корректным изменением, успешный **DinD gates** и отчёты. После принятого релизного PR в `main` показать успешную публикацию и наличие полного SHA в списке тегов Registry. Сопоставить SHA в GitHub, теге и OCI-метке.
2. В отдельной демонстрационной ветке в `tests/test_logic.py` поменять ожидаемый объём `129.6` на `129.5` для размеров `40.5 × 3.2`. Отправить коммит и показать красный шаг **Tests and mutation checks**, отчёт JUnit и пропуск сборки. Закрыть демонстрационный PR без слияния. Блокировку публикации отдельно проверяют по сценарию ниже.
3. Для второй демонстрационной ветки создать специально сгенерированный маркер, который имитирует формат токена, без получения настоящего ключа GitHub.

   ```bash
   python3 -c 'import secrets; print("gh" + "p_" + secrets.token_hex(18))' > ci-demo-secret.txt
   git add ci-demo-secret.txt
   git commit -m "demo: add a synthetic secret marker"
   ```

   После push показать отказ **Search for secrets** и скрытое значение в отчёте. Закрыть PR без слияния.
4. В третьем демонстрационном PR изменить `tests/` или `Makefile`. Показать выделенный запрос review у владельца кода, отсутствие разрешения на слияние и правило, которое его блокирует. Даже если такой diff сохраняет зелёные тесты, для слияния нужен независимый review.

### Как показать блокировку публикации после ошибки

Используйте закрытый временный репозиторий для демонстрации и отдельный Registry со своими учётными данными и отдельным томом. В постоянный Registry публикация предусмотрена только для push в `main`, поэтому проверку положительного и отрицательного случаев нужно провести с одним и тем же типом события и веткой. В рабочем репозитории правила защиты остаются включёнными.

1. Перенесите чистый коммит ЛР5 в `main` временного репозитория без изменений workflow. Получите зелёные **DinD gates** и **Publish to local registry**. Запишите SHA, ссылку на запуск и строку с тегом из Registry.
2. Во временном репозитории измените ожидаемый объём по примеру выше и отправьте следующий коммит в его `main`. Поскольку событие такое же, красный **DinD gates** и `Publish to local registry: skipped` показывают, что запуск публикации остановило условие успешной приёмки. Проверьте отсутствие нового SHA и наличие предыдущего SHA в том же Registry. Сохраните ссылку на запуск, JUnit и вывод Registry без учётных данных.
3. Для отдельной пробы Gitleaks отмените дефектный коммит командой `git revert` во временном репозитории. Создайте синтетический маркер по примеру выше, отправьте коммит и сохраните ссылку на отказ и отредактированный отчёт. Значение маркера в отчёте должно быть скрыто.
4. Защиту веток покажите в рабочем репозитории. Откройте демонстрационный PR с удалением теста, отключением анализатора или снижением порога. Сохраните вывод обязательного согласования и состояние заблокированного слияния. Закройте PR без слияния.

## Материалы локальной защиты

В локальном проекте сводка прогона и журналы контрольных отказов сохраняются в
`reports/lr5-local/`. Покажите результаты стадий чистого запуска, JUnit
дефектного изменения, отчёт Gitleaks со скрытым маркером и список тегов Registry
до и после отказов. Свежий `make ci-verify` сохраняет отчёты в отдельный
каталог `reports/ci-…` и возвращает ошибку, если обязательный этап падает.
