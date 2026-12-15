"""Step 9.2 tests for secure execution screenshot retrieval and evidence scoping."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.models import (  # noqa: E402
    EvidenceRecord,
    ExplorationRecord,
    Project,
    TestExecutionRecord,
)
from app.db.repository import (  # noqa: E402
    PersistenceError,
    PersistenceRepository,
    RecordNotFoundError,
)
from app.db.session import get_db, get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import _resolve_safe_screenshot_path, create_app  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
SAMPLE_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"


class Step92EvidenceContentTests(unittest.TestCase):
    """Security and functional tests for GET /api/executions/{execution_id}/evidence/{evidence_id}/content."""

    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self._run_tag = uuid4().hex[:10]
        self._artifacts_dir = self._base / "executions"
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._created_project_ids: list[UUID] = []

        env_test_db = os.getenv("TEST_DATABASE_URL", "").strip()
        if env_test_db:
            self.db_url = env_test_db
        else:
            self.db_url = f"sqlite:///{(self._base / 'step92_test.db').as_posix()}"

        self.settings = Settings(
            database_url=self.db_url,
            gemini_api_key="test-gemini-key",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._artifacts_dir,
            playwright_dom_inspection_enabled=False,
        )
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        try:
            if self._created_project_ids:
                with self.session_factory() as session:
                    session.execute(
                        sa.delete(Project).where(Project.id.in_(self._created_project_ids))
                    )
                    session.commit()
        finally:
            self.engine.dispose()
            reset_db_engines()
            self._temp_dir.cleanup()

    def _client(self, settings: Settings | None = None) -> TestClient:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings or self.settings
        return TestClient(app)

    def _seed_execution(self, suffix: str) -> tuple[UUID, str, str]:
        project_id = uuid4()
        exploration_id = f"exp_{self._run_tag}_{suffix}"
        execution_id = f"exec_{self._run_tag}_{suffix}"
        exec_uuid = uuid4()
        self._created_project_ids.append(project_id)

        with self.session_factory() as session:
            project = Project(
                id=project_id,
                name=f"Project {suffix}",
                base_url=f"https://example-{self._run_tag}-{suffix}.com/",
                normalized_origin=f"https://example-{self._run_tag}-{suffix}.com",
                hostname=f"example-{self._run_tag}-{suffix}.com",
            )
            exploration = ExplorationRecord(
                id=uuid4(),
                project_id=project_id,
                exploration_id=exploration_id,
                url=f"https://example-{self._run_tag}-{suffix}.com/",
                scope="main workflow",
                status="completed",
                inspection_performed=True,
                raw_payload={},
            )
            execution = TestExecutionRecord(
                id=exec_uuid,
                project_id=project_id,
                exploration_record_id=exploration.id,
                execution_id=execution_id,
                exploration_id=exploration_id,
                url=f"https://example-{self._run_tag}-{suffix}.com/",
                requested_test_ids=["tc_001"],
                status="failed",
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=0,
                failed_count=1,
            )
            session.add_all([project, exploration, execution])
            session.commit()

        return exec_uuid, exploration_id, execution_id

    def _add_evidence(
        self,
        *,
        project_id: UUID,
        exploration_record_id: UUID,
        execution_record_id: UUID,
        evidence_type: str = "failure_screenshot",
        mime_type: str | None = "image/png",
        artifact_path: str | None,
    ) -> UUID:
        evidence_id = uuid4()
        with self.session_factory() as session:
            session.add(
                EvidenceRecord(
                    id=evidence_id,
                    project_id=project_id,
                    exploration_record_id=exploration_record_id,
                    execution_record_id=execution_record_id,
                    test_id="tc_001",
                    evidence_type=evidence_type,
                    provenance="runtime_artifact",
                    page_url="https://example.com/",
                    artifact_path=artifact_path,
                    mime_type=mime_type,
                    metadata_payload={"status": "failed"},
                )
            )
            session.commit()
        return evidence_id

    def _get_ids(self, execution_id: str) -> tuple[UUID, UUID, UUID]:
        with self.session_factory() as session:
            row = session.scalar(
                sa.select(TestExecutionRecord).where(
                    TestExecutionRecord.execution_id == execution_id
                )
            )
            assert row is not None
            return row.project_id, row.exploration_record_id, row.id

    def test_valid_screenshot_retrieval_by_execution_id_and_uuid(self) -> None:
        exec_uuid, exploration_id, execution_id = self._seed_execution("valid")
        project_id, exp_uuid, _ = self._get_ids(execution_id)

        shot_dir = (self._artifacts_dir / exploration_id / execution_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_file = (shot_dir / "tc_001.png").resolve()
        shot_file.write_bytes(SAMPLE_PNG_BYTES)

        evidence_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            artifact_path=str(shot_file),
        )

        with self.session_factory() as session:
            ev_item = PersistenceRepository(session).get_execution_evidence(
                execution_id, evidence_id
            )
            self.assertEqual(ev_item.id, evidence_id)
            self.assertEqual(ev_item.execution_record_id, exec_uuid)

        with self._client() as client:
            for exec_ref in (execution_id, str(exec_uuid)):
                resp = client.get(
                    f"/api/executions/{exec_ref}/evidence/{evidence_id}/content"
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertEqual(resp.content, SAMPLE_PNG_BYTES)
                self.assertEqual(resp.headers["content-type"], "image/png")
                self.assertEqual(resp.headers["cache-control"], "private, no-store")
                self.assertEqual(resp.headers["x-content-type-options"], "nosniff")
                self.assertEqual(resp.headers["content-disposition"], "inline")

    def test_evidence_belonging_to_different_execution_returns_404(self) -> None:
        exec1_uuid, exp1_id, exec1_id = self._seed_execution("one")
        exec2_uuid, exp2_id, exec2_id = self._seed_execution("two")
        proj2_id, exp2_uuid, _ = self._get_ids(exec2_id)

        shot_dir = (self._artifacts_dir / exp2_id / exec2_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_file = (shot_dir / "tc_001.png").resolve()
        shot_file.write_bytes(SAMPLE_PNG_BYTES)

        ev2_id = self._add_evidence(
            project_id=proj2_id,
            exploration_record_id=exp2_uuid,
            execution_record_id=exec2_uuid,
            artifact_path=str(shot_file),
        )

        with self.session_factory() as session:
            with self.assertRaises(RecordNotFoundError):
                PersistenceRepository(session).get_execution_evidence(exec1_id, ev2_id)

        with self._client() as client:
            resp = client.get(
                f"/api/executions/{exec1_id}/evidence/{ev2_id}/content"
            )
            self.assertEqual(resp.status_code, 404)
            self.assertNotIn(str(self._artifacts_dir), resp.text)

            missing_exec_resp = client.get(
                f"/api/executions/exec_missing_{self._run_tag}/evidence/{ev2_id}/content"
            )
            self.assertEqual(missing_exec_resp.status_code, 404)

            missing_ev_resp = client.get(
                f"/api/executions/{exec1_id}/evidence/{uuid4()}/content"
            )
            self.assertEqual(missing_ev_resp.status_code, 404)

    def test_invalid_evidence_id_returns_422(self) -> None:
        _, _, execution_id = self._seed_execution("bad_id")

        with self.session_factory() as session:
            with self.assertRaises(PersistenceError) as ctx:
                PersistenceRepository(session).get_execution_evidence(
                    execution_id, "not-a-uuid"
                )
            self.assertEqual(ctx.exception.status_code, 422)

        with self._client() as client:
            resp = client.get(
                f"/api/executions/{execution_id}/evidence/not-a-uuid/content"
            )
            self.assertEqual(resp.status_code, 422)

    def test_missing_file_and_directory_return_404_without_path_leak(self) -> None:
        exec_uuid, exploration_id, execution_id = self._seed_execution("missing")
        project_id, exp_uuid, _ = self._get_ids(execution_id)

        shot_dir = (self._artifacts_dir / exploration_id / execution_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        missing_file = shot_dir / "deleted.png"

        ev_missing_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            artifact_path=str(missing_file),
        )
        ev_dir_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            artifact_path=str(shot_dir),
        )

        with self._client() as client:
            for ev_id in (ev_missing_id, ev_dir_id):
                resp = client.get(
                    f"/api/executions/{execution_id}/evidence/{ev_id}/content"
                )
                self.assertEqual(resp.status_code, 404)
                self.assertNotIn(str(self._base), resp.text)
                self.assertNotIn("deleted.png", resp.text)

    def test_path_traversal_and_outside_paths_are_rejected(self) -> None:
        exec_uuid, exploration_id, execution_id = self._seed_execution("traversal")
        project_id, exp_uuid, _ = self._get_ids(execution_id)

        outside_secret = (self._base / "secret_outside.png").resolve()
        outside_secret.write_bytes(b"SECRET_OUTSIDE_CONTENT")

        shot_dir = (self._artifacts_dir / exploration_id / execution_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        inside_valid = shot_dir / "legit.png"
        inside_valid.write_bytes(SAMPLE_PNG_BYTES)

        traversal_paths = [
            str(outside_secret),
            f"{shot_dir}/../../secret_outside.png",
            "../../secret_outside.png",
            "..\\..\\secret_outside.png",
            f"{shot_dir}/../{execution_id}/legit.png",
        ]
        evidence_ids = [
            self._add_evidence(
                project_id=project_id,
                exploration_record_id=exp_uuid,
                execution_record_id=exec_uuid,
                artifact_path=path_str,
            )
            for path_str in traversal_paths
        ]

        with self._client() as client:
            for ev_id in evidence_ids:
                resp = client.get(
                    f"/api/executions/{execution_id}/evidence/{ev_id}/content"
                )
                self.assertEqual(resp.status_code, 404)
                self.assertNotIn(b"SECRET_OUTSIDE_CONTENT", resp.content)
                self.assertNotIn(str(self._base), resp.text)

    def test_symlink_escape_is_rejected_when_supported(self) -> None:
        exec_uuid, exploration_id, execution_id = self._seed_execution("symlink")
        project_id, exp_uuid, _ = self._get_ids(execution_id)

        outside_secret = (self._base / "secret_symlink_target.png").resolve()
        outside_secret.write_bytes(b"SYMLINK_SECRET")
        outside_dir = (self._base / "outside_dir").resolve()
        outside_dir.mkdir(parents=True, exist_ok=True)
        (outside_dir / "escaped.png").write_bytes(b"DIR_SYMLINK_SECRET")

        shot_dir = (self._artifacts_dir / exploration_id / execution_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        file_symlink = shot_dir / "link.png"
        dir_symlink = self._artifacts_dir / exploration_id / "linked_exec"

        try:
            os.symlink(outside_secret, file_symlink)
            os.symlink(outside_dir, dir_symlink, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Filesystem symlinks not permitted in this environment: {exc}")

        ev_file_link = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            artifact_path=str(file_symlink),
        )
        ev_dir_link = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            artifact_path=str(dir_symlink / "escaped.png"),
        )

        with self._client() as client:
            for ev_id in (ev_file_link, ev_dir_link):
                resp = client.get(
                    f"/api/executions/{execution_id}/evidence/{ev_id}/content"
                )
                self.assertEqual(resp.status_code, 404)
                self.assertNotIn(b"SYMLINK_SECRET", resp.content)
                self.assertNotIn(str(self._base), resp.text)

    def test_wrong_evidence_type_and_wrong_mime_type_return_404(self) -> None:
        exec_uuid, exploration_id, execution_id = self._seed_execution("types")
        project_id, exp_uuid, _ = self._get_ids(execution_id)

        shot_dir = (self._artifacts_dir / exploration_id / execution_id).resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_file = (shot_dir / "tc_001.png").resolve()
        shot_file.write_bytes(SAMPLE_PNG_BYTES)

        wrong_type_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            evidence_type="execution_outcome",
            mime_type="image/png",
            artifact_path=str(shot_file),
        )
        wrong_mime_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            evidence_type="failure_screenshot",
            mime_type="text/html",
            artifact_path=str(shot_file),
        )
        missing_mime_id = self._add_evidence(
            project_id=project_id,
            exploration_record_id=exp_uuid,
            execution_record_id=exec_uuid,
            evidence_type="failure_screenshot",
            mime_type=None,
            artifact_path=str(shot_file),
        )

        with self._client() as client:
            for ev_id in (wrong_type_id, wrong_mime_id, missing_mime_id):
                resp = client.get(
                    f"/api/executions/{execution_id}/evidence/{ev_id}/content"
                )
                self.assertEqual(resp.status_code, 404)

    def test_database_unconfigured_and_sqlalchemy_error_return_503_safely(self) -> None:
        unconfigured_settings = self.settings.model_copy(update={"database_url": ""})
        with self._client(settings=unconfigured_settings) as client:
            resp = client.get(
                f"/api/executions/exec_{self._run_tag}_missing/evidence/{uuid4()}/content"
            )
            self.assertEqual(resp.status_code, 503)

        class _BrokenSession:
            def scalar(self, *_args: object, **_kwargs: object) -> object:
                raise OperationalError(
                    "SELECT 1",
                    {},
                    Exception("secret-connection-password-must-not-leak"),
                )

            def rollback(self) -> None:
                return None

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: self.settings
        app.dependency_overrides[get_db] = lambda: _BrokenSession()
        with TestClient(app) as client:
            resp = client.get(
                f"/api/executions/exec_{self._run_tag}_err/evidence/{uuid4()}/content"
            )
            self.assertEqual(resp.status_code, 503)
            self.assertEqual(
                resp.json()["detail"],
                "Execution evidence is temporarily unavailable.",
            )
            self.assertNotIn("secret-connection-password-must-not-leak", resp.text)

    def test_symlink_check_rejects_symlinked_leaf_or_directory_deterministically(self) -> None:
        shot_dir = (self._artifacts_dir / f"exp_{self._run_tag}" / f"exec_{self._run_tag}").resolve()
        shot_dir.mkdir(parents=True, exist_ok=True)
        shot_file = (shot_dir / "tc_001.png").resolve()
        shot_file.write_bytes(SAMPLE_PNG_BYTES)

        original_is_symlink = Path.is_symlink

        def _fake_leaf_symlink(path_obj: Path) -> bool:
            if path_obj == shot_file:
                return True
            return original_is_symlink(path_obj)

        with patch.object(Path, "is_symlink", autospec=True, side_effect=_fake_leaf_symlink):
            self.assertIsNone(
                _resolve_safe_screenshot_path(
                    str(shot_file),
                    artifacts_dir=self._artifacts_dir,
                )
            )

        def _fake_dir_symlink(path_obj: Path) -> bool:
            if path_obj == shot_dir:
                return True
            return original_is_symlink(path_obj)

        with patch.object(Path, "is_symlink", autospec=True, side_effect=_fake_dir_symlink):
            self.assertIsNone(
                _resolve_safe_screenshot_path(
                    str(shot_file),
                    artifacts_dir=self._artifacts_dir,
                )
            )


if __name__ == "__main__":
    unittest.main()
