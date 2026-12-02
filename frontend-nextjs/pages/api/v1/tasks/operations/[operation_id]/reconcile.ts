import type { NextApiRequest, NextApiResponse } from 'next';
import { forwardBackendApi } from '../../../../../../lib/backend-api-proxy';
export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  const id=req.query.operation_id;
  if (typeof id !== 'string' || !id || !/^[A-Za-z0-9:_-]{1,180}$/.test(id)) {res.status(400).json({error:'Invalid operation id'});return;}
  return forwardBackendApi(req,res,`/api/v1/tasks/operations/${encodeURIComponent(id)}/reconcile`,['POST'],{pathParameters:['operation_id']});
}
