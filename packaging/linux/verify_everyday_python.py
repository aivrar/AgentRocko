"""Check the image's locked everyday Python packages without installing anything."""
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
import sys


def verify_everyday(lock, *, report=True):
    total = 0
    missing = []
    for line in lock.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, version = line.split()[0].split("==")
        try:
            package = distribution(name)
            if package.version != version or package.files is None:
                missing.append(f"{name}=={version}")
                continue
            size = sum(package.locate_file(path).stat().st_size for path in package.files)
        except (PackageNotFoundError, FileNotFoundError):
            missing.append(f"{name}=={version}")
            continue
        total += size
        if report:
            print(f"{name}=={version}: {size:,} installed bytes")
    core_dependencies = {"anyio", "certifi", "h11", "httpcore", "httpx", "idna", "typing-extensions"}
    for line in lock.with_name("qualified-core-cp314.lock").read_text(encoding="utf-8").splitlines():
        pin = line.partition("#")[0].strip()
        if not pin:
            continue
        name, version = pin.split("==")
        if name.lower().replace("_", "-") not in core_dependencies:
            continue
        try:
            if distribution(name).version == version:
                continue
        except PackageNotFoundError:
            pass
        missing.append(pin)
    if missing:
        raise ValueError("The image lacks the locked everyday Python packages (" + ", ".join(missing)
                         + "). A full image build is required.")
    try:
        from PIL import Image, ImageOps  # noqa: F401
        import fastapi  # noqa: F401
        import python_multipart  # noqa: F401
        import uvicorn  # noqa: F401
    except (ImportError, OSError) as error:
        raise ValueError("The image's everyday Python packages cannot load. A full image build is required.") from error
    if total > 100_000_000:
        raise ValueError(f"Everyday Python packages exceed the 100 MB image budget: {total:,} bytes")
    if report:
        print(f"Everyday Python packages: {total:,} installed bytes")


if __name__ == "__main__":
    try:
        verify_everyday(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
