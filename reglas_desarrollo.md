# Plan de Desarrollo y Prototipado Rápido — ClinicBrief

## 1. Principios Rectores

1. **Privacidad de los datos del paciente (Prioridad 0):**
   - **100% Local-First en prototipado:** Toda inferencia de IA (OCR/Visión, transcripción de voz y Gemma Pass 1 / Pass 2) se ejecuta dentro de contenedores locales en la máquina del desarrollador, sin enviar datos clínicos (PHI/PII) a APIs externas.
   - **Aislamiento de red Docker:** Los servicios de base de datos, almacenamiento de archivos e inferencia de IA operan en una red Docker interna (`internal: true`) sin salida a Internet.
   - **Cero PHI en logs y repositorio:** Prohibido registrar texto clínico (`evidence_quote`, transcripciones, OCR crudo o nombres) en `stdout`/`stderr` o logs de contenedores. Solo se registra `source_id`, latencia y estado HTTP.
   - **Datos sintéticos exclusivamente:** Prohibido subir, usar o probar con recetas, análisis o audios reales de pacientes. Todo dato de prueba debe ser ficticio y residir en `fixtures/synthetic/`.
   - **Almacenamiento efímero / purgable:** Los archivos subidos y la base local viven en volúmenes locales ignorados por Git, con opción de purga inmediata (`DELETE /api/session` o reinicio limpio `docker compose down -v`).

2. **Despliegue rápido y sin fricción:**
   - Levantar todo el entorno debe tomar **2 comandos** (`cp .env.example .env` y `docker compose up -d`), con descarga automática del modelo local en el primer arranque y caché persistente en volumen Docker.
   - Sin dependencias obligatorias de GPU: configuración pensada para funcionar en CPU o GPU local de forma transparente.

3. **Desarrollo paralelo sin bloqueos (3 desarrolladores):**
   - **Contratos primero:** El esquema JSON/Pydantic compartido se define en `main` antes de paralelizar, permitiendo que Frontend, Pass 1 y Pass 2 trabajen contra mocks deterministas.
   - **Infraestructura desacoplada de features:** El desarrollo de `docker-compose.yml` y `Dockerfile` vive en su propia rama (`infra/*`), separada de las ramas de Épicas/User Stories (`feat/epic*`).

---

## 2. Arquitectura Docker Local y Stack de IA

```text
+-------------------------------------------------------------------+
| Host (localhost:${FRONTEND_PORT} / localhost:${BACKEND_PORT})      |
+-------------------------------------------------------------------+
        |                                       |
        v                                       v
+------------------+                  +-----------------------------+
|    frontend      |  /api/*          |          backend            |
| HTML5/CSS3/JS    | ---------------> | FastAPI + Pydantic v2       |
| (Nginx / static) |                  | PyMuPDF + RapidOCR/Whisper  |
+------------------+                  | Catálogo DCI (CSV local)    |
                                      | SQLite local (volumen)      |
                                      +-----------------------------+
                                                |
                   red interna (internal: true) | HTTP local
                                                v
                                      +-----------------------------+
                                      |         llm-engine          |
                                      | Ollama (Gemma local)        |
                                      | Volumen: ollama_models      |
                                      +-----------------------------+
```

### Componentes seleccionados para prototipado veloz

| Capa | Tecnología recomendada | Rol en ClinicBrief | Por qué agiliza el prototipo |
| :--- | :--- | :--- | :--- |
| **LLM Local (Pass 1 & 2)** | **Ollama** (`gemma3:4b` por defecto, configurable en `.env`) | Extracción JSON estricta (US-03) y consolidación factual de 1 página (US-05). | Un solo contenedor estándar; soporta `format` con JSON Schema para cumplir Pydantic y visión multimodal si hace falta. |
| **OCR / Documentos** | **PyMuPDF (`fitz`)** + **RapidOCR** (o fallback multimodal con `gemma3`) | Extraer texto de PDFs y fotografías `JPG`/`PNG` de recetas (US-01). | Corre 100% offline en CPU dentro del contenedor backend sin API keys externas. |
| **Audio / Voz** | **faster-whisper** (`base` o `small`, idioma `es`) | Transcripción local de notas de voz (US-02). | Rápido en CPU, sin latencia ni fuga de audio hacia la nube. |
| **Backend & Validación** | **Python + FastAPI + Pydantic v2** | Pipeline ingesta -> Pass 1 -> DCI -> Pass 2 -> API REST. | Validación estricta automática, OpenAPI/Swagger (`/docs`) listo para pruebas rápidas de los 3 devs. |
| **Datos y Catálogo** | **SQLite** (en volumen local) + **CSV oficial DCI** | Persistencia ligera de `source_id`, entidades y cruce genérico (US-04). | Cero configuración de servidor SQL adicional; fácil de resetear. |
| **Frontend** | **HTML5 + CSS3 + JavaScript** (alineado al stack del proyecto) | Carga, vista resumen 1 página, modal `[View Source]` y `@media print` (US-07, US-08). | Sin build complejo ni dependencias pesadas; editable y recargable al instante con volumen montado. |

