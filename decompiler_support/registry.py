"""One source-version/package/interpreter registry for the project CLI."""
import os

LEGACY_SOURCE_VERSIONS = ("3.5", "3.6", "3.7", "3.8")
NATIVE_SOURCE_VERSIONS = tuple("3.%d" % minor for minor in range(9, 16))
SOURCE_VERSIONS = LEGACY_SOURCE_VERSIONS + NATIVE_SOURCE_VERSIONS
PORTABLE_SOURCE_VERSIONS = frozenset(LEGACY_SOURCE_VERSIONS)


def package_name(version):
    if version not in SOURCE_VERSIONS:
        raise ValueError("unsupported source version " + str(version))
    return "py%sDecompiler" % version.replace(".", "")


def interpreter_path(root, version):
    return os.path.join(root, "embed_python", "python-" + version, "python.exe")
