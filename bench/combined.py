"""A+B. Apply the same compactor to the discovery toolset."""
from . import compaction, discovery


def run(*, toolbox=None, **kwargs):
    if toolbox is None:
        raise ValueError("Combined trials use the skills toolset")
    return compaction.run(toolbox=discovery.Discovery(toolbox), **kwargs)
