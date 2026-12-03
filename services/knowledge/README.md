# `al` — сервіс побудови графа знань та персональних роадмапів

Python-сервіс (Етап 1 / B1) для побудови тришарового субстрату знань у схемі `knowledge` PostgreSQL із PDF/EPUB, візуалізації HTML-звіту, побудови персонального роадмапу (тест рівня за змістом книги й правки повідомленням) та оцінки якості (`eval`) проти еталона.

## Вимоги й запуск

- Python 3.13+, `uv`
- Docker (PostgreSQL 17 з `pgvector`, образ `pgvector/pgvector:pg17`)
- Ключ `GEMINI_API_KEY` (платний Tier 1 або відкриті тексти суспільного надбання)

### 1. Запуск бази даних

З кореня репозиторію:

```bash
docker compose up -d postgres
```

Контейнер піднімається на порту `5433` і створює БД `al` (робоча) та `al_test` (тестова) зі схемами `knowledge` і `app` та розширеннями `vector`, `pg_trgm` (скрипти ініціалізації — `infra/postgres/initdb/`). Запуск сервісу, воркера й міграцій у контейнерах — [docs/deploy.md](../../docs/deploy.md).

### 2. Налаштування оточення і міграції

```bash
cd services/knowledge
cp .env.example .env
# Заповніть GEMINI_API_KEY у .env

uv sync
uv run alembic upgrade head
```

Змінні `.env`:
- `GEMINI_API_KEY` — ключ Gemini API (не комітиться, `.env` у `.gitignore`).
- `AL_DATABASE_URL` — за замовчуванням `postgresql+psycopg://al_knowledge:al_knowledge@localhost:5433/al`.
- `AL_TEST_DATABASE_URL` — за замовчуванням `postgresql+psycopg://al_knowledge:al_knowledge@localhost:5433/al_test`.
- `AL_LLM_MODE` — перемикач режиму викликів LLM/Embeddings: `batch` (50% знижка на `tree`, `chunk_index`, `extract`, `edges`) або `live` / `standard` (синхронні виклики без черги Batch API). Можна задавати в `.env` або разово перед командою: `AL_LLM_MODE=live uv run al build <path>`.

## Команди CLI (`uv run al ...`)

### Конвеєр побудови графа

- `al estimate <path> [--config configs/default.yaml]` — оцінка токенів і вартості по всіх 10 кроках без виклику API.
- `al build <path> [--config ...] [--force] [--dry-run] [--async]` — повний запуск конвеєра (`ingest → tree → chunk_index → extract → normalize → bind → edges → validate → ground → associate`). Якщо оцінка перевищує `limits.max_cost_usd`, потрібний `--force`. З `--async` кроки в режимі `mode: batch` (у [default.yaml](configs/default.yaml) це `tree`, `chunk_index`, `extract`, `edges`) ставлять запуск у статус `waiting` замість очікування на відповідь.
- `al poll <run_id> [--wait] [--dry-run]` — перевірити очікуючі задачі Gemini Batch API (`waiting_batch`) і продовжити конвеєр; з `--wait` чекає завершення поточної задачі.
- `al step <run_id> <step> [--dry-run] [--async]` — виконання або довиконання окремого кроку (ідемпотентні контрольні точки + кеш `llm_calls`).
- `al runs <book_id>` — список запусків книги і позначка активного.
- `al activate <run_id>` — призначити запуск активним для книги.
- `al report <run_id> [--out reports/<run_id>.html]` — згенерувати самодостатній HTML-звіт запуску (дерево, сфери/ОЗ, граф передумов, розірвані цикли, відхилені ОЗ, асоціативні ребра, таблиця вартості).

### Воронка (CLI), роадмап і правки

- `al funnel <run_id> [--out funnel.json] [--dry-run]` — інтерактивна воронка: шаблонні питання, відбір цілі (`select_targets`) і закриті тести на рівень з KST-виведенням.
- `al roadmap <run_id> --funnel funnel.json [--overrides overrides.json] [--out roadmap.json] [--md roadmap.md] [--dry-run]` — детермінована побудова етапів і тижневого розкладу + 1 LLM-виклик для оформлення.
- `al edit <run_id> --funnel funnel.json --overrides overrides.json "<повідомлення>" [--dry-run]` — розбір текстової правки, показ diff роадмапу і підтвердження `[y/N]`.

