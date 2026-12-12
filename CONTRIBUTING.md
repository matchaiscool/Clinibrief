# Reglas de Contribución, Ramas y Commits — ClinicBrief

Este documento define las reglas obligatorias para los **3 desarrolladores** del equipo con el fin de evitar conflictos entre código de aplicación e infraestructura Docker, mantener la coherencia del historial Git y garantizar la **privacidad de los datos médicos**.

---

## 1. Regla de Oro: Separación de Docker Compose vs. Épicas/US

1. **`main` siempre debe funcionar:** Toda rama que se integre a `main` debe levantar correctamente con `docker compose up -d` sin pasos manuales ocultos.
2. **Prohibido tocar `docker-compose.yml` desde ramas de Épicas/US:**
   - Todo cambio en `docker-compose.yml`, `Dockerfile*`, `.env.example`, red interna o inicialización de modelos locales se realiza **únicamente** en ramas `infra/*` (por ejemplo, `infra/docker-compose`).
   - Si en tu rama de feature necesitas probar puertos distintos o variables locales temporales, crea un archivo `docker-compose.override.yml` local (ignorado por Git) o usa variables en `.env`.
   - Si tu User Story necesita una nueva dependencia Python, añádela a `backend/requirements.txt`; si requiere un paquete de sistema operativo en el `Dockerfile`, solicita o coordina el cambio en `infra/*` primero.
3. **No romper contratos compartidos:** Los esquemas en `backend/app/schemas/` son el contrato entre los 3 desarrolladores. Cualquier cambio de campo se hace con un commit de tipo `schema(contracts): ...` y se avisa al equipo antes del merge.

---

## 2. Convención de Ramas (Branches)

Toda rama debe partir de `main` actualizado (`git pull origin main`) y seguir exactamente este formato en minúsculas y kebab-case:

| Propósito | Patrón de nombre | Ejemplos válidos |
| :--- | :--- | :--- |
| **Infraestructura / Docker / Modelos** | `infra/<tema>` | `infra/docker-compose`<br>`infra/ollama-gemma-setup` |
| **Nueva User Story / Épica** | `feat/epic<N>-us<NN>-<resumen>` | `feat/epic1-us01-upload-ocr`<br>`feat/epic1-us02-voice-text`<br>`feat/epic2-us03-pass1-pydantic`<br>`feat/epic2-us04-dci-catalog`<br>`feat/epic3-us05-pass2-summary`<br>`feat/epic3-us06-dci-duplicity`<br>`feat/epic4-us07-view-source`<br>`feat/epic4-us08-export-1page` |
| **Corrección de errores** | `fix/<alcance>-<resumen>` | `fix/us03-illegible-fallback`<br>`fix/infra-ollama-healthcheck` |
| **Contratos compartidos** | `schema/<resumen>` | `schema/pass1-entity-models` |
| **Documentación / Reglas** | `docs/<resumen>` | `docs/plan-and-commit-rules` |

### Buenas prácticas de rama
- **1 User Story = 1 rama corta:** Evita acumular varias épicas en una sola rama para poder testear e integrar rápido.
- **No hacer push directo a `main`:** Todo cambio entra mediante Pull Request (o merge revisado por al menos otro integrante del equipo).

---

## 3. Reglas de Commits (Estándar Obligatorio)

Todos los commits deben seguir el estándar **Conventional Commits** adaptado a nuestras Épicas/US para que cualquier desarrollador entienda qué cambió y a qué historia pertenece.

### Formato

```text
<tipo>(<alcance>): <descripción corta en imperativo y minúscula>

[cuerpo opcional: qué problema resuelve o detalle técnico relevante]

[footer opcional: Refs: US-XX | Epic-X]
```

*(Nota: puedes activar la plantilla incluida ejecutando `git config commit.template .gitmessage`).*

### Tipos permitidos (`<tipo>`)
- `feat`: Implementación total o parcial de una User Story.
- `fix`: Corrección de un fallo o bug.
- `infra`: Cambios en `docker-compose.yml`, `Dockerfile`, `.env.example`, scripts de arranque o modelos locales.
- `schema`: Cambios en modelos Pydantic / contratos JSON compartidos.
- `test`: Pruebas unitarias, integración o fixtures sintéticos.
- `docs`: Documentación (`PLAN.md`, `CONTRIBUTING.md`, `readme.md`, etc.).
- `refactor`: Mejora interna de código sin cambiar comportamiento ni esquema.
- `chore`: Limpieza, `.gitignore`, dependencias menores.

