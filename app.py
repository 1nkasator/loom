import csv
import io
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime
from typing import List, Optional, Dict, Any

from fastapi import FastAPI, HTTPException, UploadFile, File, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import database
import benchmark
import optimizer


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    """При старте сервера автоматически проверяем и наполняем БД из CSV при необходимости."""
    try:
        database.init_from_csv("data", force_reload=False)
    except Exception as exc:
        print(f"[WARN] Ошибка автоинициализации БД при старте: {exc}")
    yield


app = FastAPI(
    title="LOOM Manufacturing Scheduling API",
    description="REST API и веб-платформа оперативно-календарного планирования производства",
    version="2.0.0",
    lifespan=lifespan
)

# Монтируем статические файлы для веб-интерфейса
os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


# ===================== Pydantic-схемы валидации =====================

class ResourceCreate(BaseModel):
    name: str = Field(..., examples=["Токарно-винторезный станок 16К20"])
    type: str = Field(..., examples=["токарный станок"])
    category: str = Field(..., examples=["станок"], description="'сотрудник' или 'станок'")
    priority: int = Field(default=1, ge=1, le=100)


class ProductCreate(BaseModel):
    name: str = Field(..., examples=["Муфта зубчатая"])
    description: Optional[str] = Field(default="", examples=["Узел передачи крутящего момента"])


class OperationCreate(BaseModel):
    step_number: int = Field(..., ge=1, examples=[1])
    name: str = Field(..., examples=["Токарная обработка"])
    duration: int = Field(..., ge=1, le=8, examples=[2])
    required_emp_type: str = Field(..., examples=["токарь"])
    required_mach_type: Optional[str] = Field(default=None, examples=["токарный станок"])


class OrderCreate(BaseModel):
    order_number: str = Field(..., examples=["ЗАК-2026-999"])
    product_id: int = Field(..., examples=[1])
    priority: int = Field(default=1, ge=1, le=100)
    quantity: int = Field(default=1, ge=1)
    start_time: datetime = Field(..., examples=["2026-10-01T08:00:00"])
    deadline: datetime = Field(..., examples=["2026-10-02T16:00:00"])
    penalty_per_hour: float = Field(default=0.0, ge=0.0)
    weight: int = Field(default=1, ge=1, le=5)


class ScheduleRunRequest(BaseModel):
    rule: str = Field(default="FIFO", description="Метод: FIFO, EDD, SPT, LPT, WSPT, LEGACY, ANNEALING")
    time_limit: Optional[float] = Field(default=3.5, ge=0.1, le=60.0, description="Лимит времени для алгоритма отжига (сек)")
    initial_temp: Optional[float] = Field(default=50000.0, ge=1.0, le=1000000.0)
    cooling_rate: Optional[float] = Field(default=0.997, ge=0.8, le=0.9999)
    max_iterations: Optional[int] = Field(default=4000, ge=10, le=50000, description="Лимит итераций для отжига")


# ===================== ВСПОМОГАТЕЛЬНЫЙ РАСЧЕТ СТАТИСТИКИ =====================

