"""Server readings from inside the hub container."""
import re, time

from agent.linux.readers import (LinuxCollector, _read, cpu_times, cpu_percent,
                                 parse_meminfo, parse_net_dev, read_temps)


class NasCollector(LinuxCollector):
    def __init__(self, proc="/proc", net_dev="/host/net_dev", hwmon="/sys/class/hwmon",
                 volume="/data", version_file="/host/VERSION"):
        super().__init__(proc, net_dev, hwmon, volume)
        self.version_file = version_file

    def serial(self):
        """The NAS's serial number, if DSM lets the container read it. Not part of any report."""
        return (self._proc("sys/kernel/syno_serial") or "").strip() or None

    def report(self):
        now = time.time()
        fast = {"at": now}
        for name, read in (("cpu", self._cpu), ("memory", self._memory), ("uptime", self._uptime),
                           ("temps", lambda: read_temps(self.hwmon)), ("network", self._network)):
            self._add(fast, name, read)
        out = {"v": 1, "fast": fast}
        slow, hardware = {}, {}
        self._add(slow, "disk", self._disk)
        self._add(hardware, "hardware", self._hardware)
        if slow:
            out["slow"] = dict(slow, at=now)
        if hardware:
            out["hardware"] = dict(hardware, at=now)
        return out

    @staticmethod
    def _add(section, name, read):
        try:
            value = read()
        except (OSError, ValueError, KeyError, IndexError, AttributeError, TypeError, ZeroDivisionError):
            return
        if value:
            section[name] = value

    def _hardware(self):
        info = super()._hardware()
        version = dict(re.findall(r'^(\w+)="([^"]*)"', _read(self.version_file) or "", re.M))
        dsm = version.get("productversion")
        if dsm and version.get("buildnumber"):
            dsm += "-" + version["buildnumber"]
        info.update(product=(self._proc("sys/kernel/syno_hw_version") or "").strip() or "Server",
                    os=dsm and "DSM " + dsm)
        return info