### Alcances permitidos (`<alcance>`)
- `us-01`, `us-02`, `us-03`, `us-04`, `us-05`, `us-06`, `us-07`, `us-08`
- `epic-1`, `epic-2`, `epic-3`, `epic-4`
- `docker`, `models`, `contracts`, `privacy`, `ui`

### Ejemplos válidos vs. inválidos

**Válidos:**
```text
infra(docker): add isolated internal network and ollama gemma3 service
schema(contracts): define pydantic models for pass1 entities and source_id
feat(us-01): validate jpg/png/pdf size and extract ocr text with source_id
feat(us-03): enforce LOW_ILLEGIBLE flag when handwritten dose is ambiguous
feat(us-04): match extracted drugs against local dci csv catalog
feat(us-06): flag duplicate active ingredients sharing dci across records
fix(us-07): highlight evidence_quote inside source modal
test(us-05): add synthetic patient fixture for 1-page summary generation
```

**Inválidos (NO hacer):**
- `update files` / `fix bug` / `cambios` (sin tipo, sin alcance, sin contexto).
- `feat(us-03): add pass1 and also edit docker-compose ports` (mezcla código de US con infraestructura Docker en un mismo commit).
- `feat(us-01): upload real prescription photo for testing` (violación grave de privacidad).

### Reglas de atomicidad
- **Un commit = una intención lógica.** No mezcles cambios de `infra(docker)` con `feat(us-XX)`.
- **Primera línea <= 72 caracteres**, sin punto final.
- **No hagas commits de archivos generados o binarios de prueba reales.**

---

## 4. Reglas Estrictas de Privacidad (Obligatorio en Código y Commits)

1. **Cero datos reales de pacientes en el repositorio:**
   - Prohibido subir fotografías reales de recetas, PDFs médicos reales, audios reales o bases SQLite generadas.
   - Todo ejemplo de prueba debe ser **100% sintético** y guardarse únicamente en `fixtures/synthetic/`.
2. **Cero PHI en logs:**
   - En Python/FastAPI y JS está prohibido hacer `print()` o `logger.*()` con nombres de pacientes, transcripciones de audio, texto OCR completo o `evidence_quote`.
   - Permitido loggear únicamente: `source_id`, tipo de archivo, tamaño en bytes, código HTTP, tiempo de inferencia y `certainty` (`HIGH`/`MEDIUM`/`LOW_ILLEGIBLE`).
3. **Inferencia estrictamente local en desarrollo:**
   - Prohibido hardcodear endpoints de APIs externas o enviar imágenes/audios/textos de prueba fuera de la red Docker local en el flujo por defecto.
   - Toda URL del motor de IA debe leerse desde variables de entorno (`LLM_BASE_URL`, por defecto apuntando al servicio interno `http://llm-engine:11434`).
4. **Sin diagnósticos ni inventos:**
   - Pass 1 (US-03): ante duda o escritura ilegible, devolver `LOW_ILLEGIBLE`, nunca inventar dosis ni medicamentos.
   - Pass 2 (US-05): redacción estrictamente descriptiva/factual; prohibido emitir diagnósticos o recomendaciones terapéuticas.

---

## 5. Flujo Rápido para Probar Ramas en Paralelo

Para probar dos User Stories al mismo tiempo sin cambiar de carpeta ni pisar puertos:

```bash
# 1. Crear worktree para probar otra rama sin tocar tu carpeta actual
git worktree add ../clinicbrief-us03 feat/epic2-us03-pass1-pydantic

# 2. Levantar con nombre de proyecto y puertos propios
cd ../clinicbrief-us03
COMPOSE_PROJECT_NAME=cb_us03 FRONTEND_PORT=3003 BACKEND_PORT=8003 docker compose up -d --build

# 3. Al terminar, apagar y limpiar sin afectar tu rama principal
docker compose -p cb_us03 down
cd -
git worktree remove ../clinicbrief-us03
```

---

## 6. Checklist antes de abrir un Pull Request a `main`

- [ ] Mi rama parte de `main` actualizado y no modifica `docker-compose.yml` (salvo que sea una rama `infra/*`).
- [ ] Todos mis commits siguen `<tipo>(<alcance>): <descripción>`.
- [ ] `docker compose up -d` levanta sin errores ni pasos manuales extra.
- [ ] Se probó con datos sintéticos y **sin** conexión a APIs externas para PHI.
- [ ] Revisé que no haya `.env`, `.db`, imágenes/PDFs reales ni logs con texto clínico en el diff (`git diff --cached`).
- [ ] El código respeta los esquemas Pydantic compartidos y los criterios de aceptación de la US.