def compute_schedule_stats() -> Dict[str, Any]:
    """Рассчитывает KPI расписания и загрузку каждого ресурса в % по данным из БД."""
    items = database.get_last_schedule()
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Расписание еще не сформировано"
        )

    all_resources = database.get_resources(only_active=True)
    order_end_times: Dict[int, datetime] = {}
    order_meta: Dict[int, Dict[str, Any]] = {}
    busy_hours: Dict[int, float] = {r["id"]: 0.0 for r in all_resources}

    min_start: Optional[datetime] = None
    max_end: Optional[datetime] = None

    for it in items:
        if not it.get("is_success", True):
            continue
        st = it["start_time"]
        et = it["end_time"]
        dur_h = (et - st).total_seconds() / 3600.0

        if min_start is None or st < min_start:
            min_start = st
        if max_end is None or et > max_end:
            max_end = et

        oid = it["order_id"]
        if oid not in order_end_times or et > order_end_times[oid]:
            order_end_times[oid] = et
        order_meta[oid] = {
            "deadline": it["deadline"],
            "penalty_per_hour": float(it.get("penalty_per_hour") or 0.0),
            "weight": int(it.get("weight") or 1),
        }

        emp_id = it.get("employee_id")
        if emp_id in busy_hours:
            busy_hours[emp_id] += dur_h

        mach_id = it.get("machine_id")
        if mach_id and mach_id in busy_hours:
            busy_hours[mach_id] += dur_h

    total_penalty = 0.0
    overdue_count = 0
    max_lateness = 0.0

    for oid, end_t in order_end_times.items():
        meta = order_meta[oid]
        if end_t > meta["deadline"]:
            lateness = (end_t - meta["deadline"]).total_seconds() / 3600.0
            if lateness > 0:
                overdue_count += 1
                total_penalty += lateness * meta["penalty_per_hour"] * meta["weight"]
                if lateness > max_lateness:
                    max_lateness = lateness

    if min_start and max_end:
        horizon_days = max(1, (max_end.date() - min_start.date()).days + 1)
    else:
        horizon_days = 1

    avail_hours = horizon_days * 8.0

    resource_utilization = []
    # Сначала станки, затем сотрудники
    sorted_res = sorted(all_resources, key=lambda r: (0 if r["category"] == "станок" else 1, r["id"]))
    for r in sorted_res:
        b_h = round(busy_hours.get(r["id"], 0.0), 1)
        pct = round(min(100.0, (b_h / avail_hours) * 100.0), 1) if avail_hours > 0 else 0.0
        resource_utilization.append({
            "id": r["id"],
            "name": r["name"],
            "category": r["category"],
            "type": r["type"],
            "busy_hours": b_h,
            "available_hours": avail_hours,
            "utilization_pct": pct
        })

    return {
        "total_penalty": round(total_penalty, 2),
        "overdue_count": overdue_count,
        "total_orders": len(order_end_times),
        "max_lateness": round(max_lateness, 2),
        "makespan": max_end.strftime("%d.%m %H:%M") if max_end else "—",
        "horizon_days": horizon_days,
        "available_hours_per_resource": avail_hours,
        "resource_utilization": resource_utilization
    }


# ===================== ГЛАВНАЯ СТРАНИЦА (WEB UI) =====================

@app.get("/", response_class=HTMLResponse, summary="Главная страница веб-интерфейса")
def index():
    html_path = os.path.join("static", "index.html")
    if os.path.exists(html_path):
        with open(html_path, "r", encoding="utf-8") as f:
            return HTMLResponse(
                content=f.read(),
                headers={"Cache-Control": "no-store, no-cache, must-revalidate"}
            )
    return HTMLResponse(content="<h1>Веб-интерфейс Loom загружается...</h1>")


# ===================== ЭНДПОИНТЫ API: РЕСУРСЫ =====================

@app.get("/api/resources", summary="Получить список всех ресурсов")
def get_resources():
    return database.get_resources()


@app.post("/api/resources", status_code=status.HTTP_201_CREATED, summary="Добавить ресурс")
def add_resource(res: ResourceCreate):
    cat = res.category.strip().lower()
    if cat not in ["сотрудник", "станок"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Категория ресурса должна быть 'сотрудник' или 'станок'"
        )
    new_id = database.insert_resource(
        name=res.name.strip(),
        category=cat,
        type_=res.type.strip(),
        priority=res.priority,
        is_active=True
    )
    return {"id": new_id, "name": res.name, "category": cat, "type": res.type, "priority": res.priority}


@app.delete("/api/resources/{res_id}", summary="Удалить ресурс")
def delete_resource_endpoint(res_id: int):
    resources = database.get_resources(only_active=False)
    if not any(r["id"] == res_id for r in resources):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Ресурс с ID {res_id} не найден")
    try:
        database.delete_resource(res_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Нельзя удалить ресурс, пока он задействован в текущем расписании: {exc}"
        )
    return {"status": "success", "message": f"Ресурс {res_id} успешно удален"}


# ===================== ЭНДПОИНТЫ API: ИЗДЕЛИЯ И ОПЕРАЦИИ =====================

@app.get("/api/products", summary="Получить список всех изделий")
def get_products():
    return database.get_products()


