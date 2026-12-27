# compliance-secure-rag

Assistant RAG de conformité **open source**, prêt pour la production : il répond à partir de référentiels réglementaires officiels (EU AI Act, NIST AI RMF 1.0, NIST AI 600-1, OWASP LLM Top 10) et de documents internes d'audit, **uniquement avec des citations vérifiées**, et **cloisonne les documents par rôle directement dans PostgreSQL**.

[![CI](https://github.com/realnribal/compliance-secure-rag/actions/workflows/ci.yml/badge.svg)](https://github.com/realnribal/compliance-secure-rag/actions/workflows/ci.yml)

## Le problème

Un chatbot RAG classique branché sur des documents de conformité :

1. reformule ou invente une règle sans pointer l'article exact ;
2. mélange documents publics et rapports internes dans le même index ;
3. ne mesure pas si un changement de modèle ou de prompt dégrade les réponses.

Ce projet répond par trois garanties : **citation vérifiée ou abstention**, **Row-Level Security fail-closed**, **porte qualité en CI**.

## Architecture

```mermaid
flowchart LR
    Docs["Corpus PDF / Markdown<br/>(EU AI Act, NIST AI RMF/600-1, OWASP LLM + docs internes)"] --> Parse["Ingestion hors ligne<br/>Docling / PyMuPDF4LLM + bge-m3"]
    Parse --> DB[("PostgreSQL + pgvector<br/>FTS + Row-Level Security")]

    User["Interface web / CLI"] --> API["FastAPI + JWT<br/>(Keycloak : --profile sso)"]
    Agent["Agent IA"] --> MCP["Serveur MCP scopé par rôle"]
    MCP --> API

    API -->|"set_config('app.role', …, true)"| Core["Socle partagé<br/>HybridRetriever + reranker"]
    Core <--> DB

    Core --> Switch{"CompliancePipeline<br/>PIPELINE_ENGINE"}
    Switch -->|native| Native["native.py<br/>Python pur"]
    Switch -->|langchain| LC["langchain_graph.py<br/>LangGraph"]

    Native --> LLM["LLM OpenAI-compatible<br/>HF Router ou Ollama / vLLM"]
    LC --> LLM
    LLM --> Guard["CitationVerifier + PII"]
    Guard --> API

    Native -.-> LF["Langfuse<br/>engine:native / engine:langchain"]
    LC -.-> LF
    CI["GitHub Actions<br/>RLS + eval-quality-gate"] -.-> API
```

## Stack v1

| Couche | Choix | Rôle |
| --- | --- | --- |
| Parsing | Docling, fallback PyMuPDF4LLM | Hors ligne ; conserve `source`, `article_ou_section`, `page`, `access_level` |
| Stockage | PostgreSQL 16 + pgvector + FTS | Recherche hybride (RRF) dans une seule base |
| Sécurité | JWT HS256 + RLS | `analyst` : public ; `auditor` / `admin` : public + restreint ; sans rôle : 0 ligne |
| Embeddings | BAAI/bge-m3 (ONNX, FastEmbed) | 1024 dimensions, CPU |
| Reranking | BAAI/bge-reranker-v2-m3 (-int8 sur Space) | Cross-encoder local |
| Orchestration | `CompliancePipeline` | `native` ou `langchain` (LangGraph), comparaison côte à côte dans l'UI |
| LLM | Open-weights, API OpenAI-compatible | HF Router par défaut (fallback recherche & reranking sans `HF_TOKEN`), Ollama / vLLM via `LLM_BASE_URL` |
| Garde-fous | CitationVerifier + regex PII (+ Presidio optionnel) | Abstention si la preuve manque |
| Agents | SDK MCP officiel (v2) | `search_compliance_docs`, `ask_compliance` |
| Observabilité | Langfuse | Comparaison des deux moteurs |
| Évaluation | eval-quality-gate + pytest RLS | GO / NO-GO et tests anti-fuite |

## Corpus pré-ingéré (`db/dumps/corpus.dump`, 4,2 Mo)

| Niveau | Documents (9 au total) | Chunks (895) | Rôles |
| --- | --- | --- | --- |
| `public` | EU AI Act FR (EUR-Lex 2024/1689), NIST AI RMF 1.0, NIST AI 600-1 GenAI, OWASP LLM01 / LLM02 / LLM08 | 876 | `analyst`, `auditor`, `admin` |
| `restricted` | `docs/adr/0001-architecture-choices.md`, `SECURITY.md`, `docs/internal/pv-recette-rls-v1.md` | 19 | `auditor`, `admin` |

Le manifeste est `data/corpus/manifest.yaml`. Le niveau d'accès est déclaré, jamais déduit.

## Démarrage rapide

```bash
cp .env.example .env   # renseigner HF_TOKEN (optionnel : mode Recherche & Reranking actif sans HF_TOKEN)
make demo              # PostgreSQL + API + UI
```

- Interface de démo : http://localhost:8000
- Documentation OpenAPI : http://localhost:8000/docs
- État système & corpus : http://localhost:8000/v1/status

Ré-ingestion complète du corpus (hors ligne) :

```bash
make fetch-corpus
make ingest
make dump        # produit db/dumps/corpus.dump pour le Space Hugging Face
```

## Déploiement

- **Démo publique Hugging Face Spaces (Docker SDK, port 7860)** : voir le guide pas-à-pas [docs/deploy-hf-space.md](docs/deploy-hf-space.md) et le manifeste [deploy/hf-space/README.space.md](deploy/hf-space/README.space.md).
- **Production** : `docker-compose.yml` sur un VPS, derrière un reverse proxy TLS (Caddy ou Traefik), PostgreSQL sauvegardé, `DEMO_MODE=false`, profil `--profile langfuse`.

## Comparaison native vs LangChain / LangGraph

Même corpus, mêmes briques, même jeu de recette. Les valeurs seront renseignées à partir des traces Langfuse et des rapports eval-quality-gate.

| Métrique | native | langchain |
| --- | --- | --- |
| Exactitude des citations | à mesurer | à mesurer |
| Taux d'abstention correcte | à mesurer | à mesurer |
| Fuites RBAC (doit être 0) | à mesurer | à mesurer |
| Latence p50 / p95 | à mesurer | à mesurer |
| Tokens moyens / requête | à mesurer | à mesurer |

## Commandes

| Commande | Effet |
| --- | --- |
| `make demo` | Démarre la stack et affiche les jetons de démo |
| `make up` / `make down` | Démarre / arrête les services |
| `make fetch-corpus` / `make ingest` | Télécharge et ingère le corpus hors ligne |
| `make dump` | Exporte `db/dumps/corpus.dump` |
| `make lint` | ruff + mypy |
| `make test` | Tests unitaires |
| `make test-rls` | Tests RLS réels (nécessite `TEST_DATABASE_URL`) |
| `make eval` | Porte qualité eval-quality-gate |

Profils Docker optionnels :

```bash
docker compose --profile ingest run --rm ingest
docker compose --profile langfuse up -d
docker compose --profile local-llm up -d    # Ollama ; puis LLM_BASE_URL=http://ollama:11434/v1
docker compose --profile sso up -d          # Keycloak
```

## Décisions

Voir [docs/adr/0001-architecture-choices.md](docs/adr/0001-architecture-choices.md) et [docs/internal/pv-recette-rls-v1.md](docs/internal/pv-recette-rls-v1.md).

## Licence

Apache-2.0. Les référentiels ingérés restent soumis aux licences de leurs éditeurs.
