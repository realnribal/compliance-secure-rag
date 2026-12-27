# ADR 0001 — Choix d'architecture de compliance-secure-rag

- Statut : accepté
- Date : 2026-12-27
- Portée : v1

## Contexte

Les équipes sécurité et conformité interrogent des référentiels longs (ANSSI, EU AI Act, NIST AI RMF, CIS Controls) et des documents internes d'audit. Un RAG générique pose trois problèmes : réponses non vérifiables, fuites entre niveaux d'accès, et absence de mesure de fiabilité.

Ce document fait partie du **corpus interne restreint** du projet : il n'est visible que des rôles `auditor` et `admin`.

## Décisions

### 1. Parsing structuré avec Docling (fallback PyMuPDF4LLM)

Les PDF réglementaires contiennent des articles numérotés, des annexes et des tableaux. Un découpage à taille fixe casse les citations. Docling conserve la structure ; chaque chunk garde `source`, `article_ou_section`, `page` et `access_level`. Le parsing s'exécute **hors ligne uniquement**, jamais dans l'API runtime, pour limiter la mémoire CPU.

### 2. SQL explicite + PostgreSQL RLS plutôt qu'une abstraction de vector store

Le cloisonnement est appliqué par la base :

- rôle applicatif `app_user` non superuser, sans `BYPASSRLS` ;
- `ENABLE` et `FORCE ROW LEVEL SECURITY` ;
- `SELECT set_config('app.role', $1, true)` dans une transaction explicite (équivalent paramétré de `SET LOCAL`) ;
- sans rôle, ou avec un rôle inconnu : 0 ligne (fail-closed).

Un filtre applicatif ajouté après la recherche pourrait être oublié. La RLS s'applique à toute lecture de `chunks` et `documents`.

### 3. Deux moteurs derrière `CompliancePipeline`

`PIPELINE_ENGINE=native|langchain`. Le socle partagé expose seulement les briques atomiques (`HybridRetriever`, `RerankerProvider`, `CitationVerifier`, `LLMClient`). Chaque moteur orchestre la boucle recherche → rerank → génération → vérification des citations → retry ou abstention. La comparaison dans Langfuse (tags `engine:native` et `engine:langchain`) porte donc sur l'orchestration, pas sur un simple appel LLM.

### 4. Pourquoi pas LlamaIndex

LlamaIndex est adapté au RAG, mais :

1. Le projet compare déjà un moteur natif open source et LangChain/LangGraph. Un troisième framework augmenterait la surface sans répondre à une question nouvelle.
2. Dans les offres AI Engineer orientées agents, RAG de production et MCP, LangChain/LangGraph est plus souvent demandé.
3. LlamaIndex abstrait la couche de données. Ici, la valeur démontrée est justement un retrieval SQL lisible (`pgvector` + FTS + RLS), explicable ligne par ligne en entretien ou en audit.

### 5. LLM open-weights, mode hybride

API OpenAI-compatible unique. Par défaut, Hugging Face Router (`https://router.huggingface.co/v1`, `HF_TOKEN`). Bascule souveraine par `LLM_BASE_URL` vers Ollama ou vLLM. Aucun SDK propriétaire.

### 6. Authentification v1

JWT HS256 signés par l'API, rôles `analyst`, `auditor`, `admin`. Keycloak reste un profil Docker optionnel (`--profile sso`).

### 7. Observabilité

Langfuse, auto-hébergé (profil `langfuse`) ou offre cloud. Désactivé si les clés sont absentes.

## Conséquences

- L'ingestion utilise le rôle propriétaire ; l'API n'a que `SELECT`.
- Les chiffres du tableau comparatif du README doivent provenir de mesures réelles (Langfuse + eval-quality-gate), jamais d'estimations.
- Le Space Hugging Face est une démo publique ; la production cible est Docker Compose sur un VPS, derrière un reverse proxy TLS.
