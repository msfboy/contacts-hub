import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8080')}"
workers = 1
threads = 4
timeout = 120
accesslog = "-"
errorlog = "-"


def post_worker_init(worker):
    try:
        import wa_broadcast

        wa_broadcast.recover_interrupted_broadcasts()
    except Exception:
        pass
    try:
        import wa_client

        wa_client.start_bridge_watchdog()
    except Exception:
        pass


def worker_exit(server, worker):
    try:
        import wa_client

        wa_client.stop_bridge_gracefully()
    except Exception:
        pass
