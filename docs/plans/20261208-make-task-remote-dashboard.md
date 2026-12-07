# make-task: дашборд вне agterm — `mt watch` и `mt serve`

## Overview

- Прогон make-task сейчас виден только в оверлее agterm. Нужно видеть его из Rex (в том числе с iPad
  по удалённой сессии) и в обычном браузере (Mac, iPad по WireGuard, Mac = `10.0.0.2`).
- Два независимых куска: `mt watch` — текстовый дашборд в панели терминала, автозапуск в панели Rex
  из `mt init`; `mt serve` — HTTP-сервер только для чтения над `~/.local/state/make-task/`, браузерный
  режим `dashboard.html`, страница всех прогонов (`index.html` + `index.js`) и адрес дашборда в выводе.
- Формат данных прогона (`state.json`, `state.js`, `artifacts/<id>.js`) не меняется.
- Спецификация: `docs/superpowers/specs/2026-12-08-make-task-remote-dashboard-design.md` (лежит в этой
  ветке). Её раздел «Не делаем пока» не делаем.

## Context (from discovery)

- `skills/make-task/scripts/mt` (Python, uv script, ~5000 строк): `cmd_init` (≈стр. 811) копирует
  `dashboard.html` и пишет `viewer-<tab>.html`, в agterm открывает оверлей (`open_dashboard`);
  `save()` пишет `state.json` и `state.js` атомарно; `state_root()`, `config_root()`; `warn()`;
  `build_parser()` в конце файла; usage в docstring модуля.
- `skills/make-task/assets/dashboard.html`: кнопки файлов (`FILES`, `fileButton`, `openArgs`),
  Close/Expand/Agent, обработчик кликов шлёт `agterm.request('session.overlay.open', …)`; без
  `window.agterm` клики сейчас ничего не делают. `viewer.html` от agterm не зависит (только цвета).
- Тесты: `skills/make-task/tests/` — `conftest.py` (autouse `isolate`: убирает `AGTERM_*`/`MT_*`,
  `MT_STATE_HOME`/`MT_CONFIG_HOME` в `tmp_path`, фейковый `agtermctl` на PATH), `test_agterm.py`
  (`run_page`, `base_state`, node со stub DOM), `test_viewer.py` (статические проверки страниц:
  нет `fetch(`, нет внешних `<script src>`, нет объявленных `--agterm-*`), `test_state.py`,
  `test_skill_md.py`.
- Правила правки скилла: `skills/make-task/CLAUDE.md`. Тесты:
  `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`.
- Окружение: Rex задаёт `TERM_PROGRAM=rex`, `REX_BLOCK=block:<uuid>`; `rex split -b BLOCK
  --focus=false --json --label L -- CMD…` создаёт блок (без `--keep-open` блок закрывается, когда
  команда выходит); `rex block close BLOCK` закрывает блок.

## Development Approach

- **testing approach**: Regular (код, затем тесты в той же задаче)
- complete each task fully before moving to the next
- make small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- run tests after each change
- maintain backward compatibility: старые прогоны (их скопированный `dashboard.html`, нет новых ключей
  в `state.json`) должны открываться и не ломать `mt`

## Testing Strategy

- unit-тесты pytest для каждой задачи; страницы — в node со stub DOM (`run_page`); сервер — реальный
  `ThreadingHTTPServer` на `127.0.0.1` со свободным портом внутри теста, без автозапуска.
- Тесты никогда не трогают живой терминал и не поднимают долгоживущих процессов: conftest ставит
  `MT_SERVE_AUTOSTART=0` и убирает `TERM_PROGRAM`, `REX_*`.

## Progress Tracking

- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix

## Solution Overview

