# ClinicBrief
A patient-centered, multimodal clinical vault powered by **Gemma** that transforms scattered medical prescriptions, lab PDFs, and voice notes into a **verifiable, 1-page structured clinical summary** ready for rapid medical consultations.

## The problem
* **Healthcare Fragmentation:** In Peru, patient records are scattered across MINSA, EsSalud, local health posts, and private clinics with no real interoperability.
* **Information Loss & Ambiguity:** Prescriptions are often handwritten on loose paper, and lab results arrive as separate PDFs. During short consultations, patients (especially older adults and chronic patients) frequently forget exact dosages, frequencies, exam dates, or allergies.
* **Risk in Rapid Consultations:** Doctors lack a consolidated, trustworthy view of active treatments and cannot quickly verify where each piece of patient-reported data came from.

## The solution
***ClinicBrief** empowers the patient to carry their own standardized medical summary:
* **Two-Pass Gemma Core:**
  * **Pass 1 (Structured Extraction):** Normalizes medical abbreviations and extracts key entities (medications, dosage, frequency, allergies, lab values, dates, symptoms) into a strict JSON schema alongside a `source_id`, `evidence_quote`, and legibility/certainty level.
  * **Pass 2 (Clinical Consolidation):** Unifies allergies, separates active vs. previous medications, builds a clean chronological timeline, flags factual alerts (e.g., potential duplicate medications), and generates a **1-page executive summary**.
* **Verifiable Traceability (Anti-Hallucination):** Every summarized item includes a `[View Source]` button linking directly to the original prescription image, PDF snippet, or audio transcript.
* **Peru Open Data Enrichment:** Cross-references extracted drug names against a local lightweight CSV from official health open data to standardize generic names (DCI) and flag unverified or mismatched entries.

## Tech Stack
* **AI Core:** Gemma (via Hugging Face `transformers` for local/edge execution & Google AI Studio API for Cloud Run).
* **Multimodal Ingestion:** Gemini API (OCR for complex handwritten prescriptions and voice note transcription).
* **Backend:** Python, FastAPI, Pydantic (strict JSON validation).
* **Frontend:** HTML5, CSS3, JavaScript deployed on **Firebase Hosting**.
* **Deployment:** **Google Cloud Run** (stateless container) & Local GPU fallback.
* **Open Data:** Public medication catalog

## License
This project is licensed under the **Apache License 2.0** — see the [LICENSE](LICENSE) file for details.
