"""What's wrong with a config, before anything starts."""


class DojoError(ValueError):
    pass


class DojoConfigError(DojoError):
    pass
