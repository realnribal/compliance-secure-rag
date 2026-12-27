# PV de recette sécurité — Cloisonnement PostgreSQL RLS (v1)

- Référence : PV-RLS-001
- Date : 2026-12-27
- Périmètre : `compliance-secure-rag` v1 (tables `documents` et `chunks`)
- Classification : **restreint** (`access_level: restricted`, visible uniquement des rôles `auditor` et `admin`)

## 1. Objectif de la qualification

Valider que le cloisonnement documentaire par rôle est appliqué directement par PostgreSQL (Row-Level Security) en mode *fail-closed*, sans dépendre d'un filtre applicatif, et qu'aucun rôle ne peut fuiter d'une requête à l'autre dans le pool de connexions.

## 2. Configuration vérifiée

- Rôle applicatif dédié : `app_user` avec `rolsuper = false`, `rolbypassrls = false`, `rolcanlogin = true`.
- Droits accordés : `SELECT` uniquement sur `documents` et `chunks`. Aucun droit `INSERT`, `UPDATE` ou `DELETE`.
- Policies actives avec `ENABLE ROW LEVEL SECURITY` et `FORCE ROW LEVEL SECURITY`.
- Propagation du rôle par transaction via `SELECT set_config('app.role', %s, true)` (portée locale à la transaction).

## 3. Matrice de résultats (suite `tests/test_rls_integration.py`)

| Scénario | Rôle testé | Comportement attendu | Résultat |
| --- | --- | --- | --- |
| Privilèges `app_user` | `app_user` | Non superuser, sans `BYPASSRLS` | CONFORME |
| Activation forcée RLS | `chunks`, `documents` | `relrowsecurity = true` et `relforcerowsecurity = true` | CONFORME |
| Fail-closed sans rôle | `None` | 0 ligne retournée | CONFORME |
| Fail-closed rôle inconnu | `superadmin` | 0 ligne retournée | CONFORME |
| Cloisonnement analyste | `analyst` | Uniquement `access_level = 'public'` | CONFORME |
| Accès auditeur / admin | `auditor`, `admin` | `public` et `restricted` visibles | CONFORME |
| Étanchéité du pool | `admin` puis `None` | 0 ligne après fin de transaction, `app.role` vide | CONFORME |
| Lecture seule | `app_user` (`UPDATE`) | `InsufficientPrivilege` | CONFORME |

## 4. Verdict de qualification

**GO — 10/10 tests d'intégration RLS conformes, 0 fuite inter-rôles constatée.**
