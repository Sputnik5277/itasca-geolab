"""Compatibility entrypoint for ``python -m itasca_personal.server``."""
from itasca_geolab.server import *  # noqa: F401,F403
from itasca_geolab.server import main, mcp

if __name__ == "__main__":
    main()
