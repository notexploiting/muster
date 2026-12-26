"""A development hub on port 8788 with made-up devices, for looking at the page.
    /usr/bin/python3 -m tests.demo"""
import math, os, random, tempfile, threading, time

from hub import server

GB = 2 ** 30


def fast(t, busy, nas=False, *, sensors=True):
    wave = (math.sin(t / 300) + 1) / 2
    memory = {"used": (3 if nas else 9) * GB + wave * GB, "total": (6 if nas else 16) * GB, "free_pct": 42,
              "cached": GB, "swap_total": 2 * GB, "swap_used": GB / 4}
    if not nas:
        memory.update(wired=2 * GB, app=5 * GB, compressed=GB, unused=GB)
    out = {"at": t, "cpu": {"busy": round(busy + 30 * wave, 1), "user": 8.0, "system": 4.0,
                            "load": [1.2, 1.4, 1.5], "cores": 4 if nas else 10},
           "memory": memory, "uptime": {"boot": int(t - 200000)},
           "network": [{"device": "eth0" if nas else "en0", "label": "Ethernet" if nas else "Wi-Fi",
                        "ip": None if nas else "192.0.2.10", "down": 1.4e6, "up": 2.2e4,
                        "received": 1, "sent": 1}]}
    if nas:
        chip_max = 40 + 15 * wave
        out["temps"] = {"chip_max": chip_max, "chip_avg": chip_max - 1, "ssd": None, "warning": False}
        if sensors:
            out["temps"]["sensors"] = [["Core 0", chip_max - 2], ["Core 1", chip_max], ["Board", 36.5]]
    else:
        chip_max = 45 + 20 * wave
        out.update(gpu={"busy": int(20 * wave), "mem": GB, "renderer": 12, "tiler": 3, "allocated": 2 * GB},
                   temps={"chip_max": chip_max, "chip_avg": chip_max - 12.25, "ssd": 33.0, "warning": False},
                   battery={"source": "Battery Power", "percent": 76, "state": "discharging",
                            "remaining": "4:10 remaining"})
        if sensors:
            readings = [["PMU tdie%d" % (i % 10 + 1), chip_max - i / 2] for i in range(50)]
            readings.extend([["NAND CH0 temp", 33.0], ["NAND CH1 temp", 32.5],
                             ["gas gauge", 28.2], ["gas gauge", 28.8], ["<img src=x onerror=alert(1)>", 29.0]])
            random.Random(t).shuffle(readings)
            out["temps"]["sensors"] = readings
    return out


