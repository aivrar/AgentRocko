"""Release-local pip launcher. Check the actual transport on every request, including redirects."""
import sys
from urllib.parse import urlsplit


def official_url(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc in {"pypi.org", "files.pythonhosted.org"}


def main(args):
    from pip._internal.cli.main import main as pip_main
    from pip._internal.operations.prepare import RequirementPreparer
    from pip._internal.network.session import PipSession
    original = PipSession.get_adapter

    def checked(self, url):
        if not official_url(url):
            raise ValueError("SDK wheel resolution left official PyPI HTTPS hosts")
        return original(self, url)

    prepare = RequirementPreparer.prepare_linked_requirement

    def wheel_only(self, req, *args, **kwargs):
        if not req.link.is_wheel or not official_url(req.link.url):
            raise ValueError("SDK dependencies must be official PyPI wheels")
        return prepare(self, req, *args, **kwargs)

    RequirementPreparer.prepare_linked_requirement = wheel_only
    PipSession.get_adapter = checked
    return pip_main(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
