# Постоянный стенд campus-app

[CI](../.github/workflows/ci.yml) проверяет push и PR. Отдельный [CD](../.github/workflows/cd.yml) на push в ветку GitFlow ждёт успешного CI по имени ветки и полному SHA. Тестовая доставка, откат, Ansible и инцидент выполняются на временной Ubuntu. PR из форка не получает задачу на ВМ. После слияния в develop или main тот же процесс автоматически обновляет [стенд ВМ](http://172.16.114.10:18080). Для первого запуска предусмотрено временное разрешение на один проверенный SHA. Оно удаляется после демонстрации.

## Как проверить

На Mac в сети VMware выполните следующие команды.

```bash
gh run list -R swelock/DevOps -w cd.yml -L 5
gh api repos/swelock/DevOps/actions/runners --jq '.runners[] | [.name,.status,.busy]'
curl -fsS http://172.16.114.10:18080/health
curl -fsS http://172.16.114.10:18080/version
```

Сверьте revision с SHA запуска CD. В задаче **Deploy and verify on campus-app** должны быть RELEASE_OK с digest и HEALTH_OK. На самой ВМ доступны дополнительные проверки.

```bash
systemctl is-enabled campus-actions
systemctl is-active campus-actions
sudo journalctl -u campus-actions -n 20 --no-pager
sudo docker ps --filter label=com.docker.compose.project=campus-vm
sudo python3 -I /opt/campus-release/release.py verify
sudo cat /opt/campus-release/state.json
```

Для возврата после двух успешных доставок выполните на ВМ `sudo python3 -I /opt/campus-release/release.py rollback`, затем verify и проверку версии. При провале проверки нового образа release.py самостоятельно возвращает предыдущую принятую версию. ЛР2 на порту 8000 и ЛР4 на 8080 используют свои данные. Новый проект campus-vm имеет собственный том и закрытую БД. Настройки и пароли находятся на ВМ за правами root. Для добавления пользователя используйте `sudo docker exec -it campus-vm-app1-1 flask --app campus create-user operator` и интерактивный ввод пароля.

## Путь образа и ограничения

1. Проверки CI, сборка x64 и сканирование проходят в DinD. CD получает артефакт из конкретного зелёного запуска. На Ubuntu ARM64 в GitHub параллельно с временным стендом собирается и сканируется нативный образ для VMware.
2. Только после двух успешных задач отдельный раннер GitHub подписывает SHA коммита, SHA256 архива и номер запуска ключом GitHub Environment `campus-vm`. Этот ключ не передаётся на локальную ВМ.
3. Служба `campus-actions` получает готовый архив и подпись. Пользователь campus-actions не входит в группы sudo и docker. На ВМ не выполняются checkout, сборка и сценарии из PR. Доступ к локальной сети для службы ограничен systemd. У внешних участников запуск workflow из форка требует подтверждения. Не разрешайте задания для локального раннера из недоверенных веток.
4. Ограниченный ключ SSH на loopback разрешает одну команду. До загрузки образа она проверяет подпись, номер выпуска и контрольную сумму. Проверенный образ загружается в закрытый TLS Registry на 127.0.0.1:5000. Приложение разворачивается по digest с проверкой обеих реплик, входа, CRUD, сводки и очистки тестовых данных. Конфигурация Compose на ВМ управляется отдельно, её изменение требует проверки администратором.
5. Если ВМ выключена, задача ждёт доступного раннера. После включения служба стартует автоматически. Повторный запуск CD проверяет актуальность SHA и блокирует устаревшую доставку. Проверяйте свободное место через `df -h /` и `sudo docker system df`. Храните образы текущей и предыдущей версии.

## Установка на чистой ВМ

Подготовьте Ubuntu 24.04 ARM64 с установленными Docker, Compose v2 с поддержкой !override, Python 3, python3-bcrypt, openssh-server, curl, jq, openssl и sudo. В [установщике](../deploy/runner/install.sh) указан адрес учебной сети 172.16.114.10. Для другой сети замените его. Проверьте владельца репозитория в [ограничителе](../deploy/runner/guard.sh).

1. Создайте GitHub Environment campus-vm, разрешите только ветки main и develop. Сгенерируйте отдельную пару Ed25519 для подписи. Закрытую часть передайте через `gh secret set CAMPUS_SIGNING_KEY --env campus-vm`, открытую установите как `/var/lib/campus-bootstrap/signing.pub` на ВМ. Никогда не загружайте в Git закрытый ключ и файлы регистрации раннера.
2. Скачайте официальный архив actions/runner для Linux ARM64 из Settings → Actions → Runners. Сверьте SHA256 с опубликованным GitHub значением и положите архив в `/var/lib/campus-bootstrap/runner.tar.gz`. Из проверенной копии проекта выполните `sudo bash deploy/runner/install.sh`.
3. В /opt/campus-actions от пользователя campus-actions выполните `./config.sh --url https://github.com/swelock/DevOps --name campus-app-arm64 --labels campus-delivery`. Одноразовый токен регистрации вводится по запросу. Службу запускает `sudo systemctl enable --now campus-actions`. Проверьте статус online и установите переменную репозитория CAMPUS_VM_ENABLED=true.
4. Включите обязательное подтверждение для всех внешних участников. Не передавайте раннеру ключи администратора. Приватный ключ транспорта на ВМ разрешает только приём подписанных пакетов. Защита веток, проверка SHA и подпись дополняют друг друга.
