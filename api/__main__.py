"""Start the web demo: uv run python -m api"""
import argparse

import uvicorn

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    # Localhost only: the agent's code is not isolated yet, so this must not be reachable from other machines.
    uvicorn.run("api.server:app", host="127.0.0.1", port=args.port)
