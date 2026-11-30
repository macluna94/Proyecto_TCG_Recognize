import json
import os
import statistics
import time
from collections import defaultdict
import requests

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TEST_DIR = os.path.join(BASE_DIR, "data", "test_dataset")
GT_PATH = os.path.join(TEST_DIR, "ground_truth.json")
REPORT_PATH = os.path.join(BASE_DIR, "docs", "s4_evaluation_results.json")

# Link  de la API de evaluación (FastAPI) 
API_URL = os.getenv("TCG_API_URL", "http://127.0.0.1:8000/api/v1/scan")


def norm_num(val) -> str:
    return str(val or "").strip().split("/")[0].lstrip("0")


def run_evaluation():
    if not os.path.exists(GT_PATH):
        raise FileNotFoundError(f"No se encontró {GT_PATH}. Ejecuta primero src/prepare_test_dataset.py")

    with open(GT_PATH, "r", encoding="utf-8") as f:
        ground_truth = json.load(f)

    if not ground_truth:
        print("El archivo ground_truth.json está vacío.")
        return

    print(f"=== Evaluación Formal Semana 4 (S4-T2 & S4-T3) ===")
    print(f"Endpoint: {API_URL}")
    print(f"Muestras a evaluar: {len(ground_truth)}\n")

    results = []
    latencies = []
    by_condition = defaultdict(lambda: {"total": 0, "correct": 0})
    by_method = defaultdict(int)

    correct_count = 0
    false_positive_count = 0
    unidentified_count = 0
    error_count = 0

    for idx, (filename, meta) in enumerate(ground_truth.items(), 1):
        img_path = os.path.join(TEST_DIR, filename)
        expected_num = norm_num(meta.get("expected_number"))
        expected_name = meta.get("expected_name", "")
        condition = meta.get("condition", "estandar")

        if not os.path.exists(img_path):
            print(f"[{idx}/{len(ground_truth)}] [OMITIDA] No existe el archivo: {filename}")
            error_count += 1
            continue

        by_condition[condition]["total"] += 1
        mime = "image/png" if filename.lower().endswith(".png") else "image/jpeg"

        t0 = time.perf_counter()
        try:
            with open(img_path, "rb") as img_file:
                resp = requests.post(
                    API_URL,
                    files={"file": (filename, img_file, mime)},
                    timeout=30,
                )
            elapsed = time.perf_counter() - t0
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            elapsed = time.perf_counter() - t0
            print(f"[{idx}/{len(ground_truth)}] [ERROR HTTP] {filename} ({elapsed:.2f}s): {e}")
            error_count += 1
            continue

        latencies.append(elapsed)
        match = payload.get("match", {})
        match_type = match.get("match_type", "none")
        score = match.get("score", 0.0)
        card = match.get("card") or {}
        pred_num = norm_num(card.get("number"))
        pred_name = card.get("name") or "No identificada"
        by_method[match_type] += 1

        if match_type == "none" or not card:
            status = "NO_IDENTIFICADA"
            unidentified_count += 1
        elif pred_num == expected_num:
            status = "ACIERTO"
            correct_count += 1
            by_condition[condition]["correct"] += 1
        else:
            status = "FALSO_POSITIVO"
            false_positive_count += 1

        print(
            f"[{idx:02d}/{len(ground_truth):02d}] {status:<15} | {filename:<18} | "
            f"Esp: #{expected_num:<3} | Pred: #{pred_num or '--':<3} ({pred_name}) | "
            f"{match_type:<12} ({score}%) | {elapsed:.3f}s"
        )

        results.append(
            {
                "filename": filename,
                "condition": condition,
                "expected_number": expected_num,
                "expected_name": expected_name,
                "predicted_number": pred_num or None,
                "predicted_name": pred_name,
                "match_type": match_type,
                "score": score,
                "status": status,
                "latency_sec": round(elapsed, 4),
                "ocr_raw": payload.get("ocr_raw"),
            }
        )

    evaluated = len(latencies)
    if evaluated == 0:
        print("\nNo se pudo evaluar ninguna imagen. Verifica que FastAPI esté corriendo.")
        return

    accuracy = (correct_count / evaluated) * 100
    fp_rate = (false_positive_count / evaluated) * 100
    unid_rate = (unidentified_count / evaluated) * 100

    lat_sorted = sorted(latencies)
    p95_idx = min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))

    summary = {
        "api_url": API_URL,
        "total_evaluated": evaluated,
        "http_errors": error_count,
        "accuracy_pct": round(accuracy, 2),
        "correct": correct_count,
        "false_positives": false_positive_count,
        "false_positive_pct": round(fp_rate, 2),
        "unidentified": unidentified_count,
        "unidentified_pct": round(unid_rate, 2),
        "by_method": dict(by_method),
        "by_condition": {
            cond: {
                "total": stats["total"],
                "correct": stats["correct"],
                "accuracy_pct": round((stats["correct"] / stats["total"]) * 100, 2)
                if stats["total"]
                else 0.0,
            }
            for cond, stats in by_condition.items()
        },
        "latency_sec": {
            "avg": round(statistics.mean(latencies), 3),
            "median": round(statistics.median(latencies), 3),
            "min": round(min(latencies), 3),
            "max": round(max(latencies), 3),
            "p95": round(lat_sorted[p95_idx], 3),
            "total": round(sum(latencies), 3),
        },
        "details": results,
    }

    os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n================ RESUMEN (PRECISIÓN) ================")
    print(f"Imágenes evaluadas:  {evaluated}")
    print(f"Aciertos reales:     {correct_count} ({accuracy:.2f}%)")
    print(f"Falsos positivos:    {false_positive_count} ({fp_rate:.2f}%)")
    print(f"No identificadas:    {unidentified_count} ({unid_rate:.2f}%)")
    print(f"Métodos usados:      {dict(by_method)}")
    print("\nDesglose por condición:")
    for cond, stats in summary["by_condition"].items():
        print(f"  - {cond:<15}: {stats['correct']}/{stats['total']} ({stats['accuracy_pct']:.2f}%)")

    print("\n================ RESUMEN (LATENCIA) =================")
    lat = summary["latency_sec"]
    print(f"Promedio: {lat['avg']:.3f} s | Mediana: {lat['median']:.3f} s")
    print(f"Mínimo:   {lat['min']:.3f} s | Máximo:  {lat['max']:.3f} s | P95: {lat['p95']:.3f} s")
    print(f"Total:    {lat['total']:.2f} s")
    print(f"\nReporte guardado en: {REPORT_PATH}")


if __name__ == "__main__":
    run_evaluation()