### Regla de despliegue simple
El repositorio mantendrá en `infra/docker-compose`:
- `docker-compose.yml`: definición base limpia (`frontend`, `backend`, `llm-engine`) con `healthcheck` y red interna para privacidad.
- `.env.example`: puertos parametrizados (`FRONTEND_PORT=3000`, `BACKEND_PORT=8000`, `OLLAMA_MODEL=gemma3:4b`, `MOCK_LLM=false`).
- `Makefile` (o `scripts/dev.sh`): atajos simples (`make up`, `make down`, `make test`, `make purge`).
- **Perfil `mock` (`MOCK_LLM=true`)**: permite probar Frontend, ingesta y lógica de alertas/DCI al instante en equipos con poca RAM sin levantar `llm-engine`.

---

## 3. Alcance Técnico por Épica y User Story

| Épica / US | Funcionalidad clave | Entregable técnico y criterio crítico |
| :--- | :--- | :--- |
| **Épica 1 · US-01** | Carga de recetas (`JPG`, `PNG`) y análisis (`PDF`) | Validación de formato y tamaño máximo sin bloquear la UI; asignación de `source_id` UUID; extracción OCR cruda almacenada localmente. |
| **Épica 1 · US-02** | Notas de voz o texto rápido | Grabación/subida de audio + transcripción literal local con `faster-whisper` (o texto libre directo) vinculada a un `source_id` y enviada al Pass 1. |
| **Épica 2 · US-03** | Extracción atómica (Gemma Pass 1 + Pydantic) | Esquema estricto con `entity_type` (`medication`, `dosage`, `frequency`, `allergy`, `lab_value`, `date`, `symptom`), `source_id`, `evidence_quote` textual exacta y certeza (`HIGH`, `MEDIUM`, `LOW_ILLEGIBLE`). **Regla:** si es ambiguo/ilegible, marcar `LOW_ILLEGIBLE` y nunca inferir. |
| **Épica 2 · US-04** | Normalización con catálogo abierto DCI (CSV) | Búsqueda exacta y por similitud controlada (ej. `rapidfuzz`) contra CSV local. Adjunta `dci_name` oficial o etiqueta `"No verificado en catálogo"`. |
| **Épica 3 · US-05** | Resumen clínico consolidado de 1 página (Pass 2) | Consolida **Alergias**, **Medicación Activa vs. Previa**, **Cronología de Eventos/Síntomas** y **Resultados Recientes de Laboratorio**. Estrictamente descriptivo/factual: prohibido diagnosticar o recomendar tratamientos. |
| **Épica 3 · US-06** | Alertas factuales (duplicidad de DCI) | Regla determinista sobre datos consolidados + Pass 2: detecta >= 2 registros activos con la misma **DCI** (ej. dos marcas de Paracetamol) y enlaza ambos `source_id`. |
| **Épica 4 · US-07** | Verificación `[View Source]` | Modal en UI que carga el archivo original por `source_id` (imagen, fragmento PDF o transcripción) y resalta `evidence_quote`; alerta visual destacada si es `LOW_ILLEGIBLE`. |
| **Épica 4 · US-08** | Exportación PDF / Impresión 1 página | Vista `@media print` (y/o generación PDF limpia) de 1 sola página: fecha de generación, alertas arriba, jerarquía clara, sin barras de navegación. |

---

## 4. Estrategia de Ramas y Reparto para 3 Desarrolladores

### Principio clave: `docker-compose` separado de las Épicas/US

- **`main`**: Rama estable de integración. Siempre debe poder levantarse con `docker compose up -d`.
- **`infra/docker-compose`**: Rama exclusiva para `Dockerfile`, `docker-compose.yml`, `.env.example`, red privada, caché de modelos y `Makefile`. **Ninguna rama de Épica/US debe modificar `docker-compose.yml`.**
- **`feat/epic<N>-us<NN>-<nombre>`**: Ramas independientes por User Story o pareja de User Stories.

### Reparto sugerido (3 Desarrolladores en paralelo)

| Desarrollador | Responsabilidad principal | Ramas asignadas |
| :--- | :--- | :--- |
| **Dev 1** | **Ingesta Multimodal + Modo Consulta UI** (Épica 1 y Épica 4) | `feat/epic1-us01-upload-ocr`<br>`feat/epic1-us02-voice-text`<br>`feat/epic4-us07-view-source`<br>`feat/epic4-us08-export-1page` |
| **Dev 2** | **Núcleo IA Pass 1 + Catálogo DCI** (Épica 2) | `feat/epic2-us03-pass1-pydantic`<br>`feat/epic2-us04-dci-catalog` |
| **Dev 3** | **Consolidación Pass 2 + Alertas + Contratos API** (Épica 3 + Infra base) | `infra/docker-compose` (Fase 0)<br>`feat/epic3-us05-pass2-summary`<br>`feat/epic3-us06-dci-duplicity` |

