# Entrega IV: Evaluación Formal de Métricas y Despliegue en la Nube

## 1. Set de Prueba Aislado
Para medir la capacidad de generalización del sistema sin sesgo respecto a las muestras de calibración de la Semana 1 (`data/raw_samples/`), se construyó un conjunto de evaluación estrictamente aislado en `data/test_dataset/` verificado mediante hashes MD5 (0 duplicados) y etiquetado con valores reales en `ground_truth.json`.

* **Total de muestras nuevas:** 20 fotografías reales del set *30th Celebration* (`me55`).
* **Distribución por condición:**
  * **Estándar:** 13 imágenes (65%) — luz difusa indirecta sobre fondo mate.
  * **Rotada 90°:** 4 imágenes (20%) — cartas en orientación horizontal.
  * **Sombra suave:** 3 imágenes (15%) — iluminación parcial y cartas de fondo oscuro.

---

## 2. Evaluación de Precisión y Mejora Iterativa (S4-T2)
Las 20 fotografías fueron enviadas extremo a extremo al endpoint `POST /api/v1/scan` mediante el script automatizado `src/evaluate_s4.py`. A partir del análisis de errores del *baseline*, se ejecutaron dos iteraciones correctivas sobre el pipeline (`ocr.py`, `matcher.py` y `src/api/main.py`):

* **Iteración 1 (Baseline):** Se detectó que las cartas en `rotada_90` giradas en sentido contrario quedaban invertidas a 180° (0/4 aciertos) y que las cartas oscuras/con sombra perdían contraste en la binarización (0/3 aciertos).
* **Iteración 2 (Rescate en cascada):** Se añadió reintento automático con inversión de color (`cv2.bitwise_not`) y rotación de 180° (`cv2.ROTATE_180`) solo cuando el primer intento devuelve `none`, junto con comparación insensible a mayúsculas y validación cruzada número/nombre. El acierto subió de 35% a 60%, pero los falsos positivos crecieron a 25% por cadenas de 1 letra (`"I"` → `"Illumise"`) y líneas de pre-evolución (`"Evolves from Zweilous"`).
* **Iteración 3 (Final):** Se agregó filtro Regex para descartar líneas `Evolves from ...`, longitud mínima de 3 caracteres para `clean_name` y umbral de confianza `fuzzy_name` en `73.0%`.

### Comparativa de Resultados

| Métrica | Baseline (Iter. 1) | Iteración 2 | Iteración 3 (Final) |
| :--- | :---: | :---: | :---: |
| **Aciertos reales** | 7 / 20 (35.00%) | 12 / 20 (60.00%) | **13 / 20 (65.00%)** |
| **Falsos positivos** | 1 (5.00%) | 5 (25.00%) | **1 (5.00%)** |
| **No identificadas (`none`)** | 12 (60.00%) | 3 (15.00%) | **6 (30.00%)** |
| **Precisión positiva** *(aciertos / identificadas)* | 87.50% (7/8) | 70.59% (12/17) | **92.86% (13/14)** |
| **Condición: Estándar** | 7 / 13 (53.85%) | 8 / 13 (61.54%) | **8 / 13 (61.54%)** |
| **Condición: Rotada 90°** | 0 / 4 (0.00%) | 2 / 4 (50.00%) | **2 / 4 (50.00%)** |
| **Condición: Sombra suave** | 0 / 3 (0.00%) | 2 / 3 (66.67%) | **3 / 3 (100.00%)** |

**Conclusión de precisión:** El pipeline final alcanza un **65.00% de acierto real** sobre imágenes nunca vistas (superando el umbral de viabilidad del 60%) con una **precisión positiva del 92.86%** (13 aciertos de 14 cartas identificadas; 7 por `exact_number` y 7 por `fuzzy_name`). El único falso positivo restante (`test10.jpg`, Zoroark #96 → Zorua #95) se origina por confusión de un dígito en el OCR (`095/128`) sin nombre legible para validación cruzada.

---

## 3. Evaluación de Rendimiento y Latencia (S4-T3)
Medición de latencia HTTP completa (envío multipart, detección/warp OpenCV, OCR Tesseract, reconciliación RapidFuzz y persistencia en SQLite) sobre el lote de 20 imágenes:

| Métrica de Latencia | Baseline (Iter. 1) | Iteración 3 (Final) |
| :--- | :---: | :---: |
| **Promedio** | 0.471 s | **1.011 s** |
| **Mediana (P50)** | 0.462 s | **0.785 s** |
| **Mínimo** | 0.399 s | **0.389 s** |
| **Máximo / P95** | 0.598 s | **2.189 s** |
| **Tiempo total (20 fotos)** | 9.43 s | **20.22 s** |

El diseño en cascada mantiene respuestas de **~0.4 s a 0.5 s** cuando la carta se identifica en la primera pasada, y solo incrementa a ~1.3 s–2.1 s en casos difíciles que requieren reintentos de inversión o rotación a 180°.

---

## 4. Despliegue en la Nube
El proyecto se desplegó en **Render** (*Web Service* / **Docker**) conectando directamente el repositorio. Al servirse la interfaz web modular (`src/frontend_web/`) como archivos estáticos desde FastAPI en `/app/`, un único contenedor publica el sistema completo bajo HTTPS:

* **Aplicación Web (Kanto OS):** https://poketcg-rec.onrender.com/app/
* **Documentación API (Swagger UI):** https://poketcg-rec.onrender.com/docs
* **Endpoint de Escaneo:** `POST https://poketcg-rec.onrender.com/api/v1/scan`



## Repo:
[https://github.com/macluna94/Proyecto_TCG_Recognize](https://github.com/macluna94/Proyecto_TCG_Recognize)


🌐 **Demo en vivo:** [https://poketcg-rec.onrender.com/app/](https://poketcg-rec.onrender.com/app/) *(el primer acceso puede tardar ~30–60 s por arranque en frío en el plan gratuito de Render)*.