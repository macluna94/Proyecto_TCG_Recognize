import csv
import io
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime
from typing import Optional

import cv2
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

# Importes de base de datos
from src.database.connection import Base, engine, get_db
from src.database.models import ScanHistory

# Importes del pipeline de visión
from src.pipeline.detector import detect_and_warp_card
from src.pipeline.matcher import load_metadata, match_card
from src.pipeline.ocr import extract_card_text

# 1. Inicialización de Base de Datos y Migración Ligera (Fase 2)
Base.metadata.create_all(bind=engine)

# Añade columnas nuevas a scan_history sin perder datos existentes en SQLite."""
def _run_sqlite_migrations():
    with engine.begin() as conn:
        cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(scan_history)")).fetchall()
        }
        if "condition" not in cols:
            conn.execute(
                text("ALTER TABLE scan_history ADD COLUMN condition TEXT NOT NULL DEFAULT 'Near Mint'")
            )
        if "is_holo" not in cols:
            conn.execute(
                text("ALTER TABLE scan_history ADD COLUMN is_holo BOOLEAN NOT NULL DEFAULT 0")
            )
        if "manually_edited" not in cols:
            conn.execute(
                text("ALTER TABLE scan_history ADD COLUMN manually_edited BOOLEAN NOT NULL DEFAULT 0")
            )


_run_sqlite_migrations()

try:
    METADATA_DB = load_metadata()
    print(f"Metadata cargada correctamente: {len(METADATA_DB)} cartas.")
except Exception as e:
    print(f"Error cargando metadata: {e}")
    METADATA_DB = []

VALID_CONDITIONS = {"Near Mint", "Lightly Played", "Played", "Damaged"}


class ScanUpdatePayload(BaseModel):
    card_number: Optional[str] = None
    condition: Optional[str] = None
    is_holo: Optional[bool] = None


app = FastAPI(
    title="TCG Recognize API",
    description="API para escaneo y reconocimiento de cartas coleccionables",
    version="1.2.0",
)

# Habilitar CORS para permitir peticiones desde cualquier origen local
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Directorios
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
UPLOAD_DIR = os.path.join(BASE_DIR, "data", "uploads")
FRONTEND_DIR = os.path.join(BASE_DIR, "src", "frontend_web")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(FRONTEND_DIR, exist_ok=True)

# Servir imágenes subidas para el modal del historial
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

