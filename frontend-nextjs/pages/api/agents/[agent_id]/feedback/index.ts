import type { NextApiRequest, NextApiResponse } from 'next';
import { forwardBackendApi } from '../../../../../lib/backend-api-proxy';

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  const agent_id = req.query.agent_id;
  if (typeof agent_id !== 'string' || !agent_id || agent_id === '.' || agent_id === '..') {
    res.status(400).json({ error: 'Invalid feedback path' });
    return;
  }
  return forwardBackendApi(req, res, `/api/agents/${encodeURIComponent(agent_id)}/feedback`, ['POST'],
    { pathParameters: ['agent_id'] });
}
