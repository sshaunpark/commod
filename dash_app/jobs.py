"""Server-side cache refreshes, independent of browser sessions."""

from apscheduler.schedulers.background import BackgroundScheduler

from dash_app.caching.storage import warm_storage_data, warm_storage_figures


def refresh_caches():
    warm_storage_data()
    warm_storage_figures()


def start_cache_jobs():
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        refresh_caches, "interval", minutes=20,
        id="dashboard-caches", replace_existing=True, max_instances=1, coalesce=True,
    )
    scheduler.start()
    return scheduler
