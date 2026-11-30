# 🃏 Pokémon TCG Recognizer (`TCG Recognize`)

> **Aplicación web full-stack para el reconocimiento automático y gestión de colecciones de cartas Pokémon TCG mediante visión por computadora clásica, OCR y emparejamiento difuso (*fuzzy matching*).**

## 📖 Descripción del Proyecto
**Pokémon TCG Recognizer** identifica cartas coleccionables a partir de fotografías tomadas con un teléfono móvil o cargadas desde archivo local, sin depender de modelos pesados de Deep Learning. El sistema opera sobre el set conmemorativo **30th Celebration (ID: `me55`)**, orquestando un pipeline de procesamiento de imágenes que aísla la carta, corrige su perspectiva y orientación, extrae el texto impreso y lo reconcilia contra un catálogo oficial (`metadata_set.json`).

Además del motor de reconocimiento, la aplicación incluye una **API REST en FastAPI**, persistencia ligera en **SQLite** y una interfaz web responsiva (**Pastel Kanto OS**) para gestionar la colección mediante un Escáner, Álbum visual (*Binder*), Dashboard analítico e Historial de escaneos.

---

## 🔬 Metodología y Pipeline de Reconocimiento

El motor de visión fue diseñado bajo una arquitectura modular de tres etapas secuenciales (`src/pipeline/`), validada con un **75.00% de tasa de acierto** (15/20 imágenes reales en condiciones variadas) y una velocidad promedio de **~0.42 s por carta** (8.37 s en lote de 20 muestras).

