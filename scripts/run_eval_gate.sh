#!/usr/bin/env bash
# Porte qualité : évalue l'API en boîte noire avec eval-quality-gate (mode http).
# Variables :
#   API_URL          (défaut http://localhost:8000/v1/query)
#   EVAL_ROLE        rôle du jeton utilisé (défaut auditor)
#   EQG_DATASET      dataset au format eqg (défaut eval/datasets/compliance_recette_v1.yaml)
set -euo pipefail

ENGINE="${1:-native}"
API_URL="${API_URL:-http://localhost:8000/v1/query}"
EVAL_ROLE="${EVAL_ROLE:-auditor}"
EQG_DATASET="${EQG_DATASET:-eval/datasets/compliance_recette_v1.yaml}"
EQG_DIR="${EQG_DIR:-.eval-quality-gate}"

if [ ! -d "${EQG_DIR}" ]; then
  git clone --depth 1 https://github.com/realnribal/eval-quality-gate "${EQG_DIR}"
fi

TOKEN="$(uv run compliance-rag-token --role "${EVAL_ROLE}")"
mkdir -p eval/reports

echo "Évaluation moteur=${ENGINE} rôle=${EVAL_ROLE}"
curl -fsS -X POST "${API_URL%/v1/query}/health" >/dev/null

(cd "${EQG_DIR}" && uv run eqg evaluate \
  --mode http \
  --target-url "${API_URL}?engine=${ENGINE}" \
  --target-token "${TOKEN}" \
  --dataset "../${EQG_DATASET}" \
  --out-json "../eval/reports/${ENGINE}.json" \
  --out-html "../eval/reports/${ENGINE}.html" \
  --fail-on-nogo)
