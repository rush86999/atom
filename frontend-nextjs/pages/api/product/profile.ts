import type { NextApiRequest, NextApiResponse } from 'next';
import { resolveConfiguredBackend } from '../../../lib/web-auth-config';

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'GET') {
    res.setHeader('Allow', 'GET');
    return res.status(405).json({ error: 'Method not allowed' });
  }

  try {
    const response = await fetch(new URL('/api/product/profile', resolveConfiguredBackend()), {
      headers: { Accept: 'application/json' },
      redirect: 'error',
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) {
      return res.status(502).json({ error: 'Product profile is unavailable' });
    }
    return res.status(200).json(await response.json());
  } catch {
    return res.status(502).json({ error: 'Product profile is unavailable' });
  }
}
