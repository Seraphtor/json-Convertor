"""Collect Tcl/Tk scripts from the exact environment used for the build."""

import os
import sys
from pathlib import Path


tcl_library = Path(os.environ["JSON_CONVERTER_TCL_LIBRARY"])
tk_library = Path(os.environ["JSON_CONVERTER_TK_LIBRARY"])
python_prefix = Path(sys.prefix)

binary_candidates = (
    python_prefix / "Library" / "bin",  # Conda
    python_prefix / "DLLs",  # python.org CPython
    python_prefix,
)
binary_directory = next(
    (
        candidate
        for candidate in binary_candidates
        if (candidate / "tcl86t.dll").is_file()
        and (candidate / "tk86t.dll").is_file()
    ),
    None,
)
if binary_directory is None:
    raise RuntimeError("Unable to locate matching Tcl/Tk DLLs for this Python.")

datas = [
    (str(tcl_library), "_tcl_data"),
    (str(tk_library), "_tk_data"),
]

tcl_modules = tcl_library.parent / "tcl8"
if tcl_modules.is_dir():
    datas.append((str(tcl_modules), "tcl8"))

# Conda's dependency scanner can resolve these names from the base environment
# even when _tkinter.pyd belongs to a child environment. Explicit entries from
# the child environment keep the DLL and script patch versions identical.
binaries = [
    (str(binary_directory / "tcl86t.dll"), "."),
    (str(binary_directory / "tk86t.dll"), "."),
]
