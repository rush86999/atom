import type { NextApiRequest, NextApiResponse } from 'next';
import { forwardBackendApi } from '../../../../../lib/backend-api-proxy';

export default function handler(req: NextApiRequest, res: NextApiResponse) {
  const canvas_id = req.query.canvas_id;
  if (typeof canvas_id !== 'string' || !canvas_id || canvas_id === '.' || canvas_id === '..') {
    res.status(400).json({ error: 'Invalid feedback path' });
    return;
  }
  return forwardBackendApi(req, res, `/api/canvas/${encodeURIComponent(canvas_id)}/chat-feedback/clear`, ['POST'],
    { pathParameters: ['canvas_id'] });
}
