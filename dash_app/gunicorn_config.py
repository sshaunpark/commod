"""Container server settings; local development still uses dash_app.app.main."""

import os


bind = f"0.0.0.0:{int(os.environ.get('PORT', '8050'))}"
# Keep one cache scheduler per container. Threads handle concurrent requests.
workers = 1
worker_class = "gthread"
threads = 4
timeout = 120
accesslog = None
errorlog = "-"
# Application startup prints the ready message and browser addresses.
loglevel = "warning"
# Container lifecycle is managed externally; no control socket or home directory is needed.
control_socket_disable = True


def post_worker_init(worker):
    from dash_app.app import prepare_dashboard, print_startup_urls
    from dash_app.jobs import start_cache_jobs

    prepare_dashboard(force=True)
    worker.cache_scheduler = start_cache_jobs()
    for listener in worker.sockets:
        address = listener.getsockname()
        if isinstance(address, tuple):
            print_startup_urls(address[1])
            break


def worker_exit(server, worker):
    scheduler = getattr(worker, "cache_scheduler", None)
    if scheduler is not None:
        scheduler.shutdown(wait=False)