### Еталон і eval

- `al export <run_id> --out gold/<book>.yaml` — експорт канонічних сфер, ОЗ і всіх кандидатів передумов у редагований YAML.
- `al import-gold <run_id> <file.yaml>` — імпорт еталона як нового запуску з `gold_of_run_id` та `origin='author'`.
- `al eval <run_id> --gold <gold_run_id> [--out eval.md] [--dry-run]` — розрахунок Precision / Recall / F1 для сфер, ОЗ та передумов.
- `al compare-verifiers <gold_run_id> --generative gemini-3.5-flash-lite [--dry-run]` — порівняння `gemini-decision-1` із генеративною моделлю (F1, 10-bin ECE, вартість).

## HTTP-ендпоінт тесту рівня

HTTP-воронки (`funnel/*`) немає: тест рівня — `POST /v1/runs/{run_id}/quiz/batch` ([ADR-0022](../../docs/decisions/0022-test-rivnia-za-zmistom-pid-chas-obrobky.md)). Модуль `al/funnel` і CLI `al funnel` лишилися для експериментів.

- **Де працює:** у процесі API, поза чергою воркера, для запуску в будь-якому статусі, крім `failed` (409 `run_failed`); невідомий запуск — 404 `run_not_found`. Код — `src/al/api/quiz.py`, `src/al/quiz/`.
- **Вхід:** `goal`, `purpose?` (`exam` / `work` / `interest` / `other`), `history: [{anchor, stem, correct}]` (історія відповідей), `size` (1–8, типово 4), `first` (`true` для першого пакета).
- **Вихід** (`status`):
  - `ok` — `questions: [{id, anchor, section, stem, options[4], correct_index, quote}]`; `budget` лише при `first=true` (залишок ETA запуску ÷ `quiz.seconds_per_question`, обмежений `[quiz.min_questions; quiz.max_questions]`; без ETA або для `done` — `min_questions`);
  - `not_ready` — `retry_after` (секунди): розділи ще недоступні (PDF без закладок, поки не завершено крок `tree`);
  - `422 quiz_unavailable` (помилка, не `status`) — немає розділів або жодного валідного питання після повтору.
- **Якорі** (`anchor`) непрозорі для Laravel: `node:<uuid>` — вузол дерева `doc_nodes` (коли крок `tree` завершено); `toc:v1:<сторінка>:<sha1[:8]>` — закладка PDF / навігація EPUB, прочитана з файлу книги (sha1 нормалізованого заголовка). Історія з `toc:`-якорями перед вибором розділів перекладається в `node:`, якщо дерево вже готове.
- **Перевірка питань:** `quote` — підрядок тексту розділу, 4 різні варіанти, `correct_index` у [0; 3]; браковані відкидаються, при залишку < 2 — один повтор генерації. У dry-run (`AL_DRY_RUN=1`) кроки `quiz_sections` і `quiz_generate` детерміновані й безкоштовні.
- **`quiz` у роадмапі:** `POST /v1/runs/{run_id}/roadmap` і `/edits/preview` приймають `quiz: [{anchor, correct}]`. Python детерміновано (без LLM) рахує рівні сфер (`known` / `review` / `normal` / `focus`; пороги й множники — `roadmap.mastery` у конфігу) і повертає `Stage.marks {review, focus}` та `Roadmap.mastery {known, review, focus, answered, unresolved}`; `unresolved` — відповіді, чиї якорі не вдалося зіставити з вузлом дерева.

Контракт — [`docs/api/knowledge-v1.openapi.json`](../../docs/api/knowledge-v1.openapi.json).

## Тестування

### Офлайн-тести (фейкові клієнти, без викликів Gemini API)

```bash
cd services/knowledge
uv run pytest -v
uv run ruff check src tests
```

### Живі перевірки Gemini API (`@pytest.mark.live`)

За замовчуванням live-тести вимкнені через `addopts = "-m 'not live'"` у [pyproject.toml](pyproject.toml). Для запуску з реальним ключем:

```bash
cd services/knowledge
GEMINI_API_KEY=... uv run pytest -m live tests/llm -v
```