- **Конфиг сервера** `<config root>/serve.json`: `{"listen": [...], "port": 8733, "autostart": true}`,
  всё необязательно. Без файла: `listen = ["127.0.0.1"]`, порт 8733. `127.0.0.1` добавляется всегда.
  Принимаются только IPv4 (`ipaddress.IPv4Address`); `0.0.0.0`, IPv6, пустая строка и не-IP — ошибка
  конфига (`MtError` с понятным текстом). Решение пользователя: адреса только явным списком,
  автоопределения интерфейсов нет.
- **`mt serve`**: один процесс на машину, по `ThreadingHTTPServer` на каждый адрес в своём потоке;
  корень — `state_root()`. `127.0.0.1` не привязался → exit 1. Другой адрес не привязался (WireGuard
  выключен) — строка в stderr, фоновая повторная попытка раз в 30 с, первая удача пишется в лог.
  Маркер сообщает реально привязанные адреса; `dashboard_urls` везде строятся из них, а не из конфига.
- **Проверка `Host`** (защита от DNS rebinding из браузера на Mac): запрос с `Host`, не равным
  `<привязанный адрес>:<port>` или `localhost:<port>`, получает 421 Misdirected Request.
- **Чужой сайт** (подключение `index.js`/`state.js`/`artifacts/<id>.js` тегом `<script>` со страницы
  другого сайта): 403, если `Sec-Fetch-Site` не `same-origin`/`none` и `Sec-Fetch-Mode` не `navigate`;
  без `Sec-Fetch-Site` (любой браузер на plain-http адресе из `listen`, старые браузеры) — если `Origin`
  или `Referer` называют другой хост (кроме `/` и `*.html`), а для файла, отдаваемого как JavaScript, —
  ещё и когда ни `Origin`, ни `Referer` не называют этот хост: чужая страница может убрать оба заголовка
  (тег `<script>` не шлёт `Origin`, `referrerpolicy="no-referrer"` убирает `Referer`), поэтому их
  отсутствие скрипт не пропускает. Свои страницы грузят скрипты с того же origin и шлют `Referer`;
  проба `mt` запрашивает `/.mt-serve` (JSON) и заголовков не требует. Прочие файлы чужая страница
  прочитать не может (нет CORS, `nosniff`).
- **Индекс прогонов**: `index.json` (словарь run id → сводка) и `index.js` (`window.mtIndex(<json>)`)
  в корне. Обновляет `save()` под `fcntl.flock` (`<root>/index.lock`), только когда сводка изменилась.
- **`assets/index.html`** — страница всех прогонов; `mt init` копирует её в корень.
- **Браузерный режим `dashboard.html`** — по наличию `window.agterm`.
- **`mt watch`** — ANSI-перерисовка кадра из `state.json`; `--once` — один кадр без ANSI.
- **Rex**: `mt init` открывает `mt watch` в соседнем блоке.
- Вся UI-часть (сервер, индекс, Rex) только предупреждает и никогда не валит workflow-команды `mt`.

## Technical Details

- Сводка прогона в индексе: `id` (имя каталога), `title`, `repo`, `branch`, `phase` (id идущей фазы
  или последней законченной), `activity`, `now_kind`, `error`, `final_status`, `started`, `finished`,
  `tasks_done`, `tasks_total`. Ключей может не быть в старых прогонах — `.get()` везде.
- Нет или битый `index.json` → полная пересборка по всем `<root>/*/state.json` (нечитаемые пропустить).
  Под замком — записи, у которых `<root>/<id>/state.json` больше нет, удаляются.
- Замок индекса — неблокирующий `fcntl.flock(LOCK_EX | LOCK_NB)` с опросом и сроком ~2 с, как
  `dir_lock`; не взят → предупреждение и пропуск. Прогон, чей каталог не лежит прямо в `state_root()`
  (`--run` на чужой каталог), не индексируется.
