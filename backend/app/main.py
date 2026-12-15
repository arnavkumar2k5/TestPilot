"""FastAPI application entrypoint for TestPilot AI."""

from __future__ import annotations

import logging
import os
import re
import stat
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.repository import PersistenceError, PersistenceRepository
from app.db.session import get_db, get_db_optional, reset_db_engines
from app.runtime import (
    configure_windows_event_loop_policy,
    create_proactor_event_loop,
    get_event_loop_diagnostics,
)

configure_windows_event_loop_policy()
from app.schemas import (
    DashboardSummaryResponse,
    ExecutionDetail,
    ExecutionSummary,
    ExplorationDetail,
    GenerateFromExplorationRequest,
    InspectAndGenerateResponse,
    PaginatedExecutionsResponse,
    PaginatedExplorationsResponse,
    PaginatedProjectsResponse,
    PaginatedTestPlansResponse,
    ProjectDetail,
    RegenerateBlockedTestsRequest,
    RegenerateBlockedTestsResponse,
    TestExecutionRequest,
    TestPlan,
    TestPlanDetail,
    WebsiteExploration,
    WebsiteRequest,
)
from app.services.dom_inspector import inspect_exploration_dom
from app.services.exploration_store import (
    ExplorationStore,
    ExplorationStoreError,
    validate_exploration_id,
)
from app.services.gemini import (
    GeminiConfigurationError,
    GeminiServiceError,
    generate_test_plan,
    generate_test_plan_from_exploration,
    regenerate_targeted_test_cases,
)
from app.services.playwright_executor import execute_test_cases
from app.services.test_plan_store import (
    TestPlanConflictError,
    TestPlanNotFoundError,
    TestPlanStore,
    TestPlanStoreError,
    TestPlanWriteError,
)
from app.services.tinyfish import (
    TinyFishConfigurationError,
    TinyFishServiceError,
    explore_website,
)


def _configure_logging() -> None:
    """Configure concise structured application logging without touching secret values."""
    app_logger = logging.getLogger("app")
    if not app_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                fmt="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S",
            )
        )
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False


logger = logging.getLogger(__name__)

_MAX_SCREENSHOT_ARTIFACT_BYTES = 25 * 1024 * 1024


def _resolve_safe_screenshot_path(
    artifact_path: str | None,
    *,
    artifacts_dir: Path,
) -> Path | None:
    """Resolve a stored failure screenshot path strictly within `artifacts_dir` without symlinks."""
    raw = (artifact_path or "").strip()
    if not raw or "\x00" in raw:
        return None
    if ".." in re.split(r"[\\/]+", raw):
        return None

    try:
        base_root = artifacts_dir.resolve(strict=True)
    except OSError:
        return None
    if not base_root.is_dir():
        return None

    candidate = Path(raw)
    if not candidate.is_absolute():
        if candidate.drive or candidate.root or raw.startswith(("/", "\\")):
            return None
        candidate = base_root / candidate

    if ":" in candidate.name:
        return None

    rel_parts: tuple[str, ...] | None = None
    probe_root: Path | None = None
    for root_candidate in (base_root, artifacts_dir):
        try:
            rel = candidate.relative_to(root_candidate)
            if rel.parts:
                rel_parts = rel.parts
                probe_root = root_candidate
                break
        except ValueError:
            continue

    if rel_parts is None or probe_root is None:
        return None

    # Reject symlinks anywhere below the artifact root to block both external and cross-execution escapes.
    current = probe_root
    for part in rel_parts:
        current = current / part
        try:
            if current.is_symlink():
                return None
        except OSError:
            return None

    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None

    if resolved == base_root or not resolved.is_relative_to(base_root):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _read_safe_screenshot_bytes(
    artifact_path: str | None,
    *,
    artifacts_dir: Path,
) -> bytes | None:
    """Validate and read screenshot bytes from disk, returning None on any invalid or missing artifact."""
    resolved = _resolve_safe_screenshot_path(artifact_path, artifacts_dir=artifacts_dir)
    if resolved is None:
        return None

    try:
        with resolved.open("rb") as fh:
            file_stat = os.fstat(fh.fileno())
            if not stat.S_ISREG(file_stat.st_mode):
                return None
            if file_stat.st_size > _MAX_SCREENSHOT_ARTIFACT_BYTES:
                return None
            content = fh.read(_MAX_SCREENSHOT_ARTIFACT_BYTES + 1)
    except OSError:
        return None

    if len(content) > _MAX_SCREENSHOT_ARTIFACT_BYTES:
        return None
    return content


