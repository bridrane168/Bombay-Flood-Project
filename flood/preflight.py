"""Check the local demonstration inputs before starting the Flask server."""

import argparse
import socket
import sys


def check():
    from . import application
    from .api import DIST, table_file
    from .phase2 import inference
    from .phase2.features import IMERG, PERSIANN, archive_files

    if not (DIST / "index.html").is_file() or not (DIST / "assets").is_dir():
        raise ValueError("Frontend build is missing. Run npm.cmd ci, then npm.cmd run build.")
    paths = (application.GEOGRAPHY, application.WARDS, application.WARDS.with_suffix(".source.json"),
             application.EVALUATION, *archive_files(IMERG), *archive_files(PERSIANN))
    missing = [path.relative_to(application.ROOT).as_posix() for path in paths if not path.is_file()]
    if missing:
        raise ValueError(f"Restore the supplied runtime files: {', '.join(missing)}.")
    for layer in ("drains", "manholes"):
        table_file(layer)
    options = application.options()
    selected = options["selected_model"]
    replay = options["default_historical"]
    if not replay or not replay["cells_with_rainfall"]:
        raise ValueError("The prepared archives have no three-hour rainfall example. Check the archive and mapping files.")
    for model in options["models"]:
        try:
            inference.load_model(model)
        except inference.PredictionUnavailable as error:
            raise ValueError(f"Restore the fitted {model} artifact or matching Python dependencies. {error}") from error
    print(f"Prepared data and {len(options['models'])} fitted models verified. Default: {selected}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="Also verify the requested loopback port is available")
    args = parser.parse_args()
    try:
        if args.port is not None:
            with socket.socket() as listener:
                if sys.platform == "win32":
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    listener.bind(("127.0.0.1", args.port))
                except OSError as error:
                    raise ValueError(f"Loopback port {args.port} is unavailable. Choose another with -Port.") from error
        check()
    except ModuleNotFoundError as error:
        sys.exit(f"Setup check failed: {error}. Install requirements.txt into .venv as shown in README.md.")
    except Exception as error:
        sys.exit(f"Setup check failed: {error}")


if __name__ == "__main__":
    main()
