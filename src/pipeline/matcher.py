import json
import os
import re
from rapidfuzz import process, fuzz, utils

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data")
METADATA_FILE = os.path.join(DATA_DIR, "metadata_set.json")


def load_metadata():
    if not os.path.exists(METADATA_FILE):
        raise FileNotFoundError(f"No se encontró la metadata en: {METADATA_FILE}")
    with open(METADATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def clean_ocr_text(raw_name, raw_number):
    """Filtra el ruido del OCR y descarta líneas de pre-evolución ('Evolves from ...')."""
    lines = [
        line
        for line in (raw_name or "").splitlines()
        if not re.search(r"evolves\s*from", line, flags=re.IGNORECASE)
    ]
    filtered_name = " ".join(lines)

    # Mantener solo letras, espacios y guiones
    clean_name = re.sub(r"[^a-zA-Z\s\-]", "", filtered_name).strip()
    clean_name = re.sub(r"\s+", " ", clean_name)

    # Evitar falsos positivos por letras sueltas (ej. "I" -> "Illumise" 90%)
    if len(clean_name) < 3:
        clean_name = ""

    # Extraer patrón XX/YY ignorando dígitos sueltos
    num_match = re.search(r"(\d{1,3}/\d{1,3})", raw_number or "")
    clean_number = num_match.group(1) if num_match else ""

    return clean_name, clean_number


def match_card(raw_name, raw_number, metadata, threshold=73.0):
    """Cascada con validación cruzada entre número exacto y nombre difuso."""
    clean_name, clean_number = clean_ocr_text(raw_name, raw_number)
    valid_names = [card["name"] for card in metadata]

    # Mejor candidato por nombre (insensible a mayúsculas/minúsculas)
    best_fuzzy = None
    if clean_name:
        res = process.extractOne(
            clean_name,
            valid_names,
            scorer=fuzz.WRatio,
            processor=utils.default_process,
        )
        if res:
            best_fuzzy = (res[0], round(res[1], 2), res[2])

    # Nivel 1: Coincidencia exacta por número con validación cruzada contra el nombre
    if clean_number:
        base_num = clean_number.split("/")[0].lstrip("0")
        for card in metadata:
            card_num = str(card.get("number", "")).lstrip("0")
            if card_num == base_num:
                # Si el nombre contradice fuertemente al número pero coincide bien con otra carta, preferir el nombre
                if clean_name and best_fuzzy:
                    score_vs_num = fuzz.WRatio(
                        clean_name, card["name"], processor=utils.default_process
                    )
                    if score_vs_num < 45.0 and best_fuzzy[1] >= threshold:
                        return {
                            "match_type": "fuzzy_name",
                            "score": best_fuzzy[1],
                            "card": metadata[best_fuzzy[2]],
                        }
                return {"match_type": "exact_number", "score": 100.0, "card": card}

    # Nivel 2: Fuzzy matching por nombre
    if best_fuzzy and best_fuzzy[1] >= threshold:
        return {
            "match_type": "fuzzy_name",
            "score": best_fuzzy[1],
            "card": metadata[best_fuzzy[2]],
        }

    return {"match_type": "none", "score": 0.0, "card": None}