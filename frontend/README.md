# CareerPilot dashboard

The private dashboard. It runs on this computer only and talks to the FastAPI backend.

From the project root:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
scripts/dashboard.sh
```

Then open <http://127.0.0.1:3000>. Press Ctrl+C to stop both servers.

- `src/components/dashboard` and `src/lib/contracts.ts` are shared with the public demo. Keep private values, network calls and private imports out of them.
- `src/components/private`, `src/lib/real-provider.ts` and `src/app` are private.
- `src/app/api/[...path]/route.ts` passes a fixed list of operations to the backend.

After changing a shared file, run `scripts/sync_demo.sh`, build the demo, then run `scripts/check_demo.py`.
