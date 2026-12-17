#!/usr/bin/env bash
set -euo pipefail

# Atom Dev Launcher
# Run: ./scripts/dev.sh
# Starts the FULL app (main_api_app) + frontend in one command.
# Ports are overridable: BACKEND_PORT=9000 FRONTEND_PORT=4000 ./scripts/dev.sh

BACKEND_PORT="${BACKEND_PORT:-8001}"
FRONTEND_PORT="${FRONTEND_PORT:-3001}"

cd "$(dirname "$0")/.."

echo "🚀 Starting Atom (backend + frontend)"
echo "====================================="

# Check .env exists
if [ ! -f "backend/.env" ]; then
    echo "❌ backend/.env not found. Run ./scripts/quickstart.sh first."
    exit 1
fi

# Fail before starting servers or writing config if a configured port is
# already taken. Never stops or reuses an existing listener.
if ! python3 scripts/dev_readiness.py --preflight \
    --backend-port "$BACKEND_PORT" \
    --frontend-port "$FRONTEND_PORT"; then
    exit 1
fi

# Start backend (the FULL app — same as `make backend`)
echo "Starting backend on :$BACKEND_PORT..."
cd backend
if [ -d "venv" ]; then
    source venv/bin/activate
fi
ADDITIONAL_ALLOWED_ORIGINS="${ADDITIONAL_ALLOWED_ORIGINS:-http://localhost:$FRONTEND_PORT,http://127.0.0.1:$FRONTEND_PORT}" \
ALLOWED_HOSTS="${ALLOWED_HOSTS:-localhost,127.0.0.1,localhost:$BACKEND_PORT,127.0.0.1:$BACKEND_PORT,localhost:$FRONTEND_PORT,127.0.0.1:$FRONTEND_PORT,testserver}" \
FRONTEND_URL="${FRONTEND_URL:-http://localhost:$FRONTEND_PORT}" \
PYTHONPATH=..:. python -m uvicorn main_api_app:app --reload --port "$BACKEND_PORT" &
BACKEND_PID=$!
cd ..

# Start frontend against the backend this invocation actually started. Without
# this, `make dev BACKEND_PORT=8101` still baked the default :8001 from
# .env.local into the browser, so login and data reads hit the wrong server.
echo "Starting frontend on :$FRONTEND_PORT (API :$BACKEND_PORT)..."
cd frontend-nextjs
if [ -f .env.local ]; then
  grep -v '^NEXT_PUBLIC_API_URL=' .env.local > .env.local.tmp || true
  printf 'NEXT_PUBLIC_API_URL=http://localhost:%s\n' "$BACKEND_PORT" >> .env.local.tmp
  mv .env.local.tmp .env.local
fi
# NextAuth must advertise the origin this launch actually serves. Quickstart
# writes the :3000 default, but dev.sh serves :3001 (or FRONTEND_PORT); without
# this override the provider sign-in and callback URLs point at the wrong port.
NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://localhost:$BACKEND_PORT}" \
NEXTAUTH_URL="${NEXTAUTH_URL:-http://localhost:$FRONTEND_PORT}" \
NEXT_PUBLIC_ALLOW_LOOPBACK=1 \
npm run dev -- -p "$FRONTEND_PORT" &
FRONTEND_PID=$!
cd ..

# Trap Ctrl+C and kill both processes (and their children) before any waiting,
# including the readiness wait below.
trap "kill $BACKEND_PID $FRONTEND_PID 2>/dev/null || true; exit 0" INT TERM

echo ""
echo "Waiting for backend and frontend readiness..."

set +e
python3 scripts/dev_readiness.py \
    --backend-port "$BACKEND_PORT" \
    --frontend-port "$FRONTEND_PORT" \
    --backend-pid "$BACKEND_PID" \
    --frontend-pid "$FRONTEND_PID"
READY_STATUS=$?
set -e

if [ "$READY_STATUS" -eq 130 ]; then
    kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
    exit 0
elif [ "$READY_STATUS" -eq 2 ]; then
    echo ""
    echo "⚠️  Startup readiness timed out; startup is still in progress or needs more time."
    echo "   Dev servers were left running."
    echo "   From the same checkout, in a second terminal, recheck the running servers with:"
    echo "   python3 scripts/dev_readiness.py --backend-port $BACKEND_PORT --frontend-port $FRONTEND_PORT --deadline 300"
    echo "   Fix the route reported above, or press Ctrl+C to stop them."
elif [ "$READY_STATUS" -ne 0 ]; then
    echo ""
    echo "❌ Startup failed; stopping both dev servers."
    kill "$BACKEND_PID" "$FRONTEND_PID" 2>/dev/null || true
    exit 1
else
    echo ""
    echo "✅ Atom is running!"
    echo "   Frontend: http://localhost:$FRONTEND_PORT"
    echo "   Backend:  http://localhost:$BACKEND_PORT"
    echo "   Swagger:  http://localhost:$BACKEND_PORT/docs"
    echo ""
    echo "   Admin sign-in: admin@example.com (password in backend/logs/bootstrap_admin_password.txt)"
    echo ""
    echo "Press Ctrl+C to stop both."
fi

wait
