"""Bounded pre-start route waits; never replay an admitted model attempt."""


def retryable_route_unavailable(error):
    # Local import avoids the fabric/application-update composition cycle.
    from .orchestrator_fabric import ModelRouteExecutionUnavailable
    return isinstance(error, ModelRouteExecutionUnavailable) and error.code in {
        'route_missing', 'route_unhealthy', 'generation_changed', 'capacity_exhausted',
    }


def notification_retry_delay(deferrals):
    """Slow cold-load/busy observation without raising retained retry limits."""
    return (2, 4, 8, 15, 30, 60)[min(max(deferrals - 1, 0), 5)]
