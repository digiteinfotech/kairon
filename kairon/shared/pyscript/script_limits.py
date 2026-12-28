import os
import resource

from loguru import logger

SCRIPT_MAX_MEMORY_MB = int(os.environ.get("SCRIPT_MAX_MEMORY_MB", 1024))


def limit_script_process(cpu_seconds: int):
    """Called in the script process only (forked child or analytics worker). Caps memory growth, CPU time and core dumps.

    The child is a fork of a large worker, so the address-space cap is current size + headroom,
    not an absolute number. Linux only; elsewhere the limits are skipped.
    """
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        with open("/proc/self/statm") as statm:
            current = int(statm.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
        cap = current + SCRIPT_MAX_MEMORY_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    except (OSError, ValueError) as e:
        logger.warning("Script resource limits not applied: {}", e)
