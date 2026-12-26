"""Read-only readings from this Mac. Each reader runs a system command and parses its output.
Serial numbers and hardware IDs are deliberately never read out."""
import glob, json, math, os, re, shutil, subprocess, time
from datetime import date, datetime, timedelta

from agent import sensors
from agent.collect import collect  # noqa: F401 (part of this module's interface)

HOME = os.path.expanduser("~")
LMS = HOME + "/.lmstudio/bin/lms"
LOGS = HOME + "/.lmstudio/apps/bionic/server-logs"
# Apple's published figures, which macOS does not report: (Neural Engine cores, memory GB/s).
# Chips whose bandwidth varies by configuration are left out.
SPECS = {"M1": (16, 68.25), "M1 Pro": (16, 200), "M1 Max": (16, 400), "M2": (16, 100),
         "M2 Pro": (16, 200), "M2 Max": (16, 400), "M3": (16, 100), "M3 Pro": (16, 150),
         "M4": (16, 120), "M4 Pro": (16, 273)}


def run(*cmd, timeout=15):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=True).stdout


def sysctl(name):
    return run("/usr/sbin/sysctl", "-n", name).strip()


def parse_cpu(top):
    user, system, idle = map(float, re.findall(r"([\d.]+)% user, ([\d.]+)% sys, ([\d.]+)% idle", top)[-1])
    return {"user": user, "system": system, "busy": round(100 - idle, 1)}


def cpu():
    out = parse_cpu(run("/usr/bin/top", "-l", "2", "-n", "0", "-s", "1"))
    out.update(load=[round(x, 2) for x in os.getloadavg()], cores=os.cpu_count())
    return out


def parse_memory(vm_stat, memsize, free_pct, swapusage):
    page = int(re.search(r"page size of (\d+)", vm_stat).group(1))

    def pages(name):
        return int(re.search(re.escape(name) + r":\s+(\d+)", vm_stat).group(1)) * page

    wired, purgeable = pages("Pages wired down"), pages("Pages purgeable")
    app = pages("Anonymous pages") - purgeable
    compressed = pages("Pages occupied by compressor")
    swap = re.findall(r"([\d.]+)M", swapusage)
    return {"app": app, "compressed": compressed, "cached": pages("File-backed pages") + purgeable,
            "unused": pages("Pages free"), "total": memsize, "used": wired + app + compressed,
            "wired": wired, "free_pct": free_pct,
            "swap_total": float(swap[0]) * 2**20, "swap_used": float(swap[1]) * 2**20}


def memory():
    return parse_memory(run("/usr/bin/vm_stat"), int(sysctl("hw.memsize")),
                        int(sysctl("kern.memorystatus_level")), sysctl("vm.swapusage"))


def parse_gpu(ioreg):
    def value(key):
        return int(re.search('"%s"=(\\d+)' % key, ioreg).group(1))

    return {"busy": value("Device Utilization %"), "mem": value("In use system memory"),
            "renderer": value("Renderer Utilization %"), "tiler": value("Tiler Utilization %"),
            "allocated": value("Alloc system memory")}


def gpu():
    return parse_gpu(run("/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator"))