---

## 5. Cómo Testear Varias Funcionalidades al Mismo Tiempo

Para que los 3 desarrolladores (o un mismo dev en su máquina) puedan levantar y probar **distintas ramas simultáneamente** sin colisiones de puertos ni re-descargar modelos:

1. **Contratos Pydantic compartidos desde la Fase 0:**
   - El directorio `backend/app/schemas/` (con los modelos `IngestResponse`, `ExtractedEntity`, `DCIEnrichedEntity`, `ClinicalSummary`, `DuplicateAlert`) se mergea primero a `main`.
   - Cada servicio expone datos sintéticos de fallback cuando `MOCK_LLM=true` o usando `fixtures/synthetic/*.json`. Así Dev 1 puede probar `[View Source]` (US-07) sin esperar a que Dev 2 termine Pass 1 (US-03).

2. **Múltiples ramas corriendo en paralelo con `git worktree` + `COMPOSE_PROJECT_NAME`:**
   - En lugar de hacer `git checkout` destructivo cada vez, cada rama puede abrirse en una carpeta paralela con `git worktree`:
     ```bash
     git worktree add ../cb-us01 feat/epic1-us01-upload-ocr
     git worktree add ../cb-us03 feat/epic2-us03-pass1-pydantic
     ```
   - Cada instancia se levanta con distinto nombre de proyecto y puertos en `.env` (o variables inline), **compartiendo el mismo volumen de modelos Ollama (`ollama_models`)**:
     ```bash
     # Terminal 1 (probar US-01)
     COMPOSE_PROJECT_NAME=cb_us01 FRONTEND_PORT=3001 BACKEND_PORT=8001 docker compose up -d --build

     # Terminal 2 (probar US-03)
     COMPOSE_PROJECT_NAME=cb_us03 FRONTEND_PORT=3003 BACKEND_PORT=8003 docker compose up -d --build
     ```
   - Si no se quieren levantar 2 instancias de `ollama`, se define un `ollama` compartido o se usa `MOCK_LLM=true` en las ramas de UI/reglas deterministas.

3. **Cambios locales temporales sin ensuciar el repo:**
   - Si un desarrollador necesita probar una variable o montaje especial en su rama de feature, usa `docker-compose.override.yml` (que está en `.gitignore`) y **nunca** edita `docker-compose.yml`.

---

## 6. Roadmap de Ejecución en Fases Cortas

### Fase 0: Cimientos y Contratos (Bloque inicial)
- Merge de `infra/docker-compose`: `docker-compose.yml` funcional, red interna de privacidad, Ollama + `gemma3:4b`, `backend` FastAPI skeleton y `frontend` estático.
- Merge de `schema(contracts)`: modelos Pydantic exactos (`source_id`, `evidence_quote`, `certainty`, entidades, resumen 1 página), CSV DCI de ejemplo y `fixtures/synthetic/`.
- **Criterio de salida:** Los 3 devs ejecutan `docker compose up -d` y ven `/docs` + UI base en `< 5 minutos`.

### Fase 1: Desarrollo Paralelo por Épica (Sprints cortos independientes)
- **Dev 1:** US-01 (upload + OCR local) y US-02 (audio Whisper + texto).
- **Dev 2:** US-03 (prompt + JSON Schema Gemma Pass 1 + `LOW_ILLEGIBLE`) y US-04 (cruce CSV DCI).
- **Dev 3:** US-05 (prompt Gemma Pass 2 factual 1 página) y US-06 (lógica de duplicidad por DCI).
- Cada US se valida de forma aislada con pruebas unitarias y `curl`/Swagger usando fixtures sintéticos.

### Fase 2: Integración Progresiva en `main`
1. Merge de US-01 / US-02 + US-03 / US-04 (pipeline completo Ingesta -> Pass 1 -> DCI).
2. Merge de US-05 / US-06 (consolidación Pass 2 + alertas).
3. Merge de US-07 / US-08 (trazabilidad `[View Source]` + exportación/impresión 1 página).

### Fase 3: Verificación End-to-End y Auditoría de Privacidad
- Prueba de flujo completo con al menos: 1 receta manuscrita sintética (con un dato ilegible), 1 PDF de laboratorio sintético, 1 nota de voz/texto y 2 medicamentos con distinta marca pero igual DCI.
- Verificación de privacidad:
  - Contenedores de datos/IA funcionando sin acceso a Internet (`internal: true`).
  - Inspección de `docker compose logs` verificando cero fugas de PHI.
  - Verificación de `git status` confirmando cero archivos de prueba reales ni `.env` versionados.