- Маршруты сервера (строка запроса `?…` отбрасывается до разбора пути):
  - `GET /.mt-serve` → `{"mt_serve": 1, "pid": <pid>, "listen": [<привязанные адреса>], "port": N}`
    (`application/json`);
  - `GET /` → `<root>/index.html`;
  - `GET /<run>/wrapup/<rel>` → файл из каталога страницы `wrapup` (запись `artifacts` с `id ==
    "wrapup"`, поле `html` или `source`, как его пишет `artifact wrapup`) в `<root>/<run>/state.json`;
  - иначе — статический файл под корнем.
  - Отказы: не GET/HEAD → 405; сегмент пути с точкой в начале, `..`, каталог (кроме `/`), файла нет,
    `realpath` вне своей базы (корня или каталога wrapup) → 404. Заголовки: `Cache-Control: no-store`,
    `X-Content-Type-Options: nosniff`, тип из `mimetypes` (`.js` → `text/javascript`, `.json` →
    `application/json`, `.html` → `text/html; charset=utf-8`). В лог (stderr) — только ответы не 2xx/304
    и события привязки; `serve.log` открывается заново (`"w"`) при каждом запуске. Ctrl+C → выход 0
    без трейсбека.
- Автозапуск в `mt init`: `serve_config()`; если `MT_SERVE_AUTOSTART=0` или `autostart: false` →
  `serve: "off"`; иначе проба маркера через `http.client.HTTPConnection("127.0.0.1", port,
  timeout=0.5)` (без прокси) → `running`; не отвечает → `subprocess.Popen([sys.executable,
  str(Path(__file__).resolve()), "serve"], cwd=state_root(), start_new_session=True,
  stdin=DEVNULL, stdout/stderr → <root>/serve.log)` (тот же интерпретатор с
  зависимостями uv) и ожидание маркера до ~2 с → `started` или `failed` (+ предупреждение). Порт занят
  не нашим сервером (ответ без маркера) → `failed` с предупреждением.
- `init` выводит `serve` и `dashboard_urls` (`http://<addr>:<port>/<run id>/dashboard.html` на каждый
  адрес из `listen` маркера, `127.0.0.1` первым; пусто при `off`/`failed`), `status` печатает
  `dashboard_urls` (заново по маркеру; сервер не отвечает → пусто).
- Браузерный режим `dashboard.html` (нет `window.agterm`): кнопки Design/Plan/Progress/Review/Stats,
  ссылка на план в фазе Plan и «Open live review» в блоке живого раунда —
  `<a class="file" href="viewer-<id>.html" target="_blank">`; Wrapup —
  `wrapup/<имя файла>` при `location.protocol` http(s), иначе `file://` + путь; Changes, Close,
  Expand, Agent не рисуются; при http(s) в шапке ссылка «All runs» на `/`. В agterm разметка и
  поведение не меняются.
- `mt watch`: кадр — заголовок; `repo · branch · worktree/in place`; адреса дашборда, если сервер
  отвечает (проба раз в ~10 с, не каждый кадр); строка «сейчас» (`✓ <final_status>`, `! <error>`,
  `? <activity>` при `now_kind == wait`, иначе `▸ <activity>`) и общая длительность; фазы со статусом
  (`✓`, `▸`, `·`, `–` skipped) и длительностью; в exec — `✓ done/total` и текущая задача
  `Task <n> · <title>`; в review — по раунду `r<n> <verdict>` и счётчики `unresolved`/`deferred`;
  последние 6 непустых строк файла `progress_path`. Все строки обрезаются по ширине терминала
  (`shutil.get_terminal_size`). Перерисовка: `\x1b[H\x1b[2J` + кадр, только если кадр изменился;
  период `--interval` (по умолчанию 1,5 с); `KeyboardInterrupt` → выход 0; после конца прогона
  продолжает показывать финальный кадр. Нечитаемый `state.json` — строка ошибки в кадре, не падение.
