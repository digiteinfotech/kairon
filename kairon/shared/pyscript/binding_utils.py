from kairon.exceptions import AppException


def _bind(fn, **bound):
    """Bind application-provided context so scripts cannot override it."""

    def wrapper(*args, **kwargs):
        for key, value in bound.items():
            if kwargs.pop(key, value) != value:
                raise AppException(f"'{key}' cannot be overridden in scripts")
        return fn(*args, **bound, **kwargs)

    return wrapper