@app.post("/api/products", status_code=status.HTTP_201_CREATED, summary="Добавить новое изделие")
def create_product(prod: ProductCreate):
    new_id = database.insert_product(name=prod.name.strip(), description=(prod.description or "").strip())
    return {"id": new_id, "name": prod.name, "description": prod.description}


@app.get("/api/products/{product_id}/operations", summary="Получить операции техпроцесса изделия")
def get_product_operations(product_id: int):
    prods = database.get_products()
    if not any(p["id"] == product_id for p in prods):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Изделие с ID {product_id} не найдено")

    return database.get_operations(product_id=product_id)


@app.post("/api/products/{product_id}/operations", status_code=status.HTTP_201_CREATED, summary="Добавить операцию техпроцесса")
def add_product_operation(product_id: int, op: OperationCreate):
    prods = database.get_products()
    if not any(p["id"] == product_id for p in prods):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Изделие с ID {product_id} не найдено")

    mach = op.required_mach_type.strip() if op.required_mach_type else None
    new_id = database.insert_operation(
        product_id=product_id,
        step_number=op.step_number,
        name=op.name.strip(),
        duration=op.duration,
        required_emp_type=op.required_emp_type.strip(),
        required_mach_type=mach
    )
    return {
        "id": new_id,
        "product_id": product_id,
        "step_number": op.step_number,
        "name": op.name,
        "duration": op.duration,
        "required_emp_type": op.required_emp_type,
        "required_mach_type": mach
    }


@app.delete("/api/operations/{op_id}", summary="Удалить операцию техпроцесса")
def delete_operation_endpoint(op_id: int):
    ops = database.get_operations()
    if not any(o["id"] == op_id for o in ops):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Операция {op_id} не найдена")
    database.delete_operation(op_id)
    return {"status": "success", "message": f"Операция {op_id} удалена"}


# ===================== ЭНДПОИНТЫ API: ЗАКАЗЫ =====================

@app.get("/api/orders", summary="Получить список всех заказов")
def get_orders():
    return database.get_orders()


@app.post("/api/orders", status_code=status.HTTP_201_CREATED, summary="Создать новый заказ")
def create_order(order: OrderCreate):
    if order.deadline <= order.start_time:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Срок 'закончить не позднее' (дедлайн) должен быть строго позже срока 'начать не ранее'"
        )

    prods = database.get_products()
    if not any(p["id"] == order.product_id for p in prods):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Указанный вид изделия (ID {order.product_id}) не существует в базе данных"
        )

    new_id = database.insert_order(
        order_number=order.order_number.strip(),
        product_id=order.product_id,
        priority=order.priority,
        quantity=order.quantity,
        start_time=order.start_time,
        deadline=order.deadline,
        penalty_per_hour=order.penalty_per_hour,
        weight=order.weight,
        status="Новый"
    )
    return {
        "id": new_id,
        "order_number": order.order_number,
        "product_id": order.product_id,
        "priority": order.priority,
        "start_time": order.start_time,
        "deadline": order.deadline
    }


@app.delete("/api/orders/{order_id}", summary="Удалить заказ")
def delete_order_endpoint(order_id: int):
    orders = database.get_orders()
    if not any(o["id"] == order_id for o in orders):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Заказ с идентификатором {order_id} не найден"
        )

    database.delete_order(order_id)
    return {"status": "success", "message": f"Заказ {order_id} успешно удален"}


@app.post("/api/orders/import", summary="Импорт заказов из CSV-файла")
async def import_orders_csv(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Недопустимый формат файла. Требуется файл с расширением .csv"
        )

    content = await file.read()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1251", errors="replace")

    reader = csv.DictReader(io.StringIO(text))
    valid_prods = {p["id"] for p in database.get_products()}

    accepted = 0
    rejected = 0
    errors = []

    for row_idx, row in enumerate(reader, start=2):
        try:
            if "product_id" not in row or not row["product_id"]:
                raise ValueError("Отсутствует обязательное поле product_id")
            p_id = int(row["product_id"])
            if p_id not in valid_prods:
                raise ValueError(f"Изделие с ID {p_id} не существует в базе")

            st = database.parse_dt(row["start_time"])
            dl = database.parse_dt(row["deadline"])
            if dl <= st:
                raise ValueError("Дедлайн меньше или равен дате начала")

            ord_num = row.get("order_number", f"ИМП-{row_idx}").strip()
            prio = int(row.get("priority", 1))
            qty = int(row.get("quantity", 1))
            penalty = float(row.get("penalty_per_hour", 0.0))
            weight = int(row.get("weight", 1))

            database.insert_order(
                order_number=ord_num,
                product_id=p_id,
                priority=prio,
                quantity=qty,
                start_time=st,
                deadline=dl,
                penalty_per_hour=penalty,
                weight=weight,
                status="Новый"
            )
            accepted += 1
        except Exception as e:
            rejected += 1
            errors.append(f"Строка {row_idx}: {str(e)}")

    return {
        "status": "completed",
        "total_processed": accepted + rejected,
        "accepted": accepted,
        "rejected": rejected,
        "errors": errors
    }