def get_exploration_store(
    app_settings: Settings = Depends(get_settings),
) -> ExplorationStore:
    """Provide the configured local JSON exploration store."""
    return ExplorationStore(app_settings.exploration_store_dir)


def get_test_plan_store(
    app_settings: Settings = Depends(get_settings),
) -> TestPlanStore:
    """Provide the configured local JSON generated test plan store."""
    return TestPlanStore(app_settings.test_plan_store_dir)


def _inflight_key(url: str, scope: str) -> tuple[str, str]:
    parsed = urlsplit(url.strip())
    path = parsed.path.rstrip("/") or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    normalized_url = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}{query}"
    normalized_scope = " ".join(scope.split()).lower()
    return (normalized_url, normalized_scope)


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    _configure_logging()
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        diag = get_event_loop_diagnostics()
        if diag["subprocess_supported"]:
            logger.info(
                "Runtime event loop verified: platform=%s loop_class=%s subprocess_supported=true",
                diag["platform"],
                diag["loop_class"],
            )
        else:
            logger.warning(
                "Incompatible Windows event loop active for direct Playwright subprocesses: "
                "platform=%s loop_class=%s. Start with 'python run.py' or "
                "'uvicorn app.main:app --reload --loop app.runtime:create_proactor_event_loop' "
                "(or '--loop none'); Playwright execution will isolate subprocess operations on a ProactorEventLoop.",
                diag["platform"],
                diag["loop_class"],
            )
        yield
        reset_db_engines()

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        description=(
            "Backend API for TestPilot AI. Supports read-only website exploration via "
            "TinyFish TinyAgent, local exploration persistence, and structured test plan "
            "generation via Google Gemini."
        ),
    )
    application.state.inflight_explorations = set()
    application.state.inflight_plan_regenerations = set()

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    async def _run_and_persist_exploration(
        request: WebsiteRequest,
        app_settings: Settings,
        store: ExplorationStore,
        db: Session | None,
    ) -> WebsiteExploration:
        """Run TinyFish exploration with in-flight deduplication and persist completed results."""
        key = _inflight_key(request.url, request.scope)
        inflight: set[tuple[str, str]] = application.state.inflight_explorations
        if key in inflight:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "An exploration for this URL and scope is already in progress. "
                    "Please wait for it to finish rather than starting a duplicate TinyFish run."
                ),
            )

        inflight.add(key)
        try:
            exploration = await explore_website(
                request.url,
                request.scope,
                settings=app_settings,
            )
            exploration = await inspect_exploration_dom(
                exploration,
                settings=app_settings,
            )
            if db is not None:
                repo = PersistenceRepository(db)
                db_record = repo.save_exploration(exploration, scope=request.scope)
                return WebsiteExploration.model_validate(db_record.raw_payload)
            record = store.save(exploration, scope=request.scope)
            return record.exploration
        except TinyFishConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except TinyFishServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except (ExplorationStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error persisting exploration")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database persistence error while saving exploration.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        finally:
            inflight.discard(key)

    @application.get("/", tags=["General"], summary="API welcome message")
    async def root(app_settings: Settings = Depends(get_settings)) -> dict[str, str]:
        return {
            "message": "Welcome to the TestPilot AI API.",
            "service": app_settings.app_name,
            "version": app_settings.app_version,
            "docs": "/docs",
        }

    @application.get("/health", tags=["Health"], summary="Backend health check")
    async def health(app_settings: Settings = Depends(get_settings)) -> dict[str, object]:
        return {
            "status": "ok",
            "service": app_settings.app_name,
            "version": app_settings.app_version,
            "database_configured": bool(app_settings.database_url),
            "gemini_configured": bool(app_settings.gemini_api_key),
            "gemini_model": app_settings.gemini_model,
            "tinyfish_configured": bool(app_settings.tinyfish_api_key),
        }

    @application.get(
        "/api/dashboard/summary",
        response_model=DashboardSummaryResponse,
        tags=["Dashboard"],
        summary="Retrieve global persisted dashboard statistics",
    )
    async def get_dashboard_summary(
        db: Session = Depends(get_db),
    ) -> DashboardSummaryResponse:
        try:
            return PersistenceRepository(db).get_dashboard_summary()
        except SQLAlchemyError as exc:
            logger.exception("Database error retrieving dashboard summary")
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Dashboard summary is temporarily unavailable.",
            ) from exc

    @application.post(
        "/api/tests/generate",
        response_model=TestPlan,
        status_code=status.HTTP_200_OK,
        tags=["Test Generation"],
        summary="Generate AI-proposed website test cases (URL & scope only)",
    )
    async def generate_tests(
        request: WebsiteRequest,
        app_settings: Settings = Depends(get_settings),
        db: Session | None = Depends(get_db_optional),
    ) -> TestPlan:
        """Generate 5-8 proposed test scenarios from URL and scope without inspecting the site."""
        try:
            plan = await generate_test_plan(
                request.url,
                request.scope,
                settings=app_settings,
            )
            if db is not None:
                PersistenceRepository(db).save_test_plan(plan, exploration_id=None)
            return plan
        except GeminiConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except GeminiServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except PersistenceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error persisting URL-only test plan")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database persistence error while saving test plan.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

    @application.post(
        "/api/explorations/run",
        response_model=WebsiteExploration,
        status_code=status.HTTP_200_OK,
        tags=["Website Exploration"],
        summary="Run read-only website exploration via TinyFish",
    )
    async def run_exploration(
        request: WebsiteRequest,
        app_settings: Settings = Depends(get_settings),
        store: ExplorationStore = Depends(get_exploration_store),
        db: Session | None = Depends(get_db_optional),
    ) -> WebsiteExploration:
        """Explore a public website in read-only mode using TinyFish and persist the result."""
        return await _run_and_persist_exploration(request, app_settings, store, db)

    @application.post(
        "/api/tests/inspect-and-generate",
        response_model=InspectAndGenerateResponse,
        status_code=status.HTTP_200_OK,
        tags=["Test Generation"],
        summary="Explore website with TinyFish and generate test cases with Gemini",
    )
    async def inspect_and_generate(
        request: WebsiteRequest,
        app_settings: Settings = Depends(get_settings),
        store: ExplorationStore = Depends(get_exploration_store),
        plan_store: TestPlanStore = Depends(get_test_plan_store),
        db: Session | None = Depends(get_db_optional),
    ) -> InspectAndGenerateResponse:
        """Run TinyFish exploration, save the completed exploration, then feed it to Gemini."""
        exploration = await _run_and_persist_exploration(request, app_settings, store, db)

        saved_plan_id: str | None = None
        try:
            test_plan = await generate_test_plan_from_exploration(
                exploration,
                request.scope,
                settings=app_settings,
            )
            if db is not None:
                saved_plan_record = PersistenceRepository(db).save_test_plan(
                    test_plan,
                    exploration_id=exploration.exploration_id,
                )
                saved_plan_id = str(saved_plan_record.id)
            else:
                plan_store.save(test_plan, exploration_id=exploration.exploration_id)
        except (
            GeminiConfigurationError,
            GeminiServiceError,
            TestPlanStoreError,
            PersistenceError,
            SQLAlchemyError,
            ValueError,
        ) as exc:
            if db is not None and isinstance(exc, SQLAlchemyError):
                db.rollback()
            logger.warning(
                "Partial failure in inspect-and-generate: exploration_id=%s preserved, generation/save failed (%s)",
                exploration.exploration_id,
                type(exc).__name__,
            )
            return InspectAndGenerateResponse(
                success=False,
                exploration_id=exploration.exploration_id,
                test_plan_id=None,
                exploration=exploration,
                test_plan=None,
                error=(
                    f"Website exploration succeeded and was saved as '{exploration.exploration_id}', "
                    f"but test plan generation failed: {exc}"
                ),
            )

        return InspectAndGenerateResponse(
            success=True,
            exploration_id=exploration.exploration_id,
            test_plan_id=saved_plan_id,
            exploration=exploration,
            test_plan=test_plan,
            error=None,
        )

    @application.post(
        "/api/tests/generate-from-exploration",
        response_model=InspectAndGenerateResponse,
        status_code=status.HTTP_200_OK,
        tags=["Test Generation"],
        summary="Generate test cases from a previously saved TinyFish exploration ID",
    )
    async def generate_from_exploration(
        request: GenerateFromExplorationRequest,
        app_settings: Settings = Depends(get_settings),
        store: ExplorationStore = Depends(get_exploration_store),
        plan_store: TestPlanStore = Depends(get_test_plan_store),
        db: Session | None = Depends(get_db_optional),
    ) -> InspectAndGenerateResponse:
        """Retrieve a saved completed exploration and generate grounded Gemini test cases."""
        load_started = time.monotonic()
        existing_db_updated_at = None
        existing_json_updated_at: str | None = None
        try:
            if db is not None:
                repo = PersistenceRepository(db)
                record = repo.get_stored_exploration_record(request.exploration_id)
                existing_db_updated_at = repo.get_optional_test_plan_updated_at(record.exploration_id)
                db.rollback()
            else:
                record = store.get(request.exploration_id)
                try:
                    existing_json_updated_at = plan_store.get(record.exploration_id).updated_at
                except TestPlanNotFoundError:
                    existing_json_updated_at = None
        except (ExplorationStoreError, TestPlanStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc

        logger.info(
            "Loaded saved exploration: exploration_id=%s duration_seconds=%.4f pages=%d status=%s",
            record.exploration_id,
            time.monotonic() - load_started,
            len(record.exploration.pages),
            record.exploration.status,
        )

        effective_scope = request.scope or record.scope
        saved_plan_id: str | None = None
        try:
            test_plan = await generate_test_plan_from_exploration(
                record.exploration,
                effective_scope,
                settings=app_settings,
            )
            if db is not None:
                saved_plan_record = PersistenceRepository(db).save_test_plan(
                    test_plan,
                    exploration_id=record.exploration_id,
                    expected_updated_at=existing_db_updated_at,
                )
                saved_plan_id = str(saved_plan_record.id)
            else:
                plan_store.save(
                    test_plan,
                    exploration_id=record.exploration_id,
                    expected_updated_at=existing_json_updated_at,
                )
        except GeminiConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except GeminiServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except (TestPlanStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error saving generated test plan")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database persistence error while saving test plan.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        return InspectAndGenerateResponse(
            success=True,
            exploration_id=record.exploration_id,
            test_plan_id=saved_plan_id,
            exploration=record.exploration,
            test_plan=test_plan,
            error=None,
        )

    @application.post(
        "/api/tests/regenerate-blocked",
        response_model=RegenerateBlockedTestsResponse,
        status_code=status.HTTP_200_OK,
        tags=["Test Generation"],
        summary="Safely repair/regenerate blocked or failed test cases in a saved test plan",
    )
    async def regenerate_blocked_tests(
        request: RegenerateBlockedTestsRequest,
        app_settings: Settings = Depends(get_settings),
        store: ExplorationStore = Depends(get_exploration_store),
        plan_store: TestPlanStore = Depends(get_test_plan_store),
        db: Session | None = Depends(get_db_optional),
    ) -> RegenerateBlockedTestsResponse:
        """
        Regenerate only blocked, failed, or explicitly requested test cases while preserving
        passing test cases, original test intent, and atomic concurrency safety.
        """
        repo = PersistenceRepository(db) if db is not None else None
        plan_row = None
        stored_plan_record = None

        try:
            if repo is not None:
                plan_row = repo.get_test_plan_record_by_uuid(request.test_plan_id)
                saved_plan = TestPlan.model_validate(plan_row.plan_payload)
                plan_id_str = str(plan_row.id)
                resolved_exploration_id = plan_row.exploration_id or saved_plan.exploration_id
                if request.exploration_id and resolved_exploration_id != request.exploration_id:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Provided exploration_id '{request.exploration_id}' does not match "
                            f"test plan '{plan_id_str}'."
                        ),
                    )
                if not resolved_exploration_id:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Target test plan is not linked to a saved website exploration.",
                    )
                exploration = repo.get_stored_exploration_record(resolved_exploration_id).exploration
                loaded_db_updated_at = plan_row.updated_at
                loaded_json_updated_at = None
            else:
                # Single-worker JSON fallback assumes one saved plan file per exploration_id.
                validated_plan_id = validate_exploration_id(request.test_plan_id)
                if request.exploration_id and request.exploration_id != validated_plan_id:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Provided exploration_id '{request.exploration_id}' does not match "
                            f"test_plan_id '{validated_plan_id}'."
                        ),
                    )
                if request.execution_id is not None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="execution_id lookup is supported only with PostgreSQL persistence.",
                    )
                stored_plan_record = plan_store.get(validated_plan_id)
                saved_plan = stored_plan_record.test_plan
                plan_id_str = validated_plan_id
                resolved_exploration_id = validated_plan_id
                exploration = store.get(resolved_exploration_id).exploration
                loaded_db_updated_at = None
                loaded_json_updated_at = stored_plan_record.updated_at
        except (ExplorationStoreError, TestPlanStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc

        inflight_plans: set[str] = application.state.inflight_plan_regenerations
        if plan_id_str in inflight_plans:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"A regeneration request for test plan '{plan_id_str}' is already in progress. "
                    "Retry once it completes."
                ),
            )

        inflight_plans.add(plan_id_str)
        try:
            if repo is not None and plan_row is not None:
                global_outcomes = repo.resolve_plan_execution_outcomes(
                    plan_row,
                    execution_id=None,
                )
                scoped_outcomes = (
                    repo.resolve_plan_execution_outcomes(
                        plan_row,
                        execution_id=request.execution_id,
                    )
                    if request.execution_id is not None
                    else global_outcomes
                )
            else:
                global_outcomes = {}
                scoped_outcomes = {}

            cases_by_id = {tc.test_id: tc for tc in saved_plan.test_cases}
            passed_ids: set[str] = set()
            eligible_ids: list[str] = []
            failure_notes_by_id: dict[str, str] = {}

            for tc in saved_plan.test_cases:
                if tc.test_id in global_outcomes:
                    global_status, global_err = global_outcomes[tc.test_id]
                else:
                    global_status = tc.verification_status
                    global_err = tc.manual_review_reason

                if global_status == "passed":
                    passed_ids.add(tc.test_id)

                if tc.test_id in scoped_outcomes:
                    scoped_status, scoped_err = scoped_outcomes[tc.test_id]
                else:
                    scoped_status, scoped_err = global_status, global_err

                note_text = scoped_err or global_err
                if note_text:
                    failure_notes_by_id[tc.test_id] = note_text

                if (
                    scoped_status in {"blocked", "failed", "error"}
                    or tc.execution_readiness == "manual_review_required"
                ):
                    if tc.test_id not in passed_ids or request.regenerate_passed:
                        eligible_ids.append(tc.test_id)

            if request.test_ids is not None:
                missing_ids = [tid for tid in request.test_ids if tid not in cases_by_id]
                if missing_ids:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Requested test_id(s) not found in test plan: {', '.join(missing_ids)}.",
                    )
                if not request.regenerate_passed:
                    explicit_passed = [tid for tid in request.test_ids if tid in passed_ids]
                    if explicit_passed:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=(
                                f"Refusing to regenerate passed test case(s) ({', '.join(explicit_passed)}) "
                                "while regenerate_passed=false."
                            ),
                        )
                targeted_ids = list(request.test_ids)
            else:
                targeted_ids = eligible_ids

            preserved_passed_ids = {
                tid for tid in passed_ids if tid not in targeted_ids or not request.regenerate_passed
            }

            if not targeted_ids:
                if repo is not None and plan_row is not None and loaded_db_updated_at is not None:
                    repo.verify_test_plan_version(
                        plan_row.id,
                        expected_updated_at=loaded_db_updated_at,
                    )
                elif loaded_json_updated_at is not None:
                    plan_store.verify_version_unmodified(
                        resolved_exploration_id,
                        expected_updated_at=loaded_json_updated_at,
                    )
                return RegenerateBlockedTestsResponse(
                    test_plan_id=plan_id_str,
                    exploration_id=resolved_exploration_id,
                    mode=request.mode,
                    targeted_test_ids=[],
                    regenerated_test_ids=[],
                    preserved_passed_test_ids=[tc.test_id for tc in saved_plan.test_cases if tc.test_id in preserved_passed_ids],
                    unchanged_test_ids=[],
                    test_plan=saved_plan,
                )

            updated_plan, regenerated_ids, unchanged_ids = await regenerate_targeted_test_cases(
                saved_plan,
                exploration,
                targeted_test_ids=targeted_ids,
                preserved_passed_ids=preserved_passed_ids,
                failure_notes_by_id=failure_notes_by_id,
                mode=request.mode,
                settings=app_settings,
            )

            if updated_plan.model_dump(mode="json") != saved_plan.model_dump(mode="json"):
                if repo is not None and plan_row is not None and loaded_db_updated_at is not None:
                    repo.update_test_plan_cas(
                        plan_row.id,
                        updated_plan,
                        expected_updated_at=loaded_db_updated_at,
                    )
                elif loaded_json_updated_at is not None:
                    plan_store.update_if_unmodified(
                        resolved_exploration_id,
                        updated_plan,
                        expected_updated_at=loaded_json_updated_at,
                    )
            else:
                if repo is not None and plan_row is not None and loaded_db_updated_at is not None:
                    repo.verify_test_plan_version(
                        plan_row.id,
                        expected_updated_at=loaded_db_updated_at,
                    )
                elif loaded_json_updated_at is not None:
                    plan_store.verify_version_unmodified(
                        resolved_exploration_id,
                        expected_updated_at=loaded_json_updated_at,
                    )

            return RegenerateBlockedTestsResponse(
                test_plan_id=plan_id_str,
                exploration_id=resolved_exploration_id,
                mode=request.mode,
                targeted_test_ids=targeted_ids,
                regenerated_test_ids=regenerated_ids,
                preserved_passed_test_ids=[tc.test_id for tc in updated_plan.test_cases if tc.test_id in preserved_passed_ids],
                unchanged_test_ids=unchanged_ids,
                test_plan=updated_plan,
            )
        except GeminiConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc
        except GeminiServiceError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except (ExplorationStoreError, TestPlanStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error during targeted test regeneration")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database persistence error during test plan regeneration.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        finally:
            inflight_plans.discard(plan_id_str)

    @application.post(
        "/api/tests/execute",
        response_model=ExecutionSummary,
        status_code=status.HTTP_200_OK,
        tags=["Test Execution"],
        summary="Execute selected deterministic test cases using Playwright",
    )
    async def execute_tests(
        request: TestExecutionRequest,
        app_settings: Settings = Depends(get_settings),
        store: ExplorationStore = Depends(get_exploration_store),
        plan_store: TestPlanStore = Depends(get_test_plan_store),
        db: Session | None = Depends(get_db_optional),
    ) -> ExecutionSummary:
        """Load saved exploration and TestPlan and run selected deterministic_executable tests."""
        try:
            if db is not None:
                repo = PersistenceRepository(db)
                exploration_record = repo.get_stored_exploration_record(request.exploration_id)
                plan_record = repo.get_stored_test_plan_record(request.exploration_id)
                # Release the read transaction before launching Playwright so no idle DB transaction
                # stays open during browser execution and save_execution() begins a fresh transaction.
                db.rollback()
            else:
                exploration_record = store.get(request.exploration_id)
                plan_record = plan_store.get(request.exploration_id)
        except (ExplorationStoreError, TestPlanStoreError, PersistenceError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc

        try:
            summary = await execute_test_cases(
                exploration_record.exploration,
                plan_record.test_plan,
                request.test_ids,
                settings=app_settings,
                plan_store=None,
            )
        except (PersistenceError, ExplorationStoreError, TestPlanStoreError) as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=str(exc),
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error during Playwright test execution")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database error while executing tests.",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        try:
            if db is not None:
                PersistenceRepository(db).save_execution(summary)
            else:
                plan_store.update_verification_statuses(request.exploration_id, summary.results)
            return summary
        except (PersistenceError, ExplorationStoreError, TestPlanStoreError) as exc:
            if isinstance(exc, TestPlanConflictError):
                error_category = "lock_timeout"
            elif isinstance(exc, TestPlanWriteError):
                error_category = "write_failure"
            elif exc.status_code == 422:
                error_category = "validation_error"
            else:
                error_category = "persistence_error"
            raise HTTPException(
                status_code=exc.status_code,
                detail={
                    "error": str(exc),
                    "error_category": error_category,
                    "persisted": False,
                    "execution_summary": summary.model_dump(mode="json"),
                },
            ) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": f"Disk write failure while persisting execution status: {type(exc).__name__}",
                    "error_category": "write_failure",
                    "persisted": False,
                    "execution_summary": summary.model_dump(mode="json"),
                },
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error persisting execution results")
            if db is not None:
                db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "Database persistence error while saving execution history.",
                    "error_category": "database_error",
                    "persisted": False,
                    "execution_summary": summary.model_dump(mode="json"),
                },
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "error": str(exc),
                    "error_category": "validation_error",
                    "persisted": False,
                    "execution_summary": summary.model_dump(mode="json"),
                },
            ) from exc

    @application.get(
        "/api/projects",
        response_model=PaginatedProjectsResponse,
        tags=["Projects"],
        summary="List website testing projects with pagination",
    )
    async def list_projects(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> PaginatedProjectsResponse:
        items, total = PersistenceRepository(db).list_projects(limit=limit, offset=offset)
        return PaginatedProjectsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        )

    @application.get(
        "/api/projects/{project_id}",
        response_model=ProjectDetail,
        tags=["Projects"],
        summary="Retrieve a single website testing project by UUID",
    )
    async def get_project(
        project_id: UUID,
        db: Session = Depends(get_db),
    ) -> ProjectDetail:
        try:
            return PersistenceRepository(db).get_project(project_id)
        except PersistenceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @application.get(
        "/api/projects/{project_id}/explorations",
        response_model=PaginatedExplorationsResponse,
        tags=["Website Exploration"],
        summary="List saved explorations for a project with pagination",
    )
    async def list_project_explorations(
        project_id: UUID,
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> PaginatedExplorationsResponse:
        try:
            items, total = PersistenceRepository(db).list_project_explorations(
                project_id,
                limit=limit,
                offset=offset,
            )
        except PersistenceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return PaginatedExplorationsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        )

    @application.get(
        "/api/explorations",
        response_model=PaginatedExplorationsResponse,
        tags=["Website Exploration"],
        summary="List saved explorations with pagination",
    )
    async def list_explorations(
        project_id: UUID | None = Query(default=None),
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> PaginatedExplorationsResponse:
        try:
            items, total = PersistenceRepository(db).list_explorations(
                project_id=project_id,
                status_filter=status_filter,
                limit=limit,
                offset=offset,
            )
        except PersistenceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return PaginatedExplorationsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        )

    @application.get(
        "/api/explorations/{exploration_id}",
        response_model=ExplorationDetail,
        tags=["Website Exploration"],
        summary="Retrieve a saved exploration by exploration_id or UUID",
    )
    async def get_exploration(
        exploration_id: str,
        db: Session = Depends(get_db),
    ) -> ExplorationDetail:
        try:
            return PersistenceRepository(db).get_exploration(exploration_id)
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @application.get(
        "/api/test-plans",
        response_model=PaginatedTestPlansResponse,
        tags=["Test Generation"],
        summary="List generated test plans with pagination",
    )
    async def list_test_plans(
        project_id: UUID | None = Query(default=None),
        exploration_id: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> PaginatedTestPlansResponse:
        try:
            items, total = PersistenceRepository(db).list_test_plans(
                project_id=project_id,
                exploration_id=exploration_id,
                limit=limit,
                offset=offset,
            )
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return PaginatedTestPlansResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        )

    @application.get(
        "/api/test-plans/{plan_id}",
        response_model=TestPlanDetail,
        tags=["Test Generation"],
        summary="Retrieve a saved test plan by UUID or exploration_id",
    )
    async def get_test_plan(
        plan_id: str,
        db: Session = Depends(get_db),
    ) -> TestPlanDetail:
        try:
            return PersistenceRepository(db).get_test_plan(plan_id)
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @application.get(
        "/api/executions",
        response_model=PaginatedExecutionsResponse,
        tags=["Test Execution"],
        summary="List Playwright execution runs with pagination",
    )
    async def list_executions(
        project_id: UUID | None = Query(default=None),
        exploration_id: str | None = Query(default=None),
        status_filter: str | None = Query(default=None, alias="status"),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> PaginatedExecutionsResponse:
        try:
            items, total = PersistenceRepository(db).list_executions(
                project_id=project_id,
                exploration_id=exploration_id,
                status_filter=status_filter,
                limit=limit,
                offset=offset,
            )
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return PaginatedExecutionsResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
            has_more=(offset + len(items)) < total,
        )

    @application.get(
        "/api/executions/{execution_id}",
        response_model=ExecutionDetail,
        tags=["Test Execution"],
        summary="Retrieve a Playwright execution run, its step results, and evidence metadata",
    )
    async def get_execution(
        execution_id: str,
        db: Session = Depends(get_db),
    ) -> ExecutionDetail:
        try:
            return PersistenceRepository(db).get_execution(execution_id)
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @application.get(
        "/api/executions/{execution_id}/evidence/{evidence_id}/content",
        tags=["Test Execution"],
        summary="Retrieve failure screenshot PNG bytes for an execution evidence record",
        responses={
            200: {"content": {"image/png": {}}},
            404: {"description": "Execution or screenshot artifact not found"},
            503: {"description": "Database unavailable"},
        },
    )
    async def get_execution_evidence_content(
        execution_id: str,
        evidence_id: UUID,
        app_settings: Settings = Depends(get_settings),
        db: Session = Depends(get_db),
    ) -> Response:
        try:
            evidence = PersistenceRepository(db).get_execution_evidence(
                execution_id,
                evidence_id,
            )
        except (PersistenceError, ExplorationStoreError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        except SQLAlchemyError as exc:
            logger.exception("Database error retrieving execution evidence")
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Execution evidence is temporarily unavailable.",
            ) from exc

        if (
            evidence.evidence_type != "failure_screenshot"
            or (evidence.mime_type or "").strip().lower() != "image/png"
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Screenshot artifact not found.",
            )

        content = _read_safe_screenshot_bytes(
            evidence.artifact_path,
            artifacts_dir=app_settings.execution_artifacts_dir,
        )
        if content is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Screenshot artifact not found.",
            )

        return Response(
            content=content,
            media_type="image/png",
            headers={
                "Cache-Control": "private, no-store",
                "Pragma": "no-cache",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline",
            },
        )

    return application


app = create_app()
