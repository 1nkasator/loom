# Loom — Система оперативно-календарного планирования производства (APS)

**Loom** — клиент-серверное веб-приложение (и десктопная версия на PyQt5) для оперативного планирования производственных заказов, распределения технологических операций по рабочим сменам (08:00–16:00), минимизации штрафов за срыв дедлайнов и визуализации загрузки ресурсов на интерактивной диаграмме Ганта.

---

## Стек технологий
- **Язык:** Python 3.11+
- **Backend / REST API:** FastAPI, Uvicorn, Pydantic
- **База данных:** PostgreSQL (`psycopg2-binary`)
- **Frontend:** HTML5, CSS3, чистый JavaScript + **vis.js Timeline**
- **Оптимизация:** Конструктивные эвристики (`FIFO`, `EDD`, `SPT`, `LPT`, `WSPT`) + метаэвристика **Simulated Annealing (Имитация отжига)**
- **Desktop GUI (опционально):** PyQt5 (`main.py`)

---

## Структура проекта и расположение данных
- `app.py` — FastAPI-сервер, REST API и раздача веб-интерфейса.
- `static/index.html` — веб-интерфейс (диаграмма Ганта, управление заказами/ресурсами/техпроцессами, графики экспериментов).
- `database.py` — слой работы с PostgreSQL и парсинга CSV-файлов.
- `create_tables.sql` — DDL-скрипт создания таблиц и ограничений целостности БД.
- `benchmark.py` — движок планирования, эвристики приоритетов, генератор тестовых наборов данных.
- `optimizer.py` — алгоритм оптимизации расписания методом Имитации отжига (`Simulated Annealing`).
- `experiment_lab5.py` — скрипт подбора параметров и итогового эксперимента (5 запусков с разными `random.seed`).
- `data/` — папка с исходными CSV-файлами справочников и заказов:
  - `data/resources.csv` — штат сотрудников и станочный парк;
  - `data/products.csv` — номенклатура выпускаемых изделий;
  - `data/operations.csv` — маршрутные карты техпроцессов;
  - `data/orders.csv` — базовый пул производственных заказов;
  - `data/small/`, `data/medium/`, `data/large/` — сгенерированные тестовые наборы на 10, 30 и 50 заказов.

---

## Установка и настройка базы данных

### 1. Требования
- Установленный **Python 3.11+**
- Установленная СУБД **PostgreSQL** (версии 14–18)

### 2. Создание базы данных и пользователя в PostgreSQL
Выполните в pgAdmin (Query Tool) или `psql`:
```sql
CREATE USER loom_user WITH PASSWORD '1234';
CREATE DATABASE loom_bd OWNER loom_user;
GRANT ALL PRIVILEGES ON DATABASE loom_bd TO loom_user;
```
Для PostgreSQL 15+ в базе `loom_bd` дополнительно выдайте права на схему `public`:
```sql
GRANT ALL ON SCHEMA public TO loom_user;
```
*(Параметры подключения можно переопределить через переменные окружения `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`.)*

### 3. Установка зависимостей Python
```powershell
git clone https://github.com/1nkasator/loom.git
cd loom
python -m venv .venv1
.\.venv1\Scripts\activate
pip install -r requirements.txt
```

---

## Запуск приложения

### Веб-версия (FastAPI + vis.js Timeline)
```powershell
.\.venv1\Scripts\uvicorn.exe app:app --reload
```
При первом запуске сервер **автоматически** выполнит `create_tables.sql` и наполнит пустую базу исходными данными из папки `data/`.

После запуска откройте в браузере:
- Веб-интерфейс системы: `http://localhost:8000`
- Интерактивная документация REST API (Swagger UI): `http://localhost:8000/docs`

### Скрипты экспериментов и десктопная версия
- Итоговый эксперимент (подбор параметров + сравнение подходов на 10/30/50 заказах):
  ```powershell
  .\.venv1\Scripts\python.exe experiment_lab5.py
  ```
- Бенчмарк 5 правил приоритета:
  ```powershell
  .\.venv1\Scripts\python.exe benchmark.py
  ```
- Десктопное приложение (PyQt5):
  ```powershell
  .\.venv1\Scripts\python.exe main.py
  ```
