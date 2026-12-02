import os
import threading
from argparse import ArgumentParser, ArgumentDefaultsHelpFormatter
from typing import List

from loguru import logger
from rasa.cli import SubParsersAction

from kairon.events.definitions.crm_lead_analysis import CRMLeadAnalysisEvent
from kairon.events.definitions.crm_lead_dispatch import CRMLeadDispatchEvent
from kairon.events.definitions.crm_lead_prompt_test import CRMLeadPromptTestEvent
from kairon.shared.crm.processor import lead_config
from kairon.shared.data.constant import EVENT_STATUS

TIMEOUT_EXIT_CODE = 124
LOG_WAIT_SECONDS = 10


def _start_watchdog(event: CRMLeadAnalysisEvent) -> threading.Timer:
    """
    Hard limit for a per-bot task: if a call hangs past the timeout and its grace period, the failure is recorded and
    the process ends. The lease expires on its own, so the bot is picked up again later. Only used by this command,
    which runs in a process of its own.
    """
    limit = lead_config("task_timeout_seconds") + lead_config("task_timeout_grace_seconds")

    def stop():
        logger.error(f"[CRMLeadAnalysis] bot={event.bot} exceeded {limit}s; ending the task")
        # best effort: a hung database must not keep the process alive past its hard limit
        recorder = threading.Thread(
            target=event.log, daemon=True, args=(EVENT_STATUS.FAIL,),
            kwargs={"executor_log_id": event.executor_log_id, "exception": f"Task exceeded {limit} seconds"})
        recorder.start()
        recorder.join(LOG_WAIT_SECONDS)
        os._exit(TIMEOUT_EXIT_CODE)

    timer = threading.Timer(limit, stop)
    timer.daemon = True
    timer.start()
    return timer


def dispatch(_args):
    CRMLeadDispatchEvent().execute()


def run_analysis(args):
    logger.info("bot: {}", args.bot)
    event = CRMLeadAnalysisEvent(args.bot, args.user)
    timer = _start_watchdog(event)
    try:
        event.execute()
    finally:
        timer.cancel()


def run_prompt_test(args):
    logger.info("bot: {}", args.bot)
    CRMLeadPromptTestEvent(args.bot, args.user, test_id=args.test_id).execute()


def schedule(_args):
    CRMLeadDispatchEvent.register_schedule()
    logger.info("lead dispatch scheduled: {}", lead_config("cron"))


def add_subparser(subparsers: SubParsersAction, parents: List[ArgumentParser]):
    parser = subparsers.add_parser(
        "crm_lead_analysis",
        conflict_handler="resolve",
        formatter_class=ArgumentDefaultsHelpFormatter,
        parents=parents,
        help="CRM lead analysis tasks",
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("dispatch", help="Trigger a task for every bot with work").set_defaults(func=dispatch)
    actions.add_parser("schedule", help="Register the dispatch job on the event server").set_defaults(func=schedule)
    for name, handler, help_text in (("run", run_analysis, "Analyse one bot"),
                                     ("test", run_prompt_test, "Run one prompt test")):
        action = actions.add_parser(name, help=help_text)
        action.add_argument('bot', type=str, help="Bot id", action='store')
        action.add_argument('user', type=str, help="Kairon user who is initiating the command", action='store')
        if name == "test":
            action.add_argument('test_id', type=str, help="Prompt test id", action='store')
        action.set_defaults(func=handler)
