<p align="center">
  <img src="assets/banner.svg" alt="TikTok Autoscroll" width="100%">
</p>

<p align="center">
  <img alt="Python 3.9+" src="https://img.shields.io/badge/Python-3.9%2B-3776ab?style=flat-square&logo=python&logoColor=white">
  <img alt="Firefox BiDi" src="https://img.shields.io/badge/Firefox-BiDi-ff7139?style=flat-square&logo=firefoxbrowser&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-0f172a?style=flat-square&logo=windows11&logoColor=white">
  <img alt="MIT License" src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square">
</p>

**TikTok Autoscroll** — один Python-скрипт, который открывает ленту «Рекомендации» в отдельном окне Firefox и листает её как человек. Пауза каждый раз случайная, некоторые ролики досматриваются до конца, изредка ставятся лайки. Комментарии скрипт не пишет.

<p align="center">
  <img src="assets/card.svg" alt="TikTok Autoscroll: паузы 2.4–3.2 с, досмотр раз в 4–6 видео, лайк раз в 5–7 видео" width="760">
</p>

## Что делает

| Действие | Подробности |
| --- | --- |
| Листает вниз | Пауза перед следующим видео — **2.4–3.2 с**, каждый раз случайная |
| Досматривает | Раз в **4–6 видео** досматривает ролик до конца и только потом листает |
| Ставит лайк | Раз в **5–7 видео**, затем проверяет, что лайк встал. Уже лайкнутое не трогает |
| Ищет слова | «грею», «греть», «прогрев», «для прогрева» в описании → `logs/comments_queue.csv` |
| Не пишет комментарии | Скрипт только складывает найденные видео в CSV, текст ты пишешь сам |

## Запуск

Нужны Python 3.9+ и установленный Firefox. Больше ничего ставить не нужно.

1. Скачай репозиторий или сделай `git clone`.
2. Двойной клик по `run.cmd` (либо `python tiktok_bot.py`).
3. Первый запуск откроет отдельное окно Firefox с профилем в `profile\`. Куки TikTok подтягиваются из основного профиля Firefox; если просит войти — войди в этом окне, и профиль запомнит вход.

Остановить: **Ctrl+C** в консоли или `stop.cmd` (создаёт файл `STOP`, скрипт аккуратно выходит).

## Флаги

| Флаг | Что делает |
| --- | --- |
| `--minutes N` | Работать N минут и выйти |
| `--videos N` | Посмотреть N видео и выйти |
| `--scroll-min 2.4` / `--scroll-max 3.2` | Пауза перед листанием, секунды |
| `--like-min 5` / `--like-max 7` | Лайк раз в столько видео |
| `--watch-min 4` / `--watch-max 6` | Досмотр раз в столько видео |
| `--headless` | Без видимого окна |
| `--no-cookies` | Не переносить куки из основного профиля Firefox |
| `--probe` | Показать состояние страницы и выйти |

Примеры:

```bat
run.cmd --minutes 30
run.cmd --videos 100 --scroll-min 2 --scroll-max 4
run.cmd --like-min 8 --like-max 12
```

## Журналы

- `logs/session-ДАТА.log` — что происходило за запуск;
- `logs/actions.csv` — время, номер видео, действие, описание;
- `logs/comments_queue.csv` — видео, где нашлись ключевые слова;
- `logs/firefox.log` — вывод Firefox, если браузер не стартует.

В репозиторий не попадают `profile/`, `logs/`, `__pycache__/`, `firefox.pid` и `STOP` — они перечислены в `.gitignore`.

## Как это устроено

- `tiktok_bot.py` — логика ленты: клики, паузы, лайки, CSV.
- `bidi.py` — маленький клиент Firefox BiDi: запуск браузера, WebSocket-команды, поиск элементов.
- `run.cmd` / `stop.cmd` — запуск и остановка на Windows.

## Если что-то не так

- Окно Firefox открылось, но лента пустая или просит логин — войди в этом окне.
- Не видно кнопки лайка — TikTok иногда отдаёт упрощённый плеер; подвигай мышь по видео или перезапусти `run.cmd`.
- Вылезла капча — скрипт пишет «лента стоит»; реши капчу руками, и он поедет дальше.
- TikTok меняет разметку — селекторы иногда приходится обновлять.

Автолистание и лайки — это автоматизация действий в аккаунте. Она может нарушать правила TikTok и привести к ограничениям. Запускай на свой риск.

## Лицензия

MIT. См. [LICENSE](LICENSE).