def occasional(t, nas=False):
    slow = {"at": t, "disk": {"total": 8e12 if nas else 5e11, "free": 3.1e12 if nas else 3.5e10}}
    if nas:
        hardware = {"product": "Demo Server", "chip": "Example Processor", "cores": 2, "threads": 2,
                    "memory": 6 * GB, "kernel": "Linux 4.4", "arch": "x86_64", "os": "DSM 7.2"}
    else:
        slow.update(processes={"cpu": [{"name": "WindowServer", "cpu": 21.5, "rss": GB // 4}],
                               "mem": [{"name": "Browser Helper", "cpu": 2.0, "rss": GB}]},
                    model={"running": True, "models": [{"identifier": "demo/model-27b", "status": "idle",
                           "contextLength": 131072, "maxContextLength": 262144, "sizeBytes": 20 * GB, "queued": 0}]},
                    errors={"today": 0, "last": None, "age": None})
        hardware = {"product": "Example Laptop (2023)", "name": "Laptop", "year": "2023",
                    "identifier": "Demo14,1", "chip": "Example ARM processor", "cores": 10, "threads": 10,
                    "clusters": [{"name": "Performance", "cores": 6, "l1i": 196608, "l1d": 131072,
                                  "l2": 16777216, "per_l2": 3}], "gpu_cores": "16", "metal": "Metal 4",
                    "neural_cores": 16, "bandwidth": 200, "memory": 16 * GB, "memory_type": "LPDDR5",
                    "unified": True, "macos": "27.0.1", "build": "26A434", "kernel": "Darwin 27.0.0",
                    "arch": "arm64", "drives": [{"name": "APPLE SSD", "size": 5e11, "smart": "Verified",
                    "trim": "Yes"}], "displays": [{"name": "Built-in", "resolution": "3024 x 1964", "main": True}],
                    "battery": {"cycles": 120, "condition": "Good", "capacity": "96%"}}
    return {"slow": slow, "hardware": {"at": t, "hardware": hardware}}


def windows(report):
    """The same made-up readings as a Windows PC would send them: no temperatures or Mac extras."""
    fast_part = report["fast"]
    fast_part.pop("temps", None)
    fast_part["cpu"].pop("load")
    fast_part["memory"] = {k: fast_part["memory"][k] for k in ("used", "total", "free_pct")}
    fast_part["gpu"] = {"busy": fast_part["gpu"]["busy"], "mem": GB}
    fast_part["network"][0].update(device="Wi-Fi", label="Wi-Fi")
    fast_part["battery"] = {"source": "AC Power", "percent": None, "state": None, "remaining": None}
    if "slow" in report:
        report["slow"] = {k: report["slow"][k] for k in ("at", "disk")}
        report["hardware"]["hardware"] = {
            "platform": "windows", "product": "Example Desktop", "chip": "Example 8-core processor", "cores": 8,
            "threads": 16, "memory": 16 * GB, "arch": "AMD64", "os": "Windows 11 Home 25H2", "build": "26200.1",
            "graphics": ["Example graphics card", "Example built-in graphics"], "unified": False,
            "drives": [{"name": "Example SSD", "size": 1e12, "smart": "Healthy"}]}
    return report


def report(t, busy, nas=False, *, sensors=True, **extra):
    return dict({"v": 1, "agent_version": VERSION, "fast": fast(t, busy, nas, sensors=sensors)}, **extra)


def main():
    global VERSION
    os.environ.update(MUSTER_PORT="8788", MUSTER_DATA=tempfile.mkdtemp(prefix="muster-demo-"), MUSTER_NAS="0")
    os.environ.pop("MUSTER_URL", None)
    httpd = server.create(["--dev"])
    store, VERSION = httpd.app.store, httpd.app.versions["mac"]
    now = time.time()
    clock = store.clock
    store.clock = lambda: now - 366 * 86400
    store.ensure_nas("Demo Server", "DEMO00000001")
    devices = [("nas", 5, True, 0)]
    for i, (name, busy, off_for) in enumerate((("Office Mac", 12, 0), ("Laptop", 30, 2 * 3600),
                                               ("<img src=x onerror=alert(1)>", 3, 0))):
        code, _ = store.new_code()
        devices.append((store.enrol(code, name, None, "C02DEMO0000%d" % i)[0], busy, False, off_for))
    legacy_mac = devices[-1][0]  # The odd-named Mac still reports the old temperature format.
    code, _ = store.new_code()
    pc = store.enrol(code, "Desktop PC", None, "PCDEMO000001", "windows")[0]
    devices.append((pc, 45, False, 0))
    linux = store.enrol(store.new_code()[0], "Linux workstation", platform="linux")[0]
    devices.append((linux, 22, True, 0))

    def made(device, t, busy, nas, sensors=True, **extra):
        if device == linux:
            data = report(t, busy, nas, sensors=sensors, **extra)
            data["agent_version"] = httpd.app.versions["linux"]
            data["fast"]["agent_update"] = "Automatic"
            if "hardware" in data:
                hardware = data["hardware"]["hardware"]
                hardware.update(platform="linux", os="Example Linux", kernel="Linux 6.1", cores=4, threads=4)
                hardware.pop("product", None)
            return data
        if device != pc:
            return report(t, busy, nas, sensors=sensors, **extra)
        return dict(windows(report(t, busy, nas, sensors=False, **extra)),
                    agent_version=httpd.app.versions["windows"])
    code, _ = store.new_code()
    old = store.enrol(code, "Old iMac", None, "C02DEMOOLD01")[0]
    store.clock = clock
    store.ingest(old, report(now - 30 * 86400, 20, sensors=False, **occasional(now - 30 * 86400)))
    store.retire(old)
    # A year of hourly summaries, made up, so the long charts have something to draw.
    for device, busy, nas, _ in devices:
        rows = []
        for h in range(1, 366 * 24):
            t = int(now) - int(now) % 3600 - h * 3600
            wave = (math.sin(h / 50) + 1) / 2
            avg = busy + 25 * wave
            rows.append((device, t, avg, None if nas else 15 * wave, 4e9 + 2e9 * wave, None if device == pc else 40 + 15 * wave,
                         min(100, avg + 30 * (h % 97 == 0) + 10), None if nas else 30 * wave, 5e9 + 2e9 * wave,
                         None if device == pc else 55 + 20 * wave, 60))
        with store.db:
            store.db.executemany("INSERT OR IGNORE INTO hours VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    # A month of speed tests, made up. The server's connection steps up half way; the office computer's
    # latest test failed, and the retired and odd-named devices have none.
    results = {}
    with store.db:  # results older than the devices themselves would otherwise be refused
        store.db.execute("UPDATE devices SET cleared_at=0")
    for device, busy, nas, off_for in devices[:3]:
        for k in range(30 * 4, -1, -1):
            t = now - off_for - k * 6 * 3600 - 1800
            faster = nas and k < 60
            down = (180 if faster else 90 if nas else 420) + 15 * math.sin(k / 3)
            results[device] = {"t": t, "down": down, "up": (22 if faster else 10) + math.sin(k), "ping": 18.0,
                               "server": "Demo City"}
            store.ingest(device, {"v": 1, "speed": {"at": t, "failed": None, "result": results[device]}})
    office = devices[1][0]
    store.ingest(office, {"v": 1, "speed": {"at": now, "failed": now, "result": results[office]}})
    # A laptop with three months of daily health readings and an OS upgrade.
    laptop, _, _, off_for = devices[2]
    for days in range(90, 0, -1):
        t = now - off_for - days * 86400
        store.clock = lambda: t
        section = occasional(t)["hardware"]
        hardware = section["hardware"]
        hardware["battery"].update(capacity="%d%%" % (96 + days // 24), cycles=120 - days)
        if days > 20:
            hardware.update(macos="27.0", build="26A400")
        store.ingest(laptop, {"v": 1, "hardware": section})
    for device, busy, nas, off_for in devices:
        end = now - off_for
        times = list(range(int(now - 7 * 86400), int(now - 3600), 60)) + list(range(int(now - 3600), int(now), 5))
        for t in times:
            asleep = now - 2400 < t < now - 1200 or now - 3 * 86400 < t < now - 2.5 * 86400
            if t <= end and (nas or not asleep):
                store.clock = lambda t=t: t
                store.ingest(device, made(device, t, busy, nas, sensors=False))
        store.clock = lambda end=end: end
        store.ingest(device, made(device, end, busy, nas, sensors=device != legacy_mac, **occasional(end, nas)))
    store.clock = clock

    def keep_alive():
        while True:
            for device, busy, nas, off_for in devices:
                if not off_for:
                    try:
                        t = time.time()
                        store.ingest(device, made(device, t, busy, nas, sensors=device != legacy_mac, **occasional(t, nas)))
                    except Exception:
                        pass  # removed from the page
            time.sleep(5)

    threading.Thread(target=keep_alive, daemon=True).start()
    print("Demo dashboard: %s" % httpd.app.url, flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
