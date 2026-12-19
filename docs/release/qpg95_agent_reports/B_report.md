# QP-G95 Agent B report: GR-156 per-person operator database aliases (+ lead addition: canary)

Status: **DONE (local only, nothing committed)**. Date: 2026-12-18.

## Status per task
| Task | Status |
|---|---|
| Pure helper `common/operator_aliases.py` (13 operator aliases + `canary`) | DONE [CODE][TEST] |
| settings.py wired to the helper; `default` untouched | DONE [CODE][TEST] |
| New aliases version/certify/educate/activate (personal mode only) | DONE |
| Existing 9 aliases: personal mode added, legacy mode byte-identical | DONE [TEST] |
| Lead addition: `canary` alias (non-production only) + `assert_non_production()` preflight | DONE [TEST] |
| Real PG tests, PG 15 (15.4) and exact 17.11 | DONE: 146/146 on each |
| docs/OPERATOR_IDENTITY.md (§7, incl. §7.7 Canary database), `.env.example` placeholders | DONE |
| Patches for files not owned | 3 required + 1 recommended (below), validated |

## Files changed (all in wt-qpg95; CRLF, no BOM)
- `backend/LearnLM/common/operator_aliases.py` (NEW, `git add -N` done)
- `backend/LearnLM/groups/test_qpg95_operator_aliases.py` (NEW, `git add -N` done)
- `backend/LearnLM/LearnLM/settings.py`: removed the 9 `if os.getenv("<A>_USER")` blocks (their comments kept), added one `DATABASES.update(build_operator_aliases(os.environ, default_user=DATABASES['default']['USER']))`. `default` is unchanged.
- `backend/LearnLM/.env.example`: commented placeholders only.
- `docs/OPERATOR_IDENTITY.md`: status lines, §4.5 note, new §7 (7.1–7.7).

## Design (decisions)
- Per alias `<A>`, the helper reads `<A>_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}`.
- **USER empty or unset: the alias is absent**, and the other variables are ignored. This is the existing contract: the pytest plugin and the rehearsal script blank only USER. `--alias x` then fails with "connection doesn't exist". There is no fallback to `default`.
- **Personal mode** (ROLE set):
  - PASSWORD and HOST are required; there is no ambient PGPASSWORD or PGHOST.
  - HOST is one host only, and a `-pooler` host is **refused**.
  - ROLE must match `[a-z_][a-z0-9_]{0,62}` **and** equal the alias's production service role (pinned by a test to the `_preimage_ops.ALLOWED_*_ROLES`). The connection gets `OPTIONS={'options':'-c role=<role>','sslmode':<SSLMODE or 'require'>}`.
  - USER must be a lowercase identifier, not `learnlm_*`, and not the role.
  - One personal login may serve only one alias.
- **Legacy mode** (no ROLE): byte-identical to the pre-QP-G95 dict (tested). It is the rollback path of §4.7, and it stops working by itself once the service roles are NOLOGIN.
  - The 4 new aliases refuse legacy mode.
- **Every mode** refuses:
  - USER `postgres`, `neondb_owner`, or the `default` USER;
  - a bad PORT or SSLMODE;
  - a DB name containing whitespace.
- **Fail closed at settings load** (`OperatorAliasError` ⊂ ImproperlyConfigured). All problems are listed at once, by **variable name only**.
  - Consequence: a partial operator config in the web service env would stop the web app. Documented as "never set `<ALIAS>_*` on Render".
- **Redaction:** each entry is `OperatorAliasSettings(dict)`. Its repr/str show PASSWORD, USER, HOST and NAME only as `<set>`/`<unset>` (tested with repr, str, format, pprint and deepcopy).
- **Which aliases need personal identity:** all 13 write actor-attributed evidence (`captured_by`, `created_by`/`frozen_by`, `applied_by`, `recorded_by`, `approved_by`, `reviewer`, `promoted_by`, `activated_by`). `reseed` stays undefined.
- **Canary (lead addition):**
  - Built from `CANARY_*` (DB not NAME, for consistency with every other alias). USER, PASSWORD, HOST and DB are required; DB has no default. ROLE is optional but must be a valid identifier.
  - Refused for DB `neondb` (any case), **any** `neon.tech` host, an empty host, a multi-host value, or `neondb_owner`.
  - Decision: no Neon host at all, because a branch endpoint cannot be told apart from production by name. A Neon-branch canary would need another DB name **and** a reviewed code change pinning the branch endpoint. This is documented.
  - `assert_non_production(databases)` requires that `default` and `canary` both exist, are both non-production, and are the SAME host, port and name. It raises with names and reasons only.
  - Lead finding confirmed [CODE]: `_question_trust.resolve_operator` uses `get_user_model().objects.filter(...)` with no `.using`, so it reads `default`. `load_dotenv(override=False)` means shell vars win. The procedure documented in §7.7 is to point POSTGRES_* at the canary DB too.

## Tests: exact results
- `groups/test_qpg95_operator_aliases.py`: **146 passed** on PG 15 (`server_version=15.4`, DB `test_learnlm_g95_b`), and **146 passed** on exact PG 17.11 (port 5434, `server_version=17.11 (Debian 17.11-1.pgdg13+2)`, DB `test_learnlm_g95_b1711`).
  - Pure construction and refusals: injection strings in ROLE, pooled or multi host, forbidden logins, duplicate logins, legacy byte-compat, no leakage.
  - Canary build and refusals; preflight pass and refuse.
  - Real `LearnLM.settings` in a child process, with every operator variable blanked first: no alias; personal aliases built; `default` identical, including its pool OPTIONS; 7 invalid configs refuse to load without leaking; canary preflight ok vs split.
  - Real PG:
    - (session_user, current_user) = (person, service);
    - `pg_stat_activity.usename` = person and rolinherit = false;
    - the person without ROLE gets "permission denied" and has_table_privilege(person) = False;
    - a role not held fails at connect;
    - the canary connects and passes the preflight.
