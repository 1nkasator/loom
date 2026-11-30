import math
import random
import time
from datetime import datetime, timedelta
from typing import List, Tuple, Dict, Any, Optional

import database
import benchmark

# Фиксируем seed для воспроизводимости базового запуска
random.seed(42)


def ensure_valid_database_data():
    """
    Автоматически восстанавливает и заполняет таблицу заказов в БД.
    """
    database.init_from_csv("data", force_reload=False)


def _mutate_orders(orders: List[benchmark.OrderObj], rng: random.Random) -> List[benchmark.OrderObj]:
    """
    Комбинированный оператор мутации перестановки:
    - с вероятностью 50% обмен двух случайных заказов (Swap)
    - с вероятностью 50% перенос случайного заказа на новую позицию (Shift/Insert)
    """
    neighbor = list(orders)
    n = len(neighbor)
    if n < 2:
        return neighbor

    if rng.random() < 0.5:
        i, j = rng.sample(range(n), 2)
        neighbor[i], neighbor[j] = neighbor[j], neighbor[i]
    else:
        i = rng.randrange(n)
        j = rng.randrange(n)
        while j == i:
            j = rng.randrange(n)
        item = neighbor.pop(i)
        neighbor.insert(j, item)
    return neighbor


def plan_detailed(
    order_list: List[benchmark.OrderObj],
    resource_list: List[benchmark.ResourceObj],
    initial_rule: str = "EDD",
    initial_temp: float = 10000.0,
    cooling_rate: float = 0.995,
    max_iterations: int = 2000,
    time_limit: float = 3.0,
    seed: Optional[int] = None
) -> Dict[str, Any]:
    """
    Алгоритм имитации отжига (Simulated Annealing) с возвратом полных метрик.
    """
    start_time = time.time()
    rng = random.Random(seed) if seed is not None else random

    # 1. Стартовое решение по конструктивной эвристике
    current_orders = benchmark.sort_orders(order_list.copy(), initial_rule)
    current_records, current_end_times = benchmark.run_schedule(resource_list, current_orders)
    current_metrics = benchmark.evaluate_schedule(current_orders, current_end_times)
    current_penalty = current_metrics["penalty"]

    best_orders = list(current_orders)
    best_records = list(current_records)
    best_metrics = dict(current_metrics)
    best_penalty = current_penalty

    temperature = initial_temp
    iterations = 0

    if len(order_list) < 2:
        return {
            "records": best_records,
            "orders": best_orders,
            "metrics": best_metrics,
            "penalty": best_penalty,
            "iterations": iterations,
            "elapsed_time": time.time() - start_time
        }

    # 2. Итерационный процесс поиска с критерием Метрополиса
    while iterations < max_iterations and (time.time() - start_time) < time_limit:
        iterations += 1

        neighbor_orders = _mutate_orders(current_orders, rng)
        neighbor_records, neighbor_end_times = benchmark.run_schedule(resource_list, neighbor_orders)
        neighbor_metrics = benchmark.evaluate_schedule(neighbor_orders, neighbor_end_times)
        neighbor_penalty = neighbor_metrics["penalty"]

        delta = neighbor_penalty - current_penalty

        if delta < 0:
            current_orders = neighbor_orders
            current_penalty = neighbor_penalty

            if neighbor_penalty < best_penalty:
                best_penalty = neighbor_penalty
                best_orders = list(neighbor_orders)
                best_records = list(neighbor_records)
                best_metrics = dict(neighbor_metrics)
        else:
            prob = math.exp(-delta / max(temperature, 1e-6))
            if rng.random() < prob:
                current_orders = neighbor_orders
                current_penalty = neighbor_penalty

        temperature *= cooling_rate

    elapsed_time = time.time() - start_time
    return {
        "records": best_records,
        "orders": best_orders,
        "metrics": best_metrics,
        "penalty": best_penalty,
        "iterations": iterations,
        "elapsed_time": elapsed_time
    }


def plan(
    order_list: List[benchmark.OrderObj],
    resource_list: List[benchmark.ResourceObj],
    initial_rule: str = "EDD",
    initial_temp: float = 10000.0,
    cooling_rate: float = 0.995,
    max_iterations: int = 2000,
    time_limit: float = 3.0,
    seed: Optional[int] = None
) -> Tuple[List[Dict[str, Any]], float, int, float]:
    """
    Обертка для обратной совместимости: возвращает (best_records, best_penalty, iterations, elapsed_time).
    """
    res = plan_detailed(
        order_list=order_list,
        resource_list=resource_list,
        initial_rule=initial_rule,
        initial_temp=initial_temp,
        cooling_rate=cooling_rate,
        max_iterations=max_iterations,
        time_limit=time_limit,
        seed=seed
    )
    return res["records"], res["penalty"], res["iterations"], res["elapsed_time"]


if __name__ == "__main__":
    print("===============================================================================")
    print("       ЛАБОРАТОРНАЯ РАБОТА №3-4: ОПТИМИЗАЦИЯ РАСПИСАНИЯ (SIMULATED ANNEALING)  ")
    print("===============================================================================")

    ensure_valid_database_data()
    resources, orders = benchmark.load_objects_from_db()
    print(f"\nЗагружено из БД -> Ресурсов: {len(resources)}, Заказов: {len(orders)}")

    wspt_orders = benchmark.sort_orders(orders.copy(), "EDD")
    wspt_records, wspt_end_times = benchmark.run_schedule(resources, wspt_orders)
    wspt_metrics = benchmark.evaluate_schedule(wspt_orders, wspt_end_times)
    base_pen = wspt_metrics["penalty"]

    print("\n--- [1] Базовое расписание по правилу EDD ---")
    print(f"Суммарный штраф:             {base_pen:.2f} руб.")
    print(f"Просроченных заказов:        {wspt_metrics['overdue_count']}")
    print(f"Дата завершения (Makespan):  {wspt_metrics['makespan']}")

    print("\n--- [2] Запуск алгоритма Имитации Отжига (Simulated Annealing) ---")
    opt_res = plan_detailed(
        order_list=orders,
        resource_list=resources,
        initial_rule="EDD",
        initial_temp=10000.0,
        cooling_rate=0.995,
        max_iterations=2000,
        time_limit=3.0,
        seed=42
    )

    opt_pen = opt_res["penalty"]
    diff_penalty = base_pen - opt_pen
    percent_improvement = (diff_penalty / base_pen * 100) if base_pen > 0 else 0.0

    print(f"Выполнено итераций:          {opt_res['iterations']}")
    print(f"Время работы алгоритма:      {opt_res['elapsed_time']:.3f} сек")
    print(f"Штраф после оптимизации:     {opt_pen:.2f} руб.")
    print(f"Просроченных заказов:        {opt_res['metrics']['overdue_count']}")
    print(f"Удалось сократить штраф на:  {diff_penalty:.2f} руб. ({percent_improvement:.1f}%)")

    database.save_schedule(opt_res["records"])
    database.export_schedule_to_csv("schedule.csv")
    print("\n[OK] Оптимальное расписание успешно сохранено в БД и файл schedule.csv")
    print("===============================================================================")