- Rex в `mt init` (не в agterm; `TERM_PROGRAM == "rex"`, `REX_BLOCK` задан, `rex` на PATH):
  файл `<root>/rex-watch-<REX_BLOCK, не [A-Za-z0-9_-] → ->` хранит id прошлого watch-блока →
  `rex block close <id>` (ошибка игнорируется; id, равный текущему `REX_BLOCK`, не закрывается
  никогда); `rex split -b <REX_BLOCK> --focus=false --json --label make-task -- <sys.executable>
  <путь к mt> --run <run> watch` (тот же интерпретатор, что у сервера: uv может быть на PATH только
  из `.zshrc`; таймаут ~10 с); id нового блока — поле `block_id` из JSON; запасной разбор —
  `block:[0-9a-f-]+`, кроме значения, равного `REX_BLOCK`; id не найден → предупреждение, файл не
  пишется (реальный `rex split --json` отдаёт `anchor_id` и список `block_ids`, а не `block_id`: id берётся
  первым из `block_ids`, затем `block_id`, затем из текста). id → в этот файл и в `state.rex_watch_block`.
  Ошибки — в `warnings`. Перед написанием
  фейка исполнитель один раз снимает реальный вывод `rex split --focus=false --json -- true` и
  повторяет его форму в фейке.

## What Goes Where

- **Implementation Steps**: код `mt`, страницы, тесты, SKILL.md/README/CLAUDE.md скилла.
- **Post-Completion**: ручная проверка с iPad и в Rex, `serve.json` пользователя.

## Implementation Steps

### Task 1: Индекс прогонов и страница всех прогонов

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Create: `skills/make-task/assets/index.html`
- Create: `skills/make-task/tests/test_index.py`
- Modify: `skills/make-task/tests/test_viewer.py` (статические проверки для `index.html`)

- [x] в `mt`: `run_summary(run, state)`, `write_index(root, run_id, summary)` (неблокирующий flock на
      `index.lock` со сроком ~2 с, пересборка без/при битом `index.json`, удаление записей без
      `state.json`, запись `index.json` и `index.js` только при изменении, прогон вне `state_root()`
      не индексируется), вызов из `save()` через обёртку, которая ловит любые ошибки и только предупреждает
- [x] `index_js(index)` в стиле `script_json` (ASCII, экранированные `<`, `>`, `&`)
- [x] `assets/index.html`: таблица прогонов (проект, задача, фаза, статус, начало, длительность), новые
      сверху, строка — ссылка на `<run>/dashboard.html`; переподключает `index.js` раз в 1,5 с через
      `<script src>`; все строки экранируются; цвета — `--agterm-*` с запасными значениями, как в
      `dashboard.html`
- [x] `mt init` копирует `assets/index.html` в корень (ошибка — предупреждение)
- [x] тесты (`test_index.py`): сводка при `save`, нет лишней записи при той же сводке, пересборка без
      `index.json` и с битым, удалённый прогон уходит из индекса, старый прогон без ключей, занятый замок →
      предупреждение и команда успешна, `--run` вне корня не индексируется, `init` кладёт `index.html`
- [x] тест страницы `index.html` в node (stub DOM, как `run_page`): строки, экранирование, порядок
- [x] статические проверки `test_viewer.py`/`test_agterm.py` распространить на `index.html`
- [x] run tests - must pass before task 2

