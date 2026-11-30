"""
Итоговый эксперимент для Заданий №4 и №5:
1. Подбор параметров алгоритма Имитации отжига (Simulated Annealing) на наборе 30 заказов.
2. Сравнение 3 подходов (Исходный алгоритм 1-го семестра, Лучшее правило приоритета, Simulated Annealing с 5 random.seed)
   на 3 наборах данных: Малый (10), Средний (30), Большой (50).
3. Сохранение результатов в static/experiment_results.json для визуализации в веб-интерфейсе.
"""
import json
import os
import statistics
import time

import benchmark
import database
import optimizer


def run_parameter_tuning():
    print("\n" + "=" * 95)
    print("  ЭТАП 1: ПОДБОР ПАРАМЕТРОВ АЛГОРИТМА SIMULATED ANNEALING (НАБОР 50 ЗАКАЗОВ, СТАРТ С LEGACY)")
    print("=" * 95)

    database.init_from_csv("data/large", force_reload=True)
    resources, orders = benchmark.load_objects_from_db()

    configs = [
        {"name": "Быстрый (T0=100, r=0.90)", "initial_temp": 100.0, "cooling_rate": 0.90, "max_iterations": 200, "time_limit": 0.5},
        {"name": "Базовый (T0=1 000, r=0.990)", "initial_temp": 1000.0, "cooling_rate": 0.990, "max_iterations": 1000, "time_limit": 1.5},
        {"name": "Средний (T0=10 000, r=0.995)", "initial_temp": 10000.0, "cooling_rate": 0.995, "max_iterations": 2500, "time_limit": 2.5},
        {"name": "Оптимальный (T0=50 000, r=0.997)", "initial_temp": 50000.0, "cooling_rate": 0.997, "max_iterations": 4000, "time_limit": 3.5},
    ]

    tuning_results = []
    print(f"{'Конфигурация':<36} | {'Штраф (руб)':<14} | {'Просроч.':<8} | {'Итераций':<9} | {'Время (с)'}")
    print("-" * 95)

    for cfg in configs:
        res = optimizer.plan_detailed(
            order_list=orders,
            resource_list=resources,
            initial_rule="LEGACY",
            initial_temp=cfg["initial_temp"],
            cooling_rate=cfg["cooling_rate"],
            max_iterations=cfg["max_iterations"],
            time_limit=cfg["time_limit"],
            seed=42
        )
        m = res["metrics"]
        print(f"{cfg['name']:<36} | {res['penalty']:<14,.2f} | {m['overdue_count']:<8} | {res['iterations']:<9} | {res['elapsed_time']:.3f}")
        tuning_results.append({
            "name": cfg["name"],
            "initial_temp": cfg["initial_temp"],
            "cooling_rate": cfg["cooling_rate"],
            "penalty": res["penalty"],
            "overdue_count": m["overdue_count"],
            "iterations": res["iterations"],
            "time_sec": round(res["elapsed_time"], 3)
        })
    print("-" * 95)
    return tuning_results


