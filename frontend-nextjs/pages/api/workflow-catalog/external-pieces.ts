import type { NextApiRequest, NextApiResponse } from 'next';
import { forwardBackendApi } from '../../../lib/backend-api-proxy';

function isExternalPiecesCatalog(payload: unknown): boolean {
  return Array.isArray(payload);
}

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  return forwardBackendApi(req, res, '/api/v1/external-integrations/', ['GET'], { validateResponse: isExternalPiecesCatalog });
}