### 1. Alineación de Perspectiva y Corrección Geométrica (`detector.py` — OpenCV)
Aísla la carta del fondo y la normaliza a un plano frontal estándar de **500×700 px** (respetando la proporción oficial 2.5 × 3.5 pulgadas de una carta TCG):
* **Normalización de resolución:** Si la fotografía supera los `1500 px` en cualquiera de sus lados (ej. capturas 4K de móvil), se redimensiona proporcionalmente a un máximo de `1000 px` (`cv2.INTER_AREA`) para estabilizar la detección de bordes y reducir latencia.
* **Ecualización adaptativa de contraste (CLAHE):** Tras convertir a escala de grises, se aplica `cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))` para realzar los contornos de la carta bajo iluminación desigual o fondos poco contrastados.
* **Detección de bordes y cierre morfológico:** Se aplica un desenfoque gaussiano (`5×5`) para mitigar artefactos de compresión JPEG, seguido de un detector de bordes **Canny** con umbrales permisivos (`30, 100`) y una operación de cierre morfológico (`cv2.MORPH_CLOSE`, kernel `5×5`) que conecta bordes fragmentados.
* **Extracción de contornos y aproximación poligonal:** Se buscan contornos externos (`RETR_EXTERNAL`) filtrando candidatos que representen al menos el **10% del área total** de la imagen. Cada contorno se simplifica mediante el algoritmo Douglas-Peucker (`cv2.approxPolyDP` con `ε = 0.02 × perímetro`) hasta aislar un cuadrilátero de 4 vértices. Si la detección de 4 puntos falla, el sistema activa un rescate automático (*fallback*) usando el rectángulo delimitador (`cv2.boundingRect`).
* **Homografía y corrección de rotación (90°):** Los 4 vértices se ordenan (`top-left`, `top-right`, `bottom-right`, `bottom-left`) y se calculan el ancho y alto euclidianos. Si `maxWidth > maxHeight` (carta en orientación horizontal/*landscape*), se proyecta temporalmente a `700×500 px` mediante `cv2.getPerspectiveTransform` + `cv2.warpPerspective` y se rota automáticamente 90° (`cv2.ROTATE_90_CLOCKWISE`) para garantizar una salida siempre vertical de **500×700 px**.

### 2. Extracción de Texto Especializada (`ocr.py` — Tesseract OCR)
Aprovechando la geometría estandarizada de `500×700 px`, se extraen únicamente dos **Regiones de Interés (ROIs)** porcentuales:
* **ROI Nombre:** `4%–14%` en alto (`y`) y `5%–72%` en ancho (`x`), aislando el título superior y excluyendo símbolos de energía y puntos de salud (HP).
* **ROI Número:** `90%–98%` en alto (`y`) y `4%–35%` en ancho (`x`), enfocándose en el índice inferior de colección (ej. `022/128`).

Para neutralizar el patrón de **semitono (puntillismo de impresión)** y los reflejos locales que rompen la binarización global (Otsu), cada ROI atraviesa un preprocesamiento específico:
1. **Reescalado bicúbico (`3×`):** `cv2.resize(..., fx=3.0, fy=3.0, interpolation=cv2.INTER_CUBIC)` para dar mayor volumen y definición a tipografías pequeñas.
2. **Desenfoque Mediano (`cv2.medianBlur`, kernel `5`):** Filtro no lineal clave para eliminar ruido tipo "sal y pimienta" y empastar los micropuntos del fondo sin difuminar los bordes de las letras.
3. **Umbralización Adaptativa Gaussiana:** `cv2.adaptiveThreshold` (`ADAPTIVE_THRESH_GAUSSIAN_C`, `blockSize=15`, `C=5`) que calcula el umbral por vecindario local para separar la tinta del fondo incluso con sombras o brillos.
4. **Apertura Morfológica (`cv2.MORPH_OPEN`, kernel `2×2`):** Limpia píxeles aislados residuales antes de la lectura.
5. **Lectura parametrizada en Tesseract:**
   * **Nombre (`--psm 6`):** Asume un bloque uniforme de texto, aprovechando el diccionario interno y tolerando ligeras inclinaciones.
   * **Número (`--psm 11 -c tessedit_char_whitelist=0123456789/`):** Modo de texto disperso restringido estrictamente a dígitos y `/`.
   * **Portabilidad:** Soporta configuración de ruta mediante variable de entorno `TESSERACT_CMD` en Windows o resolución nativa en `PATH` dentro de Linux/Docker.

### 3. Limpieza y Reconciliación Difusa (`matcher.py` — Regex + RapidFuzz)
Compensa lecturas imperfectas del OCR (ej. `"~~ Wisniwasht ss,"` → `"Wishiwashi"`) mediante una estrategia en cascada de dos niveles contra `data/metadata_set.json`:
1. **Saneamiento con Expresiones Regulares (Regex):**
   * *Nombre:* `re.sub(r"[^a-zA-Z\s\-]", "", raw_name)` descarta símbolos residuales y bordes de ilustración.
   * *Número:* `re.search(r"(\d{1,3}/\d{1,3})", raw_number)` extrae exactamente el patrón de numeración ignorando dígitos sueltos.
2. **Nivel 1 — Coincidencia Exacta por Número (`exact_number`):** Si existe número limpio, se normaliza quitando el denominador y ceros a la izquierda (`lstrip("0")`) para buscar un emparejamiento directo con puntaje `100.0%`.
3. **Nivel 2 — Coincidencia Aproximada por Nombre (`fuzzy_name`):** Si el número no pudo leerse, se ejecuta `rapidfuzz.process.extractOne` con el algoritmo **`fuzz.WRatio`** (basado en la **Distancia de Levenshtein** ponderada) sobre el catálogo oficial, validando la coincidencia a partir de un **umbral de confianza ≥ 65.0%**.

---

## 🛠️ Stack Tecnológico y Librerías

| Capa | Tecnología / Librería | Rol en el Proyecto |
| :--- | :--- | :--- |
| **Lenguaje** | Python 3.12 | Núcleo del pipeline y servidor backend. |
| **Visión por Computadora** | `opencv-python` (`cv2`), `numpy`, `Pillow` | CLAHE, Canny, contornos, homografía (warp 500×700) y preprocesamiento de ROIs. |
| **OCR** | `pytesseract` + `tesseract-ocr` | Extracción de texto en nombre y número de carta. |
| **Matching y Datos** | `rapidfuzz`, `re`, `requests`, `json` | Limpieza Regex, distancia de Levenshtein (`WRatio`) y descarga de metadata. |
| **Backend & API** | `FastAPI`, `uvicorn`, `python-multipart` | API REST asíncrona, subida de imágenes y servidor de archivos estáticos (`/app`, `/uploads`). |
| **Persistencia** | `SQLAlchemy`, `SQLite` | Tabla `scan_history` guardando metadatos y rutas en disco (sin BLOBs). |
| **Frontend Web** | HTML5, CSS3, JavaScript (ES6+), Tailwind CSS | Interfaz responsiva modular **Pastel Kanto OS** (Escáner, Álbum, Dashboard e Historial). |
| **Infraestructura** | `Docker` (`python:3.12-slim`) | Contenerización de Python junto con binarios del sistema (`tesseract-ocr`, `libgl1`, `libglib2.0-0`). |

---

## 📂 Estructura del Proyecto

```text
tcg-recognize/
├── .gitignore
├── Dockerfile                      # Imagen Linux con Python, OpenCV y Tesseract OCR
├── README.md
├── requirements.txt
│
├── data/
│   ├── metadata_set.json           # Catálogo oficial del set objetivo (me55)
│   ├── tcg_recognize.db            # Base de datos SQLite (generada en ejecución)
│   ├── raw_samples/                # 20 fotos reales de calibración (Semana 1)
│   ├── test_dataset/               # Fotos aisladas reservadas para evaluación final (Semana 4)
│   └── uploads/                    # Fotos subidas y recortes warped (persistencia por ruta)
│
├── docs/
│   ├── entrega_I.md                # Viabilidad técnica y validación de Ruta A (75% acierto)
│   ├── entrega_II.md               # Arquitectura API REST, SQLite y Docker
│   └── entrega_III.md              # Interfaz responsiva Pastel Kanto OS y endpoints GET
│
└── src/
    ├── fetch_metadata.py           # Descarga y normalización de metadata del set me55
    ├── main.py                     # Script CLI de evaluación por lotes del pipeline
    ├── pipeline/
    │   ├── detector.py             # CLAHE, Canny, contornos y homografía 500x700
    │   ├── ocr.py                  # Extracción de ROIs, medianBlur, umbral adaptativo y Tesseract
    │   └── matcher.py              # Regex y fuzzy matching con RapidFuzz
    ├── database/
    │   ├── connection.py           # Motor y sesiones SQLAlchemy (SQLite)
    │   └── models.py               # Modelo ScanHistory
    ├── api/
    │   └── main.py                 # FastAPI: POST /scan, GET /collection, /stats, /history y /app
    └── frontend_web/
        ├── index.html              # Estructura responsiva de las 4 vistas
        ├── styles.css              # Variables y estilos Pastel Kanto OS
        └── app.js                  # Navegación, cámara/drag&drop y consumo fetch() de la API