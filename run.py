"""Start the LoadLoop backend:  python run.py

Optional:  python run.py --port 9000   |   python run.py --no-reload
"""
import argparse

import uvicorn

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-reload", action="store_true")
    a = p.parse_args()
    uvicorn.run("app.main:app", host=a.host, port=a.port, reload=not a.no_reload)
