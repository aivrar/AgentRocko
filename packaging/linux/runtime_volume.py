"""Fixed entry point for the installed runtime-volume policy; no model loading."""
from agent_rocko.runtime_storage import runtime_storage_main

if __name__ == '__main__':
    runtime_storage_main()
