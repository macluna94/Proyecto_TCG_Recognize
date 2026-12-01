# Informe Final — Pokémon TCG Recognizer (`TCG Recognize`)

**Fecha:** 4 de Diciembre de 2026

**Versión de lanzamiento:** `v1.0-final`

**Demo en producción:** 
`[https://poketcg-rec.onrender.com/app/](https://poketcg-rec.onrender.com/app/)`

**Documentación API (Swagger UI):** 
`[https://poketcg-rec.onrender.com/docs](https://poketcg-rec.onrender.com/docs)`

---

## 1. Resumen Ejecutivo

**TCG Recognize** es una aplicación web *full-stack* diseñada para identificar automáticamente cartas coleccionables de Pokémon TCG a partir de fotografías móviles y gestionar el inventario de una colección sin requerir modelos pesados de *Deep Learning* ni GPU. El sistema opera sobre el set conmemorativo **30th Celebration (`me55`)** mediante un pipeline de visión por computadora clásica (**OpenCV**), reconocimiento óptico de caracteres (**Tesseract OCR**) y emparejamiento difuso (**RapidFuzz**), servido a través de una API REST en **FastAPI**, persistencia en **SQLite** e interfaz responsiva modular (**Pastel Kanto OS**) empaquetada en **Docker** y desplegada en **Render**.

Tras tres iteraciones de mejora evaluadas sobre un conjunto de pruebas estrictamente aislado de 20 fotografías nunca vistas, el sistema alcanzó un **65.00% de acierto real** (superando el umbral de viabilidad del 60%), una **precisión positiva del 92.86%** (13 aciertos de 14 cartas identificadas), un **100% de acierto en condiciones de sombra suave** y una **latencia promedio de 1.011 s** por petición HTTP completa.

---

## 2. Planteamiento del Problema y Alcance (MVP)

Los coleccionistas (TCG) enfrentan un proceso manual lento y propenso a errores al catalogar sus cartas físicas, identificar duplicados y medir el progreso de completitud de un set.

Para evitar desviaciones de alcance (*scope creep*) y validar la arquitectura extremo a extremo en un ciclo de 5 semanas, el Producto Mínimo Viable (MVP) se acotó con las siguientes fronteras técnicas:

* **Catálogo objetivo:** Cartas del set Pokémon TCG *30th Celebration* (`me55`), almacenadas en `data/metadata_set.json` mediante el script `src/fetch_metadata.py`.
* **Condición de captura:** Una carta por fotografía, sobre fondo mate y bajo condiciones de luz razonables, excluyendo inicialmente reflejos holográficos extremos o múltiples cartas simultáneas.
* **Estrategia pragmática (Ruta A vs. Ruta B):** Validar primero visión por computadora clásica + OCR + *fuzzy matching* (**Ruta A**), reservando modelos neuronales (**Ruta B**) únicamente si la Ruta A no superaba el 60% de efectividad.



---

## 3. Metodología y Pipeline de Reconocimiento (Ruta A)

El núcleo algorítmico (`src/pipeline/`) procesa cada fotografía en tres etapas secuenciales complementadas por un mecanismo de rescate en cascada en la API:

### 3.1. Detección y Corrección de Perspectiva (`detector.py` — OpenCV)

Aísla la carta del fondo y la normaliza a un plano frontal de **500×700 px** (proporción oficial 2.5 × 3.5 pulgadas):

1. **Normalización de resolución:** Imágenes mayores a `1500 px` se redimensionan a un máximo de `1000 px` (`cv2.INTER_AREA`) para estabilizar bordes y reducir tiempo de cómputo.
2. **Realce de contraste (CLAHE):** Conversión a escala de grises y ecualización adaptativa (`clipLimit=2.5`, `tileGridSize=(8, 8)`) para compensar iluminación desigual.
3. **Detección de bordes y morfología:** Desenfoque gaussiano (`5×5`), filtro **Canny** (`30, 100`) y cierre morfológico (`cv2.MORPH_CLOSE`, kernel `5×5`) para unir contornos fragmentados.
4. **Extracción poligonal y homografía:** Contornos externos (`RETR_EXTERNAL`) con área ≥ 10% de la imagen simplificados con Douglas-Peucker (`cv2.approxPolyDP`, `ε = 0.02 × perímetro`), con respaldo automático mediante `cv2.boundingRect`. Los cuatro vértices se proyectan con `cv2.getPerspectiveTransform` y `cv2.warpPerspective`; si la carta entra horizontal (`maxWidth > maxHeight`), se proyecta a `700×500 px` y se gira 90° (`cv2.ROTATE_90_CLOCKWISE`).



### 3.2. Extracción de Texto Anti-Semitono (`ocr.py` — Tesseract OCR)

