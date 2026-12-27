# Politique de sécurité

Ce document fait partie du corpus interne restreint (`access_level: restricted`). Il n'est visible que des rôles `auditor` et `admin`.

## Modèle de menace (v1)

| Risque | Mesure |
| --- | --- |
| Fuite d'un document restreint vers un `analyst` | PostgreSQL RLS sur `chunks` et `documents`, rôle `app_user` non superuser, `FORCE ROW LEVEL SECURITY` |
| Fuite de rôle entre requêtes via le pool | `set_config('app.role', …, true)` local à la transaction |
| Contournement de la RLS par un compte privilégié | L'API refuse de démarrer si la connexion est superuser ou `BYPASSRLS` |
| Réponse non sourcée ou citation inventée | `CitationVerifier` : chaque citation doit correspondre à un chunk récupéré pour ce rôle ; sinon retry puis abstention |
| Élévation de privilège par jeton forgé | JWT HS256, algorithme imposé, expiration et émetteur vérifiés |
| Données personnelles dans les réponses | Détection regex (e-mail, IBAN, clés d'API, IP), Presidio optionnel, masquage ou blocage |
| Injection de prompt | Règles déterministes en complément ; elles ne remplacent pas la RLS |

## Secrets

- Ne jamais committer `.env`, `HF_TOKEN`, `JWT_SECRET` ni les clés Langfuse.
- Générer `JWT_SECRET` avec `openssl rand -hex 32`.
- En production, changer les mots de passe `postgres` et `app_user` fournis pour le développement local.

## Signalement

Signaler une vulnérabilité en privé au mainteneur du dépôt, sans ouvrir d'issue publique.
