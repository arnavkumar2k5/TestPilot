"""Tests for the database-backed global dashboard summary endpoint."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.db.models import (  # noqa: E402
    ExplorationRecord,
    Project,
    TestExecutionRecord,
    TestPlanRecord,
    TestStepResultRecord,
)
from app.db.session import get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import create_app  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
EXECUTION_STATUSES = ("passed", "failed", "blocked", "partial", "error")
CASE_STATUSES = ("passed", "failed", "blocked", "skipped", "error")


class DashboardSummaryApiTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self.db_url = f"sqlite:///{(self._base / 'dashboard.db').as_posix()}"
        self.settings = Settings(
            database_url=self.db_url,
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
        )
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        reset_db_engines()
        self._temp_dir.cleanup()

    def _client(self, settings: Settings | None = None) -> TestClient:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings or self.settings
        return TestClient(app)

    def test_empty_database_returns_zero_counts_and_empty_recent_lists(self) -> None:
        with self._client() as client:
            response = client.get("/api/dashboard/summary")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "total_projects": 0,
                "total_explorations": 0,
                "total_test_plans": 0,
                "total_test_cases": 0,
                "total_executions": 0,
                "execution_runs_by_status": {
                    "passed": 0,
                    "failed": 0,
                    "blocked": 0,
                    "partial": 0,
                    "error": 0,
                    "other": 0,
                },
                "test_case_outcomes": {
                    "passed": 0,
                    "failed": 0,
                    "blocked": 0,
                    "skipped": 0,
                    "error": 0,
                    "other": 0,
                },
                "recent_explorations": [],
                "recent_executions": [],
            },
        )

    def test_global_aggregates_include_more_than_100_records_and_recent_five(self) -> None:
        now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        project_ids = [uuid4(), uuid4()]
        exploration_rows = [
            ExplorationRecord(
                id=uuid4(),
                project_id=project_ids[index % 2],
                exploration_id=f"exp_dashboard_{index:03d}",
                url=f"https://dashboard-{index}.example.com/",
                scope="all pages",
                status="completed" if index % 2 == 0 else "partial",
                raw_payload={},
                created_at=now + timedelta(minutes=index),
                updated_at=now + timedelta(minutes=index),
            )
            for index in range(7)
        ]
        plans = [
            TestPlanRecord(
                id=uuid4(),
                project_id=project_ids[index % 2],
                exploration_record_id=None,
                exploration_id=None,
                url=f"https://plan-{index}.example.com/",
                scope="",
                model="test-model",
                inspection_performed=False,
                exploration_status=None,
                status="proposed",
                summary="summary",
                test_cases_count=index % 4,
                plan_payload={"test_cases": []},
                created_at=now + timedelta(seconds=index),
                updated_at=now + timedelta(seconds=index),
            )
            for index in range(105)
        ]

        executions = [
            TestExecutionRecord(
                id=uuid4(),
                project_id=project_ids[index % 2],
                exploration_record_id=exploration_rows[index % len(exploration_rows)].id,
                test_plan_record_id=None,
                execution_id=f"exec_dashboard_{index:03d}",
                exploration_id=exploration_rows[index % len(exploration_rows)].exploration_id,
                url=exploration_rows[index % len(exploration_rows)].url,
                requested_test_ids=["TC-001"],
                status=EXECUTION_STATUSES[index % len(EXECUTION_STATUSES)],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1 if EXECUTION_STATUSES[index % len(EXECUTION_STATUSES)] == "passed" else 0,
                failed_count=1 if EXECUTION_STATUSES[index % len(EXECUTION_STATUSES)] == "failed" else 0,
                blocked_count=1 if EXECUTION_STATUSES[index % len(EXECUTION_STATUSES)] == "blocked" else 0,
                automation_error_count=1 if EXECUTION_STATUSES[index % len(EXECUTION_STATUSES)] == "error" else 0,
                total_duration_ms=1.0,
                created_at=now + timedelta(seconds=index),
                updated_at=now + timedelta(seconds=index),
            )
            for index in range(105)
        ]
        case_results = [
            TestStepResultRecord(
                id=uuid4(),
                execution_record_id=executions[index].id,
                case_order=0,
                test_id="TC-001",
                test_title="Repeated case ID across executions",
                execution_readiness="deterministic_executable",
                test_status=CASE_STATUSES[index % len(CASE_STATUSES)],
                verification_status="proposed",
                step_number=step_number,
                instruction=f"Step {step_number}",
                action="navigate" if step_number == 1 else "assert_heading_visible",
                status="passed",
                duration_ms=1.0,
                created_at=now + timedelta(seconds=index),
            )
            for index in range(105)
            for step_number in ((1, 2) if index == 0 else (1,))
        ]
        case_results.extend(
            TestStepResultRecord(
                id=uuid4(),
                execution_record_id=executions[index].id,
                case_order=1,
                test_id="TC-002",
                test_title="Second case in one execution",
                execution_readiness="deterministic_executable",
                test_status="failed",
                verification_status="failed",
                step_number=1,
                instruction="Check second case",
                action="assert_heading_visible",
                status="failed",
                duration_ms=1.0,
                created_at=now + timedelta(seconds=index),
            )
            for index in [0]
        )

        with self.session_factory() as session:
            session.add_all(
                [
                    Project(
                        id=project_id,
                        name=f"Dashboard project {index}",
                        base_url=f"https://dashboard-project-{index}.example.com/",
                        normalized_origin=f"https://dashboard-project-{index}.example.com",
                        hostname=f"dashboard-project-{index}.example.com",
                        created_at=now,
                        updated_at=now,
                    )
                    for index, project_id in enumerate(project_ids)
                ]
            )
            session.flush()
            session.add_all(exploration_rows)
            session.flush()
            session.add_all(plans)
            session.add_all(executions)
            session.flush()
            session.add_all(case_results)
            session.commit()

        with self._client() as client:
            response = client.get("/api/dashboard/summary")

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["total_projects"], 2)
        self.assertEqual(body["total_explorations"], 7)
        self.assertEqual(body["total_test_plans"], 105)
        self.assertEqual(body["total_test_cases"], sum(index % 4 for index in range(105)))
        self.assertEqual(body["total_executions"], 105)
        self.assertEqual(
            body["execution_runs_by_status"],
            {
                "passed": 21,
                "failed": 21,
                "blocked": 21,
                "partial": 21,
                "error": 21,
                "other": 0,
            },
        )
        expected_case_counts = {
            status: sum(1 for index in range(105) if CASE_STATUSES[index % len(CASE_STATUSES)] == status)
            for status in CASE_STATUSES
        }
        expected_case_counts["failed"] += 1
        expected_case_counts["other"] = 0
        self.assertEqual(body["test_case_outcomes"], expected_case_counts)
        self.assertEqual(sum(body["test_case_outcomes"].values()), 106)
        self.assertEqual(
            [item["exploration_id"] for item in body["recent_explorations"]],
            [f"exp_dashboard_{index:03d}" for index in range(6, 1, -1)],
        )
        self.assertEqual(
            [item["execution_id"] for item in body["recent_executions"]],
            [f"exec_dashboard_{index:03d}" for index in range(104, 99, -1)],
        )

    def test_test_case_outcomes_count_cases_once_per_execution(self) -> None:
        now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
        project_id = uuid4()
        exploration = ExplorationRecord(
            id=uuid4(),
            project_id=project_id,
            exploration_id="exp_dashboard_outcomes",
            url="https://outcomes.example.com/",
            scope="all pages",
            status="completed",
            raw_payload={},
            created_at=now,
            updated_at=now,
        )
        execution_one = TestExecutionRecord(
            id=uuid4(),
            project_id=project_id,
            exploration_record_id=exploration.id,
            test_plan_record_id=None,
            execution_id="exec_dashboard_outcomes_1",
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            requested_test_ids=["TC-SHARED", "TC-SECOND"],
            status="failed",
            total_requested=2,
            attempted_count=2,
            completed_count=2,
            executed_count=2,
            passed_count=1,
            failed_count=1,
            blocked_count=0,
            automation_error_count=0,
            total_duration_ms=2.0,
            created_at=now,
            updated_at=now,
        )
        execution_two = TestExecutionRecord(
            id=uuid4(),
            project_id=project_id,
            exploration_record_id=exploration.id,
            test_plan_record_id=None,
            execution_id="exec_dashboard_outcomes_2",
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            requested_test_ids=["TC-SHARED"],
            status="blocked",
            total_requested=1,
            attempted_count=1,
            completed_count=0,
            executed_count=0,
            passed_count=0,
            failed_count=0,
            blocked_count=1,
            automation_error_count=0,
            total_duration_ms=1.0,
            created_at=now + timedelta(seconds=1),
            updated_at=now + timedelta(seconds=1),
        )
        step_rows = [
            TestStepResultRecord(
                id=uuid4(),
                execution_record_id=execution_one.id,
                case_order=0,
                test_id="TC-SHARED",
                test_title="Shared case",
                execution_readiness="deterministic_executable",
                test_status="passed",
                verification_status="passed",
                step_number=step_number,
                instruction=f"Step {step_number}",
                action="navigate",
                status="passed",
                duration_ms=1.0,
                created_at=now,
            )
            for step_number in (1, 2)
        ]
        step_rows.extend(
            [
                TestStepResultRecord(
                    id=uuid4(),
                    execution_record_id=execution_one.id,
                    case_order=1,
                    test_id="TC-SECOND",
                    test_title="Second case",
                    execution_readiness="deterministic_executable",
                    test_status="failed",
                    verification_status="failed",
                    step_number=1,
                    instruction="Check second case",
                    action="assert_heading_visible",
                    status="failed",
                    duration_ms=1.0,
                    created_at=now,
                ),
                TestStepResultRecord(
                    id=uuid4(),
                    execution_record_id=execution_two.id,
                    case_order=0,
                    test_id="TC-SHARED",
                    test_title="Shared case",
                    execution_readiness="deterministic_executable",
                    test_status="blocked",
                    verification_status="proposed",
                    step_number=1,
                    instruction="Navigate",
                    action="navigate",
                    status="blocked",
                    duration_ms=1.0,
                    created_at=now + timedelta(seconds=1),
                ),
            ]
        )

        with self.session_factory() as session:
            session.add(
                Project(
                    id=project_id,
                    name="Dashboard outcome project",
                    base_url="https://outcomes.example.com/",
                    normalized_origin="https://outcomes.example.com",
                    hostname="outcomes.example.com",
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            session.add(exploration)
            session.flush()
            session.add_all([execution_one, execution_two])
            session.flush()
            session.add_all(step_rows)
            session.commit()

        with self._client() as client:
            response = client.get("/api/dashboard/summary")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["test_case_outcomes"],
            {
                "passed": 1,
                "failed": 1,
                "blocked": 1,
                "skipped": 0,
                "error": 0,
                "other": 0,
            },
        )

    def test_missing_database_configuration_returns_http_503(self) -> None:
        settings_without_database = Settings(
            database_url="",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
        )
        with self._client(settings_without_database) as client:
            response = client.get("/api/dashboard/summary")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"],
            "PostgreSQL database is not configured. Set DATABASE_URL in backend/.env and run 'alembic upgrade head'.",
        )

    def test_sqlalchemy_failure_returns_safe_http_503(self) -> None:
        class FailingSession:
            def scalar(self, _statement: object) -> None:
                raise sa.exc.OperationalError(
                    "SELECT 1",
                    {},
                    RuntimeError("sensitive database diagnostics"),
                )

            def rollback(self) -> None:
                return None

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: self.settings
        app.dependency_overrides[get_db] = lambda: FailingSession()
        with TestClient(app) as client:
            response = client.get("/api/dashboard/summary")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": "Dashboard summary is temporarily unavailable."},
        )
        self.assertNotIn("sensitive database diagnostics", response.text)


if __name__ == "__main__":
    unittest.main()
