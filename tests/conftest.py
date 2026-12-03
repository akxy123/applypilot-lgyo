"""Shared pytest fixtures for applypilot tests.

`tmp_db` yields a factory returning a fresh, schema-initialized SQLite
connection rooted at a tmp path. Each call is isolated — tests that need
multiple DBs get multiple calls.

Adaptation notes vs. original plan:
- database uses `_local` (threading.local), not `_thread_local`
- connections are cached in `_local.connections` dict keyed by path string
- init_db(db_path) accepts a path arg and returns the connection directly
"""

import sqlite3
from datetime import UTC

import pytest

# Module-level counter so repeated seed_job calls get unique URLs by default.
_seed_counter = [0]


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Yield a factory that returns a fresh sqlite3.Connection backed by a tmp file.

    Also monkeypatches applypilot.config.DB_PATH and APP_DIR so that
    `applypilot.database.get_connection()` returns the same connection.
    """
    from applypilot import config, database

    db_file = tmp_path / "applypilot.db"
    monkeypatch.setattr(config, "DB_PATH", db_file)
    monkeypatch.setattr(config, "APP_DIR", tmp_path)
    # Every user file resolves under tmp_path so tests never read or write
    # the real ~/.applypilot (profile, resume, searches, generated output).
    for name, rel in (("PROFILE_PATH", "profile.json"), ("RESUME_PATH", "resume.txt"),
                      ("RESUME_PDF_PATH", "resume.pdf"), ("SEARCH_CONFIG_PATH", "searches.yaml"),
                      ("ENV_PATH", ".env"), ("TAILORED_DIR", "tailored_resumes"),
                      ("COVER_LETTER_DIR", "cover_letters"), ("LOG_DIR", "logs")):
        monkeypatch.setattr(config, name, tmp_path / rel)
    # database.DB_PATH is imported by-name at module load, so patching only
    # config.DB_PATH leaves database.DB_PATH pointing at the real DB.
    monkeypatch.setattr(database, "DB_PATH", db_file)

    # Reset the module-level thread-local connection cache so get_connection
    # opens fresh against the new tmp path.  _local.connections is a dict
    # keyed by path string; clear it entirely to avoid any stale handle.
    if hasattr(database._local, "connections"):
        for conn in database._local.connections.values():
            try:
                conn.close()
            except Exception:
                pass
        database._local.connections.clear()

    def _factory() -> sqlite3.Connection:
        # init_db(db_path) creates the schema and returns the connection.
        return database.init_db(db_file)

    yield _factory

    # Cleanup: close the connection opened for the tmp db_file
    if hasattr(database._local, "connections"):
        path_key = str(db_file)
        conn = database._local.connections.pop(path_key, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


@pytest.fixture(autouse=True)
def _isolate_user_dir(tmp_path_factory, monkeypatch):
    """Every test runs against a throwaway app dir: no test can read or write
    the real ~/.applypilot (database, profile, settings, generated files).
    tmp_db re-points these again at its own tmp_path."""
    from applypilot import config, database
    home = tmp_path_factory.mktemp("applypilot_home")
    monkeypatch.setattr(config, "APP_DIR", home)
    monkeypatch.setattr(config, "DB_PATH", home / "applypilot.db")
    monkeypatch.setattr(database, "DB_PATH", home / "applypilot.db")
    for name, rel in (("PROFILE_PATH", "profile.json"), ("RESUME_PATH", "resume.txt"),
                      ("RESUME_PDF_PATH", "resume.pdf"), ("SEARCH_CONFIG_PATH", "searches.yaml"),
                      ("ENV_PATH", ".env"), ("TAILORED_DIR", "tailored_resumes"),
                      ("COVER_LETTER_DIR", "cover_letters"), ("LOG_DIR", "logs")):
        monkeypatch.setattr(config, name, home / rel)


@pytest.fixture(autouse=True)
def _presubmit_passes(request, monkeypatch):
    """Apply-selection tests that are not about the pre-submit check get a
    passing check, since their seeded jobs have no real package files.
    Mark a test ``@pytest.mark.real_presubmit`` to run the real check."""
    if request.node.get_closest_marker("real_presubmit"):
        return
    try:
        from applypilot.scoring import presubmit
    except ImportError:
        return
    monkeypatch.setattr(presubmit, "presubmit_ok", lambda conn, job: (True, []))


def pytest_configure(config):
    config.addinivalue_line("markers", "real_presubmit: run the real pre-submit check")


@pytest.fixture
def seed_job():
    """Return a callable that inserts a minimally-valid job row into a connection.

    Returns the full row dict so callers can assert on any field.
    The URL is available at ``row["url"]``.

    ``url_suffix`` is an optional keyword-only override (stripped before INSERT)
    that customises the URL path segment.  When omitted an auto-incrementing
    suffix is used so that repeated calls never collide on the UNIQUE ``url``
    constraint.
    """
    from datetime import datetime

    def _seed(conn: sqlite3.Connection, **overrides) -> dict:
        default_suffix = f"auto-{_seed_counter[0]}"
        _seed_counter[0] += 1
        suffix = overrides.get("url_suffix", default_suffix)
        now = datetime.now(UTC).isoformat()
        row = {
            "url": f"https://example.com/job/{suffix}",
            "title": "Senior Software Engineer",
            "description": "A job.",
            "full_description": "A full description.",
            "location": "Remote (US)",
            "site": "linkedin",
            "company": "acme",
            "application_url": "https://boards.greenhouse.io/acme/jobs/1",
            "fit_score": 9,
            "tailored_resume_path": "/tmp/resume.pdf",
            "cover_letter_path": "/tmp/cover.pdf",
            "discovered_at": now,
            "apply_status": None,
            "apply_attempts": 0,
            "scorer_version": 12,
            "package_version": 12,
        }
        row.update({k: v for k, v in overrides.items() if k != "url_suffix"})
        cols = ", ".join(row.keys())
        qs = ", ".join("?" * len(row))
        conn.execute(f"INSERT INTO jobs ({cols}) VALUES ({qs})", tuple(row.values()))
        conn.commit()
        return row

    return _seed


@pytest.fixture(autouse=True)
def _no_real_claude_calls(monkeypatch):
    """Tests must never spend the user's Claude usage: a real `claude -p`
    call from the claude-code provider fails the test. Tests of the provider
    monkeypatch claude_code._run_claude themselves."""
    try:
        from applypilot import claude_code
    except ImportError:
        return

    def _blocked(*args, **kwargs):
        raise AssertionError("A test tried to run the real Claude Code CLI")

    monkeypatch.setattr(claude_code, "_run_claude", _blocked)