- Mutation check (manual, restored byte-exact): **19/19 killed**. The 11 GR-156 mutants were: pooler, role pin, identifier, password, host, legacy-for-new, forbidden logins, duplicate logins, repr, sslmode default, and service-role-as-user. The 8 canary/preflight mutants were: neondb, neon host, empty host, DB default, split target, missing alias, canary not built, and role unchecked.
- Wider run on PG 15: `common/` + test_qpg86b + test_pre_image + test_qpg94_identity_production + test_qpg90_operator_identity + test_question_writer_guard + test_census + test_reference_create gave **1302 passed, 2 failed**. Both failures are the expected source-scan tests, fixed by patches P1/P2 below. With the patches applied in a temporary copy, the check passed 7/7; that file has been deleted.

## RED evidence
Before the settings.py wiring, the settings tests ran against the old settings: **7 failed / 10 passed**.
- `VERSION_USER` without a role was silently absent instead of refused.
- `STATUS_USER=postgres` **built a `status` alias as the cluster superuser** (old settings accepted it).
- A pooled host was accepted.
- A role injection was not refused.
- A missing password was accepted.
- The settings did not use the helper.

## Patches needed in files I do not own (validated)
**P1: `backend/LearnLM/common/test_feature_flags.py`**, in `env_vars_read_in_code()`, after the execution_config loop:
```python
    from common import operator_aliases
    for name in operator_aliases.ENVIRONMENT_VARIABLES:
        found.setdefault(name, set()).add("common/operator_aliases.py")
```
**P2: `docs/FEATURE_FLAGS.md`**: insert the section in `.../scratchpad/g95/agents/B_patch_FEATURE_FLAGS_section.md` before `## Adding configuration`. It covers the new `*_ROLE`/`*_SSLMODE`, `VERSION_*`, `CERTIFY_*`, `EDUCATE_*`, `ACTIVATE_*` and `CANARY_*` variables. P1 and P2 must land together, because without P1 the old names become "ghosts".

**P3: `backend/LearnLM/groups/test_qpg86b_legacy_reseed_retired.py`:**
```python
ROLE_ALIASES = ("remediate", "preimage", "hiddentest", "contract",
                "boilerplate", "oracle", "approve", "promote", "status",
                "version", "certify", "educate", "activate", "canary")
...
def test_the_observer_covers_every_alias_settings_can_define():
    from common.operator_aliases import ALL_ALIASES
    settings_source = (BACKEND_DIR / "LearnLM" / "settings.py").read_text(
        encoding="utf-8")
    # settings.py now defines operator aliases only through the helper.
    assert set(re.findall(r"DATABASES\[['\"]([a-z_]+)['\"]\]",
                          settings_source)) == {"default"}
    assert "build_operator_aliases(" in settings_source
    assert set(ALL_ALIASES) == set(ROLE_ALIASES)
```
(`test_the_readme_names_the_real_role_for_reseed_orchestrate` still passes: there is no `DATABASES['reseed']`.)

**P4 (recommended safety, pre-existing hazard): `backend/LearnLM/sparklm_test_isolation.py`.** Only `PREIMAGE_*` are blanked today. A developer `.env` with a complete legacy `ORACLE_*`/`APPROVE_*`/… set would create that alias under pytest, **pointing at production**. Append:
```python
from common.operator_aliases import ENVIRONMENT_VARIABLES as _OPERATOR_KEYS
for _name in _OPERATOR_KEYS:
    os.environ[_name] = ""
```
(`common/operator_aliases.py` is pure and safe to import before Django setup.) The same applies to `scripts/qpg92_local_reseed_rehearsal.py` `_BLANKED`: add `VERSION_USER`, `CERTIFY_USER`, `EDUCATE_USER`, `ACTIVATE_USER` and `CANARY_USER`.

## Residual risks
- [ASSUMPTION] Not verified on Neon:
  - whether Neon's direct endpoint accepts `-c role=` for a NOINHERIT login created by `neondb_owner`;
  - the `-pooler` refusal is a Neon host-name heuristic only.
- Fail-closed at load would take down the web app if a partial `<ALIAS>_*` set ever reached the Render env. Documented; the owner should keep these vars off Render.
- Legacy mode, which uses the shared service login, is still accepted for the 9 old aliases while enforcement is OFF. It is needed for the §4.7 rollback. There is no global "personal-only" switch; legacy mode dies naturally at §4.6 step 8 (NOLOGIN).
- libpq still reads other `PG*` env vars (PGSERVICE, PGSSLROOTCERT, …). The explicit user, password, host, port, db, options and sslmode win.
- Env-name collisions are possible for generic prefixes (`VERSION_*`, `STATUS_*`, `ORACLE_*`). `ORACLE_HOME`/`ORACLE_SID` are not read; only the 7 suffixes are.
- The canary refuses every Neon host, so a Neon-branch canary is impossible without a reviewed code change. This is deliberate.
- The canary preflight is a function. The canary procedure or command must actually call it (lead/runbook).
- SPARKLM_OPERATOR_IDENTITY was not touched; no network, no manage.py, no .env read.