def run_final_experiment():
    benchmark.generate_datasets()
    tuning_results = run_parameter_tuning()

    datasets = [
        ("Малый (10)", "small"),
        ("Средний (30)", "medium"),
        ("Большой (50)", "large"),
    ]
    heuristics = ["FIFO", "EDD", "SPT", "LPT", "WSPT"]
    seeds = [42, 100, 2026, 777, 1337]

    # Подобранные параметры SA
    sa_params = {
        "initial_temp": 50000.0,
        "cooling_rate": 0.997,
        "max_iterations": 4000,
        "time_limit": 3.5
    }

    summary_rows = []
    heuristics_table = []

    print("\n" + "=" * 120)
    print("  ЭТАП 2: ИТОГОВЫЙ ЭКСПЕРИМЕНТ (ИСХОДНЫЙ ЖАДНЫЙ vs ЛУЧШЕЕ ПРАВИЛО vs SIMULATED ANNEALING x5 SEEDS)")
    print("=" * 120)

    for ds_title, ds_dir in datasets:
        database.init_from_csv(os.path.join("data", ds_dir), force_reload=True)
        resources, orders = benchmark.load_objects_from_db()

        # 1. Исходный алгоритм 1-го семестра (LEGACY)
        t0 = time.perf_counter()
        leg_orders = benchmark.sort_orders(orders, "LEGACY")
        _, leg_end = benchmark.run_schedule(resources, leg_orders)
        leg_ms = (time.perf_counter() - t0) * 1000.0
        leg_metrics = benchmark.evaluate_schedule(leg_orders, leg_end)

        summary_rows.append({
            "dataset": ds_title,
            "approach": "Исходный жадный (1 сем.)",
            "best_penalty": leg_metrics["penalty"],
            "worst_penalty": leg_metrics["penalty"],
            "avg_penalty": leg_metrics["penalty"],
            "overdue_count": leg_metrics["overdue_count"],
            "makespan": leg_metrics["makespan"],
            "time_ms": round(leg_ms, 2)
        })

        # 2. Все 5 правил приоритета -> выбираем лучшее
        best_rule_name = None
        best_rule_metrics = None
        best_rule_ms = 0.0

        for rule in heuristics:
            t0 = time.perf_counter()
            r_orders = benchmark.sort_orders(orders, rule)
            _, r_end = benchmark.run_schedule(resources, r_orders)
            r_ms = (time.perf_counter() - t0) * 1000.0
            r_metrics = benchmark.evaluate_schedule(r_orders, r_end)

            heuristics_table.append({
                "dataset": ds_title,
                "rule": rule,
                "penalty": r_metrics["penalty"],
                "overdue_count": r_metrics["overdue_count"],
                "max_lateness": r_metrics["max_lateness"],
                "makespan": r_metrics["makespan"],
                "time_ms": round(r_ms, 2)
            })

            if best_rule_metrics is None or r_metrics["penalty"] < best_rule_metrics["penalty"]:
                best_rule_name = rule
                best_rule_metrics = r_metrics
                best_rule_ms = r_ms

        summary_rows.append({
            "dataset": ds_title,
            "approach": f"Лучшее правило ({best_rule_name})",
            "best_penalty": best_rule_metrics["penalty"],
            "worst_penalty": best_rule_metrics["penalty"],
            "avg_penalty": best_rule_metrics["penalty"],
            "overdue_count": best_rule_metrics["overdue_count"],
            "makespan": best_rule_metrics["makespan"],
            "time_ms": round(best_rule_ms, 2)
        })

        # 3. Simulated Annealing (5 запусков с разными seed)
        sa_runs = []
        for sd in seeds:
            res = optimizer.plan_detailed(
                order_list=orders,
                resource_list=resources,
                initial_rule=best_rule_name,
                initial_temp=sa_params["initial_temp"],
                cooling_rate=sa_params["cooling_rate"],
                max_iterations=sa_params["max_iterations"],
                time_limit=sa_params["time_limit"],
                seed=sd
            )
            sa_runs.append({
                "seed": sd,
                "penalty": res["penalty"],
                "overdue_count": res["metrics"]["overdue_count"],
                "makespan": res["metrics"]["makespan"],
                "iterations": res["iterations"],
                "time_ms": res["elapsed_time"] * 1000.0
            })

        penalties = [r["penalty"] for r in sa_runs]
        times = [r["time_ms"] for r in sa_runs]
        overdues = [r["overdue_count"] for r in sa_runs]
        best_run = min(sa_runs, key=lambda x: x["penalty"])

        summary_rows.append({
            "dataset": ds_title,
            "approach": "Имитация отжига (SA, x5 seed)",
            "best_penalty": round(min(penalties), 2),
            "worst_penalty": round(max(penalties), 2),
            "avg_penalty": round(statistics.mean(penalties), 2),
            "overdue_count": best_run["overdue_count"],
            "avg_overdue": round(statistics.mean(overdues), 1),
            "makespan": best_run["makespan"],
            "time_ms": round(statistics.mean(times), 2),
            "runs": sa_runs
        })

    # Печатаем общую сводную таблицу
    print(f"\n{'Набор':<14} | {'Подход':<28} | {'Штраф (лучш.)':<15} | {'Штраф (сред.)':<15} | {'Штраф (худш.)':<15} | {'Просроч.':<9} | {'Время (мс)'}")
    print("-" * 120)
    for row in summary_rows:
        print(
            f"{row['dataset']:<14} | "
            f"{row['approach']:<28} | "
            f"{row['best_penalty']:<15,.2f} | "
            f"{row['avg_penalty']:<15,.2f} | "
            f"{row['worst_penalty']:<15,.2f} | "
            f"{row['overdue_count']:<9} | "
            f"{row['time_ms']:.2f}"
        )
    print("-" * 120)

    # Сохраняем JSON для фронтенда
    os.makedirs("static", exist_ok=True)
    out_path = os.path.join("static", "experiment_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "tuning": tuning_results,
            "heuristics": heuristics_table,
            "summary": summary_rows
        }, f, ensure_ascii=False, indent=2)
    print(f"\n[OK] Результаты эксперимента сохранены в {out_path}")

    # Возвращаем базу к стандартным данным из data/
    database.init_from_csv("data", force_reload=True)
    resources, orders = benchmark.load_objects_from_db()
    best_res = optimizer.plan_detailed(orders, resources, initial_rule="EDD", seed=42)
    database.save_schedule(best_res["records"])
    database.export_schedule_to_csv("schedule.csv")
    print("[OK] База возвращена к исходным данным data/ и построено актуальное расписание.")


if __name__ == "__main__":
    run_final_experiment()
