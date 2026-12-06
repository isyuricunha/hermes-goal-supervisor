"""Observe native Hermes /goal decisions without changing agent behavior."""

from __future__ import annotations

import logging

from .core import GoalSupervisor

logger = logging.getLogger(__name__)
_supervisor = None


def register(ctx):
    global _supervisor
    from plugins.plugin_storage import plugin_db
    from hermes_constants import get_hermes_home

    supervisor = GoalSupervisor(
        db_factory=lambda: plugin_db("goal-supervisor"),
        profile_factory=lambda: str(get_hermes_home()),
    )
    _supervisor = supervisor

    def tool_observer(**kwargs):
        try:
            supervisor.on_tool(**kwargs)
        except Exception:
            logger.warning("goal-supervisor tool observer failed", exc_info=True)

    def before_judge(**kwargs):
        try:
            supervisor.before_auxiliary(**kwargs)
        except Exception:
            logger.warning("goal-supervisor judge request observer failed", exc_info=True)

    def after_judge(**kwargs):
        try:
            supervisor.after_auxiliary(**kwargs)
        except Exception:
            logger.warning("goal-supervisor judge response observer failed", exc_info=True)

    def turn_start_advice(**kwargs):
        try:
            return supervisor.on_turn_start(**kwargs)
        except Exception:
            logger.warning("goal-supervisor turn advice failed", exc_info=True)
            return None

    def turn_end_observer(**kwargs):
        try:
            supervisor.on_turn_end(**kwargs)
        except Exception:
            logger.warning("goal-supervisor final turn observer failed", exc_info=True)

    def api_success(**kwargs):
        try:
            supervisor.on_api_attempt("success", **kwargs)
        except Exception:
            logger.warning("goal-supervisor API success observer failed", exc_info=True)

    def api_error(**kwargs):
        try:
            supervisor.on_api_attempt("error", **kwargs)
        except Exception:
            logger.warning("goal-supervisor API error observer failed", exc_info=True)

    def child_start(**kwargs):
        try:
            supervisor.on_subagent("start", **kwargs)
        except Exception:
            logger.warning("goal-supervisor child start observer failed", exc_info=True)

    def child_stop(**kwargs):
        try:
            supervisor.on_subagent("stop", **kwargs)
        except Exception:
            logger.warning("goal-supervisor child stop observer failed", exc_info=True)

    ctx.register_hook("subagent_start", child_start)
    ctx.register_hook("subagent_stop", child_stop)
    ctx.register_hook("post_api_request", api_success)
    ctx.register_hook("api_request_error", api_error)
    ctx.register_hook("post_llm_call", turn_end_observer)
    ctx.register_hook("post_tool_call", tool_observer)
    ctx.register_hook("pre_auxiliary_call", before_judge)
    ctx.register_hook("post_auxiliary_call", after_judge)
    ctx.register_hook("pre_llm_call", turn_start_advice)