# ===================== ЭНДПОИНТЫ API: РАСПИСАНИЕ, СТАТИСТИКА И ОПТИМИЗАЦИЯ =====================

@app.post("/api/schedule/run", summary="Запуск построения и оптимизации расписания")
def run_schedule_endpoint(req: ScheduleRunRequest):
    rule = req.rule.strip().upper()
    valid_methods = ["FIFO", "EDD", "SPT", "LPT", "WSPT", "LEGACY", "ANNEALING", "SA", "SIMULATED_ANNEALING", "ОТЖИГ"]
    if rule not in valid_methods:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Недопустимый метод планирования. Доступны: FIFO, EDD, SPT, LPT, WSPT, LEGACY, ANNEALING"
        )

    resources, orders = benchmark.load_objects_from_db()
    if not resources or not orders:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Недостаточно данных в базе: отсутствуют активные ресурсы или заказы"
        )

    # 1. Имитация отжига (Simulated Annealing)
    if rule in ["ANNEALING", "SA", "SIMULATED_ANNEALING", "ОТЖИГ"]:
        opt_res = optimizer.plan_detailed(
            order_list=orders,
            resource_list=resources,
            initial_rule="EDD",
            initial_temp=req.initial_temp or 50000.0,
            cooling_rate=req.cooling_rate or 0.997,
            time_limit=req.time_limit or 3.5,
            max_iterations=req.max_iterations or 4000
        )
        database.save_schedule(opt_res["records"])
        database.export_schedule_to_csv("schedule.csv")

        return {
            "status": "success",
            "method": "Имитация отжига (Simulated Annealing)",
            "operations_count": len(opt_res["records"]),
            "iterations": opt_res["iterations"],
            "calculation_time_sec": round(opt_res["elapsed_time"], 3),
            "metrics": opt_res["metrics"]
        }

    # 2. Конструктивная эвристика / Исходный жадный алгоритм
    t0 = datetime.now()
    sorted_orders = benchmark.sort_orders(orders, rule)
    records, end_times = benchmark.run_schedule(resources, sorted_orders)
    metrics = benchmark.evaluate_schedule(sorted_orders, end_times)
    t_elapsed = (datetime.now() - t0).total_seconds()

    database.save_schedule(records)
    database.export_schedule_to_csv("schedule.csv")

    method_label = "Исходный жадный алгоритм (1-й семестр)" if rule == "LEGACY" else f"Правило приоритета ({rule})"
    return {
        "status": "success",
        "method": method_label,
        "operations_count": len(records),
        "calculation_time_sec": round(t_elapsed, 4),
        "metrics": metrics
    }


@app.get("/api/schedule", summary="Получить текущее сохраненное расписание из БД")
def get_current_schedule():
    items = database.get_last_schedule()
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Расписание еще ни разу не строилось либо таблица пуста"
        )
    return items


@app.get("/api/schedule/stats", summary="Получить статистику по расписанию и загрузку ресурсов в %")
def get_schedule_stats():
    return compute_schedule_stats()


