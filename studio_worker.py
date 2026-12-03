"""Poll the durable distribution queue independently of news collection."""
import os
import signal
from threading import Event

from app import app, studio


def main():
    stop = Event()
    for event in (signal.SIGINT, signal.SIGTERM):
        signal.signal(event, lambda *_: stop.set())
    interval = max(5, int(os.environ.get('STUDIO_POLL_SECONDS', '20')))
    while not stop.is_set():
        try:
            studio.run_due()
        except Exception:
            app.logger.exception('Studio queue cycle failed')
        stop.wait(interval)


if __name__ == '__main__':
    main()
