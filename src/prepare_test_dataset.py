import glob
import hashlib
import json
import os

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RAW_DIR = os.path.join(BASE_DIR, "data", "raw_samples")
TEST_DIR = os.path.join(BASE_DIR, "data", "test_dataset")
GT_PATH = os.path.join(TEST_DIR, "ground_truth.json")
META_PATH = os.path.join(BASE_DIR, "data", "metadata_set.json")

EXTENSIONS = ("*.jpg", "*.jpeg", "*.png", "*.JPG", "*.JPEG", "*.PNG")


def get_images(folder):
    files = []
    for ext in EXTENSIONS:
        files.extend(glob.glob(os.path.join(folder, ext)))
    return sorted(set(files))


def file_md5(path):
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def main():
    os.makedirs(TEST_DIR, exist_ok=True)

    raw_imgs = get_images(RAW_DIR)
    test_imgs = get_images(TEST_DIR)

    print(f"Fotos en data/raw_samples/:  {len(raw_imgs)}")
    print(f"Fotos en data/test_dataset/: {len(test_imgs)}")

    if not test_imgs:
        print("\n[PENDIENTE] Copia de 10 a 20 fotos nuevas en 'data/test_dataset/' y vuelve a ejecutar este script.")
        return

    # 1. Verificar aislamiento estricto por hash MD5
    raw_hashes = {file_md5(p): os.path.basename(p) for p in raw_imgs}
    dupes = []
    for p in test_imgs:
        h = file_md5(p)
        if h in raw_hashes:
            dupes.append((os.path.basename(p), raw_hashes[h]))

    if dupes:
        print("\n[ALERTA] Se encontraron fotos duplicadas respecto a data/raw_samples/:")
        for test_name, raw_name in dupes:
            print(f"  - {test_name} es idéntica a raw_samples/{raw_name}")
        print("Reemplázalas por fotografías nuevas antes de evaluar S4-T2.")
    else:
        print("[OK] Aislamiento verificado: 0 fotos repetidas con data/raw_samples/.")

    # 2. Cargar ground_truth existente (si ya hay avances, los conserva)
    gt = {}
    if os.path.exists(GT_PATH):
        with open(GT_PATH, "r", encoding="utf-8") as f:
            gt = json.load(f)

    # 3. Cargar catálogo para autocompletar expected_name cuando ya exista expected_number
    meta_by_num = {}
    if os.path.exists(META_PATH):
        with open(META_PATH, "r", encoding="utf-8") as f:
            for card in json.load(f):
                key = str(card.get("number", "")).lstrip("0")
                meta_by_num[key] = card.get("name", "")

    added = 0
    for p in test_imgs:
        fname = os.path.basename(p)
        if fname not in gt:
            gt[fname] = {
                "expected_number": "",
                "expected_name": "",
                "condition": "estandar",
            }
            added += 1
        else:
            num_key = str(gt[fname].get("expected_number", "")).lstrip("0")
            if num_key and not gt[fname].get("expected_name") and num_key in meta_by_num:
                gt[fname]["expected_name"] = meta_by_num[num_key]

    with open(GT_PATH, "w", encoding="utf-8") as f:
        json.dump(gt, f, ensure_ascii=False, indent=2)

    pending = [k for k, v in gt.items() if not str(v.get("expected_number", "")).strip()]

    print(f"\nArchivo actualizado: {GT_PATH} (+{added} entradas nuevas)")
    print(f"Total etiquetadas:   {len(gt) - len(pending)} / {len(gt)}")
    if pending:
        print(f"Faltan por llenar 'expected_number': {len(pending)} -> {pending[:5]}{'...' if len(pending) > 5 else ''}")
    elif not dupes and 10 <= len(test_imgs) <= 25:
        print("\n[LISTO] Dataset de prueba preparado para evaluación de S4-T2")


if __name__ == "__main__":
    main()