@app.get("/api/schedule/timeline", summary="Форматированные данные для диаграммы vis.js Timeline")
def get_timeline_data():
    items = database.get_last_schedule()
    if not items:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Расписание отсутствует")

    all_resources = database.get_resources(only_active=True)

    # Строки шкалы: ВСЕ активные ресурсы (сначала станки, затем сотрудники)
    groups = []
    sorted_res = sorted(all_resources, key=lambda r: (0 if r["category"] == "станок" else 1, r["id"]))
    for r in sorted_res:
        prefix = "mach" if r["category"] == "станок" else "emp"
        icon = "🛠️" if r["category"] == "станок" else "👤"
        groups.append({
            "id": f"{prefix}_{r['id']}",
            "content": f"{icon} {r['name']}",
            "type": r["category"]
        })

    # Вычисляем время завершения каждого заказа целиком (для окраски просроченных заказов)
    order_max_end: Dict[int, datetime] = {}
    for it in items:
        oid = it["order_id"]
        et = it["end_time"]
        if oid not in order_max_end or et > order_max_end[oid]:
            order_max_end[oid] = et

    timeline_items = []
    for it in items:
        if not it.get("is_success", True):
            continue

        oid = it["order_id"]
        is_order_overdue = order_max_end[oid] > it["deadline"]
        cls = "item-overdue" if is_order_overdue else "item-ontime"
        content_text = f"{it['order_number']} · {it['operation_name']}"

        tooltip = (
            f"Заказ: {it['order_number']}\n"
            f"Операция: Шаг {it['step_number']} — {it['operation_name']}\n"
            f"Сотрудник: {it['employee_name']}\n"
            f"Станок: {it['machine_name']}\n"
            f"Начало: {it['start_time'].strftime('%d.%m.%Y %H:%M')}\n"
            f"Окончание: {it['end_time'].strftime('%d.%m.%Y %H:%M')}\n"
            f"Статус заказа: {'Просрочен (дедлайн ' + it['deadline'].strftime('%d.%m %H:%M') + ')' if is_order_overdue else 'В срок'}"
        )

        # 1. Добавляем операцию на дорожку сотрудника
        timeline_items.append({
            "id": f"emp_op_{it['id']}",
            "group": f"emp_{it['employee_id']}",
            "content": content_text,
            "start": it["start_time"].isoformat(),
            "end": it["end_time"].isoformat(),
            "className": cls,
            "title": tooltip
        })

        # 2. Если операция использует станок — добавляем её и на дорожку станка
        if it.get("machine_id"):
            timeline_items.append({
                "id": f"mach_op_{it['id']}",
                "group": f"mach_{it['machine_id']}",
                "content": content_text,
                "start": it["start_time"].isoformat(),
                "end": it["end_time"].isoformat(),
                "className": cls,
                "title": tooltip
            })

    return {"groups": groups, "items": timeline_items}


@app.get("/api/schedule/export", summary="Выгрузить расписание в виде файла CSV")
def export_schedule_file():
    filepath = "schedule.csv"
    if not os.path.exists(filepath):
        database.export_schedule_to_csv(filepath)

    if not os.path.exists(filepath):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Файл расписания отсутствует. Сначала запустите расчет расписания."
        )

    return FileResponse(
        path=filepath,
        filename="schedule.csv",
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=schedule.csv"}
    )


# ===================== ЭНДПОИНТЫ API: НАБОРЫ ДАННЫХ И ЭКСПЕРИМЕНТЫ =====================

@app.post("/api/datasets/load/{dataset_name}", summary="Перезагрузить БД одним из наборов данных")
def load_dataset_preset(dataset_name: str, reset_all: bool = False):
    mapping = {
        "base": "data",
        "small": os.path.join("data", "small"),
        "medium": os.path.join("data", "medium"),
        "large": os.path.join("data", "large"),
    }
    if dataset_name not in mapping:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Доступные наборы: base, small, medium, large"
        )
    data_dir = mapping[dataset_name]
    if not os.path.exists(data_dir):
        benchmark.generate_datasets()
    if reset_all:
        database.init_from_csv(data_dir=data_dir, force_reload=True)
    else:
        database.load_orders_preset(data_dir=data_dir)
    orders = database.get_orders()
    return {"status": "success", "dataset": dataset_name, "orders_count": len(orders)}


@app.get("/api/experiments", summary="Получить результаты итогового эксперимента")
def get_experiment_results():
    exp_path = os.path.join("static", "experiment_results.json")
    if not os.path.exists(exp_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Результаты экспериментов не найдены")
    with open(exp_path, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
