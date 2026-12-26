# Aegis Health Clinic — HIPAA Local Access & Encryption Policy

All patient clinical records at Aegis Health Clinic must be processed exclusively on air-gapped local infrastructure with zero cloud LLM egress.

## Session Lock & Access Controls (`HIPAA-SEC-04`)
- Policy **`HIPAA-SEC-04`** mandates an automatic **15-minute idle session lock** on all clinician workstations and RAG terminals.
- Every document retrieval query is logged with operator ID and collection name for quarterly HIPAA audits.

## Encryption at Rest & Key Rotation
- Local vector stores and SQLite metadata databases must reside on **AES-256-GCM** encrypted volumes with keys rotated every **90 days**.
- Unauthorized export of Protected Health Information (PHI) to external cloud endpoints is strictly prohibited.
