/**
 * One desktop host, full window: what Player opens for a desktop in a new tab (services/player.py
 * gives its VM this page's URL, /d/<deployment>/desktop/<hostname>). No header, no navigation; the
 * session must have use of the deployment, as the workspace's Desktop button needs.
 */
import React, { useLayoutEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { DesktopViewer } from '../../components/DesktopViewer';
import { apiService } from '../../services/api';
import { useDeployments } from '../../shell/DeploymentsProvider';
import { useDocumentTitle } from '../../shell/title';

export const DesktopPage: React.FC = () => {
  const { dep, hostname = '' } = useParams();
  const { find, loaded } = useDeployments();
  useDocumentTitle(find);
  const deployment = find(dep);
  const id = deployment?.id;
  // The viewer's websocket is the deployment's: set it before the viewer mounts
  const [opened, setOpened] = useState<string | null>(null);
  useLayoutEffect(() => {
    if (!id) return;
    apiService.setDeployment(id);
    setOpened(id);
  }, [id]);

  if (!deployment) {
    return (
      <div className="gs-page"><div className="gs-empty">
        {loaded ? <>No deployment <span className="gs-mono">{dep}</span>, or it isn't yours to see.</> : 'Loading…'}
      </div></div>
    );
  }
  if (deployment.worker.state !== 'running') {
    return (
      <div className="gs-page"><div className="gs-banner warn">
        {deployment.id}'s backend is {deployment.worker.state}. It restarts on its own; reload this page to connect.
      </div></div>
    );
  }
  if (opened !== deployment.id) return null;
  return (
    <div className="desktop-page">
      <DesktopViewer hostname={hostname} />
    </div>
  );
};
