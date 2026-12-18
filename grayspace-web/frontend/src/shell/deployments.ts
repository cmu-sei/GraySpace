/** What the switcher and the home page say about a deployment, from its record and summary. */
import { Deployment, DeploymentState } from '../types/control';

/** The deployment's backend didn't answer, so whether its core is deployed can't be told (contract 1.34). */
export const isUnreachable = (d: Deployment | null | undefined): boolean => d?.core?.status === 'unreachable';

/** Live: a core is deployed (healthy, degraded, or unknown: deployed, its health unread). The operate views need one. */
export const isLive = (d: Deployment | null | undefined): boolean =>
  Boolean(d?.core && d.core.status !== 'not_deployed' && d.core.status !== 'unreachable');

/** Whether something may be deployed, so settings fixed at creation are locked: also while that can't be told,
 * and after a failure, which may have left guests behind. */
export const mayHaveDeployed = (d: Deployment): boolean =>
  isLive(d) || isUnreachable(d) || ['deploying', 'failed'].includes(deploymentState(d))
  || Boolean(d.summary?.instances_live || d.summary?.instances_failed);

export const deploymentState = (d: Deployment): DeploymentState => {
  if (d.worker.state !== 'running') return 'down';
  if (isUnreachable(d)) return 'unreachable';
  const summary = d.summary;
  if (summary?.active_job && ['rollout', 'deploy_base', 'destroy_base'].includes(summary.active_job.kind)) return 'deploying';
  // Live or not: a deploy that failed partway leaves a core that is deployed, and still failed
  if (summary?.last_core_job?.state === 'failed') return 'failed';
  if (!isLive(d)) return summary?.draft?.saved ? 'draft' : 'none';
  return d.core?.status === 'degraded' ? 'degraded' : 'live';
};

export const STATE_LABELS: Record<DeploymentState, [string, string]> = {
  none: ['', 'Not deployed'],
  draft: ['info', 'Draft'],
  deploying: ['info', 'Deploying'],
  live: ['ok', 'Live'],
  degraded: ['warn', 'Degraded'],
  failed: ['bad', 'Failed'],
  down: ['bad', 'Worker down'],
  unreachable: ['warn', 'Not answering'],
};