# Montar todo el frontend estático en /app (sirve index.html, styles.css y app.js)
app.mount("/app", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")


def _card_num_sort_key(number_str: str) -> int:
    match = re.search(r"(\d+)", str(number_str or ""))
    return int(match.group(1)) if match else 99999


@app.get("/")
def read_root():
    return {
        "status": "online",
        "message": "Bienvenido a TCG Recognize API",
        "app_url": "/app",
        "docs_url": "/docs",
    }


# Devuelve el catálogo completo del set ordenado por número (para edición manual)."""
@app.get("/api/v1/catalog")
def get_catalog():
    cards = [
        {
            "id": c.get("id"),
            "name": c.get("name"),
            "number": str(c.get("number", "")),
            "rarity": c.get("rarity", "Special"),
            "image_url": c.get("image_url"),
        }
        for c in METADATA_DB
    ]
    cards.sort(key=lambda c: _card_num_sort_key(c["number"]))
    return {"total": len(cards), "cards": cards}


# Endpoint principal: Recibe imagen, procesa OCR, busca coincidencia y guarda historial."""
@app.post("/api/v1/scan")
async def scan_card(file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="El archivo enviado no es una imagen válida.")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_filename = f"{timestamp}_{file.filename}"
    file_path = os.path.join(UPLOAD_DIR, safe_filename)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        warped_path, warped_img = detect_and_warp_card(file_path, output_dir=UPLOAD_DIR)

        # Intentos en cascada: (imagen, invert)
        attempts = [
            (warped_img, False),                                  # 1. Normal (0°)
            (warped_img, True),                                   # 2. Invertido (0°, cartas oscuras/sombra)
            (cv2.rotate(warped_img, cv2.ROTATE_180), False),      # 3. Rotado 180° (rescata rotada_90)
            (cv2.rotate(warped_img, cv2.ROTATE_180), True),       # 4. Rotado 180° + invertido
        ]

        ocr_results = {"raw_name": "", "raw_number": ""}
        match_result = {"match_type": "none", "score": 0.0, "card": None}

        for img_try, inv in attempts:
            ocr_try = extract_card_text(img_try, invert=inv)
            match_try = match_card(ocr_try["raw_name"], ocr_try["raw_number"], METADATA_DB)
            if match_try["match_type"] != "none":
                ocr_results = ocr_try
                match_result = match_try
                break
            if not ocr_results["raw_name"] and ocr_try["raw_name"]:
                ocr_results = ocr_try
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Fallo crítico en el motor de visión: {str(e)}")

    card_info = match_result.get("card")

    new_scan = ScanHistory(
        image_path=file_path,
        card_name=card_info["name"] if card_info else None,
        card_number=card_info["number"] if card_info else None,
        match_type=match_result["match_type"],
        match_score=match_result["score"],
    )

    db.add(new_scan)
    db.commit()
    db.refresh(new_scan)

    return {
        "scan_id": new_scan.id,
        "success": match_result["match_type"] != "none",
        "ocr_raw": ocr_results,
        "match": match_result,
    }


# Cruza el catálogo del set (metadata_set.json) con los escaneos exitosos en SQLite."""
@app.get("/api/v1/collection")
def get_collection(db: Session = Depends(get_db)):
    scans = db.query(ScanHistory).filter(ScanHistory.match_type != "none").all()
    counts = Counter(str(s.card_number) for s in scans if s.card_number)
    holo_counts = Counter(str(s.card_number) for s in scans if s.card_number and s.is_holo)
    conditions_map = defaultdict(list)
    for s in scans:
        if s.card_number:
            conditions_map[str(s.card_number)].append(s.condition or "Near Mint")

    cards = []
    for card in METADATA_DB:
        num = str(card.get("number", ""))
        qty = counts.get(num, 0)
        cards.append(
            {
                "id": card.get("id"),
                "name": card.get("name"),
                "number": num,
                "rarity": card.get("rarity", "Special"),
                "image_url": card.get("image_url"),
                "owned": qty > 0,
                "count": qty,
                "holo_count": holo_counts.get(num, 0),
                "conditions": conditions_map.get(num, []),
            }
        )

    cards.sort(key=lambda c: _card_num_sort_key(c["number"]))

    total_set = len(cards)
    unique_owned = sum(1 for c in cards if c["owned"])
    total_physical = sum(counts.values())
    progress_pct = round((unique_owned / total_set) * 100, 1) if total_set else 0.0

    return {
        "set_name": "30th Celebration",
        "set_id": "me55",
        "total_cards": total_set,
        "unique_owned": unique_owned,
        "total_physical": total_physical,
        "progress_pct": progress_pct,
        "cards": cards,
    }


# Devuelve métricas del coleccionista, progreso del set y top duplicados."""
@app.get("/api/v1/stats")
def get_stats(db: Session = Depends(get_db)):
    all_scans = db.query(ScanHistory).order_by(ScanHistory.scanned_at.desc()).all()
    success_scans = [s for s in all_scans if s.match_type and s.match_type != "none"]

    total_scans = len(all_scans)
    success_count = len(success_scans)
    success_rate = round((success_count / total_scans) * 100, 1) if total_scans else 0.0
    avg_score = (
        round(sum(s.match_score or 0 for s in success_scans) / success_count, 1)
        if success_count
        else 0.0
    )

    meta_by_num = {str(c.get("number")): c for c in METADATA_DB}
    unique_nums = {str(s.card_number) for s in success_scans if s.card_number}
    total_set = len(METADATA_DB) or 50
    progress_pct = round((len(unique_nums) / total_set) * 100, 1) if total_set else 0.0

    # Top cartas repetidas
    counts = Counter((str(s.card_number), s.card_name) for s in success_scans if s.card_number)
    duplicates = []
    for (num, name), qty in counts.most_common(5):
        card_meta = meta_by_num.get(num, {})
        duplicates.append(
            {
                "number": num,
                "name": name or card_meta.get("name", "Desconocida"),
                "count": qty,
                "image_url": card_meta.get("image_url"),
            }
        )

    return {
        "total_scans": total_scans,
        "successful_scans": success_count,
        "failed_scans": total_scans - success_count,
        "success_rate": success_rate,
        "avg_score": avg_score,
        "unique_cards": len(unique_nums),
        "total_set_cards": total_set,
        "progress_pct": progress_pct,
        "duplicates": duplicates,
    }


# Devuelve el historial completo de escaneos ordenado del más reciente al más antiguo."""
@app.get("/api/v1/history")
def get_history(db: Session = Depends(get_db)):
    scans = db.query(ScanHistory).order_by(ScanHistory.scanned_at.desc()).all()
    meta_by_num = {str(c.get("number")): c for c in METADATA_DB}

    total = len(scans)
    success = sum(1 for s in scans if s.match_type and s.match_type != "none")
    success_rate = round((success / total) * 100, 1) if total else 0.0

    items = []
    for s in scans:
        num = str(s.card_number) if s.card_number else ""
        meta = meta_by_num.get(num, {})
        filename = os.path.basename(s.image_path) if s.image_path else None
        items.append(
            {
                "id": s.id,
                "scanned_at": s.scanned_at.strftime("%d %b %Y, %H:%M") if s.scanned_at else "--",
                "card_name": s.card_name or "No identificada",
                "card_number": num or "--",
                "rarity": meta.get("rarity", "Sin clasificar"),
                "match_type": s.match_type or "none",
                "match_score": round(s.match_score or 0.0, 1),
                "condition": s.condition or "Near Mint",
                "is_holo": bool(s.is_holo),
                "manually_edited": bool(s.manually_edited),
                "image_url": meta.get("image_url"),
                "uploaded_image": f"/uploads/{filename}" if filename else None,
            }
        )

    return {"total": total, "success_rate": success_rate, "items": items}


# Corrige manualmente la carta identificada, su estado físico o acabado holográfico."""
@app.patch("/api/v1/history/{scan_id}")
def update_history_item(
    scan_id: int, payload: ScanUpdatePayload, db: Session = Depends(get_db)
):
    scan = db.query(ScanHistory).filter(ScanHistory.id == scan_id).first()
    if not scan:
        raise HTTPException(status_code=404, detail="Registro de escaneo no encontrado.")

    if payload.card_number is not None:
        target_num = str(payload.card_number).strip()
        meta_by_num = {str(c.get("number")): c for c in METADATA_DB}
        card_meta = meta_by_num.get(target_num)
        if not card_meta:
            raise HTTPException(
                status_code=400, detail=f"La carta #{target_num} no existe en el catálogo me55."
            )
        if str(scan.card_number or "") != target_num or scan.match_type == "none":
            scan.card_number = target_num
            scan.card_name = card_meta.get("name")
            scan.match_type = "manual"
            scan.match_score = 100.0
            scan.manually_edited = True

    if payload.condition is not None:
        if payload.condition not in VALID_CONDITIONS:
            raise HTTPException(
                status_code=400,
                detail=f"Estado inválido. Opciones: {', '.join(sorted(VALID_CONDITIONS))}",
            )
        scan.condition = payload.condition

    if payload.is_holo is not None:
        scan.is_holo = payload.is_holo

    db.commit()
    db.refresh(scan)

    return {
        "status": "updated",
        "id": scan.id,
        "card_name": scan.card_name,
        "card_number": scan.card_number,
        "match_type": scan.match_type,
        "match_score": scan.match_score,
        "condition": scan.condition,
        "is_holo": scan.is_holo,
        "manually_edited": scan.manually_edited,
    }


# Elimina un escaneo de SQLite y borra su imagen física asociada (RT-03)."""
@app.delete("/api/v1/history/{scan_id}")
def delete_history_item(scan_id: int, db: Session = Depends(get_db)):
    scan = db.query(ScanHistory).filter(ScanHistory.id == scan_id).first()
    if not scan:
        raise HTTPException(status_code=404, detail="Registro de escaneo no encontrado.")

    image_path = scan.image_path
    db.delete(scan)
    db.commit()

    # Eliminar archivo físico si existe en data/uploads/
    if image_path and os.path.exists(image_path):
        try:
            os.remove(image_path)
        except OSError:
            pass

    return {"status": "deleted", "id": scan_id}


# Exporta la colección consolidada en formato CSV o JSON."""
@app.get("/api/v1/export")
def export_collection(
    format: str = Query("csv", pattern="^(csv|json)$"),
    db: Session = Depends(get_db),
):
    scans = db.query(ScanHistory).filter(ScanHistory.match_type != "none").all()
    meta_by_num = {str(c.get("number")): c for c in METADATA_DB}

    grouped = defaultdict(list)
    for s in scans:
        if s.card_number:
            grouped[str(s.card_number)].append(s)

    rows = []
    for num, items in grouped.items():
        meta = meta_by_num.get(num, {})
        cond_counts = Counter(i.condition or "Near Mint" for i in items)
        rows.append(
            {
                "set_id": "me55",
                "card_number": num,
                "card_name": meta.get("name") or items[0].card_name or "Desconocida",
                "rarity": meta.get("rarity", "Special"),
                "quantity": len(items),
                "holo_quantity": sum(1 for i in items if i.is_holo),
                "conditions": "; ".join(f"{k}: {v}" for k, v in cond_counts.items()),
            }
        )

    rows.sort(key=lambda r: _card_num_sort_key(r["card_number"]))
    stamp = datetime.now().strftime("%Y%m%d_%H%M")

    if format == "json":
        payload = json.dumps(
            {
                "set_id": "me55",
                "set_name": "30th Celebration",
                "exported_at": datetime.utcnow().isoformat() + "Z",
                "total_unique": len(rows),
                "total_physical": sum(r["quantity"] for r in rows),
                "cards": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
        return Response(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="tcg_collection_{stamp}.json"'},
        )

    output = io.StringIO()
    fieldnames = [
        "set_id",
        "card_number",
        "card_name",
        "rarity",
        "quantity",
        "holo_quantity",
        "conditions",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)

    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="tcg_collection_{stamp}.csv"'},
    )