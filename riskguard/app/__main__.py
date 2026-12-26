"""Start the API and the dashboard on this computer.

.venv/bin/python -m riskguard.app          # recorded runs only, no cost, no cloud calls
.venv/bin/python -m riskguard.app --live   # also allows confirmed, paid agent runs
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import uvicorn

from riskguard.agents.specs import UC5_PLANNER, UC6_ANSWERER
from riskguard.app.api import create_app
from riskguard.config import REPO_ROOT
from riskguard.datagen.monitoring import LAST_WEEK
from riskguard.harness.agent_run import LiveDrafter
from riskguard.rag.retrieval import RagService
from riskguard.store import Store, seed_demo
from riskguard.usecases.assessment.service import STORE_PATH, LiveAssessor
from riskguard.usecases.monitoring.schedule import MonitoringSchedule
from riskguard.usecases.questionnaire.service import answer_questionnaire
from riskguard.usecases.remediation.service import plan_remediation


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--store", type=Path, default=STORE_PATH)
    parser.add_argument("--api-port", type=int, default=8600)
    parser.add_argument("--ui-port", type=int, default=8601)
    parser.add_argument("--ui-address", default="127.0.0.1", help="0.0.0.0 only in a container")
    parser.add_argument(
        "--monitor-hours", type=float, default=24, help="hours between monitoring runs; 0 is off"
    )
    args = parser.parse_args()
    if args.monitor_hours < 0:
        parser.error("--monitor-hours cannot be negative")

    options: dict[str, Any] = {}
    if args.live:
        from riskguard.config import get_settings
        from riskguard.providers.spend import SpendLedger

        settings = get_settings()
        ledger, assessor = SpendLedger.from_settings(settings), LiveAssessor()
        options = {
            "settings": settings,
            "live": {
                "uc1": assessor,
                "uc5": LiveDrafter(UC5_PLANNER, plan_remediation, assessor.tracer),
                "uc6": LiveDrafter(UC6_ANSWERER, answer_questionnaire, assessor.tracer),
            },
            "tracer": assessor.tracer,
            "spend": lambda: {"used": ledger.committed_usd, "cap": ledger.cap_usd},
        }
    store = seed_demo(Store(args.store))
    schedule = None
    if args.monitor_hours:  # rules and a local model only, so it costs nothing
        every = timedelta(hours=args.monitor_hours)
        schedule = MonitoringSchedule(store, "tenant-acme", every, LAST_WEEK, options.get("tracer"))
    app = create_app(store, RagService.default(), schedule=schedule, **options)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.api_port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while thread.is_alive() and not server.started:  # the dashboard needs the API from the start
        time.sleep(0.05)
    if not server.started:
        print(f"The API could not start. Is port {args.api_port} already in use?")
        return 1
    if schedule:
        schedule.start(threading.Event())
    print(f"API http://127.0.0.1:{args.api_port}/docs  Dashboard http://127.0.0.1:{args.ui_port}")
    command = [
        sys.executable, "-m", "streamlit", "run", str(REPO_ROOT / "riskguard/app/ui.py"),
        "--server.port", str(args.ui_port), "--server.address", args.ui_address,
    ]  # fmt: skip
    env = {**os.environ, "RG_API_URL": f"http://127.0.0.1:{args.api_port}"}
    try:
        return subprocess.call(command, env=env, cwd=REPO_ROOT)  # noqa: S603  # nosec B603
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
