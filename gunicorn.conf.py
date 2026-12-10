def post_worker_init(worker):
    # Start after forking so the poller and web requests share the worker's state.
    from app import start_poller

    start_poller()
