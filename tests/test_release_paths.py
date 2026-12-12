import pytest
import sqlite3

from core.orchestrator.config import PipelineError, private_file


@pytest.mark.parametrize("name", [".env", ".env.local", "nested/.env.private", "../outside.txt"])
def test_private_artifacts_reject_credentials_and_escapes(tmp_path, name):
    with pytest.raises(PipelineError):
        private_file(tmp_path / "private", name)


def test_private_artifact_allows_placeholder_and_regular_files(tmp_path):
    assert private_file(tmp_path, "draft/email.txt") == tmp_path / "draft" / "email.txt"
    assert private_file(tmp_path, ".env.example") == tmp_path / ".env.example"


def test_private_artifacts_reject_internal_credential_symlink(tmp_path):
    sentinel = tmp_path / ".env"
    sentinel.write_text("SYNTHETIC=unchanged", encoding="utf-8")
    link = tmp_path / "email.txt"
    try:
        link.symlink_to(sentinel)
    except OSError:
        pytest.skip("Creating symlinks requires Windows developer mode or privilege")
    with pytest.raises(PipelineError, match="Linked"):
        private_file(tmp_path, "email.txt")
    assert sentinel.read_text(encoding="utf-8") == "SYNTHETIC=unchanged"


def test_doctor_closes_its_database_connection(paths, monkeypatch):
    from core.orchestrator import cli
    cli.initialize(paths)
    original = cli.connect
    opened = []

    def tracked(*args, **kwargs):
        connection = original(*args, **kwargs)
        opened.append(connection)
        return connection

    monkeypatch.setattr(cli, "connect", tracked)
    cli.doctor(paths)
    assert opened
    for connection in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")
