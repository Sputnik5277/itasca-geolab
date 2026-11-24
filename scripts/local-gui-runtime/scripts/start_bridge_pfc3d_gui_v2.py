"""Start Bridge 0.6.13 in PFC3D 9.0 GUI and prepare a live ball plot."""

import os
import sys

RUNTIME = r"D:\CodexSidecars\itasca-mcp\runtime"
BRIDGE_DIR = os.path.join(RUNTIME, "candidates/bridge-0.6.13")
PRODUCT_ROOT = os.path.join(RUNTIME, "products", "pfc3d")
LOG_PATH = os.path.join(RUNTIME, "logs", "pfc3d-bridge-9012-gui-v2.log")
PLOT_NAME = "MCP Live Model"

os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
os.makedirs(PRODUCT_ROOT, exist_ok=True)
log_file = open(LOG_PATH, "a", encoding="utf-8", buffering=1)


class Tee:
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            try:
                stream.write(text)
                stream.flush()
            except Exception:
                pass
        return len(text)

    def flush(self):
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass


sys.stdout = Tee(sys.stdout, log_file)
sys.stderr = Tee(sys.stderr, log_file)
BRIDGE_SRC_DIR = os.path.join(BRIDGE_DIR, "src")
BRIDGE_IMPORT_DIR = BRIDGE_SRC_DIR if os.path.isdir(os.path.join(BRIDGE_SRC_DIR, "itasca_mcp_bridge")) else BRIDGE_DIR
if BRIDGE_IMPORT_DIR not in sys.path:
    sys.path.insert(0, BRIDGE_IMPORT_DIR)
os.chdir(PRODUCT_ROOT)

import itasca_mcp_bridge

print("PFC3D bridge v2:", itasca_mcp_bridge.__version__, itasca_mcp_bridge.__file__)
itasca_mcp_bridge.start(
    host="127.0.0.1",
    port=9012,
    mode="auto",
    auto_upgrade=False,
)

try:
    import itasca

    itasca.command("plot create '{}'".format(PLOT_NAME))
    itasca.command("plot '{}' current".format(PLOT_NAME))
    itasca.command("plot '{}' item create ball".format(PLOT_NAME))
    itasca.command("plot view reset")
    print("MCP_PFC3D_GUI_PLOT_READY name={} item=ball".format(PLOT_NAME))
except Exception as exc:
    print("MCP_PFC3D_GUI_PLOT_ERROR: {}: {}".format(type(exc).__name__, exc))
