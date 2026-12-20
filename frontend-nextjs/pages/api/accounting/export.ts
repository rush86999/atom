import { NextApiRequest, NextApiResponse } from 'next';

const BACKEND_URL = process.env.PYTHON_API_SERVICE_BASE_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
    if (req.method !== 'GET') {
        return res.status(405).json({ error: 'Method not allowed' });
    }

    const authHeader = req.headers.authorization;
    const { type } = req.query;

    if (!type || (type !== 'gl' && type !== 'tb')) {
        return res.status(400).json({ error: 'Invalid export type. Must be "gl" or "tb".' });
    }

    try {
        const endpoint = type === 'gl' ? '/api/ai-accounting/export/ledger/gl' : '/api/ai-accounting/export/ledger/trial-balance';
        const url = `${BACKEND_URL}${endpoint}`;

        const response = await fetch(url, {
            headers: {
                ...(authHeader ? { 'Authorization': authHeader } : {}),
            },
        });

        if (!response.ok) {
            const errorText = await response.text();
            console.error(`Backend export error: ${response.status} - ${errorText}`);
            return res.status(response.status).json({ error: `Failed to export ${type}` });
        }

        if (type === 'gl') {
            // CSV Response
            const blob = await response.blob();
            const arrayBuffer = await blob.arrayBuffer();
            const buffer = Buffer.from(arrayBuffer);

            res.setHeader('Content-Type', 'text/csv');
            res.setHeader('Content-Disposition', 'attachment; filename=general_ledger.csv');
            return res.status(200).send(buffer);
        } else {
            // JSON Response
            const data = await response.json();
            
            res.setHeader('Content-Type', 'application/json');
            res.setHeader('Content-Disposition', 'attachment; filename=trial_balance.json');
            // Send as pretty-printed JSON
            return res.status(200).send(JSON.stringify(data, null, 2));
        }

    } catch (error) {
        console.error('Export proxy error:', error);
        return res.status(500).json({ error: 'Internal server error during export' });
    }
}
