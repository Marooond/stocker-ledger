"""Start the app: python run.py"""
import logging
import threading
import webbrowser

import uvicorn

from stocker.api import create_app

ADDRESS = "http://127.0.0.1:8765"

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    threading.Timer(3, webbrowser.open, (ADDRESS,)).start()
    print(f"The Stocker Ledger is starting at {ADDRESS}  (press Ctrl+C to stop)")
    uvicorn.run(create_app(), host="127.0.0.1", port=8765, log_level="warning")
