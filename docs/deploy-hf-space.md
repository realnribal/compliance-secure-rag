# Déployer compliance-secure-rag sur Hugging Face Spaces (Docker SDK)

Ce guide permet de publier la démo live sur Hugging Face Spaces en 5 minutes, avec le corpus déjà pré-ingéré (`db/dumps/corpus.dump`, 9 documents / 895 chunks).

## Prérequis

- Un compte Hugging Face et un token avec droit d'inférence (`HF_TOKEN`).
- Le dépôt `compliance-secure-rag` cloné en local (contenant `db/dumps/corpus.dump`).

## Étape 1 — Créer le Space

1. Ouvrir [huggingface.co/new-space](https://huggingface.co/new-space).
2. Choisir :
   - **Space name** : `compliance-secure-rag`
   - **License** : `apache-2.0`
   - **Select the Space SDK** : **Docker** (template *Blank*)
   - **Space hardware** : `CPU basic (2 vCPU · 16 GB RAM · Free)`
3. Cliquer sur **Create Space**.

## Étape 2 — Configurer les Secrets du Space

Dans l'onglet **Settings → Variables and secrets** du Space :

| Nom | Type | Requis | Valeur |
| --- | --- | --- | --- |
| `HF_TOKEN` | Secret | Recommandé | Votre token Hugging Face (active la génération LLM via HF Router). Sans lui, le Space tourne en mode Recherche & Reranking. |
| `LLM_MODEL` | Variable | Optionnel | `Qwen/Qwen2.5-72B-Instruct` (défaut) |
| `LANGFUSE_PUBLIC_KEY` | Secret | Optionnel | Clé publique Langfuse |
| `LANGFUSE_SECRET_KEY` | Secret | Optionnel | Clé secrète Langfuse |
| `LANGFUSE_BASE_URL` | Variable | Optionnel | `https://cloud.langfuse.com` |

## Étape 3 — Pousser le code sur le Space

Hugging Face Spaces lit `README.md` (pour le frontmatter `sdk: docker`, `app_port: 7860`) et `Dockerfile` à la racine du dépôt du Space.

```bash
# Dans un dossier temporaire ou sur une branche dédiée `hf-space`
git checkout -b hf-space
cp deploy/hf-space/README.space.md README.md
cp Dockerfile.space Dockerfile
git add README.md Dockerfile db/dumps/corpus.dump
git commit -m "chore: configure Hugging Face Space Docker SDK"

git remote add space https://huggingface.co/spaces/<votre-user>/compliance-secure-rag
git push space hf-space:main --force
```

> Note : `db/dumps/corpus.dump` pèse ~4,2 Mo ; il passe directement en Git standard sans Git LFS (ou via `git lfs track "*.dump"` si vous agrandissez le corpus).

## Étape 4 — Vérifier le déploiement

1. Suivre les logs dans l'onglet **Logs** du Space :
   - `[space] Restauration du corpus pré-ingéré (/app/db/dumps/corpus.dump)`
   - `[space] Démarrage FastAPI + UI sur 0.0.0.0:7860 (DEMO_MODE=true)`
2. Vérifier l'état :
   - `GET /health` -> `"status": "ok"`, `"database": "ok"`
   - `GET /v1/status` -> 6 documents publics (876 chunks) et 3 documents restreints (19 chunks)
3. **Tester le scénario RBAC en 2 clics dans l'UI** :
   - Laisser le rôle sur `analyst` et cliquer sur **« 🔒 Tester l'isolation RBAC (doc restreint) »** -> aucun extrait restreint n'est retourné (0 fuite ; abstention en mode LLM).
   - Cliquer sur le rôle `auditor` (génère un vrai JWT HS256 via `/v1/demo-token`) puis relancer la même question -> les extraits de `adr-0001-architecture` et `pv-recette-rls-v1` (`restricted`) apparaissent avec leurs citations vérifiées.
   - Activer **« Comparer les 2 moteurs côte à côte »** pour comparer `native` vs `langchain`.

## Remarque sur le premier appel (cold start)

Lors de la toute première requête après le démarrage du Space, FastEmbed télécharge les poids ONNX de `BAAI/bge-m3` et `BAAI/bge-reranker-v2-m3-int8` dans `/home/user/.cache/models` (~15–25 s une seule fois), puis les requêtes suivantes répondent en quelques centaines de millisecondes à 2 secondes sur CPU.