def parse_temps(temps, therm):
    chip, ssd, readings = [], [], []
    for line in temps.splitlines():
        value, _, name = line.partition("\t")
        name = name.strip()
        if not name:
            continue
        try:
            value = float(value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        readings.append([name, value])
        if "tdie" in name:
            chip.append(value)
        elif "NAND" in name:
            ssd.append(value)
    return {"chip_max": max(chip) if chip else None,
            "chip_avg": round(sum(chip) / len(chip), 1) if chip else None,
            "ssd": max(ssd) if ssd else None,
            "warning": "No thermal warning level" not in therm,
            "sensors": sensors.clean(readings)}


def temps(binary):
    return parse_temps(run(binary), run("/usr/bin/pmset", "-g", "therm"))


def disk():
    d = shutil.disk_usage("/System/Volumes/Data")
    return {"total": d.total, "free": d.free}


def parse_processes(ps):
    rows = []
    for line in ps.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3:
            rows.append({"name": os.path.basename(fields[2]), "cpu": float(fields[0]),
                         "rss": int(fields[1]) * 1024})
    return {"cpu": sorted(rows, key=lambda r: -r["cpu"])[:6],
            "mem": sorted(rows, key=lambda r: -r["rss"])[:6]}


def processes():
    return parse_processes(run("/bin/ps", "-Ao", "pcpu=,rss=,comm="))


def model():
    if not os.path.exists(LMS):
        return None
    # Only ask when Bionic is open, so the agent never starts it.
    if subprocess.run(["/usr/bin/pgrep", "-x", "Bionic"], capture_output=True).returncode:
        return {"running": False, "models": []}
    keys = ("identifier", "status", "contextLength", "maxContextLength", "sizeBytes", "queued")
    return {"running": True,
            "models": [{k: m.get(k) for k in keys} for m in json.loads(run(LMS, "ps", "--json"))]}


def parse_gpu_errors(lines):
    seen, stamp = set(), None
    for line in lines:
        m = re.match(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", line)
        if m:
            stamp = m.group(1)
        if stamp and "kIOGPUCommandBufferCallbackErrorOutOfMemory" in line:
            seen.add(stamp)
    return seen


def errors():
    if not os.path.isdir(LOGS):
        return None
    today, seen = date.today(), set()
    for day in (today - timedelta(1), today):
        for path in glob.glob("%s/%s/%s*.log" % (LOGS, day.strftime("%Y-%m"), day.isoformat())):
            with open(path, errors="replace") as f:
                seen |= parse_gpu_errors(f)
    last = max(seen) if seen else None
    age = (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() if last else None
    return {"today": sum(t.startswith(today.isoformat()) for t in seen), "last": last, "age": age}


def uptime():
    return {"boot": int(re.search(r"sec = (\d+)", sysctl("kern.boottime")).group(1))}


def parse_network(ifconfig, ports, netstat, now, last):
    """`last` keeps the previous byte counts between calls, so that rates can be worked out."""
    addresses, name = {}, None
    for line in ifconfig.splitlines():
        if line[:1].strip():
            name = line.split(":")[0]
        elif line.split()[:1] == ["inet"] and name != "lo0":
            addresses[name] = line.split()[1]
    labels = {d: p for p, d in re.findall(r"Hardware Port: (.+)\nDevice: (\S+)", ports)}
    rows = []
    for line in netstat.splitlines():
        f = line.split()
        if len(f) < 10 or not f[2].startswith("<Link") or f[0] not in addresses:
            continue
        dev, got, sent = f[0], int(f[-5]), int(f[-2])
        before, last[dev] = last.get(dev), (now, got, sent)
        dt = now - before[0] if before else 0
        ip = addresses[dev]
        tailnet = dev.startswith("utun") and ip.startswith("100.")
        rows.append({"device": dev, "label": "Tailscale" if tailnet else labels.get(dev, dev), "ip": ip,
                     "down": max(0, got - before[1]) / dt if dt else None,
                     "up": max(0, sent - before[2]) / dt if dt else None,
                     "received": got, "sent": sent})
    return rows


_net_last = {}


def network():
    return parse_network(run("/sbin/ifconfig"), run("/usr/sbin/networksetup", "-listallhardwareports"),
                         run("/usr/sbin/netstat", "-ibn"), time.time(), _net_last)


def parse_battery(pmset):
    m = re.search(r"(\d+)%;\s*([^;]+);\s*([^\n]*?)(?:\s+present|$)", pmset, re.M)
    source = re.search(r"drawing from '([^']+)'", pmset)
    return {"source": source.group(1) if source else None,
            "percent": int(m.group(1)) if m else None,
            "state": m.group(2).strip() if m else None,
            "remaining": m.group(3).strip() if m else None}


def battery():
    return parse_battery(run("/usr/bin/pmset", "-g", "batt"))


def build_hardware(profile, product, sysctl, versions):
    """Fixed facts about this Mac. Only the fields named here leave the machine."""
    def first(key):
        return (profile.get(key) or [{}])[0]

    hw, gfx, ram = first("SPHardwareDataType"), first("SPDisplaysDataType"), first("SPMemoryDataType")
    chip = hw.get("chip_type") or hw.get("cpu_type") or sysctl("machdep.cpu.brand_string")
    clusters = []
    try:
        for i in range(int(sysctl("hw.nperflevels"))):
            def level(key, i=i):
                return sysctl("hw.perflevel%d.%s" % (i, key))
            clusters.append({"name": level("name"), "cores": int(level("physicalcpu")),
                             "l1i": int(level("l1icachesize")), "l1d": int(level("l1dcachesize")),
                             "l2": int(level("l2cachesize")), "per_l2": int(level("cpusperl2"))})
    except Exception:
        pass  # Intel Macs have no performance levels
    drives = [{"name": d.get("device_model") or d.get("_name"), "size": d.get("size_in_bytes"),
               "smart": d.get("smart_status"), "trim": d.get("spnvme_trim_support")}
              for c in profile.get("SPNVMeDataType", []) for d in c.get("_items", [])]
    screens = [{"name": s.get("_name"), "resolution": s.get("_spdisplays_resolution") or s.get("spdisplays_resolution"),
                "pixels": s.get("_spdisplays_pixels"), "main": s.get("spdisplays_main") == "spdisplays_yes"}
               for g in profile.get("SPDisplaysDataType", []) for s in g.get("spdisplays_ndrvs", [])]
    health = {}
    for item in profile.get("SPPowerDataType", []):
        info = item.get("sppower_battery_health_info", {})
        if info:
            health = {"cycles": info.get("sppower_battery_cycle_count"),
                      "condition": info.get("sppower_battery_health"),
                      "capacity": info.get("sppower_battery_health_maximum_capacity")}
    spec = SPECS.get(chip.replace("Apple ", ""))
    year = re.search(r"\b(20\d\d)\b", product or "")
    out = {"product": product or hw.get("machine_name"),
           "name": hw.get("machine_name"), "year": year.group(1) if year else None,
           "identifier": hw.get("machine_model"), "model_number": hw.get("model_number"),
           "chip": chip, "cores": int(sysctl("hw.physicalcpu")), "threads": int(sysctl("hw.logicalcpu")),
           "clusters": clusters, "gpu_cores": gfx.get("sppci_cores"),
           "metal": (gfx.get("spdisplays_mtlgpufamilysupport") or "").replace("spdisplays_metal", "Metal ") or None,
           "neural_cores": spec[0] if spec else None, "bandwidth": spec[1] if spec else None,
           "memory": int(sysctl("hw.memsize")), "memory_type": ram.get("dimm_type"),
           "memory_maker": ram.get("dimm_manufacturer"), "unified": sysctl("hw.optional.arm64") == "1",
           "drives": drives, "displays": screens, "battery": health or None,
           "firmware": hw.get("boot_rom_version")}
    out.update(versions)
    return out


def hardware():
    # "mini" leaves serial numbers and hardware UUIDs out, and ioreg is asked for one node only.
    profile = json.loads(run("/usr/sbin/system_profiler", "-json", "-detailLevel", "mini", "SPHardwareDataType",
                             "SPDisplaysDataType", "SPMemoryDataType", "SPNVMeDataType", "SPPowerDataType",
                             timeout=60))
    product = re.search(r'"product-(?:description|name)" = <"([^"]+)">',
                        run("/usr/sbin/ioreg", "-r", "-d", "1", "-p", "IODeviceTree", "-n", "product"))
    versions = {"macos": run("/usr/bin/sw_vers", "-productVersion").strip(),
                "build": run("/usr/bin/sw_vers", "-buildVersion").strip(),
                "kernel": "Darwin " + os.uname().release, "arch": os.uname().machine}
    return build_hardware(profile, product.group(1) if product else None, sysctl, versions)


def fast_parts(temps_bin):
    return {"cpu": cpu, "memory": memory, "gpu": gpu, "temps": lambda: temps(temps_bin),
            "network": network, "battery": battery, "uptime": uptime}


def slow_parts():
    return {"disk": disk, "processes": processes, "model": model, "errors": errors}


def hardware_parts():
    return {"hardware": hardware}
