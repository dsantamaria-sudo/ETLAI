"""Start the web demo: uv run python -m api"""
import argparse

import uvicorn
from dotenv import load_dotenv

load_dotenv()

from api import settings  # noqa: E402

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1", help="0.0.0.0 only inside a container, with ETLAI_PUBLIC=1")
    args = parser.parse_args()
    # Without the limits of the public mode anyone who reaches the server could spend money on the model.
    if args.host != "127.0.0.1" and not settings.PUBLIC:
        parser.error("set ETLAI_PUBLIC=1 to listen on other addresses")
    uvicorn.run("api.server:app", host=args.host, port=args.port)
