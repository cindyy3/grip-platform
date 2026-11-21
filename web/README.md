# Grip dashboard

Web dashboard for the grip backend: list grips, view them in 3D, adjust, approve.

## Run

```bash
# terminal 1, repo root: the backend
python -m backend.main

# terminal 2, this folder
npm install        # first time only
npm run dev
```

Open http://localhost:3000.

The dashboard calls the backend at `http://localhost:8000`. To change that,
copy `.env.example` to `.env.local` and edit it.