### Task 2: `mt serve` — конфиг и HTTP-сервер только для чтения

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_serve.py`

- Create: `skills/make-task/tests/test_serve.py`

- [x] `serve_config()`: чтение `<config root>/serve.json`, значения по умолчанию, проверка адресов
      (только IPv4) и порта, `127.0.0.1` всегда первым
- [x] обработчик (`BaseHTTPRequestHandler`): проверка `Host` (421), маршруты `/.mt-serve` (с привязанными
      адресами), `/`, `/<run>/wrapup/<rel>`, статика под корнем; строка запроса отбрасывается; отказы
      404/405, контроль `realpath`, заголовки из Technical Details; лог только не-2xx
- [x] `cmd_serve`: по `ThreadingHTTPServer` (daemon_threads) на адрес в потоках, `127.0.0.1` не
      привязался → exit 1, другие — stderr и повтор раз в 30 с; Ctrl+C → 0; парсер `serve` и usage
- [x] тесты (сервер в потоке на `127.0.0.1:<свободный порт>`): 200 для `dashboard.html`/`state.js`/
      `state.js?123`/`index.html` по `/`, HEAD без тела, `Content-Type` `.js`/`.html` и `nosniff`, маркер;
      404 для `..`, `%2e%2e`, dot-сегмента, каталога, отсутствующего файла, симлинка наружу; 405 для POST;
      421 для `Host: evil.example:<port>`, 200 для `localhost:<port>`; wrapup из каталога страницы и 404
      для выхода из него; `Cache-Control`
- [x] тесты привязки: недоступный адрес (`192.0.2.1`) не валит сервер, маркер без него; `serve_config`:
      без файла, со списком, `0.0.0.0` → ошибка, IPv6 → ошибка, битый JSON → ошибка
- [x] run tests - must pass before task 3

### Task 3: Автозапуск сервера из `mt init` и адреса дашборда

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/conftest.py`
- Modify: `skills/make-task/tests/test_serve.py`

- [x] conftest: `MT_SERVE_AUTOSTART=0` после очистки `MT_*`; убрать `TERM_PROGRAM` и `REX_*`
- [x] `ensure_server(state)` в `mt init`: проба маркера, отсоединённый запуск, ожидание, ключи `serve` и
      `dashboard_urls` в state и в выводе init; ошибки — `warnings`
- [x] `status` печатает `dashboard_urls`
- [x] тесты: `MT_SERVE_AUTOSTART=0` → `off`, пустые адреса, ничего не запущено; `autostart: false` в
      конфиге → `off`; уже работающий сервер (тестовый на свободном порту в `serve.json`) → `running` и
      адреса из его маркера (непривязанного адреса нет); занятый чужим порт → `failed` + предупреждение;
      запуск подменённой командой (monkeypatch точки запуска) → `started`
- [x] тесты `status`: сервер отвечает → `dashboard_urls`; не отвечает → пусто
- [x] run tests - must pass before task 4

### Task 4: Браузерный режим `dashboard.html`

**Files:**
- Modify: `skills/make-task/assets/dashboard.html`
- Modify: `skills/make-task/tests/test_agterm.py`

- [x] без `window.agterm`: файловые кнопки, ссылка плана и «Open live review» — `<a href="viewer-<id>.html">`, недоступные
      остаются disabled-кнопками; Wrapup — ссылка (`wrapup/<имя>` по http(s), `file://` путь иначе)
- [x] без `window.agterm`: не рисовать Changes, Close, Expand, Agent; по http(s) — ссылка «All runs» на `/`
- [x] в agterm разметка и поведение прежние (существующие тесты `test_agterm.py` проходят без правок)
- [x] тесты в `run_page` без `agterm` (harness: флаг без `window.agterm` и задаваемый `location.protocol`):
      ссылки (включая «Open live review»), скрытые кнопки, Wrapup по http и по file, «All runs» только
      по http, экранирование href
- [x] run tests - must pass before task 5

### Task 5: `mt watch`

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Create: `skills/make-task/tests/test_watch.py`

- [x] `watch_frame(state, width, urls, progress_lines, now)` — чистая функция кадра по Technical Details
- [x] `cmd_watch`: цикл с `--interval`, перерисовка только при изменении, проба сервера раз в ~10 с,
      `KeyboardInterrupt` → 0, нечитаемый `state.json` → строка ошибки; `--once` — один кадр без ANSI;
      парсер и usage
- [x] тесты `watch_frame`/`watch --once` на фикстурах state: brainstorm, exec с задачами (`✓ 2/5`,
      текущая задача), review с раундами и счётчиками, ошибка, ожидание ответа, финиш, старый прогон
      без ключей, обрезка по ширине, хвост прогресса