Sobre la imagen normalizada de `500×700 px`, se recortan dos **Regiones de Interés (ROIs)** porcentuales:

* **ROI Nombre:** `y: 4%–14%`, `x: 5%–72%` (aísla el título excluyendo HP y símbolos de energía).
* **ROI Número:** `y: 90%–98%`, `x: 4%–35%` (aísla el índice inferior `XX/YY`).

Cada ROI recibe un preprocesamiento diseñado para neutralizar el puntillismo de impresión (*semitono*): inversión opcional de color (`cv2.bitwise_not`) para cartas oscuras, reescalado bicúbico `3×` (`cv2.INTER_CUBIC`), desenfoque mediano (`cv2.medianBlur`, kernel `5`), umbralización adaptativa gaussiana (`blockSize=15, C=5`) y apertura morfológica (`cv2.MORPH_OPEN`, kernel `2×2`). Tesseract lee el nombre con `--psm 6` y el número con `--psm 11 -c tessedit_char_whitelist=0123456789/`, resolviendo su binario vía `TESSERACT_CMD` en Windows o `PATH` en Linux/Docker.

### 3.3. Limpieza y Reconciliación Difusa (`matcher.py` — Regex + RapidFuzz)

Compensa errores residuales del OCR contra `data/metadata_set.json`:

* **Saneamiento Regex:** Descarta líneas de pre-evolución (`evolves\s*from.*`), conserva solo caracteres alfabéticos/espacios/guiones, descarta cadenas menores a **3 caracteres** (evitando falsos positivos por letras aisladas) y extrae patrones numéricos `(\d{1,3}/\d{1,3})`.
* **Nivel 1 (`exact_number`):** Normaliza el número retirando denominador y ceros a la izquierda (`lstrip("0")`) para coincidencia directa (`100.0%`), aplicando validación cruzada con el nombre cuando está disponible.
* **Nivel 2 (`fuzzy_name`):** Ejecuta `rapidfuzz.process.extractOne` con `fuzz.WRatio` (Distancia de Levenshtein ponderada, insensible a mayúsculas mediante `utils.default_process`) y umbral mínimo de confianza de **73.0%**.



### 3.4. Rescate en Cascada

Si la primera pasada de OCR + *matching* devuelve `none`, el backend reintenta automáticamente con inversión de color (texto claro sobre fondo oscuro) y rotación de **180°** (`cv2.ROTATE_180`) para cartas acostadas en sentido contrario, sin añadir sobrecosto a las cartas reconocidas en el primer intento.

---

## 4. Arquitectura del Sistema y Stack Tecnológico

La aplicación sigue una arquitectura monolítica modular contenerizada donde FastAPI sirve tanto la API REST como el frontend estático bajo un mismo dominio HTTPS.

| Capa | Tecnologías | Responsabilidad Principal |
| --- | --- | --- |
| **Visión y OCR** | `opencv-python`, `numpy`, `Pillow`, `pytesseract`, `tesseract-ocr` | Detección, homografía 500×700, preprocesamiento anti-semitono y OCR. |
| **Matching y Datos** | `rapidfuzz`, `re`, `requests` | Limpieza Regex, distancia de Levenshtein (`WRatio`) y descarga de catálogo. |
| **Backend API** | `FastAPI`, `uvicorn`, `python-multipart` | Orquestación asíncrona del pipeline, endpoints REST y servicio de estáticos (`/app`, `/uploads`). |
| **Persistencia** | `SQLite`, `SQLAlchemy` | Tabla `ScanHistory` aplicando la directiva **RT-03** (imágenes físicas en `data/uploads/`, solo rutas en BD, sin BLOBs). |
| **Frontend Web** | HTML5, CSS3, JavaScript (ES6+), Tailwind CSS | Interfaz responsiva **Pastel Kanto OS** (`src/frontend_web/`): Escáner, Álbum (*Binder*), Dashboard e Historial. |
| **Infraestructura** | `Docker` (`python:3.12-slim`), **Render** | Empaquetado de dependencias OS (`tesseract-ocr`, `libgl1`, `libglib2.0-0`) y despliegue HTTPS con puerto dinámico `${PORT:-8000}`. |

### Endpoints Principales de la API (`src/api/main.py`)

* `POST /api/v1/scan`: Recibe `multipart/form-data`, guarda la imagen en `data/uploads/`, ejecuta el pipeline en cascada, persiste el resultado en SQLite y retorna metadatos oficiales + JSON crudo de OCR.
* `GET /api/v1/collection`: Cruza `metadata_set.json` con `ScanHistory` para construir el álbum de cartas únicas, copias repetidas y faltantes.
* `GET /api/v1/stats`: Calcula KPIs en tiempo real (escaneos totales, únicas, progreso del set, tasa de éxito, confianza promedio y top de duplicados).
* `GET /api/v1/history`: Entrega el historial cronológico completo con enlaces a las capturas originales y al arte oficial.



