## Per-person operator connections (GR-156, QP-G95)

Every operator alias is built by `common/operator_aliases.py`, which
`settings.py` calls with `os.environ`; the module declares the variables it
reads in its ENVIRONMENT_VARIABLES tuple. The ten sections above still describe each
alias's role; this section adds the personal-login variables and four new
aliases: `version` (`learnlm_version_rw`), `certify` (`learnlm_certify_rw`),
`educate` (`learnlm_educate_rw`) and `activate` (`learnlm_activate_rw`).
Design and owner steps: `docs/OPERATOR_IDENTITY.md` §4 and §7.

Rules for every alias `<A>`: `<A>_USER` unset or empty means the alias does
not exist. With `<A>_ROLE` set (personal mode), `<A>_USER` is the person's own
NOINHERIT login, `<A>_PASSWORD` and `<A>_HOST` (the direct, non `-pooler`
endpoint) are required, and the connection assumes the service role with
`-c role=<A>_ROLE`. Without `<A>_ROLE` (legacy mode), the old shared-login
dict is built unchanged; the four new aliases refuse legacy mode. Any partial
or invalid configuration stops settings from loading, and the error names
variables only.

| Variable | What it does | Risk if wrong |
|---|---|---|
| `REMEDIATE_{ROLE,SSLMODE}`, `PREIMAGE_{ROLE,SSLMODE}`, `HIDDENTEST_{ROLE,SSLMODE}`, `CONTRACT_{ROLE,SSLMODE}`, `BOILERPLATE_{ROLE,SSLMODE}`, `ORACLE_{ROLE,SSLMODE}`, `APPROVE_{ROLE,SSLMODE}`, `PROMOTE_{ROLE,SSLMODE}`, `STATUS_{ROLE,SSLMODE}` | `_ROLE`: the service role the person assumes. It must be exactly the alias's role (e.g. `learnlm_approve_rw`) and turns personal mode on. `_SSLMODE`: libpq `sslmode`; personal mode defaults to `require`. | A wrong or malformed role refuses to load. `disable` sends the password in clear text; use it only against a local server. |
| `VERSION_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}` | The `version` alias (`version_record_canonical`, `question_versions --apply`). Personal mode only. | `VERSION_USER` without `VERSION_ROLE` refuses to load. |
| `CERTIFY_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}` | The `certify` alias (`certify_language --runner judge0 --record`, `judge0_ledger`). Personal mode only. | As above. |
| `EDUCATE_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}` | The `educate` alias (`educational_review_record`). Personal mode only. | As above. |
| `ACTIVATE_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}` | The `activate` alias (`activate_version`). Personal mode only. | As above. |

| `CANARY_{USER,PASSWORD,HOST,PORT,DB,ROLE,SSLMODE}` | The NON-PRODUCTION `canary` alias for the Judge0 canary. USER, PASSWORD, HOST and DB are required (DB has no default); ROLE is optional. | It refuses to exist for the database `neondb`, any `neon.tech` host or an empty host. The canary shell must also point `POSTGRES_*` at the same database: operator lookup reads through `default` (`OPERATOR_IDENTITY.md` §7.7). |

Except for `canary`, `_DB` defaults to `neondb` and `_PORT` to `5432` for every alias. Never set
any of these in the web service's environment (Render). They belong only on
an operator's own machine.

