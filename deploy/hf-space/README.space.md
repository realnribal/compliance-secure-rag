---
title: Compliance Secure RAG
emoji: 🛡️
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
license: apache-2.0
short_description: RAG conformité (EU AI Act, NIST, OWASP) avec PostgreSQL RLS
---

# compliance-secure-rag — Démo live

Assistant RAG de conformité open source avec :
- **Cloisonnement documentaire par rôle dans PostgreSQL** (Row-Level Security *fail-closed*, rôle `app_user` non superuser) ;
- **Recherche hybride** (`pgvector` + FTS + RRF) et **reranking** `BAAI/bge-reranker-v2-m3-int8` ;
- **Double moteur** (`native` Python pur vs `langchain` LangGraph) comparable côte à côte ;
- **Citations vérifiées** ou abstention automatique.

## Configuration des Secrets du Space

- `HF_TOKEN` *(recommandé)* : active la génération complète via Hugging Face Router (`Qwen/Qwen2.5-72B-Instruct`). Sans `HF_TOKEN`, le Space fonctionne en **mode Recherche & Reranking (sans LLM)** avec RLS 100 % actif.
- `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` *(optionnels)* : active le tracing des deux moteurs dans Langfuse.