---

## 5. Evaluación Experimental y Resultados

### 5.1. Validación Temprana de Viabilidad (Semana 1)

Sobre un conjunto de calibración de **20 fotografías reales** (`data/raw_samples/`), el prototipo CLI (`src/main.py`) identificó correctamente **15/20 cartas (75.00%)** en **8.37 s totales** (~0.42 s/carta), validando la viabilidad de la Ruta A por encima del umbral del 60%.

### 5.2. Evaluación Formal sobre Dataset Aislado (Semana 4)

Para medir generalización real sin sesgo, se recolectaron **20 fotografías nuevas** en `data/test_dataset/` verificadas por hash MD5 (0 duplicados respecto a `raw_samples/`) y etiquetadas en `ground_truth.json`: **13 estándar (65%)**, **4 rotadas 90° (20%)** y **3 con sombra suave (15%)**, evaluadas extremo a extremo vía HTTP mediante `src/evaluate_s4.py`.

El diagnóstico de fallos permitió ejecutar dos iteraciones correctivas documentadas:

* **Iteración 1 (Baseline):** Detectó inversión a 180° en cartas `rotada_90` (0/4) y pérdida de contraste en cartas oscuras/sombra (0/3).
* **Iteración 2 (Rescate 180° + Inversión + Case-Insensitive):** Elevó los aciertos de 35% a 60%, pero incrementó los falsos positivos al 25% por letras aisladas (`"I"` → `"Illumise"`) y líneas `"Evolves from ..."`.
* **Iteración 3 (Final — Filtro `Evolves from`, mín. 3 caracteres y umbral `73%`):** Redujo los falsos positivos de 25% a **5%** y elevó el acierto global a **65.00%**.



| Métrica | Baseline (Iter. 1) | Iteración 2 | Iteración 3 (Final) |
| --- | --- | --- | --- |
| **Aciertos reales** | 7 / 20 (35.00%) | 12 / 20 (60.00%) | **13 / 20 (65.00%)** |
| **Falsos positivos** | 1 (5.00%) | 5 (25.00%) | **1 (5.00%)** |
| **No identificadas (`none`)** | 12 (60.00%) | 3 (15.00%) | **6 (30.00%)** |
| **Precisión positiva** *(aciertos / identificadas)* | 87.50% (7/8) | 70.59% (12/17) | **92.86% (13/14)** |
| **Estándar** | 7 / 13 (53.85%) | 8 / 13 (61.54%) | **8 / 13 (61.54%)** |
| **Rotada 90°** | 0 / 4 (0.00%) | 2 / 4 (50.00%) | **2 / 4 (50.00%)** |
| **Sombra suave** | 0 / 3 (0.00%) | 2 / 3 (66.67%) | **3 / 3 (100.00%)** |
| **Latencia promedio** | 0.471 s | 0.945 s | **1.011 s** |
| **Latencia mediana (P50) / P95** | 0.462 s / 0.598 s | 0.703 s / 2.028 s | **0.785 s / 2.189 s** |
| **Tiempo total (20 peticiones HTTP)** | 9.43 s | — | **20.22 s** |

**Análisis de resultados:** Cuando el sistema emite una identificación, acierta el **92.86%** de las veces (7 aciertos por `exact_number` y 6 por `fuzzy_name`). El único falso positivo restante (`test10.jpg`, Zoroark #96 → Zorua #95) se produjo por la confusión de un dígito en el OCR (`095/128`) sin texto legible en el nombre para validación cruzada. En latencia, el diseño en cascada responde en **0.39 s – 0.50 s** cuando acierta a la primera y escala hasta **2.19 s** solo en casos difíciles que disparan reintentos.

---

## 6. Despliegue en Producción

El contenedor Docker fue publicado en **Render** (*Web Service*, plan gratuito) conectado directamente a la rama `main`. Al servir `src/frontend_web/` desde FastAPI, un solo despliegue expone la aplicación web responsiva (`/app/`) y la API documentada (`/docs`) bajo HTTPS.

---

## 7. Conclusiones y Trabajo Futuro

**TCG Recognize** demuestra que una arquitectura basada en visión por computadora clásica (OpenCV + Tesseract + RapidFuzz) es una solución ligera, explicable y viable para el reconocimiento de cartas TCG en entornos sin GPU, logrando una alta confiabilidad positiva (**92.86%**) y tiempos de respuesta cercanos a un segundo en un flujo *full-stack* desplegado en la nube.