- [x] тест: `watch --once` на битом `state.json` печатает ошибку и выходит 0
- [x] тест цикла `cmd_watch` (monkeypatch `time.sleep`, на N-м тике `KeyboardInterrupt`): неизменный
      state → одна перерисовка, выход 0, проба сервера не чаще раза в ~10 с, битый `serve.json` не валит
- [x] run tests - must pass before task 6

### Task 6: Автозапуск `mt watch` в панели Rex

**Files:**
- Modify: `skills/make-task/scripts/mt`
- Modify: `skills/make-task/tests/test_watch.py`

- [x] `open_rex_watch(run, state)` в `mt init` по Technical Details (только вне agterm), ключ
      `rex_watch_block` в state, файл `rex-watch-<block>` в корне
- [x] снять реальный вывод `rex split --focus=false --json -- true` и повторить его форму в фейке
      (⚠️ поля `block_id` нет: реальный вывод — `{"anchor_id", "block_ids": [...], "split_ids", "revision"}`;
      id нового блока берётся из `block_ids`, `block_id` и разбор текста — запасные)
- [x] тесты с фейковым `rex` на PATH (пишет argv в лог, отвечает JSON): аргументы `split` (с
      `sys.executable` и путём к `mt`), закрытие прошлого блока из того же `REX_BLOCK`, другой `REX_BLOCK`
      не трогается, JSON, где первым стоит id якоря, — записан `block_id` нового блока, id якоря не
      записывается и не закрывается, ошибка `rex` → предупреждение и init успешен, вне Rex и в agterm
      `rex` не вызывается
- [x] run tests - must pass before task 7

### Task 7: Документация скилла

**Files:**
- Modify: `skills/make-task/SKILL.md`
- Modify: `skills/make-task/README.md`
- Modify: `skills/make-task/CLAUDE.md`
- Modify: `skills/make-task/scripts/mt` (docstring)

- [x] SKILL.md Start step 2: ключи `serve`, `dashboard_urls`; сказать пользователю адрес дашборда; в Rex —
      панель `mt watch`; Completion step 6: адрес дашборда в финальном отчёте; раздел «Outside agterm»:
      `mt watch`, `mt serve`, `serve.json`
- [x] docstring `mt`: watch, serve, индекс, Rex, `MT_SERVE_AUTOSTART`
- [x] README: как смотреть прогон из браузера/Rex, `serve.json` с примером для WireGuard
- [x] CLAUDE.md скилла: `index.html` среди страниц, тесты не поднимают сервер и не трогают Rex
- [x] `test_skill_md.py` и остальные тесты проходят
- [x] run tests - must pass before task 8

### Task 8: Verify acceptance criteria

- [x] verify all requirements from Overview are implemented (оба куска, ссылка в выводе)
- [x] verify edge cases: WireGuard-адрес не привязывается, старый прогон, нет `rex`, нет `node`
- [x] run full test suite: `uv run --with pytest --with markdown-it-py --with mdit-py-plugins --with pyyaml pytest skills/make-task/tests -q`
- [x] ручная проверка: `mt serve` на свободном порту с временным `MT_STATE_HOME`, `curl` маркера и страницы;
      `mt watch --once` на реальном прогоне

### Task 9: [Final] Update documentation

- [x] update README.md if needed
- [x] update CLAUDE.md if new patterns discovered (skills/make-task/CLAUDE.md already covers them since task 7; no root CLAUDE.md)
- [x] move this plan to `docs/plans/completed/` (skipped - the orchestrator moves the plan at the end)

## Post-Completion

**Manual verification**:
- с iPad по WireGuard открыть `http://10.0.0.2:8733/` после записи `serve.json` с `"listen": ["10.0.0.2"]`
- в Rex запустить make-task и проверить, что блок `mt watch` открылся и заменяется при следующем прогоне
