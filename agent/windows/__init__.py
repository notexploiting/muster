"""The parts of the agent that only a Windows PC uses."""
import os, subprocess

POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                          "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def environment():
    """The environment to start Windows PowerShell with. A PSModulePath inherited through
    Python from PowerShell 7 would make it load modules it cannot run; without one it uses
    its own."""
    return {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # 0 on other systems, where tests run
