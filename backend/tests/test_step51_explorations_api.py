"""Step 5.1 tests for PersistenceRepository.list_explorations() and GET /api/explorations."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.models import ExplorationRecord, Project  # noqa: E402
from app.db.repository import PersistenceRepository  # noqa: E402
from app.db.session import get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas.exploration import PageInfo, WebsiteExploration  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _sample_exploration(
    exploration_id: str,
    *,
    url: str,
    status: str = "completed",
) -> WebsiteExploration:
    return WebsiteExploration(
        exploration_id=exploration_id,
        url=url,
        status=status,  # type: ignore[arg-type]
        inspection_performed=True,
        title=f"Title for {exploration_id}",
        pages=[
            PageInfo(
                url=url,
                title=f"Title for {exploration_id}",
                headings=["Home"],
            )
        ],
    )


class Step51ExplorationsApiTests(unittest.TestCase):
    """Tests covering global/filtered exploration listing, pagination, ordering, errors, and regressions."""

    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self._run_tag = uuid4().hex[:10]
        self._created_exploration_ids: list[str] = []
        self._created_project_ids: set[UUID] = set()

        env_test_db = os.getenv("TEST_DATABASE_URL", "").strip()
        if env_test_db:
            self.db_url = env_test_db
        else:
            db_path = self._base / "step51_test.db"
            self.db_url = f"sqlite:///{db_path.as_posix()}"

        self.settings = Settings(
            database_url=self.db_url,
            gemini_api_key="test-gemini-key",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_dom_inspection_enabled=False,
        )
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        try:
            if self._created_exploration_ids or self._created_project_ids:
                with self.session_factory() as session:
                    if self._created_exploration_ids:
                        session.execute(
                            sa.delete(ExplorationRecord).where(
                                ExplorationRecord.exploration_id.in_(self._created_exploration_ids)
                            )
                        )
                    if self._created_project_ids:
                        session.execute(
                            sa.delete(Project).where(
                                Project.id.in_(list(self._created_project_ids))
                            )
                        )
                    session.commit()
        finally:
            reset_db_engines()
            self._temp_dir.cleanup()

    def _exp_id(self, suffix: str) -> str:
        return f"exp_{self._run_tag}_{suffix}"

    def _create_exploration(
        self,
        repo: PersistenceRepository,
        *,
        suffix: str,
        url: str,
        status: str,
        created_at: datetime,
    ) -> ExplorationRecord:
        exp_id = self._exp_id(suffix)
        rec = repo.save_exploration(
            _sample_exploration(exp_id, url=url, status=status),
            scope=f"scope for {exp_id}",
            created_at=created_at,
            updated_at=created_at,
        )
        self._created_exploration_ids.append(rec.exploration_id)
        self._created_project_ids.add(rec.project_id)
        return rec

    def _build_client(self, *, custom_settings: Settings | None = None) -> TestClient:
        app = create_app()
        active_settings = custom_settings or self.settings
        app.dependency_overrides[get_settings] = lambda: active_settings
        return TestClient(app)

    def _collect_all_pages(
        self,
        client: TestClient,
        *,
        params: dict[str, str | int] | None = None,
        limit: int = 100,
    ) -> list[dict]:
        collected: list[dict] = []
        offset = 0
        while True:
            query: dict[str, str | int] = {"limit": limit, "offset": offset}
            if params:
                query.update(params)
            resp = client.get("/api/explorations", params=query)
            self.assertEqual(resp.status_code, 200, resp.text)
            body = resp.json()
            items = body["items"]
            collected.extend(items)
            if not body["has_more"] or not items:
                break
            offset += len(items)
        return collected

    def test_empty_results_for_nonexistent_project_and_offset_beyond_total(self) -> None:
        client = self._build_client()

        missing_proj = client.get("/api/explorations", params={"project_id": str(uuid4())})
        self.assertEqual(missing_proj.status_code, 200, missing_proj.text)
        self.assertEqual(
            missing_proj.json(),
            {
                "items": [],
                "total": 0,
                "limit": 20,
                "offset": 0,
                "has_more": False,
            },
        )

        global_resp = client.get("/api/explorations")
        self.assertEqual(global_resp.status_code, 200, global_resp.text)
        global_total = global_resp.json()["total"]
        beyond = client.get("/api/explorations", params={"limit": 20, "offset": global_total + 10})
        self.assertEqual(beyond.status_code, 200)
        self.assertEqual(beyond.json()["items"], [])
        self.assertFalse(beyond.json()["has_more"])
        client.close()

    def test_project_scoped_pagination_and_stable_ordering(self) -> None:
        base_time = datetime.now(timezone.utc)
        project_origin = f"https://pag-{self._run_tag}.example.com"
        created_ids_in_order: list[tuple[str, str]] = []
        project_id: str | None = None

        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            # Create 5 explorations in a single unique project; the last two share created_at
            # to verify deterministic tie-breaking by id DESC without assuming global freshness.
            specs = [
                ("001", f"{project_origin}/", "completed", base_time),
                ("002", f"{project_origin}/docs", "partial", base_time + timedelta(minutes=1)),
                ("003", f"{project_origin}/about", "completed", base_time + timedelta(minutes=2)),
                ("004", f"{project_origin}/login", "completed", base_time + timedelta(minutes=3)),
                ("005", f"{project_origin}/contact", "partial", base_time + timedelta(minutes=3)),
            ]
            for suffix, url, status, ts in specs:
                rec = self._create_exploration(
                    repo,
                    suffix=suffix,
                    url=url,
                    status=status,
                    created_at=ts,
                )
                project_id = str(rec.project_id)
                created_ids_in_order.append((str(rec.id), rec.exploration_id))

        assert project_id is not None
        same_ts_pair = sorted(created_ids_in_order[3:], key=lambda item: item[0], reverse=True)
        expected_exp_order = [
            same_ts_pair[0][1],
            same_ts_pair[1][1],
            self._exp_id("003"),
            self._exp_id("002"),
            self._exp_id("001"),
        ]

        client = self._build_client()

        page1 = client.get(
            "/api/explorations",
            params={"project_id": project_id, "limit": 2, "offset": 0},
        )
        self.assertEqual(page1.status_code, 200)
        p1 = page1.json()
        self.assertEqual(p1["total"], 5)
        self.assertEqual(p1["limit"], 2)
        self.assertEqual(p1["offset"], 0)
        self.assertTrue(p1["has_more"])
        self.assertEqual([item["exploration_id"] for item in p1["items"]], expected_exp_order[0:2])

        page2 = client.get(
            "/api/explorations",
            params={"project_id": project_id, "limit": 2, "offset": 2},
        )
        self.assertEqual(page2.status_code, 200)
        p2 = page2.json()
        self.assertEqual(p2["total"], 5)
        self.assertTrue(p2["has_more"])
        self.assertEqual([item["exploration_id"] for item in p2["items"]], expected_exp_order[2:4])

        page3 = client.get(
            "/api/explorations",
            params={"project_id": project_id, "limit": 2, "offset": 4},
        )
        self.assertEqual(page3.status_code, 200)
        p3 = page3.json()
        self.assertEqual(p3["total"], 5)
        self.assertFalse(p3["has_more"])
        self.assertEqual([item["exploration_id"] for item in p3["items"]], expected_exp_order[4:5])

        beyond = client.get(
            "/api/explorations",
            params={"project_id": project_id, "limit": 2, "offset": 10},
        )
        self.assertEqual(beyond.status_code, 200)
        b = beyond.json()
        self.assertEqual(b["total"], 5)
        self.assertEqual(b["items"], [])
        self.assertFalse(b["has_more"])

        # Bounds validation on limit and offset
        self.assertEqual(client.get("/api/explorations", params={"limit": 0}).status_code, 422)
        self.assertEqual(client.get("/api/explorations", params={"limit": 101}).status_code, 422)
        self.assertEqual(client.get("/api/explorations", params={"offset": -1}).status_code, 422)
        client.close()

    def test_global_listing_includes_created_records_across_projects(self) -> None:
        base_time = datetime.now(timezone.utc)
        alpha_url = f"https://global-a-{self._run_tag}.example.com/"
        beta_url = f"https://global-b-{self._run_tag}.example.com/"

        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            rec_a = self._create_exploration(
                repo,
                suffix="ga1",
                url=alpha_url,
                status="completed",
                created_at=base_time,
            )
            rec_b = self._create_exploration(
                repo,
                suffix="gb1",
                url=beta_url,
                status="partial",
                created_at=base_time + timedelta(seconds=10),
            )
            self.assertNotEqual(rec_a.project_id, rec_b.project_id)

        client = self._build_client()
        all_items = self._collect_all_pages(client)
        returned_ids = {item["exploration_id"] for item in all_items}
        self.assertIn(self._exp_id("ga1"), returned_ids)
        self.assertIn(self._exp_id("gb1"), returned_ids)
        client.close()

    def test_project_and_status_filtering_and_project_scoped_regression(self) -> None:
        base_time = datetime.now(timezone.utc)
        site_a = f"https://site-a-{self._run_tag}.example.com"
        site_b = f"https://site-b-{self._run_tag}.example.com"

        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            r1 = self._create_exploration(
                repo,
                suffix="a01",
                url=f"{site_a}/",
                status="completed",
                created_at=base_time,
            )
            r2 = self._create_exploration(
                repo,
                suffix="a02",
                url=f"{site_a}/sub",
                status="partial",
                created_at=base_time + timedelta(minutes=1),
            )
            r3 = self._create_exploration(
                repo,
                suffix="b01",
                url=f"{site_b}/",
                status="completed",
                created_at=base_time + timedelta(minutes=2),
            )
            project_a_id = str(r1.project_id)
            self.assertEqual(str(r2.project_id), project_a_id)
            project_b_id = str(r3.project_id)
            self.assertNotEqual(project_a_id, project_b_id)

        client = self._build_client()

        # Filter by project_id
        proj_a = client.get("/api/explorations", params={"project_id": project_a_id, "limit": 1, "offset": 0})
        self.assertEqual(proj_a.status_code, 200)
        pa_data = proj_a.json()
        self.assertEqual(pa_data["total"], 2)
        self.assertTrue(pa_data["has_more"])
        self.assertEqual([i["exploration_id"] for i in pa_data["items"]], [self._exp_id("a02")])

        # Status filter (actual persisted values: completed / partial, trimmed/lowercased)
        partial_in_proj_a = client.get(
            "/api/explorations",
            params={"project_id": project_a_id, "status": " PARTIAL "},
        )
        self.assertEqual(partial_in_proj_a.status_code, 200)
        self.assertEqual(partial_in_proj_a.json()["total"], 1)
        self.assertEqual(
            [i["exploration_id"] for i in partial_in_proj_a.json()["items"]],
            [self._exp_id("a02")],
        )

        # Global status filter includes matching record and excludes non-matching statuses
        partial_global_items = self._collect_all_pages(client, params={"status": " PARTIAL "})
        self.assertIn(self._exp_id("a02"), {item["exploration_id"] for item in partial_global_items})
        self.assertNotIn(self._exp_id("a01"), {item["exploration_id"] for item in partial_global_items})
        self.assertTrue(all(item["status"] == "partial" for item in partial_global_items))

        # Combined project_id + status filter
        proj_a_completed = client.get(
            "/api/explorations",
            params={"project_id": project_a_id, "status": "completed"},
        )
        self.assertEqual(proj_a_completed.status_code, 200)
        self.assertEqual(proj_a_completed.json()["total"], 1)
        self.assertEqual(
            [i["exploration_id"] for i in proj_a_completed.json()["items"]],
            [self._exp_id("a01")],
        )

        # Blank status string does not filter out records
        blank_status = client.get(
            "/api/explorations",
            params={"project_id": project_a_id, "status": "   "},
        )
        self.assertEqual(blank_status.status_code, 200)
        self.assertEqual(blank_status.json()["total"], 2)

        # Regression: existing project-scoped exploration endpoint works identically
        scoped = client.get(
            f"/api/projects/{project_a_id}/explorations",
            params={"limit": 1, "offset": 1},
        )
        self.assertEqual(scoped.status_code, 200)
        scoped_data = scoped.json()
        self.assertEqual(scoped_data["total"], 2)
        self.assertFalse(scoped_data["has_more"])
        self.assertEqual([i["exploration_id"] for i in scoped_data["items"]], [self._exp_id("a01")])

        self.assertEqual(
            client.get(f"/api/projects/{uuid4()}/explorations").status_code,
            404,
        )
        self.assertEqual(
            client.get("/api/projects/not-a-uuid/explorations").status_code,
            422,
        )

        # Regression: detail endpoint still resolves by exploration_id
        detail = client.get(f"/api/explorations/{self._exp_id('a02')}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["status"], "partial")
        client.close()

    def test_invalid_project_id_returns_422_and_missing_db_returns_503(self) -> None:
        client = self._build_client()
        bad_uuid = client.get("/api/explorations", params={"project_id": "not-a-uuid"})
        self.assertEqual(bad_uuid.status_code, 422)
        client.close()

        no_db_settings = Settings(
            database_url="",
            gemini_api_key="test-gemini-key",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations_nodb",
            test_plan_store_dir=self._base / "test_plans_nodb",
            execution_artifacts_dir=self._base / "executions_nodb",
            playwright_dom_inspection_enabled=False,
        )
        no_db_client = self._build_client(custom_settings=no_db_settings)
        unavailable = no_db_client.get("/api/explorations")
        self.assertEqual(unavailable.status_code, 503)
        self.assertIn("not configured", unavailable.json()["detail"].lower())
        no_db_client.close()


if __name__ == "__main__":
    unittest.main()
