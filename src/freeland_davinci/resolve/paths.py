from dataclasses import dataclass
import os
import platform
from pathlib import Path


@dataclass(frozen=True)
class ResolvePaths:
    api_path: Path
    lib_path: Path
    modules_path: Path

    def as_environment(self) -> dict[str, str]:
        return {
            "RESOLVE_SCRIPT_API": str(self.api_path),
            "RESOLVE_SCRIPT_LIB": str(self.lib_path),
        }


def default_resolve_paths() -> ResolvePaths:
    system = platform.system().lower()

    if system == "darwin":
        api_path = Path("/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting")
        lib_path = Path("/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so")
    elif system == "windows":
        program_data = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        program_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
        api_path = program_data / "Blackmagic Design" / "DaVinci Resolve" / "Support" / "Developer" / "Scripting"
        lib_path = program_files / "Blackmagic Design" / "DaVinci Resolve" / "fusionscript.dll"
    else:
        api_path = Path("/opt/resolve/Developer/Scripting")
        lib_path = Path("/opt/resolve/libs/Fusion/fusionscript.so")

    return ResolvePaths(api_path=api_path, lib_path=lib_path, modules_path=api_path / "Modules")
