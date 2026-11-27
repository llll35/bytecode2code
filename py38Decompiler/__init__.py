"""Python 3.8 adapter for the shared portable legacy back end."""
from decompiler_support.legacy import LegacyDecompiler
VERSION = "3.8"


class Decompiler(LegacyDecompiler):
    def __init__(self):
        super().__init__(VERSION)


def decompile(code):
    return Decompiler().decompile(code)
