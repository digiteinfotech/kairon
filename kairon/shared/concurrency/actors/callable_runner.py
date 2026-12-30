import asyncio
from asyncio import iscoroutinefunction
from typing import Callable

from ..actors.base import BaseActor


class CallableRunner(BaseActor):

    def execute(self, callable: Callable, *args, **kwargs):
        """
        Executes any callable as an actor.
        """
        if iscoroutinefunction(callable):
            result = asyncio.run(callable(*args, **kwargs))
        else:
            result = callable(*args, **kwargs)

        return result
