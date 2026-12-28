"""What's wrong with a config, before anything starts."""

from postlab._connect import PostLabError


class ConfigError(PostLabError):
    pass
