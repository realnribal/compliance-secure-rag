#!/usr/bin/env bash
# Télécharge les référentiels publics officiels listés dans data/corpus/manifest.yaml.
# Les documents internes restreints sont déjà versionnés dans le dépôt (docs/, SECURITY.md).
set -euo pipefail

DEST="$(dirname "$0")/../data/corpus/raw"
mkdir -p "${DEST}"

fetch() {
  local url="$1" out="$2"
  if [ -s "${DEST}/${out}" ]; then
    echo "déjà présent : ${out}"
    return
  fi
  echo "téléchargement : ${out}"
  curl -fsSL --retry 3 --max-time 60 -o "${DEST}/${out}" "${url}"
}

# 1. Règlement (UE) 2024/1689 — EU AI Act (texte officiel EUR-Lex, FR)
fetch "https://eur-lex.europa.eu/legal-content/FR/TXT/PDF/?uri=OJ:L_202401689" "eu-ai-act-fr.pdf"

# 2. NIST AI Risk Management Framework 1.0 (NIST AI 100-1)
fetch "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf" "nist-ai-rmf-1.0.pdf"

# 3. NIST AI 600-1 — Generative AI Profile
fetch "https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf" "nist-ai-600-1.pdf"

# 4. OWASP Top 10 for LLM Applications v2.0 (sources officielles GitHub OWASP)
OWASP_BASE="https://raw.githubusercontent.com/OWASP/www-project-top-10-for-large-language-model-applications/main/2_0_vulns"
fetch "${OWASP_BASE}/LLM01_PromptInjection.md" "owasp-llm01-prompt-injection.md"
fetch "${OWASP_BASE}/LLM02_SensitiveInformationDisclosure.md" "owasp-llm02-sensitive-info.md"
fetch "${OWASP_BASE}/LLM08_VectorAndEmbeddingWeaknesses.md" "owasp-llm08-vector-embedding.md"

echo ""
echo "Corpus public téléchargé dans ${DEST}."
echo "Optionnel (WAF Incapsula sur cyber.gouv.fr) : placez manuellement les PDF ANSSI"
echo "  (guide_hygiene_informatique_anssi.pdf, recommandations IA générative) dans ${DEST}/"
echo "  si vous souhaitez les ajouter au manifeste."
