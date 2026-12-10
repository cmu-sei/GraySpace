"""Whether each deployment's worker answers the control plane, as the summaries and the proxy find
it: a warning when one stops answering (what was asked and why it failed), a line when it answers
again, and nothing in between, since the UI asks again every few seconds."""
import logging
import time
from typing import Dict, Tuple

logger = logging.getLogger(__name__)

# deployment -> (since when, how many failures)
_failing: Dict[str, Tuple[float, int]] = {}


def failed(deployment_id: str, asked: str, error: object) -> None:
    since, count = _failing.get(deployment_id, (time.monotonic(), 0))
    if count == 0:
        reason = str(error) or type(error).__name__
        logger.warning("Deployment %s's backend didn't answer %s: %s (see its log, deployments/%s/run/worker.log or "
                       "the lines prefixed [%s])", deployment_id, asked, reason, deployment_id, deployment_id)
    _failing[deployment_id] = (since, count + 1)


def answered(deployment_id: str) -> None:
    found = _failing.pop(deployment_id, None)
    if found is not None:
        since, count = found
        logger.warning("Deployment %s's backend answers again (after %.0fs, %d failed request(s))", deployment_id,
                       time.monotonic() - since, count)


def failing(deployment_id: str) -> bool:
    return deployment_id in _failing
