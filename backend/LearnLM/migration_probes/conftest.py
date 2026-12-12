"""
Opt-in migration probes (QP-G90): their own disposable database, never the
suite's.

These tests migrate the schema backwards and forwards. Run on the shared test
database they would race every other test, so three things keep them apart:

  * this directory is outside `groups/` and `common/`, so `pytest groups
    common` never collects it;
  * every probe is SKIPPED unless `SPARKLM_MIGRATION_PROBE=1` is set, and
    skipped again if anything outside this directory was collected in the
    same session (the session database is shared by every test in it);
  * the test database is renamed to `PROBE_DATABASE` (must start with
    `learnlm_g90_probe`). The root conftest's locality checks still apply:
    the host must be local.
"""

import os
import pathlib

import pytest

#: A probe database name must start with one of these (QP-G91 adds its own
#: per-target names, e.g. `learnlm_g91_probe_pg1711`).
PROBE_PREFIXES = ("learnlm_g90_probe", "learnlm_g91_probe")
PROBE_DATABASE = os.getenv("SPARKLM_PROBE_DB", "learnlm_g90_probe_migrations")
_HERE = pathlib.Path(__file__).resolve().parent

if not PROBE_DATABASE.startswith(PROBE_PREFIXES):
    raise pytest.UsageError(
        f"SPARKLM_PROBE_DB={PROBE_DATABASE!r}: a probe database name must "
        f"start with one of {PROBE_PREFIXES} so it can never be a real "
        f"database")


@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    """Point the TEST database at the disposable probe database."""
    from django.conf import settings

    database = settings.DATABASES["default"]
    database.setdefault("TEST", {})["NAME"] = PROBE_DATABASE
    assert database["TEST"]["NAME"] == PROBE_DATABASE


def pytest_collection_modifyitems(config, items):
    def is_probe(item):
        return _HERE in pathlib.Path(str(item.fspath)).resolve().parents

    probes = [item for item in items if is_probe(item)]
    if not probes:
        return
    if os.getenv("SPARKLM_MIGRATION_PROBE") != "1":
        reason = "opt-in: set SPARKLM_MIGRATION_PROBE=1 (see README.md)"
    elif len(probes) != len(items):
        reason = ("migration probes must run alone: other tests share the "
                  "session database")
    else:
        return
    for item in probes:
        item.add_marker(pytest.mark.skip(reason=reason))
